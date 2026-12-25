// Run `vp -C web/viewer dev` and open /tests/ in a WebGPU browser.
import { Images, type Frame } from '../src/live/images';
import type { Draw } from '../src/live/renderer';
import { acquireRenderer } from '../src/live/rendering';
import { fit, orientation, type Plane } from '../src/scene/camera/camera';
import { navigation, type Tool } from '../src/scene/camera/navigation';
import { findOrientation, resolveOrientations, sameRotation } from '../src/scene/camera/orientations';
import { createPrimitive, drawOrder } from '../src/scene/layer';
import { boxFromBounds, boxGeometry, type VolumeBox } from '../src/scene/layers/boxes/geometry';
import { boxPrimitive, boxStyles, boxStyle, type BoxContent, type BoxDisplay } from '../src/scene/layers/boxes/layer';
import { lineGeometry } from '../src/scene/layers/lines';
import { pointGeometry } from '../src/scene/layers/points';
import { outlines, renderer, type Renderer } from '../src/scene/renderer';
import { firstIntersection } from '../src/scene/scene';

const canvas = document.createElement('canvas');
const probe = document.createElement('canvas').getContext('2d')!;
const viewport = { width: 256, height: 256 };
const back: VolumeBox = {
  id: 'back',
  label: 'Back',
  color: [1, 0, 0],
  center: [0, 0, 0],
  edges: [
    [200, 0, 0],
    [0, 200, 0],
    [0, 0, 10]
  ]
};
const front: VolumeBox = { ...back, id: 'front', color: [0, 1, 0], center: [0, 0, 0.1] };
const distant: VolumeBox = { ...back, id: 'distant', center: [50000, 0, 0] };
const single: VolumeBox = {
  ...back,
  edges: [
    [0, 0, 0],
    [0, 200, 0],
    [200, 0, 0]
  ]
};

function check(condition: boolean, name: string) {
  if (!condition) throw new Error(name);
  const li = document.createElement('li');
  li.textContent = name;
  document.querySelector('ol')!.append(li);
}

