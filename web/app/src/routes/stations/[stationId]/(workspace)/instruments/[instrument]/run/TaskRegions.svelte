<script lang="ts">
  import { onMount, untrack } from 'svelte';
  import { SvelteMap } from 'svelte/reactivity';

  import type { SpecimenAxis } from '$lib/models/instrument/config';
  import { tiledAxes, type Region } from '$lib/models/instrument/plan';
  import { Prefs } from '$lib/ui/prefs';
  import { useMarks } from '$lib/ui/spatial/marks.svelte';
  import {
    axisDirection,
    editRegion,
    pointNumbers,
    projectGrips,
    taskRegion,
    type Grip,
    type Pixel,
    type Point,
    type RegionHandle
  } from '$lib/ui/spatial/task-regions';
  import { SPATIAL_UNITS } from '$lib/ui/spatial/units';
  import { rgb } from '$lib/ui/spatial/volumes';
  import { legibleFor } from '@voxel/kit/colors';
  import { reportFailure } from '@voxel/kit/failures';
  import { TriangleAlert } from '@voxel/kit/icons';
  import { themes } from '@voxel/kit/style';
  import { Scene } from '@voxel/viewer';

  import { choice, opacityControl, percent, toggle } from './LayerSettings.svelte';
  import { usePlan } from './plan.svelte';

  const marks = useMarks();
  const viewer = Scene.useViewer();
  const layer = viewer.view.layer('regions');
  const plan = usePlan();
  const { focus } = plan;
  const { taskId, scanAxis: scan } = $derived(plan);
  const unit = $derived(SPATIAL_UNITS[Prefs.spatialUnit.get()]);

  const taskNames = layer.pref('names', true);
  const taskNumbers = layer.pref('numbers', true);
  const editRegions = layer.pref('editable', true);
  const draggableNumbers = layer.pref('draggableLabels', true);
  const axisModes = ['On hover', 'Always', 'Off'] as const;
  const axes = layer.pref<(typeof axisModes)[number]>('axes', 'On hover', (v) => axisModes.some((mode) => mode === v));
  const outlineModes = ['Active', 'All', 'Off'] as const;
  type Outlines = (typeof outlineModes)[number];
  const outlines = layer.pref<Outlines>('outlines', 'Active', (v) => outlineModes.some((mode) => mode === v));
  const regionOpacity = layer.pref<number>('outlineOpacity', 80, percent);

  const saved = $derived(
    plan.tasks.flatMap(({ id, region }, index) => {
      const shape = taskRegion(region, scan);
      return shape ? [{ id, number: String(index + 1).padStart(2, '0'), ...shape, region }] : [];
    })
  );
  type Task = (typeof saved)[number];

  function problemFor(id: string) {
    const result = plan.resultFor(id);
    return result && ('code' in result ? result.msg : result.stops.length ? undefined : 'No tiles');
  }

  // Override only the displayed shape. Edits remain relative to the saved region.
  const tasks = $derived.by(() => {
    const draft = plan.draft;
    if (!draft) return saved;
    const shape = taskRegion(draft.region, scan);
    if (!shape) return saved;
    return saved.map((task) => (task.id === draft.task ? { ...task, ...shape } : task));
  });

  const sceneMode = $derived(viewer.view.background === 'black' ? 'dark' : themes.resolvedMode);
  const color = $derived.by(() => {
    const chosen = marks.picks.regions ?? marks.themeColors.regions;
    return chosen && legibleFor(chosen, sceneMode);
  });
  const regionColor = $derived(color ? rgb(color) : undefined);

  function regionStroke({ id }: { id: string }): Scene.Stroke | false {
    const mode = outlines.get();
    if (mode === 'Off') return false;
    if (id === taskId) return { width: 1.5, color: regionColor };
    return mode === 'All' ? { opacity: 0.52, dash: [4, 4] } : false;
  }

  const placed = new SvelteMap<string, Scene.LabelBounds>();
  const [a, b] = $derived(tiledAxes(scan));
  const open = $derived(tasks.find((t) => t.id === taskId));
  const outlined = $derived(layer.visible && outlines.get() !== 'Off');
  const editable = $derived(editRegions.get() && outlined && !plan.readOnly && viewer.plane ? open : undefined);
  const inPlane = $derived(viewer.plane === (a + b).toUpperCase());
  const box = $derived(open?.region.outline.kind === 'bounding_box');
  const ordered = $derived(open?.region.outline.kind === 'explicit_points');
  let surface: HTMLDivElement;
  const names = $derived(taskNames.get());
  const numbers = $derived(taskNumbers.get());
  const showLabels = $derived(layer.visible && (names || numbers));
  const label = $derived(taskId && showLabels ? placed.get(taskId) : undefined);
  let pinned = $state.raw<Pixel>();
  let dragging = $state<string>();
  let hot = $state<string>();
  let last = $state<string>();
  let releaseHover: ReturnType<typeof setTimeout> | undefined;

  const basis = $derived((inPlane ? [a, b] : [scan]).map((axis) => axisDirection(viewer, axis)));
  const grips = $derived.by(() => {
    if (!editable) return [];
    const bounds = plan.draft?.task === editable.id ? plan.draft.region.bounds : editable.region.bounds;
    return projectGrips(viewer, editable, scan, bounds);
  });
  const numbered = $derived(ordered && inPlane ? pointNumbers(grips, label) : undefined);

  function pointPosition(index: number) {
    const point = open?.points[index];
    if (open && point && !box) return open.at(point, open.region.bounds[0]);
  }

  // Only the point-number button requests a pan. A hover, edit or drag never moves the camera.
  onMount(() => {
    focus.panToPoint = (index) => {
      const position = pointPosition(index);
      if (!position || !viewer.width || !viewer.height) return false;
      const [x, y] = viewer.project(position);
      if (x >= 0 && x < viewer.width && y >= 0 && y < viewer.height) return false;
      viewer.center(position);
      return true;
    };
    return () => (focus.panToPoint = undefined);
  });

  // When there is no editing grip, mark the start of the scan without changing layer preferences.
  const marker = $derived.by(() => {
    const index = outlined ? (focus.hovered ?? focus.picked) : focus.picked;
    if ((editable && inPlane) || index === null) return;
    const position = pointPosition(index);
    if (position) return viewer.project(position);
  });

  function cursor(g: Grip) {
    if (g.angle !== undefined)
      return ['ns-resize', 'nesw-resize', 'ew-resize', 'nwse-resize'][(Math.round((g.angle * 4) / Math.PI) + 4) % 4];
    if (g.handle.kind === 'box') {
      const [u, v] = basis[0],
        [s, t] = basis[1];
      const { x, y } = g.handle;
      return (x * u + y * s) * (x * v + y * t) > 0 ? 'nwse-resize' : 'nesw-resize';
    }
  }

  const tag = $derived.by((): Grip | undefined => {
    if (editable && inPlane && draggableNumbers.get() && numbers && label)
      return {
        key: 'label',
        name: 'Move task ' + editable.id,
        at: [label.left + 4, label.top + 4],
        handle: { kind: 'label' }
      };
  });
  const active = $derived(
    dragging ?? hot ?? (axes.get() === 'Always' ? (last ?? tag?.key ?? grips.find((g) => !g.length)?.key) : undefined)
  );
  const target = $derived(active === 'label' ? tag : grips.find((g) => g.key === active && !g.length));
  function enter(g: Grip) {
    clearTimeout(releaseHover);
    if (dragging) return;
    hot = g.key;
    if (!g.length) last = g.key;
    focus.hovered = g.handle.kind === 'point' ? g.handle.index : null;
  }

  function leave() {
    clearTimeout(releaseHover);
    releaseHover = setTimeout(() => {
      if (dragging) return;
      if (hot === 'point' + focus.hovered) focus.hovered = null;
      hot = undefined;
    }, 100);
  }

  // Dividers and the offscreen stage marker avoid these viewer-relative rectangles.
  export function obstacles() {
    if (!layer.visible) return [];
    const handles = grips
      .filter((g) => !g.length)
      .map(({ at: [x, y] }) => ({ left: x - 9, right: x + 9, top: y - 9, bottom: y + 9 }));
    return [...placed.values(), ...handles];
  }

  $effect(() => {
    const ids = new Set(showLabels ? tasks.map((t) => t.id) : []);
    for (const id of untrack(() => [...placed.keys()])) {
      if (!ids.has(id)) placed.delete(id);
    }
  });

  function place(id: string, bounds: Scene.LabelBounds | undefined) {
    const previous = untrack(() => placed.get(id));
    if (!bounds) {
      if (previous) placed.delete(id);
      return;
    }
    if (
      previous?.left !== bounds.left ||
      previous.top !== bounds.top ||
      previous.right !== bounds.right ||
      previous.bottom !== bounds.bottom
    )
      placed.set(id, bounds);
  }

  // Only the engaged grip gets arrows. Prefer the outside of the outline, away
  // from the task link and the other points. The lock is always a physical axis.
  const arms = $derived.by(() => {
    if (!target || !inPlane || axes.get() === 'Off' || !editable) return [];
    const [x, y] = target.at;
    const { minX, maxX, minY, maxY } = editable.extent;
    const [cx, cy] = viewer.project(
      editable.at({ x: (minX + maxX) / 2, y: (minY + maxY) / 2 }, editable.region.bounds[0])
    );
    return basis.map(([u, v], i) => {
      const isLabel = target?.key === 'label';
      const sign = (isLabel ? u + v > 0 : (x - cx) * u + (y - cy) * v < 0) ? -1 : 1;
      function penalty(d: number) {
        const px = x + u * d * 21,
          py = y + v * d * 21;
        if (px < 6 || py < 6 || px > viewer.width - 6 || py > viewer.height - 6) return 10;
        if (label && px >= label.left && px <= label.right && py >= label.top && py <= label.bottom) return 8;
        return grips.some((g) => !g.length && Math.hypot(g.at[0] - px, g.at[1] - py) < 12) ? 4 : 0;
      }
      const d = isLabel || penalty(sign) <= penalty(-sign) ? sign : -sign;
      return { axis: i === 0 ? a : b, angle: Math.atan2(d * v, d * u), horizontal: Math.abs(u) > Math.abs(v) };
    });
  });
  let heldArms = $state.raw<typeof arms>();
  let lock = $state<SpecimenAxis>();
  let measurement = $state('');
  let cancel: (() => void) | undefined;
  let saving = $state(false);
  const original = $derived(editable?.region);

  // Discard an in-flight drag on navigation, camera changes, a new plan or a
  // transition into acquisition. A draft does not replace the original region.
  $effect(() => {
    void taskId;
    void plan.session;
    void original;
    void layer.visible;
    void names;
    void numbers;
    void editRegions.get();
    void draggableNumbers.get();
    void axes.get();
    void scan;
    void viewer.width;
    void viewer.height;
    void viewer.pose;
    return () => {
      cancel?.();
      clearTimeout(releaseHover);
      if (hot === 'point' + focus.hovered) focus.hovered = null;
      last = hot = undefined;
    };
  });

  function save(task: Task, region: Region) {
    if (!plan.editor || saving || task.region !== original || task.id !== editable?.id) return;
    const { session, preview } = plan.editor;
    const draft = { task: task.id, region };
    plan.draft = draft;
    saving = true;
    reportFailure(
      preview.commit(session.updateTask(task.id, { region })).finally(() => {
        if (plan.draft === draft) plan.draft = undefined;
        saving = false;
      })
    );
  }

  function measure(task: Task, handle: RegionHandle, next: Region, delta: Point) {
    const fmt = unit.format;
    const coords = (x: number, y: number) => a.toUpperCase() + ' ' + fmt(x) + '   ' + b.toUpperCase() + ' ' + fmt(y);
    const points = next.outline.points;
    switch (handle.kind) {
      case 'scan':
        return scan.toUpperCase() + ' ' + fmt(next.bounds[handle.end]);
      case 'box': {
        const [p, q] = points;
        const { minX, maxX, minY, maxY } = task.extent;
        return next === task.region
          ? fmt(maxX - minX) + ' × ' + fmt(maxY - minY)
          : fmt(q[a]! - p[a]!) + ' × ' + fmt(q[b]! - p[b]!);
      }
      case 'point':
        return coords(points[handle.index][a]!, points[handle.index][b]!);
      case 'edge': {
        const p = task.points[handle.from],
          q = points[handle.from];
        return 'Edge ' + fmt(Math.hypot(q[a]! - p.x, q[b]! - p.y));
      }
      case 'label':
        return 'Δ ' + coords(delta.x, delta.y);
    }
  }

  function move(g: Grip, event: PointerEvent, axis?: SpecimenAxis) {
    if (!plan.editor || !editable || cancel || saving) return;
    if (event.button !== 0 || !event.isPrimary || event.metaKey || event.ctrlKey) return;
    const { session, preview } = plan.editor;
    const task = editable;
    const { pointerId, clientX, clientY } = event;
    event.preventDefault();
    viewer.focus();
    enter(g);
    if (g.handle.kind === 'point') focus.picked = g.handle.index;
    const from = label;
    const scale = viewer.pose.scale;
    const controller = new AbortController();
    const { signal } = controller;
    const options = { signal, capture: true };
    let dx = 0,
      dy = 0;
    let release: (() => void) | undefined;
    let next: Region | undefined;

    // Capture on a stable surface. A hull edge can disappear under the pointer.
    const capture = surface;
    capture.setPointerCapture(pointerId);
    function update(modifiers: MouseEvent | KeyboardEvent) {
      if (!release) {
        if (Math.hypot(dx, dy) < 3) return;
        release = session.edits.hold();
        heldArms = arms;
        dragging = g.key;
        lock = axis;
      }
      const dot = ([u, v]: Pixel) => (dx * u + dy * v) / scale;
      const x = axis === b ? 0 : dot(basis[0]);
      const y = axis === a || !inPlane ? 0 : dot(basis[1]);
      const delta = { x, y };
      next = editRegion(task.region, scan, task, g.handle, delta, {
        altKey: modifiers.altKey,
        shiftKey: !axis && modifiers.shiftKey
      });
      if (!next) {
        measurement = g.handle.kind === 'scan' ? 'Start must precede end' : 'Points must be distinct';
        plan.draft = undefined;
        preview.clear();
        return;
      }
      plan.draft = { task: task.id, region: next };
      if (next === task.region) preview.clear();
      else if (modifiers.type !== 'pointerup') preview.update({ task_id: task.id, region: next });
      if (g.handle.kind === 'label' && from) {
        pinned = [
          from.left + scale * (basis[0][0] * x + basis[1][0] * y),
          from.top + scale * (basis[0][1] * x + basis[1][1] * y)
        ];
      }
      measurement = measure(task, g.handle, next, delta) + ' ' + unit.label;
    }
    function finish(commit = false) {
      controller.abort();
      cancel = undefined;
      if (capture.hasPointerCapture(pointerId)) capture.releasePointerCapture(pointerId);
      heldArms = undefined;
      dragging = lock = pinned = undefined;
      measurement = '';
      plan.draft = undefined;
      if (commit && next && next !== task.region) save(task, next);
      else preview.clear();
      release?.();
      if (release || event.pointerType !== 'touch' || !commit) leave();
    }
    cancel = () => finish();
    const moved = (e: PointerEvent) => {
      if (e.pointerId !== pointerId) return;
      dx = e.clientX - clientX;
      dy = e.clientY - clientY;
      update(e);
      if (e.type === 'pointerup') finish(true);
    };
    const abort = (e: PointerEvent) => {
      if (e.pointerId === pointerId) finish();
    };
    const key = (e: KeyboardEvent) => {
      if (e.key === 'Escape') finish();
      else if (e.key === 'Alt' || e.key === 'Shift') update(e);
      else return;
      e.preventDefault();
      e.stopPropagation();
    };
    window.addEventListener('pointermove', moved, options);
    window.addEventListener('pointerup', moved, options);
    window.addEventListener('pointercancel', abort, options);
    capture.addEventListener('lostpointercapture', abort, options);
    window.addEventListener('blur', cancel, { signal });
    window.addEventListener('keydown', key, options);
    window.addEventListener('keyup', key, options);
  }

  function nudge(g: Grip, event: KeyboardEvent, axis?: SpecimenAxis) {
    if (!editable || cancel || saving || event.metaKey || event.ctrlKey) return;
    const dx = Number(event.key === 'ArrowRight') - Number(event.key === 'ArrowLeft');
    const dy = Number(event.key === 'ArrowDown') - Number(event.key === 'ArrowUp');
    if (!dx && !dy) return;
    event.preventDefault();
    event.stopPropagation();
    const dot = ([u, v]: Pixel) => Math.round(dx * u + dy * v) * (event.shiftKey ? 100 : 10);
    const delta = { x: axis === b ? 0 : dot(basis[0]), y: axis === a || !inPlane ? 0 : dot(basis[1]) };
    const next = editRegion(editable.region, scan, editable, g.handle, delta, {
      altKey: event.altKey,
      shiftKey: false
    });
    if (next && next !== editable.region) save(editable, next);
  }

  function gripEvents(g: Grip, axis?: SpecimenAxis) {
    return {
      onpointerenter: () => enter(g),
      // Opening a link in place doesn't produce a second pointerenter.
      onpointermove: () => {
        if (hot !== g.key) enter(g);
      },
      onpointerleave: (e: PointerEvent) => {
        if (e.pointerType !== 'touch') leave();
      },
      onfocus: () => enter(g),
      onblur: leave,
      onpointerdown: (e: PointerEvent) => move(g, e, axis),
      onkeydown: (e: KeyboardEvent) => nudge(g, e, axis)
    };
  }
