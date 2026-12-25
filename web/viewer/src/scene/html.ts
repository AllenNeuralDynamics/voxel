import type { Snippet } from 'svelte';

import { placeLabels, type Anchor } from './html-placement';
import source from './html.wgsl?raw';
import type { RenderFrame } from './layer';
import type { Surface } from './surface';

export interface HtmlAnchor extends Anchor {
  readonly children: Snippet;
}

// These native HTML-in-Canvas APIs are not yet in TypeScript's DOM declarations.
interface DrawableCanvas extends HTMLCanvasElement {
  requestPaint(): void;
  getElementImageDefaultSize(element: Element): { width: number; height: number };
  updateElementGeometry(element: Element, options: { canvasTransform: DOMMatrix }): void;
  clearElementGeometry(element: Element): void;
}

interface DrawableQueue extends GPUQueue {
  drawElementImageToTexture(
    source: { source: Element },
    destination: { texture: GPUTexture; size: GPUExtent3D; premultipliedAlpha: boolean }
  ): void;
}

function supportsHtml(canvas: HTMLCanvasElement): canvas is DrawableCanvas {
  return (
    'requestPaint' in canvas &&
    'getElementImageDefaultSize' in canvas &&
    'updateElementGeometry' in canvas &&
    'clearElementGeometry' in canvas
  );
}

function supportsUpload(queue: GPUQueue): queue is DrawableQueue {
  return 'drawElementImageToTexture' in queue;
}

interface Label {
  anchor: Anchor;
  rect: GPUBuffer;
  texture?: GPUTexture;
  group?: GPUBindGroup;
  left?: number;
  top?: number;
  width: number;
  height: number;
}

// Browsers without native canvas HTML still use the same projection, collision rules and links.
export function htmlOverlay(invalidate: () => void) {
  const labels = new Map<HTMLElement, { anchor: Anchor; width: number; height: number }>();
  let observer: ResizeObserver | undefined;
  return {
    mount: (anchor: Anchor) => (element: HTMLElement) => {
      observer ??= new ResizeObserver((entries) => {
        for (const { target } of entries) {
          if (!(target instanceof HTMLElement)) continue;
          const label = labels.get(target);
          if (!label) continue;
          label.width = target.offsetWidth;
          label.height = target.offsetHeight;
        }
        invalidate();
      });
      labels.set(element, { anchor, width: 0, height: 0 });
      observer.observe(element);
      return () => {
        observer?.unobserve(element);
        labels.delete(element);
        invalidate();
      };
    },
    draw(frame: RenderFrame) {
      if (!labels.size) return;
      const placed = placeLabels(frame, labels.values(), frame.labelInset);
      for (const [element, label] of labels) {
        const box = placed.get(label);
        label.anchor.onplace?.(box);
        element.style.visibility = box ? 'visible' : 'hidden';
        if (box) element.style.translate = box.left + 'px ' + box.top + 'px';
      }
    }
  };
}

function resources({ device, format, depthFormat, samples }: Surface) {
  const module = device.createShaderModule({ code: source, label: 'HTML anchors' });
  const over: GPUBlendComponent = { srcFactor: 'one', dstFactor: 'one-minus-src-alpha' };
  const pipeline = device.createRenderPipeline({
    layout: 'auto',
    primitive: { topology: 'triangle-strip' },
    vertex: { module, entryPoint: 'vertex' },
    fragment: { module, entryPoint: 'fragment', targets: [{ format, blend: { color: over, alpha: over } }] },
    depthStencil: { format: depthFormat, depthWriteEnabled: false, depthCompare: 'always' },
    multisample: { count: samples }
  });
  return { pipeline, sampler: device.createSampler({ magFilter: 'linear', minFilter: 'linear' }) };
}