function checkNavigation() {
  // Programmatic pointer events have no hardware pointer for the browser to capture.
  const canvas = Object.assign(document.createElement('canvas'), { setPointerCapture() {} });
  const clicks: PointerEvent[] = [];
  const menus: PointerEvent[] = [];
  const initial = fit(undefined, orientation('3D'), viewport);
  const controls = {
    camera: initial,
    orbitSpeed: 1,
    zoomSpeed: 1,
    manual() {},
    stop() {},
    pointerdown(event: PointerEvent) {
      if (event.altKey) event.preventDefault();
    },
    click(event: PointerEvent) {
      clicks.push(event);
    },
    contextmenu(event: PointerEvent) {
      menus.push(event);
    },
    hover() {},
    leave() {},
    doubleClick() {},
    actions: {
      tool: 'pan' as Tool,
      tools: ['pan', 'orbit', 'none'] as Tool[],
      setTool(next: Tool) {
        this.tool = next;
      },
      orientations: resolveOrientations(['XY']),
      fit() {},
      setOrientation(id: string) {
        controls.camera = fit(undefined, findOrientation(this.orientations, id)!.rotation!, viewport);
      }
    },
    step() {
      return false;
    },
    dismiss() {
      return false;
    }
  };
  const detach = navigation(canvas, controls);
  const mode = () => controls.actions.tool;
  const press = (key: string, options: KeyboardEventInit = {}) =>
    canvas.dispatchEvent(new KeyboardEvent('keydown', { key, ...options, cancelable: true }));
  try {
    const button = canvas.appendChild(document.createElement('button'));
    const key = new KeyboardEvent('keydown', { key: 'ArrowRight', bubbles: true, cancelable: true });
    const wheel = new WheelEvent('wheel', { deltaY: -100, bubbles: true, cancelable: true });
    check(
      button.dispatchEvent(key) && button.dispatchEvent(wheel) && controls.camera === initial,
      'Native canvas controls keep their keyboard and wheel input without moving the camera'
    );
    const pointer = (type: string, options: PointerEventInit = {}) => {
      const event = new PointerEvent(type, { pointerId: 1, cancelable: true, bubbles: true, ...options });
      canvas.dispatchEvent(event);
      return event;
    };
    pointer('pointerdown');
    pointer('pointerup');
    check(!clicks.length, 'Releasing the pointer alone does not select an item');
    button.click();
    check(!clicks.length, 'A native HTML click stays with its button');
    button.remove();
    const click = pointer('click', { shiftKey: true, detail: 1 });
    check(clicks.length === 1 && clicks[0] === click, 'Selection receives the original browser click exactly once');
    pointer('pointerdown');
    pointer('pointermove', { clientX: 18 });
    pointer('pointerup');
    pointer('click');
    check(clicks.length === 1 && controls.camera !== initial, 'Dragging away and back cannot select on release');
    controls.camera = initial;
    for (const type of ['pointercancel', 'contextmenu']) {
      pointer('pointerdown');
      pointer(type);
      pointer('pointerup');
      pointer('click');
    }
    pointer('pointerdown', { altKey: true });
    pointer('pointerup');
    pointer('click');
    check(clicks.length === 1, 'Cancellation, context menus and claimed presses suppress click selection');

    menus.length = 0;
    const right = (type: string, clientX = 10) => pointer(type, { button: 2, clientX });
    right('pointerdown');
    const early = right('contextmenu');
    check(
      !early.defaultPrevented && menus.length === 1 && menus[0] === early,
      'The menu trigger gets the original context event before release'
    );
    right('pointermove', 28);
    right('pointerup', 28);
    check(controls.camera === initial && menus.length === 1, 'Right drag in Pan leaves the camera and menu alone');

    controls.actions.tool = 'orbit';
    right('pointerdown');
    right('pointermove', 35);
    right('pointerup', 35);
    const late = right('contextmenu', 35);
    check(
      !late.defaultPrevented && menus.length === 2 && menus[1] === late && controls.camera === initial,
      'A second context event after release reaches the trigger without panning or orbiting'
    );
    press(' ');
    right('pointerdown');
    right('pointermove', 35);
    right('pointerup', 35);
    check(controls.camera === initial, 'Space does not turn a right drag into a pan');
    canvas.dispatchEvent(new KeyboardEvent('keyup', { key: ' ' }));
    for (const [name, options] of [
      ['Middle', { button: 1 }],
      ['Shift', { shiftKey: true }]
    ] as const) {
      pointer('pointerdown', options);
      pointer('pointermove', { ...options, clientX: 18 });
      pointer('pointerup', { ...options, clientX: 18 });
      check(
        sameRotation(controls.camera.rotation, initial.rotation) && controls.camera.center.some((value) => value !== 0),
        name + ' drag still pans in Orbit mode'
      );
      controls.camera = initial;
    }
    check(clicks.length === 1 && menus.length === 2, 'Camera drags neither select nor open menus');
    controls.actions.tool = 'pan';

    press('ArrowRight');
    const panned = controls.camera;
    check(
      sameRotation(panned.rotation, initial.rotation) && panned.center.some((v) => v !== 0),
      'Pan moves the camera without rotating'
    );
    check(press('1'), 'Unavailable orientation shortcuts are left to the host');
    check(
      press('o', { metaKey: true }) &&
        press('o', { ctrlKey: true }) &&
        press('o', { altKey: true }) &&
        button.dispatchEvent(new KeyboardEvent('keydown', { key: 'o', bubbles: true, cancelable: true })) &&
        mode() === 'pan',
      'Tool shortcuts leave browser commands and native canvas controls alone'
    );
    check(
      !press('p') &&
        mode() === 'none' &&
        !press('p', { repeat: true }) &&
        mode() === 'none' &&
        !press('p') &&
        mode() === 'pan',
      'P toggles Pan once per press without a toolbar'
    );
    controls.actions.tools = ['pan', 'none'];
    check(press('o') && mode() === 'pan', 'A disabled tool leaves its shortcut to the host');
    controls.actions.tools = ['pan', 'orbit'];
    check(
      !press('o') && mode() === 'orbit' && !press('o') && mode() === 'orbit' && !press('p') && mode() === 'pan',
      'A viewer can require a drag tool to stay active'
    );
    controls.actions.tools = ['pan', 'orbit', 'none'];
    const other = document.createElement('canvas');
    const second = {
      ...controls,
      actions: {
        ...controls.actions,
        orientations: resolveOrientations([
          'XY',
          'YZ',
          ...[1, 2, 3].map((n) => ({
            id: 'scan' + n,
            label: 'Scan ' + n,
            eye: [1, n, 0] as const,
            up: [0, 0, 1] as const
          }))
        ]),
        setOrientation(id: string) {
          second.camera = fit(undefined, findOrientation(this.orientations, id)!.rotation!, viewport);
        }
      }
    };
    const detachOther = navigation(other, second);
    const switchOrientation = (key: string) =>
      other.dispatchEvent(new KeyboardEvent('keydown', { key, cancelable: true }));
    check(
      !switchOrientation('1') && sameRotation(second.camera.rotation, orientation('XY')) && controls.camera === panned,
      'A second canvas can switch orientations without a toolbar or moving the first camera'
    );
    check(
      !switchOrientation('4') &&
        sameRotation(second.camera.rotation, orientation('XY', true)) &&
        switchOrientation('5'),
      'Reverse shortcuts work without a toolbar and unused digits remain available'
    );
    for (const n of [1, 2, 3]) {
      const key = String(6 + n);
      check(
        !switchOrientation(key) &&
          sameRotation(second.camera.rotation, findOrientation(second.actions.orientations, 'scan' + n)!.rotation!),
        'Digit ' + key + ' selects custom orientation ' + n
      );
    }
    check(press('v') && press('l') && press('?'), 'Canvas navigation leaves absent panel shortcuts unhandled');
    check(
      !press('o') &&
        mode() === 'orbit' &&
        !press('o') &&
        mode() === 'none' &&
        !press('o') &&
        mode() === 'orbit' &&
        second.actions.tool === 'pan' &&
        controls.camera === panned,
      'O toggles Orbit only in the receiving viewer and preserves the camera'
    );
    detachOther();
    check(switchOrientation('1'), 'An unmounted canvas releases its camera keys');
    press('ArrowRight');
    const turned = controls.camera;
    check(!sameRotation(turned.rotation, panned.rotation), 'Arrow keys rotate with Orbit selected');
    press('ArrowUp', { shiftKey: true });
    check(
      sameRotation(controls.camera.rotation, turned.rotation) &&
        controls.camera.center.some((v, i) => v !== turned.center[i]),
      'Shift and arrows pan with Orbit selected'
    );
    press(' ');
    press('ArrowRight');
    check(sameRotation(controls.camera.rotation, turned.rotation), 'Holding Space temporarily pans');
    canvas.dispatchEvent(new KeyboardEvent('keyup', { key: ' ' }));
    press('ArrowRight');
    check(!sameRotation(controls.camera.rotation, turned.rotation), 'Releasing Space restores Orbit');
    const scroll = () => canvas.dispatchEvent(new WheelEvent('wheel', { deltaY: -100 }));
    controls.camera = initial;
    scroll();
    const normal = controls.camera.scale / initial.scale;
    controls.zoomSpeed = 2;
    scroll();
    check(
      normal > 1 && Math.abs(controls.camera.scale / initial.scale - normal ** 3) < 1e-6,
      'Doubling zoom speed doubles the effective wheel distance without reattaching navigation'
    );
  } finally {
    detach();
  }
}

