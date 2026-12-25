<script lang="ts">
  import { goto } from '$app/navigation';
  import type { SpecimenAxis } from '$lib/models/instrument/config';
  import {
    tiledAxes,
    type AxisEnd,
    type AxisPath,
    type Iteration,
    type OutlineKind,
    type Point,
    type SpimTask,
    type SpimTaskFields
  } from '$lib/models/instrument/plan';
  import type { Alert } from '$lib/models/instrument/session.svelte';
  import { propertyPatch, type Property } from '$lib/models/metadata';
  import { OUTLINE_LABELS } from '$lib/ui/acquisition';
  import LevelIcon from '$lib/ui/diagnostics/LevelIcon.svelte';
  import { properties } from '$lib/ui/metadata';
  import MetadataField from '$lib/ui/MetadataField.svelte';
  import { Prefs } from '$lib/ui/prefs';
  import SamplePicker from '$lib/ui/SamplePicker.svelte';
  import StageNumericField from '$lib/ui/spatial/StageNumericField.svelte';
  import { SPATIAL_UNITS } from '$lib/ui/spatial/units';
  import {
    Button,
    buttonVariants,
    CollapsibleSection,
    DropdownMenu,
    Field,
    IssueMessage,
    NumberBox,
    RadioBar,
    Section,
    Select,
    TextBox
  } from '@voxel/kit';
  import { reportFailure } from '@voxel/kit/failures';
  import { Crosshair, Folder, GripVertical, Plus, X } from '@voxel/kit/icons';
  import * as Sortable from '@voxel/kit/sortable';

  import { useNextRun } from '../../../../next-run.svelte';
  import { usePlan } from '../plan.svelte';
  import Positions from '../Positions.svelte';

  const ITERATIONS: Record<Iteration, string> = { position_major: 'Position first', profile_major: 'Profile first' };
  const SCANS: Record<AxisPath, string> = { alternate: 'Back and forth', forward: 'One way' };
  // A point row shares the card's label column, which holds its grip, number and remove button.
  const POINT_ROW = 'col-span-full grid grid-cols-subgrid items-center';
  const POINT_CELLS = 'grid grid-cols-[minmax(0,1fr)_minmax(0,1fr)_var(--spacing-ui-sm)] items-center gap-x-2';

  const route = usePlan();
  const { focus } = route;
  const { instrument, session, taskId, task, scanAxis, readOnly: disabled } = $derived(route);
  const next = useNextRun();
  let taskOpen = $state(true);
  let volumesOpen = $state(false);
  let volumeTable = $state<HTMLTableElement>();

  // Only an explicit reveal expands and scrolls the table. Ordinary hover keeps the page still.
  $effect(() => {
    const request = focus.reveal;
    if (!request || request.task !== taskId) return;
    volumesOpen = true;
    const table = volumeTable;
    if (!table) return;
    // The section mounts its children before its opening animation has laid out the rows.
    const frame = requestAnimationFrame(async () => {
      const panel = table.closest('[data-slot="collapsible-content"]');
      if (panel) await Promise.allSettled(panel.getAnimations().map((animation) => animation.finished));
      if (!table.isConnected || focus.reveal !== request || !volumesOpen || taskId !== request.task) return;
      focus.reveal = undefined;
      const targets = request.visits.flatMap((n) => {
        const row = table.querySelector<HTMLTableRowElement>(`[data-volume="${n}"]`);
        return row ? [row] : [];
      });
      targets[0]?.scrollIntoView({ block: 'center' });
      for (const row of targets) {
        row.animate([{ backgroundColor: 'var(--element-selected)' }, { backgroundColor: 'transparent' }], 1400);
      }
    });
    return () => cancelAnimationFrame(frame);
  });
  const pointRows = $state<HTMLElement[]>([]);
  // A point picked on the map shows its row.
  $effect(() => {
    if (focus.picked !== null) pointRows[focus.picked]?.scrollIntoView({ block: 'nearest' });
  });
  const unit = $derived(SPATIAL_UNITS[Prefs.spatialUnit.get()]);
  const [a, b] = $derived(tiledAxes(scanAxis));
  const region = $derived(route.draft && route.draft.task === taskId ? route.draft.region : task?.region);
  const points = $derived(region?.outline.points ?? []);
  const kind = $derived(task?.region.outline.kind ?? 'explicit_points');
  // Only explicit points run in their listed order, so only they can be dragged.
  const ordered = $derived(kind === 'explicit_points');
  const keyed = $derived(
    (task?.region.outline.points ?? []).map((point) => ({ key: `${point[a]}\0${point[b]}`, point }))
  );
  const extent = $derived({ [a]: span(points.map((p) => p[a] ?? 0)), [b]: span(points.map((p) => p[b] ?? 0)) });
  const stageAt: Partial<Record<SpecimenAxis, number>> = $derived(session?.stage.position ?? {});
  const grid = $derived(task?.path.tiles.kind === 'grid' ? task.path.tiles : undefined);
  const fast = $derived((Object.keys(grid?.axes[0] ?? {})[0] as SpecimenAxis | undefined) ?? a);
  const way = $derived(grid?.axes[0]?.[fast] ?? 'alternate');
  // The 4 corners, as the 2 tiled axes' starting ends. They read as corners on a map of the 2 tiled axes, which a
  // Z scan draws with the 1st to the right and the 2nd up; on another map they read as axis ends.
  const corners = $derived(
    (
      [
        ['low', 'high', 'Top left'],
        ['high', 'high', 'Top right'],
        ['high', 'low', 'Bottom right'],
        ['low', 'low', 'Bottom left']
      ] as [AxisEnd, AxisEnd, string][]
    ).map(([endA, endB, corner]) => ({
      key: `${endA}:${endB}`,
      label: scanAxis === 'z' ? corner : `${a.toUpperCase()} ${endA}, ${b.toUpperCase()} ${endB}`
    }))
  );
  const corner = $derived(`${grid?.start?.[a] ?? 'low'}:${grid?.start?.[b] ?? 'low'}`);
  const others = $derived((instrument?.state.profileIds ?? []).filter((id) => !task?.profiles.includes(id)));
  const planned = $derived(task ? session?.planned(task.id) : undefined);
  const plan = $derived(planned && !('code' in planned) ? planned : undefined);
  // Numbered among the volumes of every task, as the run takes them.
  const volumes = $derived(
    (session?.plan.volumes ?? []).map((volume, i) => ({ ...volume, n: i })).filter((volume) => volume.task === taskId)
  );

  function span(values: number[]): [number, number] {
    return values.length ? [Math.min(...values), Math.max(...values)] : [0, 0];
  }

  // A hull and explicit points refuse a repeated point.
  function distinct(given: Point[]): Point[] {
    return given.filter((p, i) => given.findIndex((q) => q[a] === p[a] && q[b] === p[b]) === i);
  }

  // The task's alerts, the worst first. A metadata field shows its own; the others show at the top of the page.
  const alerts = $derived(route.alertsFor(route.taskIndex));
  const otherAlerts = $derived(alerts.filter((alert) => alert.loc[2] !== 'metadata'));

  /** The worst alert at a metadata field, such as `problemAt('chamber', 'medium')`. */
  function problemAt(...path: string[]): Alert | undefined {
    return alerts.find((alert) => alert.loc[2] === 'metadata' && path.every((key, at) => alert.loc[at + 3] === key));
  }

  const metaFields = $derived(properties(session?.metadataSchema ?? {}, task?.metadata ?? {}));

  function setMeta(row: Property, text: string) {
    if (task && !disabled) return session?.updateTaskMetadata(task.id, propertyPatch(row, text));
  }

  // The page follows the task to its new address.
  async function rename(next: string): Promise<void> {
    if (!task || disabled || next === task.id) return;
    await session?.renameTask(task.id, next);
    await goto(route.taskHref(next), { replaceState: true });
  }

  function update(fields: SpimTaskFields): void {
    if (task && !disabled) reportFailure(session?.updateTask(task.id, fields));
  }

  function setPoints(next: Point[], nextKind: OutlineKind = kind): void {
    if (task) update({ region: { ...task.region, outline: { kind: nextKind, points: next } } });
  }

  function setEdge(edge: 0 | 1, axis: SpecimenAxis, value: number): void {
    const next = { ...extent, [axis]: [...extent[axis]] as [number, number] };
    next[axis][edge] = value;
    next[axis].sort((p, q) => p - q);
    setPoints([
      { [a]: next[a][0], [b]: next[b][0] },
      { [a]: next[a][1], [b]: next[b][1] }
    ]);
  }

  function setPoint(at: number, point: Point): void {
    setPoints(points.map((old, i) => (i === at ? point : old)));
  }

  function setKind(next: OutlineKind): void {
    const [[a0, a1], [b0, b1]] = [extent[a], extent[b]];
    if (next === 'bounding_box') {
      setPoints(
        [
          { [a]: a0, [b]: b0 },
          { [a]: a1, [b]: b1 }
        ],
        next
      );
    } else if (next === 'convex_hull' && kind === 'bounding_box') {
      setPoints(
        distinct([
          { [a]: a0, [b]: b0 },
          { [a]: a1, [b]: b0 },
          { [a]: a1, [b]: b1 },
          { [a]: a0, [b]: b1 }
        ]),
        next
      );
    } else setPoints(distinct(points), next);
  }

  function setBound(end: 0 | 1, value: number): void {
    if (!task) return;
    const bounds = [...task.region.bounds] as [number, number];
    bounds[end] = value;
    bounds.sort((p, q) => p - q);
    if (bounds[0] !== bounds[1]) update({ region: { ...task.region, bounds } });
  }

  function overlapOf(axis: SpecimenAxis): number {
    return Number.parseFloat(task?.overlap[axis] ?? '0');
  }

  /** The slowest axis never repeats, so only the fastest goes back and forth. */
  function setGrid(next: { fast?: SpecimenAxis; way?: AxisPath; corner?: string }): void {
    if (!task) return;
    const first = next.fast ?? fast;
    const slow = first === a ? b : a;
    const [endA, endB] = (next.corner ?? corner).split(':') as [AxisEnd, AxisEnd];
    update({
      path: {
        ...task.path,
        tiles: {
          kind: 'grid',
          axes: [{ [first]: next.way ?? way }, { [slow]: 'forward' }],
          start: { [a]: endA, [b]: endB }
        }
      }
    });
  }