/** Paint DOM changes into textures. Camera motion only moves the quads and native hit regions. */
export function htmlRenderer(canvas: HTMLCanvasElement, surface: Surface, invalidate: () => void) {
  const { device } = surface;
  const { queue } = device;
  if (!supportsHtml(canvas) || !supportsUpload(queue)) return;
  const labels = new Map<HTMLElement, Label>();
  let gpu: ReturnType<typeof resources> | undefined;
  let scaleX = 0;
  let scaleY = 0;
  let checkSizes = false;

  const paint = (event: Event & { changedElements?: readonly Element[] }) => {
    // Children can paint at the default 300 × 150 resolution while the GPU pipelines compile.
    if (!gpu || !scaleX) return;
    let dirty = false;
    for (const [element, label] of labels) {
      const changed = !event.changedElements || event.changedElements.includes(element);
      if (label.texture && !changed && !checkSizes) continue;
      const size = canvas.getElementImageDefaultSize(element);
      if (!size.width || !size.height) continue;
      label.width = element.offsetWidth;
      label.height = element.offsetHeight;
      if (label.texture?.width !== size.width || label.texture.height !== size.height) {
        label.texture?.destroy();
        label.texture = device.createTexture({
          size,
          format: 'rgba8unorm',
          usage: GPUTextureUsage.COPY_DST | GPUTextureUsage.TEXTURE_BINDING | GPUTextureUsage.RENDER_ATTACHMENT
        });
        label.group = device.createBindGroup({
          layout: gpu.pipeline.getBindGroupLayout(0),
          entries: [
            { binding: 0, resource: gpu.sampler },
            { binding: 1, resource: label.texture.createView() },
            { binding: 2, resource: { buffer: label.rect } }
          ]
        });
      } else if (!changed) continue;
      queue.drawElementImageToTexture({ source: element }, { texture: label.texture, size, premultipliedAlpha: true });
      dirty = true;
    }
    checkSizes = false;
    if (dirty) invalidate();
  };

  function remove(element: HTMLElement) {
    const label = labels.get(element);
    if (!label) return;
    labels.delete(element);
    label.texture?.destroy();
    label.rect.destroy();
    if (!labels.size) canvas.removeEventListener('paint', paint);
  }

  return {
    mount: (anchor: Anchor) => (element: HTMLElement) => {
      gpu ??= resources(surface);
      if (!labels.size) canvas.addEventListener('paint', paint);
      const rect = device.createBuffer({ size: 16, usage: GPUBufferUsage.UNIFORM | GPUBufferUsage.COPY_DST });
      labels.set(element, { anchor, rect, width: 0, height: 0 });
      if (scaleX) canvas.requestPaint();
      return () => {
        remove(element);
        invalidate();
      };
    },
    draw(pass: GPURenderPassEncoder, frame: RenderFrame) {
      if (!gpu || !labels.size) return;
      // Surface.draw has sized the buffer. A new pixel scale changes snapshot sizes
      // even when the browser reports no changes to the label elements themselves.
      const x = canvas.width / frame.width;
      const y = canvas.height / frame.height;
      if (x !== scaleX || y !== scaleY) {
        scaleX = x;
        scaleY = y;
        checkSizes = true;
        canvas.requestPaint();
      }
      const placed = placeLabels(frame, labels.values(), frame.labelInset);
      pass.setPipeline(gpu.pipeline);
      for (const [element, label] of labels) {
        if (!label.group) continue;
        const { width, height } = label;
        const box = placed.get(label);
        label.anchor.onplace?.(box);
        if (!box) {
          if (!element.inert) {
            element.inert = true;
            canvas.clearElementGeometry(element);
            label.left = undefined;
          }
          continue;
        }
        const { left, top } = box;
        if (left !== label.left || top !== label.top) {
          element.inert = false;
          label.left = left;
          label.top = top;
          canvas.updateElementGeometry(element, { canvasTransform: new DOMMatrix().translate(left, top) });
        }
        const rect = [
          (2 * left) / frame.width - 1,
          1 - (2 * top) / frame.height,
          (2 * width) / frame.width,
          (-2 * height) / frame.height
        ];
        queue.writeBuffer(label.rect, 0, new Float32Array(rect));
        pass.setBindGroup(0, label.group);
        pass.draw(4);
      }
    },
    dispose() {
      for (const element of labels.keys()) remove(element);
    }
  };
}