async function checkLiveImages() {
  const images = new Images();
  const full = { left: 0, top: 0, width: 1, height: 1 };
  const crop = { left: 0.25, top: 0.25, width: 0.5, height: 0.5 };
  const frame: Frame = {
    id: 'a',
    source: 'one',
    layer: 'overview',
    width: 1,
    height: 1,
    region: full,
    validBits: 16,
    pixels: new Uint8Array([0, 128]).buffer
  };
  const detail: Frame = { ...frame, layer: 'detail', region: crop, pixels: new Uint8Array([255, 255]).buffer };
  const draw: Draw = {
    id: frame.id,
    picture: { corner: [0, 0], width: [1, 0], height: [0, 1] },
    levels: [0, 65535],
    stops: ['#000', '#f00']
  };
  const draws = [draw, { ...draw, id: 'b', stops: ['#000', '#0f0'] }];
  const target = document.createElement('canvas');
  target.width = target.height = 16;
  const open = () => {
    const ready = Promise.withResolvers<void>();
    const owner = acquireRenderer(images, (issue) => (issue ? ready.reject(new Error(issue)) : ready.resolve()));
    return { ...owner, ready: ready.promise };
  };
  function sample({ renderer }: ReturnType<typeof open>, box = full) {
    renderer.render(target, draws, box);
    probe.clearRect(0, 0, 1, 1);
    probe.drawImage(target, -8, -8);
    return probe.getImageData(0, 0, 1, 1).data;
  }

  images.push(frame);
  const first = open();
  const second = open();
  try {
    await Promise.all([first.ready, second.ready]);
    check(
      first.renderer === second.renderer && Math.abs(sample(first)[0] - 128) < 3,
      'Live viewers share frozen textures'
    );
    first.release();
    first.release();
    images.push(detail);
    check(
      Math.abs(sample(second)[0] - 128) < 3 && sample(second, crop)[0] === 255,
      'Only a covered view uses the sharper crop'
    );
    images.push({ ...frame, source: 'two' });
    check(Math.abs(sample(second, crop)[0] - 128) < 3, 'An old crop cannot cover a new source');
    images.push({ ...frame, id: 'b' });
    const [red, green] = sample(second);
    check(red > 120 && green > 120, 'Channels add their colors');
    images.remove('a', 'overview');
    check(sample(second)[0] === 0, 'A surviving Live viewer drops the removed texture');
    images.push({ ...frame, pixels: detail.pixels });
    check(sample(second)[0] === 255, 'A surviving Live viewer receives new frames');
  } finally {
    first.release();
    second.release();
  }
  const reopened = open();
  try {
    await reopened.ready;
    check(
      reopened.renderer !== first.renderer && sample(reopened)[0] === 255,
      'Remount replays a stopped image on a fresh device'
    );
  } finally {
    reopened.release();
  }
}

