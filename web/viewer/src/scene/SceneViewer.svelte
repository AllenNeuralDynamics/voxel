<script lang="ts">
  import { onMount, untrack, type Snippet } from 'svelte';
  import { SvelteSet } from 'svelte/reactivity';

  import { ContextMenu } from '@voxel/kit';
  import { themes } from '@voxel/kit/style';

  import CanvasMenu from '../controls/CanvasMenu.svelte';
  import { watchDevice } from '../gpu/device';
  import * as Overlay from '../overlay';
  import { animation } from './camera/animation';
  import {
    cameraPose,
    intersectPlane as intersect,
    nearestPlane,
    orientation,
    restoreCamera,
    project,
    stagePlane,
    type CameraPose
  } from './camera/camera';
  import { cameraShortcut, navigation, orbitDrag, toolKeys, type FitTarget, type Tool } from './camera/navigation';
  import {
    customOrientation,
    defaultOrientations,
    findOrientation,
    poseOrientation,
    referenceGrid,
    resolveOrientations,
    sameRotation,
    type Orientation
  } from './camera/orientations';
  import { createLayers, provideViewer, type ViewerContext } from './context';
  import { ControlState } from './controls/display.svelte';
  import type { Rect, Vec3 } from './geometry';
  import Grid from './Grid.svelte';
  import { htmlOverlay, type HtmlAnchor } from './html';
  import { background, type PointerAction, type ViewerHandler, type Hit, type Intersection } from './layer';
  import { renderer, outlines, type Draw, type Renderer } from './renderer';
  import { cursorAt, frameScene, Framing, firstIntersection, toHit, hitTest as testScene, type Cursor } from './scene';
  import { cameraMemory, View } from './state.svelte';

  let {
    children,
    view = new View(),
    orientations = defaultOrientations,
    initialOrientation,
    tools = ['pan', 'orbit', 'none'],
    sceneId,
    initialFit = [],
    grid = 'dots',
    label = 'Volume map',
    allowFullscreen = true,
    fitTarget,
    onclick,
    ondblclick,
    onhover,
    menu,
    menuOffset,
    oncontextmenu,
    onpointerdown,
    onstep,
    ondismiss
  }: {
    children?: Snippet<[viewer: ViewerContext]>;
    /** Omit for a temporary View that lives only as long as this canvas. */
    view?: View;
    /** Available camera presets, including application-defined orientations. */
    orientations?: readonly Orientation[];
    /** Used when opening a scene without a retained pose. Defaults to the first orientation. */
    initialOrientation?: string;
    /** Allowed drag tools. Omit Orbit to restrict rotation. */
    tools?: readonly Tool[];
    /** Change to reset framing while keeping the GPU and display preferences. */
    sceneId?: string;
    /** First populated layer to frame when a new scene opens. */
    initialFit?: readonly string[];
    /** Metric grids follow the physical origin and axes of the aligned reference plane. */
    grid?: 'dots' | 'metric';
    label?: string;
    /** Disable when controls outside the viewer must remain accessible. */
    allowFullscreen?: boolean;
    /** Native clicks on empty space or a frontmost item without a click handler. */
    onclick?: ViewerHandler;
    ondblclick?: ViewerHandler<MouseEvent>;
    /** Optional application-defined entry in Fit and shortcut F. */
    fitTarget?: FitTarget & { label: string };
    /** Only fires when the foremost interactive row changes or the pointer leaves it. */
    onhover?: (hit: Hit | undefined) => void;
    /** Kit items for the cursor under the pointer or at the center for keyboard access. */
    menu?: Snippet<[target: Cursor, viewer: ViewerContext]>;
    /** Clearance in CSS pixels for a preview at the menu target. */
    menuOffset?: number;
    /** Prevent the native event to replace the viewer menu. */
    oncontextmenu?: ViewerHandler;
    /** An editing tool can preventDefault on the native event to claim a gesture. */
    onpointerdown?: ViewerHandler;
    onstep?: (direction: -1 | 1, event: KeyboardEvent) => void;
    ondismiss?: () => void;
  } = $props();

  const id = $props.id();
  const registry = createLayers();
  const entries = $derived(registry.entries);
  const primitives = $derived(entries.map((entry) => entry.primitive));
  const layers = $derived(registry.layers.filter((layer) => layer.label));
  const layerGrid = $derived(layers.find((layer) => layer.grid && layer.visible && layer.opacity > 0)?.grid);
  const controls = new ControlState();
  const display = $derived(view.display);
  const memory = $derived(view[cameraMemory]);

  let root: HTMLDivElement;
  let canvas: HTMLCanvasElement;
  let fallback = $state<HTMLCanvasElement>();
  let width = $state(0);
  let height = $state(0);
  let orientationId = $state(untrack(() => initialOrientation));
  let camera = $state.raw(frameScene(undefined, orientation('3D'), { width: 0, height: 0 }));
  const pose = $derived(cameraPose(camera));
  const anchors = new SvelteSet<HtmlAnchor>();
  let htmlRevision = $state(0);
  const overlay = htmlOverlay(() => {
    htmlRevision += 1;
  });
  let gpu = $state.raw<Renderer>();
  let unavailable = $state('');
  let pointer = $state.raw<PointerEvent>();
  let menuOpen = $state(false);
  let menuTarget = $state.raw<Cursor>();
  let keyboardMenu = $state(false);
  let draw = $state.raw<Draw>();
  const choices = $derived(resolveOrientations(orientations));
  const canOrbit = $derived(tools.includes('orbit'));
  const active = $derived(
    canOrbit && orientationId === customOrientation.id
      ? customOrientation
      : (findOrientation(choices, orientationId) ?? choices[0])
  );
  const available = $derived.by((): readonly Tool[] => {
    if (!tools.length) throw new RangeError('Viewer needs at least one tool');
    return [...new Set(tools)];
  });
  const tool = $derived.by(() => {
    const choice = view.tool;
    return choice && available.includes(choice) ? choice : available[0];
  });
  const themed = $derived(view.background === 'theme');
  let fullscreen = $state(false);
  let fullscreenSupported = $state(false);
  const canFullscreen = $derived(allowFullscreen && fullscreenSupported);
  const populated = $derived(primitives.filter((primitive) => primitive.geometry.world));
  const visible = $derived(primitives.filter((primitive) => primitive.visible));
  const empty = $derived(!visible.some((primitive) => primitive.geometry.world));
  const plane = $derived(stagePlane(camera.rotation));
  const planar = $derived(plane !== undefined);
  const reference = $derived(referenceGrid(choices, active, camera.rotation));
  const framing = $derived.by(() => {
    const settings = view.display;
    return new Framing(() => controls.padding(settings.scale));
  });
  const motion = animation((next) => (camera = next));
  const sample = $derived.by(() => {
    if (!pointer || menuOpen) return;
    const frame = { camera, width, height };
    // Re-evaluate a stationary pointer when a fit or orientation animation settles.
    if (motion.destination) return;
    const screen = screenPoint(pointer);
    if (screen[0] < 0 || screen[1] < 0 || screen[0] >= width || screen[1] >= height) return;
    return cursorAt(primitives, frame, screen, reference);
  });
  const hovered = $derived(sample?.target);
  const readout = $derived(hovered?.primitive.geometry.labels.get(hovered.id));

  /** Coordinates are CSS pixels relative to the top left of this viewer. */
  export function hitTest(screen: readonly [number, number]): readonly Hit[] {
    return testScene(primitives, { camera, width, height }, screen);
  }

  function screenPoint(event: MouseEvent) {
    const rect = canvas.getBoundingClientRect();
    return [event.clientX - rect.left, event.clientY - rect.top] as const;
  }

  function cameraOffset(event: MouseEvent) {
    const [x, y] = screenPoint(event);
    return [x - width / 2, y - height / 2] as const;
  }

  let previous: Intersection | undefined;
  let leaveItem: ((event?: PointerEvent) => void) | undefined;

  function leave(event?: PointerEvent) {
    pointer = undefined;
    if (!previous) return;
    previous = undefined;
    leaveItem?.(event);
    leaveItem = undefined;
    onhover?.(undefined);
  }

  $effect(() => {
    const target = hovered;
    if (previous?.primitive === target?.primitive && previous?.id === target?.id && previous?.index === target?.index)
      return;
    const hit = sample?.cursor.hit;
    const event = pointer;
    untrack(() => {
      leaveItem?.(event);
      previous = target;
      leaveItem = target && hit && event && entries[target.primitiveIndex].events.enter(event, hit);
      onhover?.(hit);
    });
  });

  function handles(action: PointerAction | 'ondblclick') {
    return entries.some(({ events }) => events.handles(action));
  }

  // Only keyboard invocations need an anchor. The kit trigger places pointer menus.
  const canvasCenter = {
    getBoundingClientRect() {
      const rect = canvas.getBoundingClientRect();
      return new DOMRect(rect.left + rect.width / 2, rect.top + rect.height / 2);
    }
  };

  function setMenuOpen(open: boolean) {
    menuOpen = open;
    if (open) {
      controls.openPanel = undefined;
      leave();
    }
  }

  function dispatch(action: PointerAction, event: PointerEvent, fallback?: ViewerHandler) {
    const screen =
      action === 'oncontextmenu' && !event.clientX && !event.clientY
        ? ([width / 2, height / 2] as const)
        : screenPoint(event);
    const { target, cursor } = cursorAt(primitives, { camera, width, height }, screen, reference);
    const events = target && entries[target.primitiveIndex].events;
    const handled = cursor.hit && events?.dispatch(action, event, cursor.hit);
    if (!handled) fallback?.(event, cursor.hit, screen);
    if (event.defaultPrevented) return;
    // Kit also opens on touch long press, before a native contextmenu may arrive.
    if (menu && (action === 'oncontextmenu' || (action === 'onpointerdown' && event.pointerType !== 'mouse'))) {
      menuTarget = cursor;
      keyboardMenu = false;
    } else if (action === 'oncontextmenu' && !handled && !fallback) {
      event.preventDefault();
    }
  }

  // Finish the rotation if a gesture interrupts a snap. Otherwise the
  // camera would stay locked at the intermediate angle.
  function aligned() {
    const { rotation } = active;
    return rotation && !sameRotation(camera.rotation, rotation) ? framing.orient(camera, rotation) : camera;
  }

  function interrupt() {
    motion.stop();
    camera = aligned();
  }

  function manual() {
    interrupt();
    framing.manual();
  }

  function moveCamera(next: typeof camera) {
    if (canOrbit && next.rotation !== camera.rotation) {
      orientationId = poseOrientation(choices, active, next.rotation, canOrbit).id;
    }
    camera = next;
  }

  function orbitBy(dx: number, dy: number) {
    if (!available.includes('orbit')) return;
    manual();
    moveCamera(orbitDrag(camera, dx, dy, display.orbitSpeed));
  }

  function canFitTarget({ layerId, itemIds }: FitTarget, content = itemIds ? populated : visible) {
    return content.some(
      (p) => p.layerId === layerId && p.geometry.world && (!itemIds || itemIds.some((id) => p.geometry.labels.has(id)))
    );
  }

  export function fit(target?: FitTarget) {
    if (target ? !canFitTarget(target) : empty) return;
    const from = aligned();
    const next = target ? framing.focus(from, target.layerId, target.itemIds) : framing.frame(from);
    motion.start(camera, next);
  }

  export function setOrientation(id: string) {
    const choice = findOrientation(choices, id);
    if (!choice) throw new RangeError('Orientation is unavailable: ' + id);
    orientationId = choice.id;
  }

  export function setTool(next: Tool) {
    if (!available.includes(next)) throw new RangeError('Tool is unavailable: ' + next);
    view.tool = next;
  }

  async function toggleFullscreen() {
    if (document.fullscreenElement === root) await document.exitFullscreen();
    else if (canFullscreen) await root.requestFullscreen();
    else return;
    canvas.focus({ preventScroll: true });
  }

  // Restore before the first fit. A pose with automatic framing uses the new pane dimensions.
  $effect(() => {
    const store = memory;
    const key = sceneId;
    untrack(() => {
      motion.stop();
      const saved = store.read(key);
      if (saved) {
        try {
          const preset = findOrientation(choices, saved.orientation);
          const choice = poseOrientation(choices, preset ?? active, saved.camera.rotation, canOrbit);
          framing.restore(key, saved.framing);
          orientationId = choice.id;
          camera = saved.camera;
          return;
        } catch (error) {
          if (!(error instanceof RangeError)) throw error;
        }
      }
      framing.restore(key, 'auto');
      orientationId = initialOrientation;
    });
    return store.flush;
  });

  $effect(() => {
    const choice = active;
    if (orientationId !== choice.id) orientationId = choice.id;
    untrack(() => {
      // A second choice can supersede a snap before its first animation frame.
      motion.stop();
      if (choice.rotation && !sameRotation(camera.rotation, choice.rotation)) {
        motion.start(camera, framing.orient(camera, choice.rotation));
      }
    });
  });

  export function center(position: Vec3) {
    setPose({ ...cameraPose(aligned()), center: position });
  }

  export function intersectPlane(screen: readonly [number, number], plane: Rect) {
    return intersect({ camera, width, height }, screen, plane);
  }

  export function setPose(value: CameraPose) {
    const next = restoreCamera(value);
    const choice = poseOrientation(choices, active, next.rotation, canOrbit);
    orientationId = choice.id;
    if (choice.rotation) next.rotation = choice.rotation;
    motion.stop();
    framing.manual();
    camera = next;
  }

  const viewer = provideViewer({
    get view() {
      return view;
    },
    controls,
    controlKey,
    registerHtml(anchor) {
      anchors.add(anchor);
      return () => {
        anchors.delete(anchor);
      };
    },
    focus() {
      // A closing control can restore focus after its viewer has unmounted.
      canvas?.focus({ preventScroll: true });
    },
    get canStep() {
      return !!onstep;
    },
    get orientation() {
      return active === customOrientation ? undefined : active.id;
    },
    get tool() {
      return tool;
    },
    get tools() {
      return available;
    },
    setTool,
    get orientations() {
      return choices;
    },
    get active() {
      return active;
    },
    get canFit() {
      return !empty;
    },
    get fitTarget() {
      const target = fitTarget;
      if (!target) return;
      return {
        label: target.label,
        disabled: !canFitTarget(target, visible),
        run: () => fit(target)
      };
    },
    get customDoubleClick() {
      return !!ondblclick || handles('ondblclick');
    },
    get camera() {
      return camera;
    },
    get element() {
      return root;
    },
    get canvas() {
      return canvas;
    },
    get width() {
      return width;
    },
    get height() {
      return height;
    },
    get plane() {
      return plane;
    },
    get nearestPlane() {
      return plane ?? nearestPlane(camera.rotation);
    },
    get cursor() {
      return sample?.cursor;
    },
    get menuTarget() {
      return menuOpen ? menuTarget : undefined;
    },
    project(point) {
      return project({ camera, width, height }, point);
    },
    get readout() {
      return readout;
    },
    get layers() {
      return layers;
    },
    get metricGrid() {
      return grid === 'metric';
    },
    get fallback() {
      return !!unavailable;
    },
    get fullscreen() {
      return fullscreen;
    },
    get canFullscreen() {
      return canFullscreen;
    },
    get pose() {
      return pose;
    },
    orbitBy,
    fit,
    registerLayer: registry.register,
    canFitTarget,
    setOrientation,
    setPose,
    center,
    hitTest,
    intersectPlane,
    toggleFullscreen
  });

  // Record bounds for the next command without disturbing a live gesture.
  $effect(() => {
    if (!width || !height) return;
    const frame = framing;
    const size = { width, height };
    const content = populated;
    const key = sceneId;
    const priority = initialFit;
    untrack(() => {
      const next = frame.update(
        { ...camera, rotation: active.rotation ?? camera.rotation },
        content,
        size,
        key,
        priority
      );
      if (next) {
        motion.stop();
        camera = next;
      }
    });
  });

  function rememberCamera() {
    const current = camera;
    const snapshot = framing.snapshot(motion.destination ?? current, active.id);
    if (snapshot) memory.save(snapshot);
  }

  $effect(rememberCamera);

  function controlKey(event: KeyboardEvent) {
    if (event.defaultPrevented || event.isComposing || event.altKey || event.ctrlKey || event.metaKey) return;
    const target = event.target;
    if (!(target instanceof HTMLElement)) return;
    if (target !== canvas && !target.closest('[data-scene-group], [data-scene-panel]')) return;
    if (target.closest('input, textarea, select, [contenteditable], [role="menu"]')) return;
    if (target === canvas && menu && (event.key === 'ContextMenu' || (event.shiftKey && event.key === 'F10'))) {
      event.preventDefault();
      const screen = [width / 2, height / 2] as const;
      menuTarget = cursorAt(primitives, { camera, width, height }, screen, reference).cursor;
      keyboardMenu = true;
      setMenuOpen(true);
      return;
    }
    const panel = controls.shortcuts.get(event.key.toUpperCase());
    if (panel) {
      if (!event.repeat) panel.toggle();
    } else if (target !== canvas && cameraShortcut(viewer, event)) {
      controls.openPanel = undefined;
      viewer.focus();
    } else return;
    event.preventDefault();
    event.stopPropagation();
  }

  function flushCamera() {
    rememberCamera();
    memory.flush();
  }

  onMount(() => {
    root.addEventListener('keydown', controlKey);
    window.addEventListener('pagehide', flushCamera);
    fullscreenSupported = !!document.fullscreenEnabled;
    const detach = navigation(canvas, {
      get camera() {
        return camera;
      },
      set camera(next) {
        moveCamera(next);
      },
      stop: interrupt,
      manual,
      get orbitSpeed() {
        return display.orbitSpeed;
      },
      get zoomSpeed() {
        return display.zoomSpeed;
      },
      click: (event) => dispatch('onclick', event, onclick),
      pointerdown(event) {
        // Ordinary pan and orbit presses do not need a geometry query.
        if (onpointerdown || handles('onpointerdown') || (menu && event.pointerType !== 'mouse')) {
          dispatch('onpointerdown', event, onpointerdown);
        }
      },
      contextmenu: (event) => dispatch('oncontextmenu', event, oncontextmenu),
      hover(event) {
        pointer = event;
      },
      leave,
      doubleClick(event) {
        const offset = cameraOffset(event);
        const target = firstIntersection(primitives, camera, ...offset);
        const hit = target && toHit(camera, ...offset, target);
        if (!target || !hit || !entries[target.primitiveIndex].events.doubleClick(event, hit))
          ondblclick?.(event, hit, screenPoint(event));
        if (hit && !event.defaultPrevented) fit({ layerId: hit.layerId, itemIds: [hit.itemId] });
      },
      actions: viewer,
      step: (direction, event) => {
        if (!onstep) return false;
        onstep(direction, event);
        return true;
      },
      dismiss: () => {
        if (!ondismiss) return false;
        ondismiss();
        return true;
      }
    });
    const release = watchDevice(
      () =>
        renderer(canvas, () => {
          htmlRevision += 1;
        }),
      (device, issue) => {
        gpu = device;
        unavailable = issue === 'disconnected' ? 'GPU disconnected' : issue ? 'WebGPU unavailable' : '';
      }
    );
    return () => {
      window.removeEventListener('pagehide', flushCamera);
      flushCamera();
      leave();
      motion.stop();
      root.removeEventListener('keydown', controlKey);
      detach();
      release();
    };
  });

  $effect(() => {
    draw = undefined;
    if (!gpu) return;
    let current = true;
    gpu.bind(primitives).then(
      (ready) => {
        if (current) {
          unavailable = '';
          draw = ready;
        }
      },
      (error) => {
        if (!current) return;
        console.warn('Viewer using outlines', error);
        unavailable = 'Layer unavailable';
      }
    );
    return () => {
      current = false;
    };
  });

  $effect(() => {
    if (!width || !height) return;
    const frame = {
      camera,
      width,
      height,
      planar,
      labelInset: controls.padding(display.scale).y,
      light: themed && themes.resolvedMode === 'light'
    };
    void htmlRevision;
    overlay.draw(frame);
    if (unavailable && fallback) outlines(fallback, primitives, frame);
    else draw?.(frame);
  });
