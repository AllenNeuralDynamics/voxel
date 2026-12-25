import { vec3d } from 'wgpu-matrix';

import type { Bounds } from './camera/camera';
import { htmlRenderer } from './html';
import { background, type Primitive, type BoxRenderer, type RenderFrame } from './layer';
import { projectedBoxes } from './layers/boxes/geometry';
import { outlines as drawBoxes } from './layers/boxes/outline';
import { boxRenderer } from './layers/boxes/renderer';
import { drawLines, screenLines } from './layers/lines';
import { overlayRenderer } from './layers/overlay-renderer';
import { drawMarkers, markers } from './layers/points';
import { union } from './scene';
import { createSurface } from './surface';

export type Renderer = Awaited<ReturnType<typeof renderer>>;
export type Draw = (frame: RenderFrame) => void;

/** Mounting and unmounting change resources. Visibility and camera changes only redraw. */
export async function renderer(canvas: HTMLCanvasElement, invalidate = () => {}) {
  const surface = await createSurface(canvas);
  const html = htmlRenderer(canvas, surface, invalidate);
  async function attach({ representation }: Primitive) {
    if (representation.kind !== 'boxes')
      return { kind: 'overlay' as const, renderer: await overlayRenderer(surface, representation) };
    return { kind: 'boxes' as const, renderer: await boxRenderer(surface, representation.content) };
  }
  const mounted = new Map<Primitive, ReturnType<typeof attach>>();

  function remove(primitive: Primitive) {
    const resource = mounted.get(primitive)!;
    mounted.delete(primitive);
    // A primitive may be removed while its pipelines are still compiling.
    void resource.then(
      (ready) => ready.renderer.dispose(),
      () => {}
    );
  }

  async function bind(primitives: readonly Primitive[]): Promise<Draw> {
    for (const primitive of mounted.keys()) if (!primitives.includes(primitive)) remove(primitive);
    const resources = await Promise.all(
      primitives.map((primitive) => {
        if (!mounted.has(primitive)) mounted.set(primitive, attach(primitive));
        return mounted.get(primitive)!;
      })
    );

    let worlds: (Bounds | undefined)[] = [];
    let origin = [0, 0, 0];
    let extent = 1;

    return (frame) => {
      // Base the shared origin on solid geometry. A moving outline may extend the
      // depth range but must not invalidate every static instance buffer.
      const solidsWithDepth = primitives.filter(
        (primitive) => primitive.visible && primitive.representation.kind === 'boxes' && !background(primitive)
      );
      // Rebase only when the visible geometry changes, never just because a fill was toggled.
      const current = solidsWithDepth.map((primitive) => primitive.geometry.world);
      if (current.length !== worlds.length || current.some((world, i) => world !== worlds[i])) {
        worlds = current;
        const bounds = union(worlds);
        const solidsBounds =
          union(
            solidsWithDepth.map(({ representation }) =>
              representation.kind === 'boxes' && representation.content.styles?.filled !== false
                ? representation.content.geometry.world
                : undefined
            )
          ) ?? bounds;
        origin = solidsBounds ? [...vec3d.lerp(solidsBounds.lo, solidsBounds.hi, 0.5)] : [0, 0, 0];
        extent = bounds
          ? Math.max(1, Math.hypot(...origin.map((n, i) => Math.max(bounds.hi[i] - n, n - bounds.lo[i]))))
          : 1;
      }
      const projection: RenderFrame = { ...frame, rectangles: frame.planar ? [] : undefined };
      const base: BoxRenderer[] = [];
      const solids: BoxRenderer[] = [];
      const overlays: Awaited<ReturnType<typeof overlayRenderer>>[] = [];
      primitives.forEach((primitive, i) => {
        if (!primitive.visible) return;
        const resource = resources[i];
        if (resource.kind === 'overlay') {
          resource.renderer.prepare(projection);
          overlays.push(resource.renderer);
        } else {
          resource.renderer.prepare(origin, projection);
          (background(primitive) ? base : solids).push(resource.renderer);
        }
      });
      surface.draw(frame, origin, extent, (pass) => {
        // Earlier box primitives win depth ties. Blended passes paint the winning primitive last.
        for (let i = base.length - 1; i >= 0; i--) base[i].draw(pass, 'fill');
        for (let i = base.length - 1; i >= 0; i--) base[i].draw(pass, 'outline');
        for (const resource of solids) resource.draw(pass, 'fill');
        for (let i = solids.length - 1; i >= 0; i--) solids[i].draw(pass, 'outline');
        for (const resource of overlays) resource.draw(pass);
        html?.draw(pass, frame);
      });
    };
  }

  return {
    html,
    lost: surface.device.lost,
    bind,
    dispose() {
      for (const primitive of mounted.keys()) remove(primitive);
      html?.dispose();
      surface.dispose();
    }
  };
}

/** Canvas2D is used only when the WebGPU renderer is unavailable. */
export function outlines(canvas: HTMLCanvasElement, primitives: readonly Primitive[], frame: RenderFrame) {
  const ctx = canvas.getContext('2d');
  if (!ctx) return;
  const { width, height } = frame;
  const ratio = devicePixelRatio;
  const w = Math.round(width * ratio);
  const h = Math.round(height * ratio);
  if (canvas.width !== w) canvas.width = w;
  if (canvas.height !== h) canvas.height = h;
  ctx.setTransform(w / width, 0, 0, h / height, 0, 0);
  ctx.clearRect(0, 0, width, height);
  const projection: RenderFrame = { ...frame, rectangles: frame.planar ? [] : undefined };
  const visible = primitives.filter((primitive) => primitive.visible);
  // Resolve coincident guides in registration order before painting back to front.
  const backgrounds = visible.filter(background);
  const guides = new Map(
    backgrounds.map((primitive) => {
      const boxes =
        primitive.representation.kind === 'boxes' &&
        primitive.representation.content.styles?.outlined !== false &&
        primitive.interactive === false &&
        !primitive.order
          ? projectedBoxes(primitive.representation.content.geometry.data, projection)
          : undefined;
      return [primitive, boxes] as const;
    })
  );
  for (const primitive of [
    ...backgrounds.reverse(),
    ...visible.filter((l) => !background(l) && l.representation.kind === 'boxes').reverse(),
    ...visible.filter((l) => l.representation.kind !== 'boxes')
  ]) {
    const { representation } = primitive;
    ctx.save();
    if (representation.kind === 'boxes') drawBoxes(ctx, representation.content, projection, guides.get(primitive));
    else if (representation.kind === 'lines') drawLines(ctx, screenLines(representation.content, projection));
    else drawMarkers(ctx, markers(representation.content, projection));
    ctx.restore();
  }
}
