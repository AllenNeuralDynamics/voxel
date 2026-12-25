<script lang="ts">
  import type { Snippet } from 'svelte';

  import { imagePath } from '$lib/models/acquisition';
  import type { Volume } from '$lib/models/acquisition';
  import { imageDetails, volumeStorage } from '$lib/ui/acquisition';
  import { STATUS_TONES } from '$lib/ui/levels';
  import { buttonVariants, CopyButton, Select, Popover } from '@voxel/kit';
  import { displayName } from '@voxel/kit/format';
  import { CircleAlert, Database, X } from '@voxel/kit/icons';

  import { useRun } from './run.svelte';

  let { volume }: { volume: Volume } = $props();
  const run = useRun();
  const { selection } = run;
  const stores = $derived(run.rawData.storage);
  const options = $derived(new Map(stores.map((store) => [store.key, store])));
  const { selected, counts } = $derived(volumeStorage(stores, volume.images, selection.preferredStorage));
  const folder = $derived(selected?.path);
  const storageLabel = $derived(selected && selected.name + ' / ' + displayName(selected.role));
  const coverageLabel = $derived(
    selected
      ? storageLabel +
          ', ' +
          (counts.get(selected.key) ?? 0) +
          ' of ' +
          volume.images.length +
          ' images with recorded paths'
      : 'No recorded paths'
  );
</script>