</script>

{#snippet place(value: number, prefix: string, label: string, onchange: (value: number) => void, axis: SpecimenAxis)}
  <StageNumericField
    {value}
    {prefix}
    {unit}
    position={stageAt[axis]}
    aria-label={label}
    {disabled}
    onEditStart={route.holdEdit}
    onChange={onchange}
  />
{/snippet}

{#if task}
  <div class="page-body flex h-full flex-col gap-4">
    <h1 class="sr-only">{task.id}</h1>
    {#if otherAlerts.length > 0 && !disabled}
      <ul class="flex flex-col gap-0.5 text-sm">
        {#each otherAlerts as alert, at (at)}
          <li class={['flex items-start gap-2', alert.level === 'warning' ? 'text-warning-fg' : 'text-danger-fg']}>
            <LevelIcon level={alert.level} />
            <IssueMessage issue={alert} class="flex-1" />
          </li>
        {/each}
      </ul>
    {/if}
    <CollapsibleSection bind:open={taskOpen}>
      {#snippet heading()}
        <span class="flex min-w-0 items-center gap-2">
          <span class="text-fg-muted">Task</span>
          <TextBox size="inline" value={task.id} class="min-w-0" aria-label="Task name" {disabled} onChange={rename} />
        </span>
      {/snippet}
      <Field.Rows>
        <Field.Row label="Sample">
          {#key `${session?.id}/${task.id}`}
            <SamplePicker sample={task.sample} {disabled} onChange={(sample) => update({ sample })} />
          {/key}
        </Field.Row>
        {#each metaFields as row, index (JSON.stringify([task.id, row.path]))}
          {#if row.group && row.group !== metaFields[index - 1]?.group}
            <div class="col-span-full pt-1 text-sm font-medium wrap-anywhere">{row.group}</div>
          {/if}
          <MetadataField
            {row}
            value={row.initial}
            {disabled}
            problem={problemAt(...row.path)}
            onEditStart={route.holdEdit}
            onChange={(text) => setMeta(row, text)}
          />
        {/each}
      </Field.Rows>
      <!-- Where the task writes, worked out from the fields above. A break may come after each / and _, and anywhere
           in a part that is still too long. -->
      <div class="mt-3 flex items-start gap-1.5 border-t border-line-faint pt-2.5 text-sm text-fg-muted">
        <Folder class="mt-0.5 size-3.5 shrink-0" aria-label="Folder" />
        <span class="min-w-0 font-mono wrap-anywhere">
          {#each (next.folders?.tasks[task.id] ?? '').split(/(?<=[/_])/) as part, i (i)}{part}<wbr />{/each}
        </span>
      </div>
    </CollapsibleSection>
    <Section heading="Outline" variant="raised">
      {#snippet trailing()}
        <Select
          class="w-40"
          size="sm"
          value={kind}
          options={Object.keys(OUTLINE_LABELS) as OutlineKind[]}
          formatLabel={(option) => OUTLINE_LABELS[option]}
          {disabled}
          onChange={setKind}
        />
      {/snippet}
      <Field.Rows>
        {#if kind === 'bounding_box'}
          {#each [0, 1] as const as edge (edge)}
            {@const name = edge ? 'Maximum' : 'Minimum'}
            <Field.Row label={name}>
              {@render place(extent[a][edge], a.toUpperCase(), `${name} ${a}`, (v) => setEdge(edge, a, v), a)}
              {@render place(extent[b][edge], b.toUpperCase(), `${name} ${b}`, (v) => setEdge(edge, b, v), b)}
            </Field.Row>
          {/each}
        {:else}
          <!-- The point rows share 1 header for the axes and the unit. -->
          <div class={[POINT_ROW, 'text-sm text-fg-muted']}>
            <span></span>
            <div class={POINT_CELLS}>
              {#each [a, b] as axis (axis)}<span class="pl-1.5">{axis.toUpperCase()} ({unit.label})</span>{/each}
            </div>
          </div>
          <Sortable.Root
            items={keyed}
            key={(item) => item.key}
            onReorder={(items) => setPoints(items.map((item) => item.point))}
            layout="vertical"
            flipDuration={120}
            scroll={false}
            containerClass={POINT_ROW}
            class={[POINT_ROW, 'gap-y-1'].join(' ')}
            itemClass={POINT_ROW}
          >
            {#snippet item(item: { key: string; point: Point }, i: number)}
              {@const active = focus.hovered === i || focus.picked === i}
              <Sortable.Item {item} class={POINT_ROW}>
                <div
                  bind:this={pointRows[i]}
                  class={[POINT_ROW, 'rounded-sm transition-colors', active && 'bg-tint-hover']}
                  role="group"
                  aria-label="Point {i + 1}"
                  onpointerenter={() => (focus.hovered = i)}
                  onpointerleave={() => focus.hovered === i && (focus.hovered = null)}
                  onfocusin={(event) => event.target instanceof HTMLInputElement && (focus.picked = i)}
                >
                  <span class="flex items-center gap-1 text-fg-muted">
                    {#if ordered}
                      <Sortable.Handle
                        {item}
                        {disabled}
                        class="flex h-ui-sm w-4 cursor-grab touch-none items-center justify-center active:cursor-grabbing"
                      >
                        <GripVertical class="size-3.5" />
                      </Sortable.Handle>
                    {/if}
                    <button
                      type="button"
                      class={[
                        'h-ui-sm min-w-4 cursor-pointer text-right tabular-nums hover:text-fg',
                        active && 'text-accent-fg'
                      ]}
                      aria-label="Show point {i + 1} on the map"
                      title="Show point {i + 1} on the map"
                      aria-pressed={focus.picked === i}
                      onclick={() => focus.showPoint(i)}>{i + 1}</button
                    >
                    <Button
                      variant="quiet"
                      size="icon-sm"
                      class="text-fg-muted hover:text-danger-fg"
                      disabled={disabled || points.length <= 1}
                      aria-label={`Remove point ${i + 1}`}
                      title="Remove the point"
                      onclick={() => setPoints(points.filter((_, j) => j !== i))}
                    >
                      <X class="size-3.5" />
                    </Button>
                  </span>
                  <div class={POINT_CELLS}>
                    {#each [a, b] as axis (axis)}
                      <NumberBox
                        value={points[i]?.[axis] ?? 0}
                        {...unit.input}
                        align="right"
                        {disabled}
                        aria-label={`Point ${i + 1} ${axis}`}
                        onEditStart={route.holdEdit}
                        onChange={(v) => setPoint(i, { ...item.point, [axis]: v })}
                      />
                    {/each}
                    <Button
                      variant="secondary"
                      size="icon-sm"
                      class="text-fg-muted"
                      disabled={disabled || stageAt[a] === undefined || stageAt[b] === undefined}
                      aria-label={`Use the stage position for point ${i + 1}`}
                      title="Use the stage position"
                      onclick={() => setPoint(i, { [a]: stageAt[a], [b]: stageAt[b] })}
                    >
                      <Crosshair class="size-3.5" />
                    </Button>
                  </div>
                </div>
              </Sortable.Item>
            {/snippet}
          </Sortable.Root>
          <Button
            variant="dashed"
            class="col-span-full"
            disabled={disabled || stageAt[a] === undefined || stageAt[b] === undefined}
            onclick={() => setPoints([...points, { [a]: stageAt[a], [b]: stageAt[b] }])}
          >
            <Plus class="size-3.5" />Add the stage position
          </Button>
        {/if}
        <Field.Row label="Overlap" hidden={kind === 'explicit_points'} controlsClass="*:basis-20">
          {#each [a, b] as axis (axis)}
            <NumberBox
              value={overlapOf(axis)}
              prefix={axis.toUpperCase()}
              suffix="%"
              min={0}
              max={99}
              step={1}
              bigStep={10}
              decimals={0}
              aria-label={`Overlap ${axis}`}
              {disabled}
              onChange={(v) => task && update({ overlap: { ...task.overlap, [axis]: `${v} %` } })}
            />
          {/each}
        </Field.Row>
        <Field.Row label={`${scanAxis.toUpperCase()} range`}>
          {@render place(
            region?.bounds[0] ?? task.region.bounds[0],
            'Start',
            `${scanAxis} start`,
            (v) => setBound(0, v),
            scanAxis
          )}
          {@render place(
            region?.bounds[1] ?? task.region.bounds[1],
            'End',
            `${scanAxis} end`,
            (v) => setBound(1, v),
            scanAxis
          )}
        </Field.Row>
      </Field.Rows>
    </Section>

    <Section heading="Acquisition" variant="raised">
      <Field.Rows>
        <Field.Row label="Mode">
          <Select
            value={task.iteration}
            options={Object.keys(ITERATIONS) as Iteration[]}
            formatLabel={(option) => ITERATIONS[option]}
            {disabled}
            onChange={(iteration) => update({ iteration })}
          />
        </Field.Row>
        <Field.Row label="First" hidden={kind === 'explicit_points'}>
          <RadioBar
            value={fast}
            options={[a, b]}
            display={(axis) => axis.toUpperCase()}
            aria-label="First axis"
            {disabled}
            onChange={(axis) => setGrid({ fast: axis })}
          />
        </Field.Row>
        <Field.Row label="Way" hidden={kind === 'explicit_points'}>
          <RadioBar
            value={way}
            options={Object.keys(SCANS) as AxisPath[]}
            display={(option) => SCANS[option]}
            aria-label="Way"
            {disabled}
            onChange={(option) => setGrid({ way: option })}
          />
        </Field.Row>
        <Field.Row label="Start" hidden={kind === 'explicit_points'}>
          <Select
            value={corner}
            options={corners.map((option) => option.key)}
            formatLabel={(key) => corners.find((option) => option.key === key)?.label ?? key}
            {disabled}
            onChange={(key) => setGrid({ corner: key })}
          />
        </Field.Row>
        <Field.Row label={`${scanAxis.toUpperCase()} scan`}>
          <Select
            value={task.path.scan[scanAxis] ?? 'forward'}
            options={Object.keys(SCANS) as AxisPath[]}
            formatLabel={(option) => SCANS[option]}
            {disabled}
            onChange={(way) => update({ path: { ...task.path, scan: { [scanAxis]: way } } })}
          />
        </Field.Row>
        <Field.Row label="Profiles" controlsClass="min-h-ui-sm items-center gap-1.5 *:grow-0 *:basis-auto">
          {#each task.profiles as profile (profile)}
            <span
              class="flex h-ui-xs items-center rounded-sm bg-element-bg pl-1.5 text-sm shadow-[inset_0_0_0_1px_var(--line-faint)]"
            >
              {profile}
              <button
                type="button"
                class="grid h-full w-6 place-items-center text-fg-faint hover:text-danger-fg disabled:opacity-35"
                disabled={disabled || task.profiles.length === 1}
                aria-label={`Remove ${profile}`}
                title={`Remove ${profile}`}
                onclick={() => update({ profiles: task.profiles.filter((id) => id !== profile) })}
              >
                <X class="size-3" />
              </button>
            </span>
          {/each}
          {#if others.length > 0}
            <DropdownMenu.Root>
              <DropdownMenu.Trigger class={buttonVariants({ variant: 'dashed', size: 'xs' })} {disabled}>
                <Plus class="size-3.5" />Add
              </DropdownMenu.Trigger>
              <DropdownMenu.Content align="start" class="min-w-40">
                {#each others as profile (profile)}
                  <DropdownMenu.Item onclick={() => update({ profiles: [...task.profiles, profile] })}>
                    {profile}
                  </DropdownMenu.Item>
                {/each}
              </DropdownMenu.Content>
            </DropdownMenu.Root>
          {/if}
        </Field.Row>
      </Field.Rows>
    </Section>

    <Positions {task} />

    <CollapsibleSection heading="Volumes" bind:open={volumesOpen} flush>
      {#snippet trailing()}
        <span class="truncate text-sm text-fg-faint">
          {#if plan}
            {plan.stops.length}
            {plan.stops.length === 1 ? 'stop' : 'stops'}, {volumes.length}
            {volumes.length === 1 ? 'volume' : 'volumes'}
          {:else if planned && 'code' in planned}
            {planned.msg}
          {/if}
        </span>
      {/snippet}
      <table bind:this={volumeTable} class="table-lined w-full text-sm tabular-nums">
        <thead>
          <tr>
            <th scope="col">Profile</th>
            <th scope="col" class="text-right">{a.toUpperCase()} ({unit.label})</th>
            <th scope="col" class="text-right">{b.toUpperCase()} ({unit.label})</th>
            <th scope="col" class="text-right">#</th>
          </tr>
        </thead>
        <tbody>
          {#each volumes as volume (volume.n)}
            {@const id = String(volume.n)}
            <tr
              data-volume={volume.n}
              class:bg-tint-hover={focus.volume === id || focus.coincident.includes(volume.n)}
              onpointerenter={() => (focus.volume = id)}
              onpointerleave={() => focus.volume === id && (focus.volume = undefined)}
            >
              <td>{volume.profile}</td>
              <td class="text-right">{unit.format(volume.at[a])}</td>
              <td class="text-right">{unit.format(volume.at[b])}</td>
              <td class="text-right text-fg-faint">{volume.n}</td>
            </tr>
          {/each}
        </tbody>
      </table>
    </CollapsibleSection>
  </div>
{:else if instrument}
  <h1 class="page-body text-sm text-fg-muted">No task {taskId} in the plan</h1>
{:else}
  <h1 class="page-body text-sm text-fg-muted">Planning unavailable for this instrument</h1>
{/if}
