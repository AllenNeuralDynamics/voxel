import type { BoxRenderer, RenderFrame } from '../../layer';
import type { Surface } from '../../surface';
import SHADER from './boxes.wgsl?raw';
import { projectedBoxes, type IndexedBox } from './geometry';
import { boxStyles, type BoxContent } from './layer';
import { DISPLAY_FLOATS, PAINT_FLOATS, packBoxes, packOrder, packStyle, packStyles } from './packing';

const pipelines = new WeakMap<Surface, ReturnType<typeof createPipelines>>();

async function createPipelines({ device, format, samples, depthFormat }: Surface) {
  const module = device.createShaderModule({ code: SHADER, label: 'Boxes' });
  const bindings = device.createBindGroupLayout({
    entries: [
      { binding: 0, visibility: GPUShaderStage.VERTEX | GPUShaderStage.FRAGMENT, buffer: {} },
      { binding: 1, visibility: GPUShaderStage.VERTEX, buffer: { type: 'read-only-storage' } },
      { binding: 3, visibility: GPUShaderStage.VERTEX, buffer: { type: 'read-only-storage' } },
      { binding: 2, visibility: GPUShaderStage.VERTEX | GPUShaderStage.FRAGMENT, buffer: { type: 'read-only-storage' } }
    ]
  });
  const layout = device.createPipelineLayout({ bindGroupLayouts: [bindings] });
  const pipeline = (kind: 'surface' | 'background' | 'stroke') =>
    device.createRenderPipelineAsync({
      layout,
      vertex: { module, entryPoint: kind === 'stroke' ? 'edgeVertex' : 'faceVertex' },
      primitive: { cullMode: kind === 'background' ? 'back' : 'none' },
      fragment: {
        module,
        entryPoint: kind === 'stroke' ? 'stroke' : 'surface',
        targets: [
          {
            format,
            blend: {
              color: { srcFactor: 'src-alpha', dstFactor: 'one-minus-src-alpha' },
              alpha: { srcFactor: 'one', dstFactor: 'one-minus-src-alpha' }
            }
          }
        ]
      },
      depthStencil: {
        format: depthFormat,
        depthWriteEnabled: kind === 'surface',
        depthCompare: kind === 'surface' ? 'less' : 'less-equal'
      },
      multisample: { count: samples }
    });
  const [surfaces, backgrounds, strokes] = await Promise.all([
    pipeline('surface'),
    pipeline('background'),
    pipeline('stroke')
  ]);
  return { bindings, surfaces, backgrounds, strokes };
}

export async function boxRenderer(surface: Surface, content: BoxContent): Promise<BoxRenderer> {
  if (!pipelines.has(surface)) pipelines.set(surface, createPipelines(surface));
  const { bindings, surfaces, backgrounds, strokes } = await pipelines.get(surface)!;
  const { device, cameraBuffer } = surface;
  let boxes: readonly IndexedBox[] | undefined;
  let styles: BoxContent['styles'];
  let sourceStyles: BoxContent['styles'];
  let background = false;
  let paint: GPUBuffer;
  let packed: ReturnType<typeof packBoxes>;
  let instances: GPUBuffer;
  let display: GPUBuffer;
  let group: GPUBindGroup;
  let order: BoxContent['order'];
  let drawn: readonly IndexedBox[] | undefined;
  let highlights: BoxContent['highlights'];
  let header: Float32Array | undefined;
  let count = 0;
  let filled = false;
  let outlined = false;
  const patch = new Float32Array(PAINT_FLOATS);

  function prepare(sceneOrigin: readonly number[], frame: RenderFrame) {
    background = content.display?.placement === 'background';
    const origin = background ? [...frame.camera.center] : sceneOrigin;
    const input = content.geometry.data;
    count = input.length;
    if (!count) return;
    const changed = boxes !== input;
    if (changed || packed.origin.some((n, i) => n !== origin[i])) {
      boxes = input;
      packed = packBoxes(input, origin);
      if (!instances || instances.size < packed.data.byteLength) {
        instances?.destroy();
        display?.destroy();
        paint?.destroy();
        instances = device.createBuffer({
          size: packed.data.byteLength,
          usage: GPUBufferUsage.STORAGE | GPUBufferUsage.COPY_DST
        });
        display = device.createBuffer({
          // Display has 16-byte alignment, including a layer with a single vec2 instance.
          size: 4 * (DISPLAY_FLOATS + 2 * Math.max(2, boxes.length)),
          usage: GPUBufferUsage.STORAGE | GPUBufferUsage.COPY_DST
        });
        paint = device.createBuffer({
          size: 4 * PAINT_FLOATS * boxes.length,
          usage: GPUBufferUsage.STORAGE | GPUBufferUsage.COPY_DST
        });
        group = device.createBindGroup({
          layout: bindings,
          entries: [
            { binding: 0, resource: { buffer: cameraBuffer } },
            { binding: 1, resource: { buffer: instances } },
            { binding: 2, resource: { buffer: display } },
            { binding: 3, resource: { buffer: paint } }
          ]
        });
      }
      device.queue.writeBuffer(instances, 0, packed.data);
    }

    // Projection culling is for coincident workspace guides only. Interactive rows
    // must retain their own identity and priority, including in a planar view.
    const guides =
      background && content.styles?.outlined !== false && content.display?.interactive === false && !content.order;
    const visible = guides ? projectedBoxes(input, frame) : input;
    count = visible.length;
    if (changed || order !== content.order || drawn !== visible) {
      drawn = visible;
      order = content.order;
      if (count) device.queue.writeBuffer(display, DISPLAY_FLOATS * 4, packOrder(visible, order));
    }
    const next = new Float32Array([
      content.display?.opacity ?? 1,
      Number(background),
      Number(!!frame.planar),
      Number(!!frame.light)
    ]);
    if (changed || !header || next.some((n, i) => n !== header![i])) {
      device.queue.writeBuffer(display, 0, next);
      header = next;
    }

    // Patch only the previous and next footprints in this viewer's resident paint buffer.
    const repaint = changed || sourceStyles !== content.styles;
    if (repaint) {
      sourceStyles = content.styles;
      styles = sourceStyles ?? boxStyles(input);
      device.queue.writeBuffer(paint, 0, packStyles(input, styles));
    }
    if (styles && (repaint || highlights !== content.highlights)) {
      if (!repaint && highlights) {
        for (const index of highlights.keys()) {
          if (!content.highlights?.has(index))
            device.queue.writeBuffer(paint, index * PAINT_FLOATS * 4, packStyle(styles.items[index], patch));
        }
      }
      highlights = content.highlights;
      filled = styles.filled;
      outlined = styles.outlined;
      if (highlights)
        for (const [index, style] of highlights) {
          device.queue.writeBuffer(paint, index * PAINT_FLOATS * 4, packStyle(style, patch));
          filled ||= style.fillOpacity > 0;
          outlined ||= style.strokeOpacity > 0 && style.width > 0;
        }
    }
  }
  return {
    prepare,
    draw(pass, phase) {
      const outline = phase === 'outline';
      if (!count || !(outline ? outlined : filled)) return;
      pass.setBindGroup(0, group);
      pass.setPipeline(outline ? strokes : background ? backgrounds : surfaces);
      pass.draw(outline ? 72 : 36, count);
    },
    dispose() {
      instances?.destroy();
      display?.destroy();
      paint?.destroy();
    }
  };
}
