import { canvasFocus } from '../../controls/canvas-focus.ts';
import { orbit, pan, zoom, type Camera } from './camera.ts';
import { allOrientations, type NamedOrientation } from './orientations.ts';

/** Primary drag behavior. A click can target an item in any mode. */
export type Tool = 'pan' | 'orbit' | 'none';

export interface FitTarget {
  layerId: string;
  /** Omit to frame the entire visible layer. Named items may also be framed when hidden. */
  itemIds?: readonly string[];
}

export interface CameraActions {
  readonly tool: Tool;
  readonly tools: readonly Tool[];
  setTool(tool: Tool): void;
  readonly orientations: readonly NamedOrientation[];
  fit(target?: FitTarget): void;
  readonly fitTarget?: { label: string; disabled: boolean; run(): void };
  setOrientation(id: string): void;
}

export const toolKeys = { pan: 'P', orbit: 'O', none: undefined } as const;

export function toggleTool(actions: CameraActions, tool: Tool) {
  const disable = actions.tool === tool && actions.tools.includes('none');
  actions.setTool(disable ? 'none' : tool);
}

/** Canvas and toolbar share camera keys. Only mounted panels handle their own keys. */
export function cameraShortcut(actions: CameraActions, event: KeyboardEvent) {
  const key = event.key === 'Home' ? 'H' : event.key.toUpperCase();
  const tool = actions.tools.find((item) => toolKeys[item] === key);
  if (tool && actions.tools.length > 1) {
    if (!event.repeat) toggleTool(actions, tool);
  } else if (key === 'H') actions.fit();
  else if (key === 'F' && actions.fitTarget && !actions.fitTarget.disabled) actions.fitTarget.run();
  else {
    if (!/^[0-9]$/.test(key)) return false;
    const choice = [...allOrientations(actions.orientations)].find((v) => v.shortcut === key);
    if (!choice) return false;
    actions.setOrientation(choice.id);
  }
  return true;
}

interface Controls {
  manual: () => void;
  camera: Camera;
  stop: () => void;
  orbitSpeed: number;
  zoomSpeed: number;
  click: (event: PointerEvent) => void;
  pointerdown: (event: PointerEvent) => void;
  contextmenu: (event: PointerEvent) => void;
  hover: (event: PointerEvent) => void;
  leave: (event?: PointerEvent) => void;
  doubleClick: (event: MouseEvent) => void;
  actions: CameraActions;
  step: (direction: -1 | 1, event: KeyboardEvent) => boolean;
  dismiss: () => boolean;
}

/** Convert the same pointer movement on any orbit surface into the same camera turn. */
export function orbitDrag(camera: Camera, dx: number, dy: number, speed: number) {
  const radians = 0.007 * speed;
  return orbit(camera, dx * radians, dy * radians);
}

