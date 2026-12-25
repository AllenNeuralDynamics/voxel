<script lang="ts">
  import { goto } from '$app/navigation';
  import { SPECIMEN_AXES, type Span, type SpecimenAxis } from '$lib/models/instrument/config';
  import { Prefs } from '$lib/ui/prefs';
  import { useStation } from '$lib/ui/shell/context';
  import { acquisitionOrientations } from '$lib/ui/spatial/acquisition-orientations';
  import { useMarks } from '$lib/ui/spatial/marks.svelte';
  import { cameraRectangles, footprintsAt, stageMove } from '$lib/ui/spatial/stage-motion';
  import { SPATIAL_UNITS } from '$lib/ui/spatial/units';
  import VolumeHover from '$lib/ui/spatial/VolumeHover.svelte';
  import {
    modes,
    orderColor,
    plannedImages,
    plannedPath,
    liveImages,
    volumeBoxes,
    progressColors,
    outlineColor,
    coverageTone,
    type VolumeBox,
    rgb,
    taskChoices,
    volumeColors,
    volumeReadout,
    type ColorBy,
    type PlannedImage
  } from '$lib/ui/spatial/volumes';
  import { Checkbox, ContextMenu, Slider } from '@voxel/kit';
  import { legibleFor } from '@voxel/kit/colors';
  import { Play } from '@voxel/kit/icons';
  import { themes } from '@voxel/kit/style';
  import {
    boxCorners,
    boxFromBounds,
    projectedHull,
    rectCorners,
    Scene,
    type RGB,
    type Vec3,
    type PointItem
  } from '@voxel/viewer';

  import CaptureGrid from './CaptureGrid.svelte';
  import { choice, opacityControl, percent, toggle } from './LayerSettings.svelte';
  import { usePlan } from './plan.svelte';
  import StageIndicator from './StageIndicator.svelte';
  import StageMenu, { type Destination } from './StageMenu.svelte';
  import TaskRegions from './TaskRegions.svelte';
  import ZoneDividers from './ZoneDividers.svelte';

  const station = useStation();
  const unit = $derived(SPATIAL_UNITS[Prefs.spatialUnit.get()]);
  const plan = usePlan();
  const { focus } = plan;
  const { session, taskId, task: openTask, published, effective, previewing } = $derived(plan);
  const plane = $derived(published?.scan === 'x' ? 'YZ' : published?.scan === 'y' ? 'XZ' : 'XY');
  const initialFit = ['planned', 'regions', 'paths', 'bounds', 'reference'] as const;
  const view = new Scene.View({ persist: 'plan', background: 'theme', gridVisible: false });
  let scene = $state<ReturnType<typeof Scene.Viewer>>();
  // Each overlay avoids those ahead of it. Projected bounds belong to this viewer.
  let regions = $state<ReturnType<typeof TaskRegions>>();
  let capture = $state<ReturnType<typeof CaptureGrid>>();
  let stageMenu = $state<ReturnType<typeof StageMenu>>();
  let zoneDividers = $state<ReturnType<typeof ZoneDividers>>();
  const regionBounds = $derived(regions?.obstacles() ?? []);
  const overlayBounds = $derived([...regionBounds, ...(zoneDividers?.obstacles() ?? [])]);
  const planned = view.layer('planned');
  const defaultPathOpacity = 0.7;
  const paths = view.layer('paths', { visible: false, opacity: defaultPathOpacity });
  const directions = paths.pref('directions', true);
  const pathMarkers = $derived<Scene.LineMarker[] | false>(directions.get() && [{ shape: 'arrow', at: 0.65, size: 6 }]);
  const pathOpacity = {
    get: () => Math.round(paths.opacity * 100),
    set: (value: number) => (paths.opacity = value / 100),
    reset: () => (paths.opacity = defaultPathOpacity)
  };
  const pathParts = {
    scan: paths.pref('scans', true),
    'next-profile': paths.pref('profiles', true),
    'next-stop': paths.pref('stops', true),
    'next-task': paths.pref('tasks', true)
  };
  const reference = view.layer('reference', { visible: false });
  const plannedPaint = volumePaint(planned, { outlined: true, outlineOpacity: 85 });
  const referencePaint = volumePaint(reference, { outlined: false, outlineOpacity: 50 });

  const referenceModes = ['Status', 'Order'] as const;
  const referenceMode = reference.pref<(typeof referenceModes)[number]>('colorBy', 'Status', (v) =>
    referenceModes.some((mode) => mode === v)
  );
  const bounds = view.layer('bounds');
  const showSpecimen = bounds.pref('specimen', true);
  const showReach = bounds.pref('reach', false);
  const stage = view.layer('position');
  const showTarget = stage.pref('target', true);
  const showIndicator = stage.pref('indicator', true);
  const showTargetFootprints = view.layer('cameras').pref('target', true);

  function boundary(id: string, label: string, { x, y, z }: Record<SpecimenAxis, Span | undefined>) {
    if (!x || !y || !z) return;
    return { id, label, ...boxFromBounds({ x, y, z }) };
  }

  const travel = $derived(session && boundary('travel', 'Stage travel', session.stage.limits));
  const specimen = $derived.by(() => {
    if (!session) return;
    const { specimen, limits } = session.stage;
    // Unconfigured axes inherit travel. Avoid offering the same box twice.
    const distinct = SPECIMEN_AXES.some(
      (axis) => specimen[axis]?.[0] !== limits[axis]?.[0] || specimen[axis]?.[1] !== limits[axis]?.[1]
    );
    if (distinct) return boundary('specimen', 'Specimen', specimen);
  });
  const showTravel = $derived(bounds.pref('travel', !specimen));
  const fitGroups = $derived([
    {
      label: 'Acquisition geometry',
      targets: ['planned', 'regions', ...(paths.visible ? ['paths'] : []), 'reference']
    },
    {
      label: 'Physical boundaries',
      targets: [specimen, travel].flatMap((box) =>
        box ? [{ layerId: 'bounds', itemIds: [box.id], label: box.label }] : []
      )
    }
  ]);

  const publishedImages = $derived(published ? plannedImages(published) : []);
  const active = $derived(station.activeAcquisition);
  const live = $derived(active && liveImages(publishedImages, active.volumes));
  const light = $derived(view.background !== 'black' && themes.resolvedMode === 'light');
  const images = $derived(live?.expected ?? (effective && previewing ? plannedImages(effective) : publishedImages));
  const currentIndex = $derived(session?.acquisition?.visit);
  const current = $derived(
    live?.expected.find((image) => image.index === currentIndex && image.box?.status === 'running')
  );
  const path = $derived(
    paths.visible && effective ? plannedPath(effective, (kind) => pathParts[kind].get()) : undefined
  );
  let destination = $state.raw<Destination>();
  const highlighted = $derived(destination?.kind === 'volume' ? String(destination.image.index) : focus.volume);
  const hoveredPath = $derived(
    !previewing && highlighted !== undefined ? path?.visits[Number(highlighted)] : undefined
  );
  const referenceRun = $derived(session && !session.acquisition ? station.latestAcquisition : undefined);
  const referenceCount = $derived(referenceRun?.record.result ? referenceRun.record.visits.length : 0);
  const recorded = $derived(
    referenceCount && reference.visible && referenceRun ? volumeBoxes(referenceRun.volumes) : undefined
  );
  const referenceColors = $derived(progressColors(light));
  const referenceLegend = $derived.by(() => {
    const present = new Set<string>(recorded?.collected.map(coverageTone));
    return Object.entries(referenceColors).filter(([label]) => present.has(label));
  });

  function referenceColor(box: VolumeBox): RGB {
    return referenceMode.get() === 'Status'
      ? rgb(referenceColors[coverageTone(box)])
      : orderColor(box.order, recorded?.acquiredCount ?? 0);
  }

  function taskTarget(task: string) {
    // Several cameras can share a volume ID. Fitting that ID includes all of them.
    const volumes = new Set<string>();
    if (planned.visible) {
      for (const image of images) if (image.task === task) volumes.add(String(image.index));
    }
    return volumes.size ? { layerId: 'planned', itemIds: [...volumes] } : { layerId: 'regions', itemIds: [task] };
  }

  const fitTarget = $derived(openTask ? { label: 'Fit current task', ...taskTarget(openTask.id) } : undefined);

  const marks = useMarks();
  // A zone keeps its palette slot when the last tile using it disappears and returns.
  const zoneSlots = $derived.by(() => {
    void session;
    return new Map<string, number>();
  });
  const zoneColors = $derived.by(() => {
    const result: string[] = [];
    for (const key of ['zone1', 'zone2', 'zone3', 'zone4'] as const) {
      const pick = marks.picks[key];
      const color = pick ? legibleFor(pick, themes.resolvedMode) : marks.themeColors[key];
      if (color) result.push(color);
    }
    return result;
  });

  function volumePaint(layer: Scene.LayerState, defaults: { outlined: boolean; outlineOpacity: number }) {
    const fill = {
      enabled: layer.pref('filled', true),
      opacity: layer.pref<number>('fillOpacity', 25, percent)
    };
    const outline = {
      enabled: layer.pref('outlined', defaults.outlined),
      opacity: layer.pref<number>('outlineOpacity', defaults.outlineOpacity, percent)
    };
    // Kit checkboxes briefly hold their last edit. An external change must supersede it.
    const restored = $state({ Fill: 0, Outline: 0 });
    return { Fill: fill, Outline: outline, restored };
  }
  type VolumePaint = ReturnType<typeof volumePaint>;

  function keepVisible(paint: VolumePaint, label: 'Fill' | 'Outline') {
    if (paint.Fill.enabled.get() || paint.Outline.enabled.get()) return;
    const other = label === 'Fill' ? 'Outline' : 'Fill';
    paint[other].enabled.set(true);
    paint.restored[other]++;
  }

  // Replacing camera presets mid-gesture can move the editing plane under the pointer.
  const orientations = $derived(acquisitionOrientations(publishedImages));

  const editing = $derived(previewing ? undefined : plan.draft?.task);
  const sceneMode = $derived(view.background === 'black' ? 'dark' : themes.resolvedMode);

  const position = $derived.by((): Vec3 | undefined => {
    const at = session?.stage.completePosition;
    if (at) return [at.x, at.y, at.z];
  });
  const marker: PointItem[] = $derived(position ? [{ id: 'stage', position }] : []);
  const markerHex = $derived.by(() => {
    const black = view.background === 'black';
    const pick = marks.picks.markers;
    if (pick) return legibleFor(pick, sceneMode);
    // The image background has its own neutral foreground, even in a light theme.
    return black ? undefined : marks.themeColors.markers;
  });
  const markerColor = $derived(markerHex ? rgb(markerHex) : undefined);

  const cameras = $derived(cameraRectangles(session?.areaImaging?.planes ?? []));
  const footprints = $derived(position ? footprintsAt(cameras, position) : []);
  const move = $derived(session && position && stageMove(position, session.stage.target, footprints));
  const preview = $derived(
    !move && position && destination ? stageMove(position, destination.point, footprints) : undefined
  );

  // Every detector corner translated to every travel corner. Their hull is the
  // imaging envelope, independent of the stage's current or requested position.
  const reach = $derived.by(() => {
    if (!travel || !cameras.length) return [];
    const stops = boxCorners(travel);
    const seen = new Set<string>();
    return cameras.flatMap((camera) => {
      const corners = rectCorners(camera);
      const key = corners
        .map((v) => v.join(','))
        .sort()
        .join(';');
      if (seen.has(key)) return [];
      seen.add(key);
      const points = stops.flatMap(([x, y, z]) => corners.map(([a, b, c]): Vec3 => [x + a, y + b, z + c]));
      return [{ id: 'reach:' + camera.id, points }];
    });
  });

  let chooser = $state.raw<{ source: typeof effective; anchor: DOMRect; choices: PlannedImage[] }>();

  const openTaskAt: Scene.ViewerHandler<MouseEvent> = (event, hit, screen) => {
    if (hit?.layerId !== 'planned' || !scene) return;
    event.preventDefault();
    const choices = taskChoices(images, scene.hitTest(screen));
    if (choices.length === 1) void revealVolume(choices[0]);
    else if (choices.length > 1) {
      chooser = { source: effective, anchor: new DOMRect(event.clientX, event.clientY), choices };
    }
  };

  // The task owns the plan. A volume is a shortcut to the generated rows in that task.
  async function revealVolume(image: PlannedImage) {
    const source = effective;
    if (taskId !== image.task) await goto(plan.taskHref(image.task), { keepFocus: true, noScroll: true });
    if (source === effective && plan.taskId === image.task) {
      focus.reveal = { task: image.task, visits: image.visits };
    }
  }

  function emphasized({ task }: { task: string }) {
    return task === taskId || task === focus.task;
  }

  function pathStroke(line: { task: string; link: boolean }): Scene.Stroke {
    const active = emphasized(line);
    return {
      width: active ? 1.25 : 1,
      opacity: editing === line.task || (!active && (taskId || focus.task)) ? 0.35 : 1,
      dash: line.link ? [4, 4] : undefined
    };
  }

  function clearPoint() {
    focus.picked = null;
  }

  function dismiss() {
    if (focus.picked !== null) clearPoint();
    else if (taskId !== undefined) void goto(plan.href, { keepFocus: true, noScroll: true });
  }