async function checkBackgrounds(gpu: Renderer) {
  const target = document.createElement('canvas');
  const ctx = target.getContext('2d', { willReadFrequently: true })!;
  const specimenStyle: BoxDisplay = { placement: 'background', interactive: false };
  const travelStyle: BoxDisplay = { placement: 'background', interactive: false };
  const specimen = boxPrimitive({
    geometry: boxGeometry([back]),
    display: specimenStyle,
    styles: boxStyles([back], { fill: { opacity: 0.1, planarOnly: true }, stroke: { opacity: 0.5 } })
  });
  const travel = boxPrimitive({
    geometry: boxGeometry([front]),
    display: travelStyle,
    styles: boxStyles([front], { fill: false, stroke: { dash: [5, 5] } })
  });
  const layers = [specimen, travel];
  const draw = await gpu.bind(layers);
  const center = () => ctx.getImageData(target.width / 2, target.height / 2, 1, 1).data[3];
  const pixels = () => ctx.getImageData(0, 0, target.width, target.height).data;
  for (const backend of ['WebGPU', 'Fallback']) {
    function paint(view: Plane | '3D', scale = 1) {
      const camera = fit(undefined, orientation(view), viewport);
      const frame = { ...viewport, camera: { ...camera, scale }, planar: view !== '3D' };
      if (backend === 'Fallback') return outlines(target, layers, frame);
      draw(frame);
      target.width = canvas.width;
      target.height = canvas.height;
      ctx.drawImage(canvas, 0, 0);
    }
    specimenStyle.visible = true;
    travelStyle.visible = true;
    paint('XY');
    check(Math.abs(center() - 26) <= 1, backend + ' fills a planar background once at its own opacity');
    check(
      !pixels().some((value, i) => i % 4 === 1 && value > 0),
      backend + ' draws a single boundary for coincident projections'
    );
    specimenStyle.visible = false;
    paint('XY');
    function topEdge(x: number, y: number) {
      const ratio = target.width / viewport.width;
      return ctx.getImageData(Math.floor(x * ratio), Math.floor(y * ratio), 1, 1).data[3];
    }
    check(
      center() === 0 && topEdge(30, 28) > 0 && topEdge(35, 28) === 0,
      backend + ' shows dashed travel when the specimen is hidden'
    );
    travelStyle.placement = 'scene';
    paint('XY', 0.5);
    check(
      center() === 0 && topEdge(80, 78) > 0 && topEdge(85, 78) === 0,
      backend + ' preserves CSS dash lengths across zoom and placement'
    );
    travelStyle.placement = 'background';
    specimenStyle.visible = true;
    travelStyle.visible = false;
    paint('3D');
    check(
      center() === 0 && pixels().some(Boolean),
      backend + ' keeps the specimen outline without the planar tint in 3D'
    );
  }
}