/** Keep all camera keys local to the focused canvas. Each input interrupts a pending fit. */
export function navigation(canvas: HTMLCanvasElement, controls: Controls) {
  const { stop, actions } = controls;
  const canPan = () => actions.tools.includes('pan');
  const points = new Map<number, [number, number]>();
  let start: [number, number] = [0, 0];
  let mayClick = false;
  let clickPointer: number | undefined;
  let canFrame = false;
  let drag: Tool = 'none';
  let space = false;

  function releaseSpace() {
    space = false;
    delete canvas.dataset.temporaryPan;
  }

  function reset() {
    releaseSpace();
    points.clear();
    clickPointer = undefined;
    canFrame = false;
    leave();
  }

  function offset(event: MouseEvent): [number, number] {
    const rect = canvas.getBoundingClientRect();
    return [event.clientX - rect.left - rect.width / 2, event.clientY - rect.top - rect.height / 2];
  }

  function withinClickDistance([x, y]: [number, number]) {
    return Math.hypot(x - start[0], y - start[1]) < 3;
  }

  function down(event: PointerEvent) {
    if (event.target !== canvas) return;
    pending = undefined;
    clickPointer = undefined;
    canFrame = false;
    controls.pointerdown(event);
    if (event.defaultPrevented || points.size >= 2) return;
    if (event.button !== 0 && !(event.button === 1 && canPan())) return;
    stop();
    focusFromPointer();
    canvas.setPointerCapture(event.pointerId);
    start = offset(event);
    points.set(event.pointerId, start);
    mayClick = points.size === 1 && !space && event.button === 0;
    // Keep the gesture stable even if Space is released before the pointer.
    drag =
      canPan() && (space || event.button === 1 || (event.shiftKey && actions.tool === 'orbit')) ? 'pan' : actions.tool;
  }

  // Only the most recent pointer position can be displayed this frame.
  let pending: PointerEvent | undefined;
  let scheduled = 0;
  function hover(event: PointerEvent) {
    pending = event;
    scheduled ||= requestAnimationFrame(() => {
      scheduled = 0;
      if (pending) controls.hover(pending);
      pending = undefined;
    });
  }
  function leave(event?: PointerEvent) {
    if (scheduled) cancelAnimationFrame(scheduled);
    scheduled = 0;
    pending = undefined;
    controls.leave(event);
  }

  function move(event: PointerEvent) {
    const prev = points.get(event.pointerId);
    if (!prev) {
      if (event.target !== canvas) return leave(event);
      if (!points.size && !event.buttons && event.pointerType !== 'touch') hover(event);
      return;
    }
    const next = offset(event);
    if (mayClick && withinClickDistance(next)) return;
    leave(event);
    mayClick = false;
    const dx = next[0] - prev[0];
    const dy = next[1] - prev[1];
    points.set(event.pointerId, next);
    if (points.size === 2) {
      controls.manual();
      const other = [...points.values()].find((p) => p !== next)!;
      const distance = ([x, y]: number[]) => Math.max(1, Math.hypot(x - other[0], y - other[1]));
      controls.camera = pan(
        zoom(controls.camera, (prev[0] + other[0]) / 2, (prev[1] + other[1]) / 2, distance(next) / distance(prev)),
        dx / 2,
        dy / 2
      );
    } else if (drag !== 'none') {
      controls.manual();
      controls.camera =
        drag === 'pan' ? pan(controls.camera, dx, dy) : orbitDrag(controls.camera, dx, dy, controls.orbitSpeed);
    }
  }

  function end(event: PointerEvent) {
    if (!points.delete(event.pointerId)) return;
    if (event.type === 'pointerup' && !points.size && !event.buttons && event.pointerType !== 'touch') hover(event);
    if (event.type !== 'pointerup' || !mayClick || space) return;
    if (withinClickDistance(offset(event))) clickPointer = event.pointerId;
  }

  // A browser can emit a click even after a captured drag. Qualify it on release,
  // then dispatch the actual click with its native modifiers and click count.
  function click(event: PointerEvent) {
    if (event.target !== canvas || clickPointer === undefined) return;
    const pointer = clickPointer;
    clickPointer = undefined;
    if (event.button !== 0 || (event.pointerId !== undefined && event.pointerId !== pointer)) return;
    controls.click(event);
    canFrame = !event.defaultPrevented;
  }

  function contextMenu(event: PointerEvent) {
    if (event.target !== canvas) return;
    // A long press or platform context click must not also select on release.
    mayClick = false;
    clickPointer = undefined;
    controls.contextmenu(event);
  }

  function wheel(event: WheelEvent) {
    if (event.target !== canvas) return;
    event.preventDefault();
    controls.manual();
    const unit = event.deltaMode === 1 ? 16 : event.deltaMode === 2 ? canvas.clientHeight : 1;
    const delta = Math.max(-1, Math.min(1, event.deltaY * unit * (event.ctrlKey ? 0.01 : 0.002) * controls.zoomSpeed));
    controls.camera = zoom(controls.camera, ...offset(event), Math.exp(-delta));
  }

  function key(event: KeyboardEvent) {
    if (event.defaultPrevented || event.isComposing || event.altKey || event.ctrlKey || event.metaKey) return;
    if (event.key.startsWith('Arrow') && actions.tool === 'none' && !canPan()) return;
    const delta = (x: number, y: number) => {
      controls.manual();
      controls.camera =
        actions.tool !== 'orbit' || space || (event.shiftKey && canPan())
          ? pan(controls.camera, x * 30, y * 30)
          : orbit(controls.camera, (x * Math.PI) / 36, (y * Math.PI) / 36);
    };
    const magnify = (factor: number) => {
      controls.manual();
      controls.camera = zoom(controls.camera, 0, 0, factor);
    };
    switch (event.key.toLowerCase()) {
      case ' ':
        if (!canPan()) return;
        space = true;
        canvas.dataset.temporaryPan = '';
        break;
      case 'escape':
        if (event.repeat || !controls.dismiss()) return;
        break;
      case 'arrowleft':
        delta(-1, 0);
        break;
      case 'arrowright':
        delta(1, 0);
        break;
      case 'arrowup':
        delta(0, -1);
        break;
      case 'arrowdown':
        delta(0, 1);
        break;
      case '=':
      case '+':
        magnify(1.25);
        break;
      case '-':
        magnify(0.8);
        break;
      case '{':
      case '[':
        if (!controls.step(-1, event)) return;
        break;
      case '}':
      case ']':
        if (!controls.step(1, event)) return;
        break;
      default:
        if (!cameraShortcut(actions, event)) return;
    }
    event.preventDefault();
    event.stopPropagation();
  }

  const controller = new AbortController();
  const options = { signal: controller.signal };
  const focusFromPointer = canvasFocus(canvas, controller.signal);
  // Removing a focused canvas fires blur during DOM teardown. In that case
  // detach owns the reset, including any reactive pointer-leave handlers.
  canvas.addEventListener(
    'blur',
    () => {
      queueMicrotask(() => {
        if (!controller.signal.aborted && canvas.ownerDocument.activeElement !== canvas) reset();
      });
    },
    options
  );
  const host = canvas.ownerDocument.defaultView;
  host?.addEventListener('blur', reset, options);
  // Space can start the first gesture before a click focuses the canvas.
  // Never take it from a button, text field or another focused viewer.
  host?.addEventListener(
    'keydown',
    (event) => {
      if (
        event.key === ' ' &&
        event.target === canvas.ownerDocument.body &&
        !event.defaultPrevented &&
        // Screen-space handles and fallback labels are siblings of the canvas.
        canvas.parentElement?.matches(':hover')
      ) {
        key(event);
      }
    },
    options
  );
  host?.addEventListener(
    'keyup',
    (event) => {
      if (event.key === ' ' && space) releaseSpace();
    },
    options
  );
  canvas.addEventListener('pointerdown', down, options);
  canvas.addEventListener('pointermove', move, options);
  canvas.addEventListener('pointerleave', leave, options);
  canvas.addEventListener('click', click, options);
  canvas.addEventListener('pointerup', end, options);
  canvas.addEventListener('pointercancel', end, options);
  canvas.addEventListener('lostpointercapture', end, options);
  canvas.addEventListener('wheel', wheel, { ...options, passive: false });
  // Resolve the hit and let custom handlers claim the event before the menu trigger.
  canvas.addEventListener('contextmenu', contextMenu, { ...options, capture: true });
  canvas.addEventListener(
    'dblclick',
    (event) => {
      if (event.target === canvas && canFrame && !space && event.button === 0) controls.doubleClick(event);
    },
    options
  );
  canvas.addEventListener(
    'keydown',
    (event) => {
      if (event.target === canvas) key(event);
    },
    options
  );
  canvas.addEventListener(
    'keyup',
    (event) => {
      if (event.key === ' ') releaseSpace();
    },
    options
  );

  return () => {
    reset();
    controller.abort();
  };
}