</script>

{#snippet paintRow(paint: VolumePaint, label: 'Fill' | 'Outline')}
  {@const { enabled, opacity } = paint[label]}
  <div>
    <div class="flex items-center gap-2">
      {#key paint.restored[label]}
        <Checkbox
          aria-label={label}
          value={enabled.get()}
          onChange={(on) => {
            enabled.set(on);
            keepVisible(paint, label);
          }}
        />
      {/key}
      <button
        type="button"
        class="flex min-h-ui-sm flex-1 items-center justify-between gap-2 rounded-xs select-none focus-visible:outline-2 focus-visible:outline-focus"
        aria-label={label + ', reset opacity and visibility'}
        title={'Double-click to reset ' + label.toLowerCase()}
        onclick={(event) => {
          // A keyboard or assistive activation has no click count.
          if (event.detail === 0 || event.detail === 2) {
            enabled.reset();
            opacity.reset();
            paint.restored[label]++;
            keepVisible(paint, label);
          }
        }}
      >
        {label}
        <span class="text-fg-muted tabular-nums">{opacity.get()}%</span>
      </button>
    </div>
    <Slider
      aria-label={label + ' opacity'}
      aria-valuetext={opacity.get() + '%'}
      min={5}
      max={100}
      step={5}
      disabled={!enabled.get()}
      value={opacity.get()}
      onChange={opacity.set}
    />
  </div>
{/snippet}

{#snippet volumeControls(paint: VolumePaint)}
  {@render paintRow(paint, 'Fill')}
  {@render paintRow(paint, 'Outline')}
{/snippet}

{#if session && effective}
  {#snippet plannedVolumes()}
    {@const { enabled: filled, opacity: fillOpacity } = plannedPaint.Fill}
    {@const { enabled: outlined, opacity: outlineOpacity } = plannedPaint.Outline}
    {@const colorBy = planned.pref<ColorBy>('colorBy', 'Progress', (v) => modes.some((mode) => mode === v))}
    {@const mode = colorBy.get()}
    {@const colors = volumeColors(images, mode, light, zoneColors, zoneSlots)}
    <Scene.Layer
      id="planned"
      label="Planned volumes"
      count={active?.volumes.length ?? effective.volumes.length}
      opacity={1}
    >
      {#if filled.get()}
        <Scene.Boxes
          data={live?.collected ?? []}
          itemId={(image) => String(image.index)}
          color={colors.color}
          fill={(image) => ({ opacity: Math.min(1, (fillOpacity.get() / 100) * (emphasized(image) ? 1.25 : 1)) })}
          stroke={false}
          interactive={false}
          priority={(image) => (image.index === currentIndex ? 2 : Number(image.task === taskId))}
          {highlighted}
          highlight={{ fill: { opacity: Math.min(1, fillOpacity.get() / 100 + 0.25) } }}
        />
      {/if}
      <Scene.Boxes
        data={images}
        itemId={(image) => String(image.index)}
        itemLabel={(image) => `Volume ${image.index} / ${image.task} / ${image.profile}`}
        color={(image) => (mode === 'Progress' && image.box ? outlineColor(image.box, light) : colors.color(image))}
        fill={!live && filled.get()
          ? (image) => ({
              opacity: Math.min(
                1,
                (fillOpacity.get() / 100) * (editing === image.task ? 0.3 : emphasized(image) ? 1.25 : 1)
              )
            })
          : false}
        stroke={outlined.get()
          ? (image) => ({
              opacity: (outlineOpacity.get() / 100) * (editing === image.task ? 0.35 : 1),
              width: emphasized(image) ? 1.25 : 1
            })
          : false}
        priority={(image) => (image.index === currentIndex ? 2 : Number(image.task === taskId))}
        highlight={{
          fill: !live && filled.get() ? { opacity: Math.min(1, fillOpacity.get() / 100 + 0.25) } : false,
          stroke: outlined.get() ? { opacity: 1, width: 1.75 } : false
        }}
        bind:highlighted={() => highlighted, (id) => (focus.volume = id)}
      />
      {#snippet settings(fallback, portal)}
        {@render choice('Color by', modes, colorBy, portal)}
        {@render volumeControls(plannedPaint)}
        {#if fallback && filled.get() && outlined.get()}
          <p class="text-sm text-fg-muted">Without WebGPU, turn off Outline to see the fill.</p>
        {/if}
        {#if colors.legend.length}
          <ul
            aria-label="Volume colors"
            class={[
              'max-h-24 gap-x-3 gap-y-1 overflow-auto text-sm text-fg-muted',
              mode === 'Progress' ? 'grid grid-cols-2' : 'flex flex-wrap'
            ]}
          >
            {#each colors.legend as [label, color] (label)}
              <li class="flex min-w-0 items-center gap-1.5">
                <span aria-hidden="true" class="size-2.5 shrink-0 rounded-xs" style:background={color}></span>
                <span class="truncate" title={label}>{label}</span>
              </li>
            {/each}
          </ul>
        {/if}
      {/snippet}
    </Scene.Layer>
  {/snippet}

  {#snippet acquisitionPaths()}
    <Scene.Layer id="paths" label="Acquisition paths">
      <Scene.Lines data={path?.lines ?? []} stroke={pathStroke} markers={pathMarkers} interactive={false} />
      <Scene.Lines
        data={hoveredPath ?? []}
        markers={pathMarkers}
        stroke={(line) => ({ width: 2, dash: line.link ? [4, 4] : undefined })}
        interactive={false}
      />
      {#snippet settings()}
        {@render toggle('Scans', pathParts.scan)}
        {@render toggle('Profile transitions', pathParts['next-profile'])}
        {@render toggle('Stop transitions', pathParts['next-stop'])}
        {@render toggle('Task transitions', pathParts['next-task'])}
        {@render toggle('Direction markers', directions)}
        {@render opacityControl(pathOpacity, 'Path opacity')}
      {/snippet}
    </Scene.Layer>
  {/snippet}

  {#snippet referenceAcquisition()}
    <Scene.Layer
      id="reference"
      label={referenceCount ? 'Reference acquisition' : undefined}
      count={referenceCount}
      opacity={1}
    >
      <Scene.Boxes
        data={recorded?.collected ?? []}
        placement="background"
        interactive={false}
        color={referenceColor}
        fill={referencePaint.Fill.enabled.get() ? { opacity: referencePaint.Fill.opacity.get() / 100 } : false}
        stroke={false}
      />
      <Scene.Boxes
        data={recorded?.boxes ?? []}
        placement="background"
        visible={referencePaint.Outline.enabled.get()}
        interactive={false}
        color={(box) =>
          referenceMode.get() === 'Order' && box.images.some(({ image }) => image.frames_collected > 0)
            ? referenceColor(box)
            : outlineColor(box, light)}
        stroke={(box) => ({
          opacity: referencePaint.Outline.opacity.get() / 100,
          dash: box.status === 'skipped' ? [4, 3] : undefined
        })}
        fill={false}
      />
      {#snippet settings(_fallback, portal)}
        <dl class="flex min-h-ui-sm items-center justify-between gap-2">
          <dt>Source</dt>
          <dd class="text-fg-muted" title={referenceRun?.record.folder}>Last acquisition</dd>
        </dl>
        {@render choice('Color by', referenceModes, referenceMode, portal)}
        {@render volumeControls(referencePaint)}
        {#if referenceMode.get() === 'Status'}
          <ul aria-label="Reference colors" class="grid grid-cols-2 gap-2 text-sm text-fg-muted">
            {#each referenceLegend as [label, color] (label)}
              <li class="flex items-center gap-1.5">
                <span aria-hidden="true" class="size-2.5 rounded-xs" style:background={color}></span>
                {label}
              </li>
            {/each}
          </ul>
        {:else if recorded && recorded.acquiredCount > 1}
          <div class="flex items-center gap-2 text-sm text-fg-muted">
            First <span class="h-2 flex-1 rounded-xs bg-linear-to-r from-[#529cff] to-[#ffd14d]"></span> Last
          </div>
        {/if}
      {/snippet}
    </Scene.Layer>
  {/snippet}

  {#snippet boundsLayer()}
    <Scene.Layer id="bounds" label="Bounds">
      <Scene.Boxes
        data={specimen ? [specimen] : []}
        visible={showSpecimen.get()}
        placement="background"
        fill={{ opacity: 0.045, planarOnly: true }}
        stroke={{ opacity: 0.42 }}
        interactive={false}
      />
      <Scene.Boxes
        data={travel ? [travel] : []}
        visible={showTravel.get()}
        placement="background"
        fill={false}
        stroke={{ opacity: 0.3, dash: [5, 5] }}
        interactive={false}
      />
      <Scene.Lines
        data={reach}
        geometry={(item) => projectedHull(item.points)}
        visible={showReach.get()}
        stroke={{ width: 1, opacity: 0.48 }}
        interactive={false}
      />
      {#snippet settings()}
        {@render toggle('Specimen', specimen && showSpecimen)}
        {@render toggle('Stage travel', travel && showTravel)}
        {@render toggle('Imaging reach', reach.length ? showReach : undefined)}
      {/snippet}
    </Scene.Layer>
  {/snippet}

  {#snippet cameraFootprints()}
    <Scene.Layer id="cameras" label="Camera footprints" count={footprints.length}>
      <Scene.Rectangles
        data={move?.footprints ?? preview?.footprints ?? []}
        visible={showTargetFootprints.get()}
        color={markerColor}
        fill={false}
        stroke={{ width: 1, dash: [5, 4], opacity: 0.9 }}
        interactive={false}
      />
      <Scene.Rectangles data={footprints} color={markerColor} fill={false} stroke={{ width: 1 }} interactive={false} />
      {#snippet settings()}
        {@render toggle('Target footprints', showTargetFootprints)}
      {/snippet}
    </Scene.Layer>
  {/snippet}

  {#snippet stagePosition()}
    <Scene.Layer id="position" label="Stage position">
      <Scene.Points data={marker} color={markerColor} marker="crosshair" size={18} interactive={false} />
      {#snippet settings()}
        {@render toggle('Movement target', showTarget)}
        {@render toggle('Offscreen indicator', showIndicator)}
      {/snippet}
    </Scene.Layer>
  {/snippet}

  <Scene.Viewer
    bind:this={scene}
    {view}
    allowFullscreen={false}
    menuOffset={stageMenu?.offset()}
    {orientations}
    initialOrientation={plane}
    sceneId={session.id}
    {initialFit}
    {fitTarget}
    grid="metric"
    label="Task regions, planned volumes and acquisition paths"
    onclick={clearPoint}
    ondblclick={openTaskAt}
    onhover={(hit) => (focus.coincident = hit?.layerId === 'planned' ? (images[hit.index]?.visits ?? []) : [])}
    ondismiss={dismiss}
  >
    {#snippet menu(target)}
      <Scene.Controls.Menu {target}>
        <StageMenu
          bind:this={stageMenu}
          {target}
          {position}
          {images}
          {taskTarget}
          cell={capture?.menuCell()}
          onpreview={(value) => (destination = value)}
        />
      </Scene.Controls.Menu>
    {/snippet}
    <TaskRegions bind:this={regions} />
    {@render plannedVolumes()}
    {@render acquisitionPaths()}
    {@render referenceAcquisition()}
    {@render boundsLayer()}
    {@render cameraFootprints()}
    <CaptureGrid bind:this={capture} highlight={!destination || destination.kind === 'cell'} />
    {@render stagePosition()}
    <!-- The viewer renders the marker in its own overlay. Keep it bound to its volume until it unmounts. -->
    {#each current && planned.visible ? [current] : [] as volume (volume.index)}
      <Scene.Html position={volume.center} priority>
        <span
          class="pointer-events-none grid size-4 place-items-center rounded-full bg-floating text-fg shadow-sm"
          role="img"
          aria-label={'Active volume ' + volume.index}
        >
          <Play class="size-2.5 fill-current" aria-hidden="true" />
        </span>
      </Scene.Html>
    {/each}
    {#if position && (stage.visible || preview)}
      <StageIndicator
        {position}
        color={markerHex}
        target={preview?.target ?? (showTarget.get() ? move?.target : undefined)}
        preview={!!preview}
        indicator={stage.visible && showIndicator.get()}
        avoid={overlayBounds}
      />
    {/if}
    <ZoneDividers bind:this={zoneDividers} avoid={regionBounds} />
    <Scene.Overlay.Default
      {fitGroups}
      coordinates={unit}
      actions={[
        {
          label: 'Center on stage',
          disabled: !position,
          onclick: (viewer) => {
            if (position) viewer.center(position);
          }
        }
      ]}
    >
      {#snippet hoverInfo(hit, label)}
        {#if hit.layerId === 'planned' && images[hit.index]}
          <VolumeHover {...volumeReadout(effective, images[hit.index], active?.volumes)} />
        {:else if label}
          {label}
        {/if}
      {/snippet}
    </Scene.Overlay.Default>
  </Scene.Viewer>
  {#if chooser && chooser.source === effective}
    {@const { anchor, choices } = chooser}
    <ContextMenu.Root open onOpenChange={() => (chooser = undefined)}>
      <ContextMenu.Content
        aria-label="Open task"
        customAnchor={{ getBoundingClientRect: () => anchor }}
        sideOffset={8}
        collisionPadding={6}
        class="min-w-40 frame-overlay! outline-none"
      >
        <ContextMenu.Label class="text-fg-muted">Open task</ContextMenu.Label>
        {#each choices as image (image.task)}
          <ContextMenu.Item {@attach focus.taskLink(image.task)} onSelect={() => revealVolume(image)}>
            <span class="max-w-60 truncate" title={image.task}>{image.task}</span>
          </ContextMenu.Item>
        {/each}
      </ContextMenu.Content>
    </ContextMenu.Root>
  {/if}
{:else}
  <p class="grid h-full place-items-center text-sm text-fg-muted">
    {plan.isOpen ? 'Planning unavailable for this instrument' : 'Instrument not open'}
  </p>
{/if}
