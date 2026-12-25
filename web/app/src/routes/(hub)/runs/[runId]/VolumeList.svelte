<script lang="ts">
  import { tick } from 'svelte';

  import { describeVolume } from '$lib/ui/acquisition';
  import { STATUS_TONES } from '$lib/ui/levels';
  import { Button, buttonVariants, DropdownMenu } from '@voxel/kit';
  import { displayName } from '@voxel/kit/format';
  import { Ban, Check, ChevronDown, CircleAlert, Loader, Minus } from '@voxel/kit/icons';

  import { useRun } from './run.svelte';
  import { navigate, presets, unfiltered, type Choice, type Outcome, type TaskGroup } from './volumes';

  let { open, within }: { open: (choice: Choice) => void; within?: TaskGroup } = $props();
  const { selection } = useRun();
  const { results, current: selected } = $derived(selection);

  let list = $state<HTMLDivElement>();
  let height = $state(0);
  const selectedRow = () => list?.querySelector<HTMLButtonElement>('[aria-pressed=true]');
  const position = $derived(selected.volume?.index ?? selected.group?.task);

  // Live updates can change the selected volume while a different row still has focus.
  async function rowKey(event: KeyboardEvent, choice: Choice) {
    if (event.altKey || event.ctrlKey || event.metaKey || event.shiftKey) return;
    if (!['Enter', 'ArrowLeft', 'ArrowRight', 'ArrowDown', 'ArrowUp', 'Home', 'End'].includes(event.key)) return;
    event.preventDefault();
    if (event.key === 'Enter') return open(choice);
    if (event.key === 'ArrowRight' && selected.volume) return open({ kind: 'volume', index: selected.volume.index });
    const next = navigate(results.groups, selected, event.key);
    if (!next) return;
    selection.pick(next);
    await tick();
    selectedRow()?.focus({ preventScroll: true });
  }

  // Scroll within the list only. Leave room for both sticky headers.
  $effect(() => {
    if (within || !height || !list) return;
    void results.filter;
    void position;
    const row = selectedRow()?.closest('tr');
    const body = row?.closest('tbody');
    if (!row || !body) return;
    const top =
      row.offsetTop -
      (list.querySelector('thead')?.offsetHeight ?? 0) -
      (row === body.rows[0] ? 0 : body.rows[0].offsetHeight);
    const bottom = row.offsetTop + row.offsetHeight;
    if (row.contains(document.activeElement) && row === body.rows[0]) return;
    if (top < list.scrollTop || row === body.rows[0]) list.scrollTop = top;
    else if (bottom > list.scrollTop + height) list.scrollTop = bottom - height;
  });

  const { filter, taskCounts, counts, presetCounts } = $derived(results);
  const { tasks, statuses } = $derived(filter);
  const preset = $derived(
    presets.find((p) => p.statuses.length === statuses.length && statuses.every((s) => p.statuses.includes(s)))
  );
  // Order by acquisition stage. Keep an explicit choice available when the last matching image changes state.
  const order: Outcome[] = [
    'pending',
    'running',
    'collecting',
    'writing',
    'completed',
    'partial',
    'gaps',
    'failed',
    'write failed',
    'interrupted',
    'cancelled',
    'skipped'
  ];
  const options = $derived(order.filter((s) => counts.has(s) || (!preset && statuses.includes(s))));
  const taskLabel = $derived(!tasks.length ? 'All tasks' : tasks.length === 1 ? tasks[0] : tasks.length + ' tasks');
  const statusLabel = $derived(
    !statuses.length ? 'All statuses' : (preset?.label ?? statuses.map(displayName).join(', '))
  );

  function toggle<T>(values: readonly T[], value: T) {
    return values.includes(value) ? values.filter((v) => v !== value) : [...values, value];
  }

  function toggleStatus(status: Outcome) {
    // A preset tracks future outcomes too. Editing its checkboxes starts from the choices in the menu.
    const current = preset ? options.filter((s) => statuses.includes(s)) : statuses;
    selection.filterBy({ tasks, statuses: toggle(current, status) });
  }

  const trigger = buttonVariants({
    variant: 'secondary',
    size: 'sm',
    class: 'relative min-w-0 shrink text-sm aria-expanded:bg-element-selected'
  });
  const item = 'min-h-ui-sm py-1 text-sm';
