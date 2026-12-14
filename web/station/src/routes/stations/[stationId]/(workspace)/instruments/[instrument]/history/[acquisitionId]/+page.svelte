<script module lang="ts">
  import { SvelteMap, SvelteSet } from 'svelte/reactivity';

  // Each run's open folders and picked status, kept while the app is open, so they stay when you switch tabs or runs.
  class RunView {
    readonly opened: SvelteSet<string>;
    status = $state<string | null>(null);
    constructor(open: string[]) {
      this.opened = new SvelteSet(open);
    }
  }
  const views = new SvelteMap<string, RunView>();
</script>

<script lang="ts">
  import { untrack } from 'svelte';

  import { page } from '$app/state';
  import type { ImageRecord } from '$lib/core/records';
  import { folderOf, imagesOf, statusOf, whereOf } from '$lib/core/records';
  import { Prefs } from '$lib/ui/prefs';
  import StatusLabel from '$lib/ui/StatusLabel.svelte';
  import { Button, CopyButton, copyText, DropdownMenu } from '@voxel/kit';
  import { displayName } from '@voxel/kit/format';
  import { Check, ChevronRight, ChevronsDownUp, ChevronsUpDown, Copy, FoldHorizontal } from '@voxel/kit/icons';

  import { getShownAcquisition } from './acquisition';

  const shown = getShownAcquisition();
  const record = $derived(shown.record);
  const folder = $derived(folderOf(record));

  // The images as their folders on disk: task, volume, profile, channel, then the camera's image. A folder's status is
  // the worst status inside it, so a closed folder still shows a problem; a volume also counts its own.
  type FileNode = { name: string; path: string; status: string; kids: FileNode[]; image?: ImageRecord; id?: string };
  const WORST_FIRST = [
    'failed',
    'partial',
    'gaps',
    'interrupted',
    'cancelled',
    'skipped',
    'collecting',
    'running',
    'pending'
  ];
  const worstOf = (statuses: string[]): string =>
    WORST_FIRST.find((status) => statuses.includes(status)) ??
    statuses.find((status) => status !== 'completed') ??
    'completed';
  const tree = $derived.by(() => {
    const root: FileNode = { name: '', path: folder, status: '', kids: [] };
    const child = (parent: FileNode, name: string, status = ''): FileNode => {
      let found = parent.kids.find((kid) => kid.name === name);
      if (!found) parent.kids.push((found = { name, path: `${parent.path}/${name}`, status, kids: [] }));
      return found;
    };
    record.visits.forEach((visit, index) => {
      const volume = child(child(root, visit.folder), String(index).padStart(6, '0'), statusOf(visit));
      volume.id = `volume-${index}`;
      for (const { channel, camera, image } of imagesOf(visit)) {
        const at = child(child(volume, visit.profile), channel);
        // A place that failed, such as an upload, marks the image failed, so it shows with 1 place too.
        const failed = image.locations.some((location) => location.status === 'failed');
        child(at, `${camera}.ome.zarr`, failed ? 'failed' : (image.status ?? statusOf(visit))).image = image;
      }
    });
    const settle = (node: FileNode): string =>
      (node.status = worstOf([node.status, ...node.kids.map(settle)].filter(Boolean)));
    root.kids.forEach(settle);
    return root.kids;
  });
  const files = $derived.by(() => {
    const leaves = (node: FileNode): FileNode[] => (node.image ? [node] : node.kids.flatMap(leaves));
    return tree.flatMap(leaves);
  });
  // Only what was written has a path to copy: a skipped volume made no folder.
  const written = (node: FileNode): boolean => (node.image ? node.image.locations.length > 0 : node.kids.some(written));
  // Each image status in the run with its count, worst first. A picked status shows only its images.
  const counts = $derived.by(() => {
    const order = [...WORST_FIRST, 'completed'];
    const by = new Map<string, number>();
    for (const file of files) by.set(file.status, (by.get(file.status) ?? 0) + 1);
    return [...by].sort(([a], [b]) => order.indexOf(a) - order.indexOf(b));
  });
  const holds = (node: FileNode): boolean => (node.image ? node.status === status : node.kids.some(holds));
  const visible = (node: FileNode): boolean => status === null || holds(node);
  // With Join paths on, a folder that holds only 1 folder shares its row, as `000002/gfp/gfp`. The row keeps the top
  // folder's status and anchor, and holds the last folder's contents.
  const rowOf = (top: FileNode): { node: FileNode; name: string } => {
    let [node, name] = [top, top.name];
    while (Prefs.joinPaths.get() && node.kids.length === 1 && !node.kids[0].image) {
      node = node.kids[0];
      name += `/${node.name}`;
    }
    return { node, name };
  };
  // The open folders. A run opens with its tasks open; a link from an error opens its volume and all in it.
  const folders = $derived.by(() => {
    const of = (node: FileNode): FileNode[] => (node.image ? [] : [node, ...node.kids.flatMap(of)]);
    return tree.flatMap(of);
  });
  $effect(() => {
    if (!views.has(record.id)) views.set(record.id, new RunView(untrack(() => tree.map((task) => task.path))));
  });
  const view = $derived(views.get(record.id) ?? new RunView([]));
  const opened = $derived(view.opened);
  // The picked status, while the run still has images with it.
  const status = $derived(counts.some(([value]) => value === view.status) ? view.status : null);
  const linked = $derived.by(() => {
    const visit = record.visits[Number(page.url.hash.replace('#volume-', ''))];
    return visit && page.url.hash ? `${folder}/${visit.folder}/${page.url.hash.slice(8).padStart(6, '0')}` : '';
  });
  // The volume a live run is writing, so its folders open as the run moves on.
  const writing = $derived.by(() => {
    const index = record.visits.findIndex((visit) => visit.status === 'running');
    return index < 0 ? '' : `${folder}/${record.visits[index].folder}/${String(index).padStart(6, '0')}`;
  });
  $effect(() => {
    const paths = [linked, writing].filter(Boolean);
    untrack(() =>
      folders.forEach(
        (at) =>
          paths.some((path) => `${path}/`.startsWith(`${at.path}/`) || at.path.startsWith(`${path}/`)) &&
          opened.add(at.path)
      )
    );
  });
  const allOpen = $derived(folders.every((at) => opened.has(at.path)));
  const toggle = (path: string): unknown => (opened.has(path) ? opened.delete(path) : opened.add(path));
  // The image whose path was copied last from its menu of places, shown as a check for a moment.
  let copied = $state<string | null>(null);
  let copiedTimer: ReturnType<typeof setTimeout> | undefined;
  async function copyPath(key: string, path: string): Promise<void> {
    if (!(await copyText(path))) return;
    copied = key;
    clearTimeout(copiedTimer);
    copiedTimer = setTimeout(() => (copied = null), 1500);
  }