</script>

<svelte:document onfullscreenchange={() => (fullscreen = document.fullscreenElement === root)} />

<div
  class="viewer"
  style:--viewer-width={width + 'px'}
  class:themed
  class:dots={!layerGrid && display.grid && grid === 'dots'}
  bind:this={root}
  bind:clientWidth={width}
  bind:clientHeight={height}
>
  {#if layerGrid}
    {@render layerGrid()}
  {:else if grid === 'metric' && display.grid && reference}
    <Grid frame={{ camera, width, height }} {...reference} />
  {/if}
  {#if unavailable}
    <canvas bind:this={fallback} aria-hidden="true" class="pointer-events-none absolute inset-0 size-full"></canvas>
  {/if}
  <ContextMenu.Root bind:open={() => menuOpen, setMenuOpen}>
    <ContextMenu.Trigger disabled={!menu}>
      {#snippet child({ props })}
        <canvas
          {...menu ? props : {}}
          bind:this={canvas}
          class:opacity-0={!!unavailable}
          class="absolute inset-0 size-full touch-none outline-none"
          data-tool={tool}
          class:hit={!!hovered && tool === 'none'}
          aria-label={label}
          aria-haspopup={menu ? 'menu' : undefined}
          aria-describedby={id}
          tabindex="0"
          {...{ content: gpu?.html && anchors.size ? 'drawable' : undefined }}
        >
          {#if gpu?.html && !unavailable}
            {@const html = gpu.html}
            {#each anchors as anchor (anchor)}
              <div class="html-anchor" {...{ drawable: '' }} {@attach html.mount(anchor)}>
                {@render anchor.children()}
              </div>
            {/each}
          {/if}
        </canvas>
      {/snippet}
    </ContextMenu.Trigger>
    {#if menu}
      <CanvasMenu
        portalProps={{ disabled: fullscreen }}
        customAnchor={keyboardMenu ? canvasCenter : undefined}
        sideOffset={menuOffset}
      >
        {#if menuTarget}{@render menu(menuTarget, viewer)}{/if}
      </CanvasMenu>
    {/if}
  </ContextMenu.Root>
  {#if (gpu && !gpu.html) || unavailable}
    {#each anchors as anchor (anchor)}
      <div class="html-anchor invisible" {@attach overlay.mount(anchor)}>
        {@render anchor.children()}
      </div>
    {/each}
  {/if}
  <p {id} class="sr-only">
    {#each entries as { layer, primitive } (primitive)}
      {@const bounds = primitive.geometry.world}
      {#if background(primitive) && primitive.visible && bounds && layer.label}
        {layer.label} in micrometres.
        {#each ['X', 'Y', 'Z'] as axis, i}
          {axis} {bounds.lo[i]} to {bounds.hi[i]}.
        {/each}
      {/if}
    {/each}
    {#if tool === 'orbit'}Drag to orbit.{:else if tool === 'pan'}Drag to pan.{/if}
    {#if available.length > 1}
      {#if available.includes('pan')}Press {toolKeys.pan} for Pan.{/if}
      {#if canOrbit}Press {toolKeys.orbit} for Orbit.{/if}
      {#if available.includes('none')}Press the active tool’s key again to turn it off.{/if}
    {/if}
    {#if available.includes('pan')}Hold Space and drag to pan.{/if}
    Scroll to zoom. {#if menu}Right-click or press Shift+F10 for view actions.{/if}
    {#if viewer.canStep}Use the bracket keys to step through objects.{/if}
    {#if viewer.fitTarget}F for {viewer.fitTarget.label}.{/if} H fits all. {#if controls.shortcuts.has('?')}Press ? for
      shortcuts.{/if}
  </p>
  {#if unavailable}
    <span class="fallback absolute right-3 bottom-3 text-sm">{unavailable} / Outlines</span>
  {/if}
  {#if display.coordinates && controls.mounted.has('coordinates') && viewer.cursor?.hit && !viewer.cursor.plane}
    {@const [x, y] = viewer.project(viewer.cursor.hit.position)}
    <span class="surface" aria-hidden="true" style:left={x + 'px'} style:top={y + 'px'}></span>
  {/if}
  <Overlay.Root bind:layout={view.overlay}>
    {@render children?.(viewer)}
  </Overlay.Root>
  {#if empty && !layerGrid}
    <div class="empty pointer-events-none absolute inset-0 grid place-items-center">
      {visible.length ? 'No positions' : 'All layers hidden'}
    </div>
  {/if}
</div>

<style>
  .viewer {
    --overlay-inset: var(--scene-inset);
    --action: var(--ui-md);
    --scene-inset: clamp(0.55rem, 2cqi, 1rem);
    position: relative;
    container-type: size;
    width: 100%;
    height: 100%;
    overflow: hidden;
    background: var(--image-bg, black);
    color: var(--fg);
    user-select: none;
  }
  .viewer.themed {
    --image-bg: var(--pane);
    --image-line: var(--line);
    --on-image: var(--fg);
    --on-image-muted: var(--fg-muted);
    --image-x: var(--axis-x, var(--danger-fg));
    --image-y: var(--axis-y, var(--success-fg));
    --image-z: var(--axis-z, var(--accent-fg));
  }
  .dots {
    background-image: radial-gradient(var(--image-line, var(--line-faint)) 0.8px, transparent 1px);
    background-size: 23px 23px;
    background-position: center;
  }
  .html-anchor {
    position: absolute;
    inset: 0 auto auto 0;
    width: max-content;
    display: grid;
    padding: 4px;
    cursor: default;
  }
  canvas {
    cursor: grab;
  }
  canvas[data-tool='none'] {
    cursor: default;
  }
  canvas[data-tool='orbit'] {
    cursor: move;
  }
  .viewer:has(> canvas:focus[data-keyboard-focus]) {
    outline: 2px solid var(--focus);
    outline-offset: -2px;
  }
  .fallback,
  .empty {
    color: var(--on-image, var(--fg));
  }
  .surface {
    position: absolute;
    translate: -50% -50%;
    width: 0.75rem;
    height: 0.75rem;
    border-radius: 50%;
    border: 1px solid var(--on-image, var(--fg));
    box-shadow: 0 0 0 1px var(--image-bg);
    pointer-events: none;
  }
  canvas.hit {
    cursor: pointer;
  }
  .viewer:has(> canvas[data-temporary-pan]) .html-anchor {
    pointer-events: none;
  }
  canvas:global([data-temporary-pan]) {
    cursor: grab;
  }
  canvas:active:not([data-tool='none']),
  canvas:global([data-temporary-pan]):active {
    cursor: grabbing;
  }
</style>