async function checkContrast(gpu: Renderer) {
  const box: BoxContent = {
    geometry: boxGeometry([back]),
    styles: boxStyles([back], { fill: false }),
    highlights: new Map([[0, boxStyle({}, 0, { fill: false, stroke: { width: 1.5 } })]])
  };
  const markers = createPrimitive({
    kind: 'points',
    content: {
      geometry: pointGeometry(
        [
          { id: 'stage', position: [0, 0, 0] },
          { id: 'fixed', position: [20, 0, 0], color: [1, 1, 1] }
        ],
        8
      ),
      display: {}
    }
  });
  const layers = [boxPrimitive(box), markers];
  const draw = await gpu.bind(layers);
  const target = document.createElement('canvas');
  const ctx = target.getContext('2d', { willReadFrequently: true })!;
  const camera = { ...fit(undefined, orientation('XY'), viewport), scale: 1 };
  for (const backend of ['WebGPU', 'Fallback']) {
    for (const light of [false, true]) {
      const frame = { ...viewport, camera, light };
      if (backend === 'Fallback') outlines(target, layers, frame);
      else {
        draw(frame);
        target.width = canvas.width;
        target.height = canvas.height;
        ctx.drawImage(canvas, 0, 0);
      }
      function matches(x: number, y: number, value: number) {
        const ratio = target.width / viewport.width;
        const [r, g, b, a] = ctx.getImageData(Math.floor(x * ratio), Math.floor(y * ratio), 1, 1).data;
        return a > 0 && r === value && g === value && b === value;
      }
      const ink = light ? 0 : 255;
      check(
        matches(128, 28, ink) && matches(128, 128, ink) && matches(148, 128, 255),
        backend +
          ' adapts highlight and marker contrast on ' +
          (light ? 'light' : 'dark') +
          ' backgrounds while preserving explicit white'
      );
    }
  }
}

async function checkLineMarkers(gpu: Renderer) {
  const line = createPrimitive({
    kind: 'lines',
    content: {
      geometry: lineGeometry(
        [
          {
            id: 'path',
            points: [
              [-50, 0, 0],
              [50, 0, 0]
            ]
          }
        ],
        () => 1
      ),
      styles: [{ width: 1, dash: [4, 4], markers: [{ shape: 'arrow', at: 0.65, size: 12 }] }]
    }
  });
  const draw = await gpu.bind([line]);
  const target = document.createElement('canvas');
  const ctx = target.getContext('2d', { willReadFrequently: true })!;
  for (const backend of ['WebGPU', 'Fallback']) {
    for (const scale of [1, 2]) {
      const frame = { ...viewport, camera: { ...fit(undefined, orientation('XY'), viewport), scale } };
      if (backend === 'Fallback') outlines(target, [line], frame);
      else {
        draw(frame);
        target.width = canvas.width;
        target.height = canvas.height;
        ctx.drawImage(canvas, 0, 0);
      }
      // Sample the broad and narrow sides of the arrow, away from the dashed stroke.
      const ratio = target.width / viewport.width;
      const center = 128 + 15 * scale;
      const alpha = (dx: number) => ctx.getImageData((center + dx) * ratio, 131 * ratio, 1, 1).data[3];
      check(
        alpha(-4) > 200 && alpha(3) < 10 && alpha(-8) < 10,
        backend + ' draws a solid direction marker at 65% with constant pixel size at scale ' + scale
      );
    }
  }
}

