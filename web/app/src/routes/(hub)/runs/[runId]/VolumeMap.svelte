<script lang="ts">
  import { describeVolume } from '$lib/ui/acquisition';
  import { Prefs } from '$lib/ui/prefs';
  import { acquisitionOrientations } from '$lib/ui/spatial/acquisition-orientations';
  import LayerAppearance from '$lib/ui/spatial/LayerAppearance.svelte';
  import { SPATIAL_UNITS } from '$lib/ui/spatial/units';
  import VolumeHover from '$lib/ui/spatial/VolumeHover.svelte';
  import {
    volumeBoxes,
    coverageTone,
    progressColors,
    outlineColor,
    orderColor,
    rgb,
    type VolumeBox
  } from '$lib/ui/spatial/volumes';
  import { Button, RadioBar, Switch } from '@voxel/kit';
  import { themes } from '@voxel/kit/style';
  import { Scene } from '@voxel/viewer';

  import { useRun } from './run.svelte';
  import { stepVolume } from './volumes';

  const run = useRun();
  const { selection } = run;
  const view = new Scene.View({ persist: 'runs', background: 'theme' });
  const planned = view.layer('planned');
  const acquired = view.layer('acquired');
  const labels = planned.pref('labels', true);
  const colorBy = acquired.pref<'Status' | 'Order'>('colorBy', 'Status', (v) => v === 'Status' || v === 'Order');
  const filled = acquired.pref('filled', true);
  const plannedFilled = planned.pref('filled', false);

  const { boxes, collected: recorded, acquiredCount } = $derived(volumeBoxes(run.acquisition.volumes));
  const light = $derived(themes.resolvedMode === 'light');
  const colors = $derived(progressColors(light));
  const orientations = $derived(acquisitionOrientations(boxes));
  const current = $derived(selection.current);
  const selected = $derived(Array.from(current.highlighted, String));
  const matching = $derived(selection.results.matching);
  const showPlan = $derived(planned.visible && planned.opacity > 0);
  const tasks = $derived(Map.groupBy(boxes.filter(matches), (box) => box.task));

  function volumeCount(items: readonly VolumeBox[]) {
    return new Set(items.map((box) => box.index)).size;
  }

  function matches(box: VolumeBox) {
    return matching.has(box.index);
  }

  function emphasis(box: VolumeBox) {
    if (!matches(box)) return 0.15;
    return current.kind === 'task' && !current.highlighted.has(box.index) ? 0.35 : 1;
  }

  function priority(box: VolumeBox) {
    return current.highlighted.has(box.index) ? 2 : matches(box) ? 1 : 0;
  }

  function stroke(box: VolumeBox): Scene.Stroke {
    const selected = current.highlighted.has(box.index);
    return {
      opacity: emphasis(box),
      width: selected ? 1.5 : 1,
      color: selected ? ink : undefined
    };
  }

  const ink = $derived<Scene.Stroke['color']>(themes.resolvedMode === 'light' ? [0, 0, 0] : [1, 1, 1]);

  function step(direction: -1 | 1) {
    const next = stepVolume(selection.results.order, current, direction);
    if (next !== undefined) selection.selectVolume(next);
  }
</script>

{#if boxes.length}
  <Scene.Viewer
    {view}
    {orientations}
    sceneId={run.id}
    grid="metric"
    label="Acquisition map"
    onstep={step}
    fitTarget={{
      label: current.kind === 'task' ? 'Fit current task' : 'Fit volume',
      layerId: showPlan ? 'planned' : 'acquired',
      itemIds: selected
    }}
  >
    <Scene.Layer id="acquired" label="Acquired" count={acquiredCount}>
      <Scene.Boxes
        data={recorded}
        color={(box) =>
          colorBy.get() === 'Order' ? orderColor(box.order, acquiredCount) : rgb(colors[coverageTone(box)])}
        fill={filled.get() ? (box) => ({ opacity: emphasis(box) }) : false}
        {stroke}
        interactive={matches}
        {priority}
        highlight={{ stroke: { width: 1.75, color: ink } }}
        bind:highlighted={selection.previewId}
        onclick={(_, box) => selection.selectVolume(box.index)}
      />
      {#snippet settings(fallback)}
        <LayerAppearance bind:opacity={acquired.opacity} bind:filled={filled.get, filled.set} {fallback} />
        <div class="grid gap-1">
          <span>Color by</span>
          <RadioBar
            aria-label="Color by"
            options={['Status', 'Order'] as const}
            value={colorBy.get()}
            onChange={colorBy.set}
          />
          {#if colorBy.get() === 'Order' && acquiredCount > 1}
            <div class="flex items-center gap-2 text-sm text-fg-muted">
              First
              <span class="h-1 flex-1 rounded-full bg-linear-to-r from-[#529cff] to-[#ffd14d]"></span>
              Last
            </div>
          {/if}
        </div>
      {/snippet}
    </Scene.Layer>
    <Scene.Layer id="planned" label="Planned" count={volumeCount(boxes)}>
      <Scene.Boxes
        data={boxes}
        placement="background"
        color={(box) => outlineColor(box, light)}
        fill={plannedFilled.get() ? (box) => ({ opacity: emphasis(box) * 0.6 }) : false}
        stroke={(box) => ({
          ...stroke(box),
          opacity: emphasis(box) * (current.highlighted.has(box.index) ? 1 : 0.7),
          dash: box.status === 'skipped' || box.status === 'cancelled' ? [4, 3] : undefined
        })}
        interactive={matches}
        {priority}
        highlight={{ stroke: { width: 1.75, color: ink, opacity: 1 } }}
        bind:highlighted={selection.previewId}
        onclick={(_, box) => selection.selectVolume(box.index)}
      />
      {#snippet settings(fallback)}
        <LayerAppearance bind:opacity={planned.opacity} bind:filled={plannedFilled.get, plannedFilled.set} {fallback} />
        <div class="flex items-center justify-between gap-2">
          Task labels
          <Switch aria-label="Task labels" value={labels.get()} onChange={labels.set} />
        </div>
      {/snippet}
    </Scene.Layer>
    {#if showPlan && labels.get()}
      {#each tasks as [name, members] (name)}
        <Scene.Html position={members[0].center} placement="top-start">
          <Button
            variant="toggle"
            size="sm"
            class="max-w-44 bg-floating/90"
            aria-pressed={current.kind === 'task' && current.group?.task === name}
            onclick={() => selection.pick({ kind: 'task', task: name })}
          >
            <span class="truncate">{name}</span>
          </Button>
        </Scene.Html>
      {/each}
    {/if}
    <Scene.Overlay.Default
      fitGroups={[{ label: 'Acquisition geometry', targets: ['planned', 'acquired'] }]}
      coordinates={SPATIAL_UNITS[Prefs.spatialUnit.get()]}
    >
      {#snippet hoverInfo(hit)}
        {@const box = hit.layerId === 'acquired' ? recorded[hit.index] : boxes[hit.index]}
        {#if box}
          <VolumeHover
            task={box.task}
            volumes={`Volume ${box.index}`}
            profiles={box.profile}
            status={describeVolume(run.acquisition.volumes[box.index]).label}
          />
        {/if}
      {/snippet}
    </Scene.Overlay.Default>
  </Scene.Viewer>
{:else}
  <div class="grid h-full place-items-center text-fg-muted">No volume positions</div>
{/if}