</script>

<!-- 1 row for each folder and image, its name indented by its depth. At the right: an image's frames, the status
     dot, and a copy button. -->
{#snippet branch(nodes: FileNode[], depth: number)}
  {#each nodes.filter(visible) as top (top.path)}
    {@const { node, name } = rowOf(top)}
    {@const open = status !== null || opened.has(node.path)}
    <li>
      <div
        id={top.id}
        class="flex scroll-mt-16 items-start gap-2 border-t border-line-faint py-0.5 pr-2.5 target:bg-element-hover"
        style:padding-left="calc(var(--spacing) * 2.5 + {depth}rem)"
      >
        {#if node.image}
          <span class="flex min-h-ui-xs min-w-0 flex-1 items-center gap-1 pl-ui-xs wrap-anywhere">{name}</span>
          <span class="flex h-ui-xs items-center whitespace-nowrap text-fg-muted tabular-nums"
            >{node.image.frames_collected} of {node.image.transform.shape[0]}</span
          >
        {:else}
          <button
            type="button"
            class="flex min-h-ui-xs min-w-0 flex-1 items-center gap-1 rounded-sm text-left wrap-anywhere hover:text-fg"
            aria-expanded={open}
            onclick={() => toggle(node.path)}
          >
            <ChevronRight
              class={['size-ui-xs shrink-0 p-1 text-fg-muted transition-transform', open && 'rotate-90']}
              aria-hidden="true"
            />
            {name}
          </button>
        {/if}
        <StatusLabel value={top.status} shown="dot" />
        {#if node.image && node.image.locations.length > 1}
          {@const image = node.image}
          <DropdownMenu.Root>
            <DropdownMenu.Trigger
              class="grid size-ui-xs shrink-0 place-items-center rounded-sm text-fg-muted hover:bg-element-hover hover:text-fg data-[state=open]:bg-element-hover"
              title="Copy path"
              aria-label="Copy path"
            >
              {#if copied === node.path}
                <Check class="size-3 text-success-fg" aria-hidden="true" />
              {:else}
                <Copy class="size-3" aria-hidden="true" />
              {/if}
            </DropdownMenu.Trigger>
            <DropdownMenu.Content align="end" class="max-w-xl">
              {#each image.locations as location, place (place)}
                {@const where = whereOf(location)}
                <DropdownMenu.Item onclick={() => copyPath(node.path, where)}>
                  <span class="w-24 shrink-0 text-fg-muted">{displayName(location.role)}</span>
                  {#if location.status}<StatusLabel value={location.status} />{/if}
                  <span class="min-w-0 truncate font-mono [direction:rtl]" title={where}>&lrm;{where}</span>
                </DropdownMenu.Item>
              {/each}
            </DropdownMenu.Content>
          </DropdownMenu.Root>
        {:else if written(node)}
          <CopyButton text={node.image ? whereOf(node.image.locations[0]) : node.path} label="Copy path" />
        {:else}
          <span class="size-ui-xs shrink-0"></span>
        {/if}
      </div>
      {#if node.kids.length > 0 && open}
        <ul>{@render branch(node.kids, depth + 1)}</ul>
      {/if}
    </li>
  {/each}
{/snippet}

<div class="overflow-hidden frame-tinted text-sm">
  <!-- Each image status in the run, with the dot and word its rows show, and a count. A click shows only its images;
       a second click shows all. -->
  <!-- A kit section header's height and side padding, as the Log tab's top row. Its icon buttons line up with the
       rows' columns: Expand over the dots, Join paths over the copy buttons. -->
  <div class="flex h-10 items-center gap-2 border-b border-line-faint px-2.5">
    {#each counts as [value, count] (value)}
      <Button
        variant="quiet"
        size="xs"
        aria-pressed={status === value}
        onclick={() => (view.status = status === value ? null : value)}
        ><StatusLabel {value} /><span class="text-fg-muted tabular-nums">{count}</span></Button
      >
    {/each}
    <Button
      variant="quiet"
      size="icon-sm"
      class="ml-auto size-ui-xs"
      disabled={status !== null}
      title={allOpen ? 'Collapse all' : 'Expand all'}
      aria-label={allOpen ? 'Collapse all' : 'Expand all'}
      onclick={() => (allOpen ? opened.clear() : folders.forEach((at) => opened.add(at.path)))}
    >
      {#if allOpen}
        <ChevronsDownUp class="size-3.5" aria-hidden="true" />
      {:else}
        <ChevronsUpDown class="size-3.5" aria-hidden="true" />
      {/if}
    </Button>
    <Button
      variant="quiet"
      size="icon-sm"
      class="size-ui-xs"
      aria-pressed={Prefs.joinPaths.get()}
      title="Join paths"
      aria-label="Join paths"
      onclick={() => Prefs.joinPaths.set(!Prefs.joinPaths.get())}
      ><FoldHorizontal class="size-3.5" aria-hidden="true" /></Button
    >
  </div>
  <ul class="[&>li:first-child>div]:border-t-0">{@render branch(tree, 0)}</ul>
</div>
{#if files.length === 0}
  <p class="text-sm text-fg-muted">No images</p>
{/if}