// Integrate antialiased coverage across an isolated edge, in CSS pixels.
async function checkStrokeWidths(gpu: Renderer) {
  const content: BoxContent = { geometry: boxGeometry([back]), styles: boxStyles([back], { fill: false }) };
  const layer = boxPrimitive(content);
  const draw = await gpu.bind([layer]);
  const target = document.createElement('canvas');
  const ctx = target.getContext('2d', { willReadFrequently: true })!;
  const camera = fit(undefined, orientation('XY'), viewport);
  for (const backend of ['WebGPU', 'Fallback']) {
    for (const scale of [0.25, 1]) {
      const frame = { ...viewport, camera: { ...camera, scale } };
      for (const expected of [1, 1.5, 2]) {
        content.highlights =
          expected === 1
            ? undefined
            : new Map([[0, boxStyle(back, 0, { stroke: { width: expected } }, content.styles!.items[0])]]);
        if (backend === 'Fallback') outlines(target, [layer], frame);
        else {
          draw(frame);
          target.width = canvas.width;
          target.height = canvas.height;
          ctx.drawImage(canvas, 0, 0);
        }
        const ratio = target.width / viewport.width;
        const strip = ctx.getImageData(target.width / 2, 0, 1, target.height / 2).data;
        let width = 0;
        for (let i = 3; i < strip.length; i += 4) width += strip[i] / 255 / ratio;
        check(
          Math.abs(width - expected) < 0.15,
          backend + ' stroke at scale ' + scale + ' expected ' + expected + 'px, measured ' + width.toFixed(2) + 'px'
        );
      }
    }
  }
}

async function checkLabelResolution() {
  const target = document.createElement('canvas');
  target.setAttribute('content', 'drawable');
  target.style.cssText = 'position:fixed;left:0;top:0;width:600px;height:600px;pointer-events:none';
  const gpu = await renderer(target);
  try {
    if (!gpu.html) return;
    document.body.append(target);
    const label = target.appendChild(document.createElement('div'));
    label.setAttribute('drawable', '');
    label.style.cssText = 'width:48px;height:32px;background:repeating-linear-gradient(#000 0 2px,#fff 2px 4px)';
    gpu.html.mount({ position: [0, 0, 0] })(label);
    const frame = { width: 600, height: 600, camera: fit(undefined, orientation('XY'), viewport) };
    const nextPaint = () =>
      new Promise<void>((resolve) => requestAnimationFrame(() => requestAnimationFrame(() => resolve())));
    // Let HTML paint against the default 300 × 150 buffer while the first scene is still loading.
    await nextPaint();
    const draw = await gpu.bind([]);
    draw(frame);
    await nextPaint();
    draw(frame);
    // Two-pixel stripes disappear when the initial low-resolution snapshot is stretched to fit.
    const ratio = target.height / frame.height;
    probe.drawImage(target, -Math.floor(target.width / 2), -Math.floor(target.height / 2));
    const sample = (y: number) => probe.getImageData(0, Math.floor(y * ratio), 1, 1).data[0];
    check(sample(3) - sample(1) > 150, 'HTML labels resolve at scene resolution without a hover repaint');
  } finally {
    gpu.dispose();
    target.remove();
  }
}