{#snippet imagePopover(title: string, triggerLabel: string, triggerClass: string, trigger: Snippet, children: Snippet)}
  <Popover.Root>
    <Popover.Trigger aria-label={triggerLabel} class={triggerClass}>
      {@render trigger()}
    </Popover.Trigger>
    <Popover.Content
      role="dialog"
      aria-label={title}
      align="end"
      collisionPadding={10}
      class="z-60 max-h-[min(70dvh,var(--bits-popover-content-available-height))] w-[min(26rem,92vw)] overflow-auto text-sm tabular-nums"
    >
      <header
        class="sticky top-0 z-10 flex min-h-ui-lg items-center justify-between gap-2 border-b border-line-faint bg-floating py-1.5 pr-2 pl-3.5"
      >
        <h4 class="text-base font-medium wrap-anywhere">{title}</h4>
        <Popover.Close class={buttonVariants({ variant: 'quiet', size: 'icon-sm' })} aria-label="Close">
          <X aria-hidden="true" class="size-3.5" />
        </Popover.Close>
      </header>
      {@render children()}
    </Popover.Content>
  </Popover.Root>
{/snippet}

<section class="min-w-0 overflow-y-auto px-inset pb-2.5">
  <header class="relative flex h-(--section-heading) items-center justify-between gap-2">
    <h3 class="text-base font-medium">Images</h3>
    {#if selected}
      <div class="relative max-w-[70%] min-w-0">
        <Database
          class="pointer-events-none absolute top-1/2 left-1.5 z-10 size-3 -translate-y-1/2"
          aria-hidden="true"
        />
        <Select
          aria-label="Image storage"
          title={coverageLabel}
          align="end"
          size="xs"
          class="w-auto max-w-full pl-6 text-sm"
          value={selected.key}
          options={[...options.keys()]}
          formatLabel={(key) => options.get(key)!.label}
          onChange={(key) => (selection.preferredStorage = key)}
        >
          {#snippet trailing(key)}
            {@const store = options.get(key)!}
            <span class="option-details flex items-baseline gap-2 text-sm text-fg-muted">
              {#if store.label !== store.path}{displayName(store.role)}{/if}
              <span class="tabular-nums">{counts.get(key) ?? 0}/{volume.images.length}</span>
            </span>
          {/snippet}
        </Select>
      </div>
    {/if}
    <span class="sr-only" role="status">{coverageLabel}</span>
  </header>

  <dl class="channels grid items-start gap-x-2.5 gap-y-1.5" aria-label={'Images in volume ' + volume.index}>
    {#each Map.groupBy(volume.images, (row) => row.channel) as [channel, cameras] (channel)}
      {@const missing = cameras.every(({ image }) => image.file?.root !== selected?.key)}
      <dt class="flex h-(--image-row) items-center text-fg-muted" class:dimmed={selected && missing}>
        <span class="truncate" title={channel}>{channel}</span>
      </dt>
      <dd class="min-w-0 divide-y divide-line-muted rounded-sm bg-tint">
        {#each cameras as { camera, image, report: outcome } (camera)}
          {@const note = imageDetails(image, outcome)}
          {@const count = image.frames_collected.toLocaleString()}
          {@const total = image.transform.shape[0].toLocaleString()}
          {@const name = channel + ' / ' + camera}
          {@const text = imagePath(selected, image.file)}
          {@const absent = selected ? 'No recorded path at ' + storageLabel : 'No recorded path'}
          {@const copyLabel = 'Copy path for ' + name + ' at ' + storageLabel}
          <div class="camera" class:missing={selected && !text} title={!text ? absent : undefined}>
            <span class="name truncate" title={camera}>{camera}</span>
            <div class="flex items-baseline justify-end gap-1 whitespace-nowrap tabular-nums">
              {#if note.dropped.count}
                {#snippet frames()}{count}{/snippet}
                {#snippet dropped()}
                  <div class="grid gap-1.5 p-3.5">
                    <p>{count} of {total} frames collected</p>
                    <p class="wrap-anywhere text-warning-fg">
                      {note.dropped.count === 1 ? 'Dropped frame' : 'Dropped frames'}
                      {note.dropped.indices}
                    </p>
                  </div>
                {/snippet}
                {@render imagePopover(
                  name,
                  count + ' frames, ' + note.dropped.count + ' dropped, show frame numbers for ' + name,
                  'text-warning-fg underline decoration-dotted underline-offset-3 hover:decoration-solid',
                  frames,
                  dropped
                )}
                <span class="text-fg-muted">{image.frames_collected === 1 ? 'frame' : 'frames'}</span>
              {:else if outcome.coverage === 'collecting' || outcome.coverage === 'partial'}
                <span
                  class="value relative"
                  class:text-warning-fg={outcome.coverage === 'partial'}
                  title={displayName(outcome.coverage)}
                >
                  {count} / {total}<span class="sr-only"> frames, {displayName(outcome.coverage)}</span>
                </span>
              {:else if outcome.coverage === 'completed'}
                <span class="value" title={note.file}
                  >{count} <span class="text-fg-muted">{image.frames_collected === 1 ? 'frame' : 'frames'}</span></span
                >
              {:else}
                <span class={['value', STATUS_TONES[outcome.coverage]]}>{displayName(outcome.coverage)}</span>
              {/if}
            </div>
            <div class="flex items-center justify-center">
              {#if note.file === 'Write failed'}
                {#snippet errorIcon()}<CircleAlert class="size-3.5" aria-hidden="true" />{/snippet}
                {#snippet failure()}
                  <div class="grid gap-2 p-3.5">
                    <p class="text-danger-fg">Writer close unconfirmed</p>
                    {#if text}
                      <div class="flex items-center justify-between gap-2">
                        <span>Recorded image path</span>
                        <CopyButton {text} label={copyLabel} />
                      </div>
                    {:else}
                      <p>{absent}</p>
                    {/if}
                  </div>
                {/snippet}
                {@render imagePopover(
                  name,
                  'Write failed for ' + name,
                  buttonVariants({ variant: 'quiet', size: 'icon-sm', class: 'text-danger-fg' }),
                  errorIcon,
                  failure
                )}
              {:else if text}
                {#key text}
                  <CopyButton {text} class="size-ui-sm" label={copyLabel} />
                {/key}
              {:else}
                <span class="relative block w-ui-sm text-center text-fg-muted" title={absent}>
                  <span aria-hidden="true">–</span><span class="sr-only">{absent}</span>
                </span>
              {/if}
            </div>
          </div>
        {/each}
      </dd>
    {/each}
  </dl>

  <dl class="mt-2.5 grid gap-1">
    <dt class="text-fg-muted">Run folder</dt>
    <dd class="field">
      {#if folder && selected}
        {@const path = selected.displayPath}
        {@const end = Math.max(path.lastIndexOf('/'), path.lastIndexOf('\\')) + 1}
        <code class="flex min-w-0 text-xs whitespace-pre" title={folder}>
          <span class="truncate">{path.slice(0, end)}</span><span class="max-w-[60%] shrink-0 truncate"
            >{path.slice(end)}</span
          >
        </code>
        {#key folder}
          <CopyButton text={folder} class="size-ui-sm" label={'Copy run folder at ' + storageLabel} />
        {/key}
      {:else}
        <span class="col-span-full text-fg-muted">No recorded paths</span>
      {/if}
    </dd>
  </dl>
</section>

<style>
  /* The kit Select renders its menu in a portal, outside this heading. */
  header .option-details {
    display: none;
  }
  .channels {
    grid-template-columns: var(--property-label) minmax(0, 1fr);
  }
  .field,
  .camera {
    display: grid;
    align-items: center;
    height: var(--image-row);
    padding-inline: 0.65rem 0.15rem;
    gap: 0.55rem;
  }
  .field {
    grid-template-columns: minmax(0, 1fr) var(--ui-sm);
    border-radius: var(--radius-sm);
    background: var(--tint);
  }
  .camera {
    grid-template-columns: minmax(0, 1fr) max-content var(--ui-sm);
  }
  .dimmed,
  .missing .name,
  .missing .value {
    opacity: 0.5;
  }
</style>