</script>

{#snippet heading(field: string, unit: string)}
  <DropdownMenu.Label class="flex justify-between gap-3 text-xs font-normal text-fg-muted">
    <span>{field}</span>
    <span>{unit}</span>
  </DropdownMenu.Label>
  <DropdownMenu.Separator />
{/snippet}

{#snippet shortcut(label: string, current: boolean, count: number, choose: () => void)}
  <DropdownMenu.Item class={item} aria-current={current ? 'true' : undefined} onSelect={choose}>
    <span class="grid size-3.5 shrink-0 place-items-center" aria-hidden="true">
      {#if current}<Check class="size-3.5" />{/if}
    </span>
    <span class="flex-1">{label}</span>
    <span class="text-fg-muted tabular-nums">{count.toLocaleString()}</span>
  </DropdownMenu.Item>
{/snippet}

{#snippet option(label: string, checked: boolean, count: number, change: () => void)}
  <DropdownMenu.CheckboxItem
    class={item}
    textValue={label}
    {checked}
    indicator={false}
    closeOnSelect={false}
    onCheckedChange={change}
  >
    <span
      aria-hidden="true"
      class={[
        'grid size-3.5 shrink-0 place-items-center rounded-sm border',
        checked ? 'border-accent bg-accent text-on-accent' : 'border-control-line bg-element-bg'
      ]}
    >
      {#if checked}<Check class="size-3" />{/if}
    </span>
    <span class="min-w-0 flex-1 wrap-anywhere">{label}</span>
    <span class="text-fg-muted tabular-nums">{count.toLocaleString()}</span>
  </DropdownMenu.CheckboxItem>
{/snippet}

{#if !within}
  {@const count = results.matching.size}
  <header
    class="flex min-h-app-bar flex-wrap items-center justify-between gap-2 border-b border-line-muted px-inset py-2"
  >
    <h2 class="flex shrink-0 items-baseline gap-2 font-medium outline-none" tabindex="-1" data-inspector-focus>
      Volumes
      <span class="relative text-sm font-normal whitespace-nowrap text-fg-muted tabular-nums" role="status">
        {count.toLocaleString()}{#if selection.filtered}<span class="@max-[26rem]/inspector:sr-only">
            {count === 1 ? ' match' : ' matches'}
          </span>{/if}
      </span>
    </h2>
    <div class="flex min-w-0 items-center gap-1.5">
      {#if taskCounts.size > 1}
        <DropdownMenu.Root>
          <DropdownMenu.Trigger
            class={[trigger, tasks.length && 'border-line-selected bg-element-selected']}
            aria-label={taskLabel + ', filter by task'}
            title={tasks.length ? tasks.join(', ') : 'Filter by task'}
          >
            <span class="truncate">{taskLabel}</span>
            <ChevronDown aria-hidden="true" class="size-3" />
          </DropdownMenu.Trigger>
          <DropdownMenu.Content
            align="start"
            class="z-60 max-w-[min(22rem,90vw)] min-w-44"
            aria-label="Tasks, counts in volumes"
          >
            {@render heading('Task', 'Volumes')}
            {@render shortcut(
              'All tasks',
              !tasks.length,
              [...taskCounts.values()].reduce((sum, n) => sum + n, 0),
              () => selection.filterBy({ tasks: [], statuses })
            )}
            <DropdownMenu.Separator />
            {#each taskCounts as [task, count] (task)}
              {@render option(task, tasks.includes(task), count, () =>
                selection.filterBy({ tasks: toggle(tasks, task), statuses })
              )}
            {/each}
          </DropdownMenu.Content>
        </DropdownMenu.Root>
      {/if}
      <DropdownMenu.Root>
        <DropdownMenu.Trigger
          class={[trigger, statuses.length && 'border-line-selected bg-element-selected']}
          title={statuses.length ? statusLabel : 'Filter by volume status'}
        >
          {#if preset || statuses.length === 1}
            <span class="truncate">{statusLabel}</span>
          {:else}
            {#if statuses.length === 2}
              <span class="hidden truncate @min-[29rem]:block">{statusLabel}</span>
            {/if}
            <span class={['truncate', statuses.length === 2 && '@min-[29rem]:hidden']}>{statuses.length} statuses</span>
          {/if}
          <span class="sr-only">, filter by volume status</span>
          <ChevronDown aria-hidden="true" class="size-3" />
        </DropdownMenu.Trigger>
        <DropdownMenu.Content align="start" class="z-60 min-w-44" aria-label="Status, counts in volumes">
          {@render heading('Status', 'Volumes')}
          {#each presets as p (p.label)}
            {@render shortcut(
              p.statuses.length ? p.label : 'All statuses',
              preset === p,
              presetCounts.get(p.label) ?? 0,
              () => selection.filterBy({ tasks, statuses: p.statuses })
            )}
          {/each}
          {#if options.length}
            <DropdownMenu.Separator />
            {#each options as status (status)}
              {@render option(displayName(status), statuses.includes(status), counts.get(status) ?? 0, () =>
                toggleStatus(status)
              )}
            {/each}
          {/if}
        </DropdownMenu.Content>
      </DropdownMenu.Root>
    </div>
  </header>
{/if}

<div
  bind:this={list}
  bind:clientHeight={height}
  class={[
    'text-sm tabular-nums',
    within ? '' : 'relative col-start-1 row-start-2 min-h-0 overflow-auto [overflow-anchor:none]'
  ]}
>
  <table
    class="relative w-full table-fixed border-separate border-spacing-0 text-left"
    aria-label={within ? 'Volumes in ' + within.task : 'Acquisition volumes'}
  >
    <thead
      ><tr>
        <th scope="col" class="w-(--volume-width) pl-inset">Vol.</th>
        <th scope="col">Profile</th>
        <th scope="col" class="w-[7.6rem] pr-inset text-right" title="Collected / planned frames across all cameras"
          >Frames</th
        >
      </tr></thead
    >
    {#each within ? [within] : results.groups as group (group.task)}
      {@const activeTask = selected.kind === 'task' && selected.group === group}
      <tbody>
        {#if !within}
          {@const taskChoice = { kind: 'task', task: group.task } as const}
          <tr class:active={activeTask}>
            <th scope="rowgroup" colspan="3" class="task">
              <div class="flex items-center">
                <button
                  type="button"
                  tabindex="-1"
                  class="identity h-ui-md truncate px-inset text-left font-medium"
                  aria-label={group.task + ', inspect task'}
                  title={'Inspect task ' + group.task}
                  onclick={() => open(taskChoice)}>{group.task}</button
                >
                <button
                  type="button"
                  data-navigator
                  aria-pressed={activeTask}
                  tabindex={activeTask ? 0 : -1}
                  aria-label={'Select task ' + group.task}
                  title={'Select task ' + group.task}
                  onclick={() => selection.pick(taskChoice)}
                  ondblclick={() => open(taskChoice)}
                  onkeydown={(event) => rowKey(event, taskChoice)}
                  class="h-ui-md min-w-fit flex-1 pr-inset text-right font-normal whitespace-nowrap text-fg-muted"
                >
                  {group.volumes.length.toLocaleString()}
                  {group.volumes.length === 1 ? 'volume' : 'volumes'}
                </button>
              </div>
            </th>
          </tr>
        {/if}
        {#each group.volumes as volume (volume.index)}
          {@const choice = { kind: 'volume', index: volume.index } as const}
          {@const active = selected.volume?.index === volume.index}
          {@const status = volume.report.status}
          {@const { label, warning } = describeVolume(volume)}
          {@const Icon =
            status === 'skipped' || status === 'pending'
              ? Minus
              : status === 'cancelled'
                ? Ban
                : status === 'running'
                  ? Loader
                  : CircleAlert}
          <tr
            class="volume relative"
            class:active
            class:preview={selection.previewId === String(volume.index)}
            onpointerenter={() => (selection.previewId = String(volume.index))}
            onpointerleave={() => selection.previewId === String(volume.index) && (selection.previewId = undefined)}
          >
            <th scope="row" class="font-normal">
              <button
                type="button"
                tabindex={within ? 0 : -1}
                class={['identity h-ui-lg w-full pl-inset text-left', within && 'after:absolute after:inset-0']}
                aria-label={volume.index + ', inspect volume'}
                title={'Inspect volume ' + volume.index}
                onclick={() => open(choice)}>{volume.index}</button
              >
            </th>
            <td class="truncate">
              {#if within}
                {volume.visit.profile}
              {:else}
                <button
                  type="button"
                  data-navigator
                  aria-pressed={active}
                  tabindex={active ? 0 : -1}
                  class="w-full truncate text-left after:absolute after:inset-y-0 after:right-0 after:left-(--volume-width)"
                  aria-label={volume.visit.profile + ', select volume ' + volume.index}
                  title={'Volume ' + volume.index + ' / ' + volume.visit.profile + ' / ' + label}
                  onclick={() => selection.pick(choice)}
                  ondblclick={() => open(choice)}
                  onkeydown={(event) => rowKey(event, choice)}>{volume.visit.profile}</button
                >
              {/if}
            </td>
            <td class="pr-inset text-right">
              <div class="flex items-center justify-end gap-1.5 whitespace-nowrap">
                {#if status !== 'completed' || warning}<Icon
                    class={['size-3.5 shrink-0', warning ? 'text-warning-fg' : STATUS_TONES[status]]}
                    aria-hidden="true"
                  />{/if}
                <span class="sr-only">{label}</span>
                {#if volume.frames.planned}<span aria-hidden={status === 'running'}
                    >{volume.frames.collected} <span class="text-fg-muted">/ {volume.frames.planned}</span></span
                  >{:else}–{/if}
              </div>
            </td>
          </tr>
        {/each}
      </tbody>
    {:else}
      <tbody
        ><tr
          ><td colspan="3" class="p-inset text-fg-muted">
            {#if selection.filtered}
              No matching volumes
              <Button
                variant="link"
                size="sm"
                onclick={async () => {
                  selection.filterBy(unfiltered);
                  await tick();
                  selectedRow()?.focus({ preventScroll: true });
                }}>Clear filters</Button
              >
            {:else}No volumes{/if}
          </td></tr
        ></tbody
      >
    {/each}
  </table>
</div>

<style>
  table {
    --volume-width: 4rem;
  }
  thead th,
  .task {
    position: sticky;
    z-index: 2;
    top: 0;
    background: var(--pane);
    font-weight: normal;
  }
  thead th {
    height: var(--ui-sm);
    font-size: var(--text-xs);
    color: var(--fg-muted);
    box-shadow: inset 0 -1px var(--line-faint);
  }
  .task {
    top: var(--ui-sm);
    z-index: 1;
    background: linear-gradient(var(--tint), var(--tint)) var(--pane);
  }
  .volume th,
  .volume td {
    box-shadow: inset 0 -1px var(--line-faint);
  }
  tr:hover .task > div,
  .volume:hover,
  .volume.preview {
    background: var(--tint-hover);
  }
  .volume.active,
  .active .task > div {
    background: var(--element-selected);
  }
  .identity {
    cursor: pointer;
  }
  .identity:focus-visible,
  [data-navigator]:focus-visible {
    outline: none;
  }
  .identity:hover,
  .identity:focus-visible,
  tr:has([data-navigator]:focus-visible) .identity {
    text-decoration: underline;
    text-underline-offset: 0.22em;
  }
</style>