async function run() {
  checkNavigation();
  await checkLabelResolution();
  await checkLiveImages();
  const gpu = await renderer(canvas);
  await checkBackgrounds(gpu);
  await checkContrast(gpu);
  await checkLineMarkers(gpu);
  await checkStrokeWidths(gpu);
  const primary: BoxContent = { geometry: boxGeometry([]) };
  const extraDisplay: BoxDisplay = {};
  const extra: BoxContent = { geometry: boxGeometry([]), display: extraDisplay };
  const layers = [boxPrimitive(primary), boxPrimitive(extra)];
  // A much larger envelope must not steal depth precision from the surfaces below.
  const extent = [-1e8, 1e8] as const;
  const enclosure: BoxDisplay = { placement: 'background', interactive: false };
  const backdrop = boxPrimitive({
    geometry: boxGeometry([{ ...front, ...boxFromBounds({ x: extent, y: extent, z: extent }) }]),
    styles: boxStyles([front], { fill: { opacity: 0.1 } }),
    display: enclosure
  });
  let draw = await gpu.bind([backdrop, ...layers]);
  // The two strips overlap along X on the same Y face. A single pixel at
  // their seam misses the blocky depth artifacts visible at high zoom.
  function seam(reverseOrder: boolean, scale: number, sweep: number) {
    const edges: VolumeBox['edges'] = [
      [620, 0, 0],
      [240, 0, 240],
      [0, 400, 0]
    ];
    const left: VolumeBox = { ...back, edges, center: [-260, 200, 0] };
    const right: VolumeBox = { ...front, edges: [[sweep, 0, 0], edges[1], edges[2]], center: [260, 200, 0] };
    primary.geometry = boxGeometry(reverseOrder ? [right, left] : [left, right]);
    primary.order = drawOrder(primary.geometry.data, (box) => Number(box.id === left.id));
    const other = reverseOrder ? 0 : 1;
    primary.highlights = new Map([[other, boxStyle(right, other, { color: [0, 0, 1] })]]);
    const camera = { ...fit(undefined, orientation('3D'), viewport), scale };
    draw({ ...viewport, camera });
    const size = 48;
    probe.clearRect(0, 0, size, size);
    probe.drawImage(
      canvas,
      Math.floor((canvas.width - size) / 2),
      Math.floor((canvas.height - size) / 2),
      size,
      size,
      0,
      0,
      size,
      size
    );
    const pixels = probe.getImageData(0, 0, size, size).data;
    let wrong = 0;
    for (let i = 0; i < pixels.length; i += 4)
      if (pixels[i] <= 40 || pixels[i + 1] || pixels[i + 2] || pixels[i + 3] !== 255) wrong++;
    if (wrong === size * size) throw new Error('Unexpected priority pixel ' + pixels.slice(0, 4).join(','));
    return wrong;
  }
  function sample(boxes: readonly VolumeBox[], view: Plane | '3D', selected?: string) {
    const camera = fit(undefined, orientation(view), viewport);
    primary.geometry = boxGeometry(boxes);
    primary.order = drawOrder(boxes, (box) => Number(box.id === selected));
    primary.highlights = new Map(
      boxes.flatMap((box, i) =>
        box.id === selected ? [[i, boxStyle(box, i, { stroke: { color: [1, 1, 1], width: 1.5 } })] as const] : []
      )
    );
    draw({ ...viewport, camera });
    // Copy before presentation clears the swapchain. Read the pixel under the cursor.
    probe.clearRect(0, 0, 1, 1);
    probe.drawImage(canvas, -Math.floor(canvas.width / 2), -Math.floor(canvas.height / 2));
    const [r, g, b, a] = probe.getImageData(0, 0, 1, 1).data;
    return { r, g, b, a, hit: firstIntersection(layers, camera, 0, 0)?.id };
  }
  try {
    check(sample([back], 'XY').r > 40, 'A translucent background cannot occlude the enclosed volume');
    enclosure.visible = false;
    const mixed = [front, back];
    primary.styles = boxStyles(mixed, {
      fill: (box) => (box === front ? false : { color: [0, 0, 1] }),
      stroke: (box) => (box === front ? { color: [1, 1, 0] } : false)
    });
    const blue = sample(mixed, 'XY');
    check(
      blue.b > 40 && blue.g === 0 && blue.hit === front.id,
      'An interactive outline lets the filled box behind it show through'
    );
    primary.styles = boxStyles(mixed, { fill: (_, i) => (i ? false : { color: [1, 0, 0] }) });
    draw({ ...viewport, camera: fit(undefined, orientation('XY'), viewport) });
    probe.drawImage(canvas, -Math.floor(canvas.width / 2), -Math.floor(canvas.height / 2));
    const recolored = probe.getImageData(0, 0, 1, 1).data;
    check(recolored[0] > 40 && !recolored[2], 'Per-item paint updates with the same geometry and selection');
    primary.styles = undefined;
    for (const sweep of [620, -620]) {
      const errors = [false, true].flatMap((reverse) => [2, 9, 31].map((scale) => seam(reverse, scale, sweep)));
      check(
        errors.every((n) => n === 0),
        'Higher priority strip wins every coplanar pixel in either order at ' +
          sweep +
          ' µm. Wrong pixels ' +
          errors.join(', ')
      );
    }
    // With a scene spanning 50 mm a selection depth bias used to hide the front face.
    for (const boxes of [
      [back, front, distant],
      [front, back, distant]
    ]) {
      const { hit, r, g } = sample(boxes, 'XY', back.id);
      check(hit === front.id && g > 40 && r === 0, 'Nearest surface wins with ' + boxes[0].id + ' drawn first');
    }
    for (const view of ['XZ', 'YZ'] as const) {
      const { hit, r, a } = sample([single], view);
      check(hit === single.id && r > 20 && a > 0, view + ' shows an edge-on frame under the pointer');
    }
    const stack: VolumeBox = {
      ...front,
      center: [0, -50, 0],
      edges: [
        [140, 0, 0],
        [0, 40, 0],
        [0, 0, 70]
      ]
    };
    const line = sample([single, stack], 'XZ');
    check(line.hit === single.id && line.r > line.g, 'An edge-on frame is drawn at its nearest boundary');
    // Put the 1.5 CSS px line on the sampled pixel center at both 1x and 2x.
    const edge: VolumeBox = { ...back, center: [-100 + 0.5 / devicePixelRatio, 0, 0] };
    const hidden = sample([edge, front, distant], 'XY', edge.id);
    check(
      hidden.hit === front.id && hidden.r === 0 && hidden.g > 40,
      'The highlighted outline respects a nearer surface'
    );
    const coplanar = sample([edge, { ...front, center: [0, 0, 0] }], 'XY', edge.id);
    check(coplanar.r > 200 && coplanar.g > 200, 'An overlapping coplanar edge is visible');
    const atAngle = sample(
      [
        { ...front, center: [75, 0, -5] },
        { ...edge, center: [-99, 0, -5] }
      ],
      '3D',
      edge.id
    );
    check(atAngle.r > 100 && atAngle.g > 100, 'A highlighted edge stays visible on an inclined coplanar face');
    const color: [number, number, number] = [1, 0, 0];
    const input = [{ ...back, color }];
    check(sample(input, 'XY').r > 40, 'Initial snapshot draws red');
    color[0] = 0;
    color[2] = 1;
    const scene = input;
    const updated = sample(scene, 'XY');
    check(updated.b > 40 && updated.r === 0, 'A changed snapshot replaces the GPU colors');
    primary.styles = boxStyles(scene, { fill: false });
    check(sample(scene, 'XY').a === 0, 'Disabling fill leaves the interior transparent');
    primary.styles = undefined;
    check(sample([], 'XY').a === 0, 'Clearing the scene removes old footprints');
    extra.geometry = boxGeometry([front]);
    const overlapping = sample([back, distant], 'XY', back.id);
    check(
      overlapping.hit === front.id && overlapping.r === 0 && overlapping.g > 40,
      'Layers share world coordinates and depth'
    );
    extraDisplay.visible = false;
    const visible = sample([back], 'XY');
    check(visible.r > 40 && visible.g === 0 && visible.hit === back.id, 'Hiding a layer removes its pixels and hits');
    extraDisplay.visible = true;
    extra.styles = boxStyles([front], { fill: false });
    extraDisplay.interactive = false;
    const plan = sample([back], 'XY');
    check(
      plan.r > 40 && plan.g === 0 && plan.hit === back.id,
      'A wireframe plan leaves acquired faces visible and interactive'
    );
    extra.styles = undefined;
    extraDisplay.interactive = true;
    extra.highlights = new Map([[0, boxStyle(front, 0, { color: [0, 0, 1] })]]);
    check(sample([], 'XY').b > 40, 'A highlight updates a second layer with resident geometry');
    const sameFace: VolumeBox = { ...back, center: front.center };
    const top = sample([sameFace], 'XY');
    check(top.r > 40 && top.b === 0 && top.hit === back.id, 'Highlight does not steal a coplanar tie across layers');
    extra.highlights = undefined;
    check(sample([], 'XY').g > 40, 'Clearing the highlight restores the original paint');
    extra.geometry = boxGeometry([{ ...front, center: edge.center }]);
    const stroke = sample([edge], 'XY', edge.id);
    check(stroke.r > 210 && stroke.b > 210, 'The highlighted outline stays white when another layer shares its edge');
    extra.geometry = boxGeometry([front]);
    draw = await gpu.bind([layers[0]]);
    check(sample([], 'XY').a === 0, 'Unmount removes the old layer');
    draw = await gpu.bind(layers);
    check(sample([], 'XY').g > 40, 'A remounted layer can draw again');
  } finally {
    gpu.dispose();
  }
}

const output = document.querySelector('output')!;
run().then(
  () => (output.value = 'Passed'),
  (error) => (output.value = 'Failed — ' + error)
);