</script>

<Scene.Layer id="regions" label="Task regions" count={tasks.length}>
  <Scene.Lines
    data={tasks}
    stroke={regionStroke}
    priority={(task) => Number(task.id === taskId)}
    highlight={outlines.get() === 'Off'
      ? false
      : {
          color: regionColor,
          stroke: (task) => (task.id === taskId ? { width: 1.5 } : { width: 1.25, opacity: 1, dash: [5, 3] })
        }}
    bind:highlighted={focus.task}
    opacity={regionOpacity.get() / 100}
    interactive={false}
  />
  {#if layer.visible}
    {@render labels()}
    {@render handles()}
  {/if}
  {#snippet settings(_fallback, portal)}
    <fieldset class="grid min-w-0 gap-1">
      <legend class="pb-1 text-sm font-medium text-fg-muted">Appearance</legend>
      {@render toggle('Task names', taskNames)}
      {@render toggle('Task numbers', taskNumbers)}
      {@render choice('Outlines', outlineModes, outlines, portal)}
      {@render opacityControl(regionOpacity, 'Outline opacity', outlines.get() === 'Off')}
    </fieldset>
    <fieldset class="grid min-w-0 gap-1">
      <legend class="w-full border-t border-line-muted pt-2 pb-1 text-sm font-medium text-fg-muted">Editing</legend>
      {@render toggle('Edit regions', editRegions)}
      {@render toggle(
        'Drag numbers to move',
        draggableNumbers,
        !editRegions.get() || !taskNumbers.get() || outlines.get() === 'Off'
      )}
      {@render choice('Axis handles', axisModes, axes, portal, !editRegions.get())}
    </fieldset>
  {/snippet}
</Scene.Layer>

{#if marker}
  <span
    aria-hidden="true"
    class="pointer-events-none absolute size-[10px] -translate-1/2 rounded-full bg-on-image"
    style:background-color={color}
    style:left={marker[0] + 'px'}
    style:top={marker[1] + 'px'}
  ></span>
{/if}

{#snippet labels()}
  {#if showLabels}
    {#each tasks as anchor (anchor.id)}
      {@const problem = problemFor(anchor.id)}
      {@const current = taskId === anchor.id}
      {@const hovered = focus.task === anchor.id}
      <Scene.Html
        position={anchor.position}
        placement="top-start"
        priority={current}
        onplace={(bounds) => place(anchor.id, bounds)}
        pinned={current ? pinned : undefined}
      >
        <div
          class="task-label relative flex max-w-48 items-center rounded-xs bg-floating/90 text-sm leading-[1.4] text-fg tabular-nums"
          class:current
          class:both={names && numbers}
          style:--region-color={color}
          title={problem ? anchor.id + ' — ' + problem : anchor.id}
          {@attach focus.taskLink(anchor.id)}
        >
          {#if current && tag}
            <button
              type="button"
              class="index draggable"
              aria-label={anchor.number + ', ' + tag.name}
              title={'Drag to move ' + anchor.id}
              {...gripEvents(tag)}>{anchor.number}</button
            >
          {:else if numbers && (current || names)}
            <span class="index"
              >{anchor.number}{#if !names}<span class="sr-only"> {anchor.id}</span>{/if}</span
            >
          {/if}
          {#if names && numbers && !current}
            <span class="h-[0.9em] w-px shrink-0 bg-current/35" aria-hidden="true"></span>
          {/if}
          {#if names || !current}
            <a
              href={plan.taskHref(anchor.id)}
              aria-current={current ? 'page' : undefined}
              aria-label={names ? undefined : anchor.number + ' ' + anchor.id}
              draggable={false}
              class="cursor-pointer rounded-xs px-1 underline-offset-2 hover:underline"
              class:underline={hovered && !current}
              class:font-semibold={current && !numbers}
              ><span class="block truncate">{names ? anchor.id : anchor.number}</span></a
            >
          {/if}
          {#if problem}
            <TriangleAlert class="mr-1 size-3 shrink-0 text-warning-fg" aria-hidden="true" />
            <span class="sr-only">{problem}</span>
          {/if}
        </div>
      </Scene.Html>
    {/each}
  {/if}
{/snippet}

{#snippet handles()}
  <div class="editor" bind:this={surface} class:dragging={!!dragging}>
    {#each grips as grip (grip.key)}
      {@const point = grip.handle.kind === 'point' ? grip.handle.index : null}
      {@const picked = point !== null && (focus.hovered === point || focus.picked === point)}
      {@const engaged = active === grip.key || picked}
      {@const scanEnd = grip.handle.kind === 'scan'}
      <button
        type="button"
        aria-label={grip.name}
        title={grip.handle.kind === 'box'
          ? grip.length
            ? 'Drag to resize. Alt resizes from the center.'
            : 'Drag to resize. Shift keeps proportions. Alt resizes from the center.'
          : grip.name}
        class:engaged
        class:edge={!!grip.length}
        class:corner={box}
        class:inner={grip.inner}
        class:scan={scanEnd}
        style:cursor={cursor(grip)}
        style:left={grip.at[0] + 'px'}
        style:top={grip.at[1] + 'px'}
        style:width={grip.length ? grip.length - 10 + 'px' : undefined}
        style:rotate={grip.angle !== undefined ? grip.angle + 'rad' : undefined}
        {...gripEvents(grip)}
        onclick={(e) => {
          if (e.detail === 0 && point !== null) focus.picked = point;
        }}
      >
        <span class="mark" style:color aria-hidden="true"></span>
        {#if point !== null && (engaged || numbered?.has(grip.key))}
          <span class="number" aria-hidden="true">{point + 1}</span>
        {/if}
      </button>
    {/each}
    {#if target}
      {#each heldArms ?? arms as arm (arm.axis)}
        {@const grip = target}
        <button
          type="button"
          class="arm"
          class:label-arm={grip.key === 'label'}
          class:locked={lock === arm.axis}
          aria-label={grip.name + ' along ' + arm.axis.toUpperCase()}
          style:color={'var(--image-' + arm.axis + ', var(--axis-' + arm.axis + '))'}
          style:left={grip.at[0] + 'px'}
          style:top={grip.at[1] + 'px'}
          style:rotate={arm.angle + 'rad'}
          style:cursor={arm.horizontal ? 'ew-resize' : 'ns-resize'}
          {...gripEvents(grip, arm.axis)}
        >
          <svg aria-hidden="true" width="22" height="12" viewBox="0 0 22 12">
            <path d="M2 6H17M13 3L17 6L13 9" />
            <path d="M2 6H17M13 3L17 6L13 9" />
          </svg>
        </button>
      {/each}
    {/if}
    {#if measurement}
      <div
        class="absolute bottom-10 left-1/2 -translate-x-1/2 rounded-sm bg-floating px-2 py-1 text-sm whitespace-pre text-fg tabular-nums shadow-sm"
      >
        {measurement}
      </div>
    {/if}
  </div>
{/snippet}

<style>
  .task-label :is(a, button) {
    position: relative;
    min-width: 0;
  }
  .task-label :is(a, button)::before {
    content: '';
    position: absolute;
    inset: -4px 0;
  }
  .task-label :is(a, button):focus-visible {
    outline: 2px solid var(--focus);
  }
  .index {
    flex-shrink: 0;
    padding-inline: var(--spacing);
    border-radius: var(--radius-xs);
    opacity: 0.75;
  }
  .both .index {
    border-top-right-radius: 0;
    border-bottom-right-radius: 0;
  }
  .current .index {
    opacity: 1;
    background: var(--region-color, var(--stage-regions));
    color: var(--image-bg);
    color: contrast-color(var(--region-color, var(--stage-regions)));
  }
  .editor {
    position: absolute;
    inset: 0;
    pointer-events: none;
    z-index: 1;
    color: var(--on-image, white);
    touch-action: none;
  }
  .editor button {
    position: absolute;
    pointer-events: auto;
    display: grid;
    place-items: center;
    width: 16px;
    height: 16px;
    translate: -50% -50%;
    touch-action: none;
    cursor: move;
  }
  .draggable {
    cursor: grab;
    touch-action: none;
  }
  .editor.dragging {
    cursor: grabbing;
  }
  .mark {
    width: 7px;
    height: 7px;
    border: 1.5px solid;
    border-radius: 50%;
    background: var(--image-bg, black);
    box-shadow: 0 0 0 1px var(--image-bg, black);
  }
  .inner .mark {
    border-style: dashed;
    opacity: 0.78;
  }
  .corner .mark {
    width: 6px;
    height: 6px;
    border-radius: 1px;
  }
  .engaged .mark,
  button:focus-visible .mark {
    background: currentColor;
    opacity: 1;
  }
  .number {
    position: absolute;
    pointer-events: none;
    left: calc(50% + 15px);
    top: calc(50% + 15px);
    translate: -50% -50%;
    font: 500 11px/1.1 system-ui;
    text-shadow:
      0 0 2px var(--image-bg, black),
      0 0 3px var(--image-bg, black);
  }
  .editor .edge,
  .editor .scan {
    height: 10px;
    cursor: ns-resize;
  }
  .edge .mark,
  .scan .mark {
    border-radius: 2px;
    width: 14px;
    height: 4px;
    border-width: 1px;
  }
  .edge:not(.engaged, :focus-visible) .mark {
    visibility: hidden;
  }
  .editor .arm {
    width: 22px;
    height: 16px;
    translate: 6px -50%;
    transform-origin: -6px 50%;
  }
  .editor .label-arm {
    translate: 0 -50%;
    transform-origin: 0 50%;
  }
  .arm svg {
    overflow: visible;
    pointer-events: none;
  }
  .arm path {
    fill: none;
    stroke: currentColor;
    stroke-linecap: round;
    stroke-linejoin: round;
    stroke-width: 1.5;
  }
  .arm path:first-child {
    stroke: var(--image-bg, black);
    stroke-width: 3.5;
  }
  .arm:is(:hover, :focus-visible, .locked) path:last-child {
    stroke-width: 2;
  }
  .arm.locked::before {
    content: '';
    position: absolute;
    width: 300cqmax;
    border-top: 1px dashed;
    opacity: 0.65;
    pointer-events: none;
  }
  :global(canvas[data-temporary-pan]) ~ .editor button {
    pointer-events: none;
  }
  @media (pointer: coarse) {
    .editor button {
      width: 28px;
      height: 28px;
    }
    .editor .arm {
      width: 34px;
      height: 28px;
      translate: 12px -50%;
      transform-origin: -12px 50%;
    }
  }
</style>
