import { regionCovers, type ImageBounds, type ImagePlacement } from '../geometry/plane';
import { requestDevice, watchDevice, type DeviceIssue } from '../gpu/device';
import type { Frame, Images } from './images';
import SHADER from './live.wgsl?raw';

/** Placement, intensity range in counts, and colormap from black up. */
export interface Draw {
  id: string;
  picture: ImagePlacement;
  levels: [black: number, white: number];
  stops: string[];
}

interface LayerFrame {
  low: GPUTexture;
  high: GPUTexture;
  source: string;
  validBits: number;
  region: ImageBounds;
}

interface GpuImage {
  overview?: LayerFrame;
  detail?: LayerFrame;
  uniform: GPUBuffer;
  lut: GPUTexture;
  lutKey: string;
  bindGroup?: GPUBindGroup;
}

interface Resources {
  device: GPUDevice;
  format: GPUTextureFormat;
  pipeline: GPURenderPipeline;
  sampler: GPUSampler;
  fallback: GPUTexture;
  lost: Promise<GPUDeviceLostInfo>;
  dispose(): void;
}

/** Shares one set of textures across all panels and their navigators. The owner disposes it after the last panel. */
export class Renderer {
  static readonly #UNIFORM_FLOATS = 32;

  readonly #images = new Map<string, GpuImage>();
  readonly #contexts = new Map<HTMLCanvasElement, GPUCanvasContext>();
  #disconnect?: () => void;
  readonly #stop: () => void;
  #closed = false;
  #resources?: Resources;
  readonly #listeners = new Set<() => void>();

  // Live images have no CPU fallback. Reopen on device loss while the stream is active.
  constructor(images: Images, onStatus?: (issue: DeviceIssue | null) => void) {
    this.#stop = watchDevice(
      Renderer.#create,
      (resources, issue) => {
        this.#resources = resources;
        if (resources) {
          this.#disconnect = images.connect(this);
          this.#notify();
        } else if (issue === 'disconnected') this.#reset();
        else this.dispose();
        onStatus?.(issue);
      },
      Infinity
    );
  }

  onChange(notify: () => void) {
    this.#listeners.add(notify);
    return () => {
      this.#listeners.delete(notify);
    };
  }

  #notify(): void {
    for (const notify of this.#listeners) notify();
  }

  upload(frame: Frame): void {
    if (this.#closed) return;
    const resources = this.#resources;
    if (!resources) return;
    const image = this.#image(resources, frame.id);
    const { width, height, source, validBits, region, pixels } = frame;
    let layer = image[frame.layer];
    if (!layer || layer.low.width !== width || layer.low.height !== height) {
      Renderer.#destroy(layer);
      const create = () =>
        resources.device.createTexture({
          size: [width, height],
          format: 'r8uint',
          usage: GPUTextureUsage.TEXTURE_BINDING | GPUTextureUsage.COPY_DST
        });
      layer = { low: create(), high: create(), source, validBits, region };
      image[frame.layer] = layer;
      image.bindGroup = undefined;
    } else {
      layer.source = source;
      layer.validBits = validBits;
      layer.region = region;
    }
    const bytes = new Uint8Array(pixels);
    const layout = { bytesPerRow: width, rowsPerImage: height };
    const count = width * height;
    resources.device.queue.writeTexture({ texture: layer.low }, bytes.subarray(0, count), layout, [width, height]);
    resources.device.queue.writeTexture({ texture: layer.high }, bytes.subarray(count), layout, [width, height]);
    this.#notify();
  }

  remove(id: string, layer: Frame['layer']): void {
    const image = this.#images.get(id);
    if (!image) return;
    Renderer.#destroy(image[layer]);
    image[layer] = undefined;
    image.bindGroup = undefined;
    if (!image.overview && !image.detail) {
      image.uniform.destroy();
      image.lut.destroy();
      this.#images.delete(id);
    }
    this.#notify();
  }

  clear(): void {
    for (const image of this.#images.values()) {
      Renderer.#destroy(image.overview);
      Renderer.#destroy(image.detail);
      image.uniform.destroy();
      image.lut.destroy();
    }
    this.#images.clear();
    this.#notify();
  }

  release(canvas: HTMLCanvasElement): void {
    this.#contexts.get(canvas)?.unconfigure();
    this.#contexts.delete(canvas);
  }

  dispose(): void {
    if (this.#closed) return;
    this.#closed = true;
    this.#listeners.clear();
    this.#reset();
    this.#stop();
    this.#resources = undefined;
  }

  #reset(): void {
    this.#disconnect?.();
    this.#disconnect = undefined;
    this.clear();
    for (const canvas of this.#contexts.keys()) this.release(canvas);
  }

  /** Add the visible images together, using plane units per canvas pixel. */
  render(
    canvas: HTMLCanvasElement,
    draws: readonly Draw[],
    box: ImageBounds,
    scale = Math.max(box.width / canvas.width, box.height / canvas.height)
  ): void {
    const resources = this.#resources;
    if (!resources || !canvas.width || !canvas.height) return;
    const context = this.#context(canvas, resources);
    const encoder = resources.device.createCommandEncoder({ label: 'image' });
    const pass = encoder.beginRenderPass({
      colorAttachments: [
        {
          view: context.getCurrentTexture().createView(),
          clearValue: { r: 0, g: 0, b: 0, a: 0 },
          loadOp: 'clear',
          storeOp: 'store'
        }
      ]
    });
    pass.setPipeline(resources.pipeline);

    for (const draw of draws) {
      const stored = this.#images.get(draw.id);
      if (!stored) continue;
      this.#updateLut(resources, stored, draw.stops);
      const { overview, detail } = stored;
      const visible =
        detail && (!overview || detail.source === overview.source) && regionCovers(detail.region, draw.picture, box)
          ? detail
          : undefined;
      const maxValue = 2 ** (overview?.validBits ?? visible?.validBits ?? 16) - 1;
      const uniforms = new Float32Array(Renderer.#UNIFORM_FLOATS);
      uniforms.set([
        canvas.width,
        canvas.height,
        box.left,
        box.top,
        scale,
        maxValue,
        draw.levels[0] / maxValue,
        draw.levels[1] / maxValue,
        ...draw.picture.width,
        ...draw.picture.height,
        ...draw.picture.corner,
        ...draw.picture.corner,
        ...Renderer.#layerUniforms(overview),
        ...Renderer.#layerUniforms(visible)
      ]);
      resources.device.queue.writeBuffer(stored.uniform, 0, uniforms);
      pass.setBindGroup(0, this.#bindGroup(resources, stored));
      pass.draw(3);
    }
    pass.end();
    resources.device.queue.submit([encoder.finish()]);
  }

  static #layerUniforms(frame?: LayerFrame): number[] {
    if (!frame) return [0, 0, 1, 1, 1, 1, 0, 0];
    const { left, top, width, height } = frame.region;
    return [left, top, width, height, frame.low.width, frame.low.height, 1, 0];
  }

  static async #create(): Promise<Resources> {
    const device = await requestDevice();
    try {
      const format = navigator.gpu.getPreferredCanvasFormat();
      const module = device.createShaderModule({ label: 'image', code: SHADER });
      const pipeline = device.createRenderPipeline({
        label: 'image',
        layout: 'auto',
        vertex: { module, entryPoint: 'vertex_main' },
        fragment: {
          module,
          entryPoint: 'fragment_main',
          // The images in a panel add up, so overlaid channels mix their colors.
          targets: [
            {
              format,
              blend: {
                color: { srcFactor: 'one', dstFactor: 'one', operation: 'add' },
                alpha: { srcFactor: 'one', dstFactor: 'one-minus-src-alpha', operation: 'add' }
              }
            }
          ]
        },
        primitive: { topology: 'triangle-list' }
      });
      const sampler = device.createSampler({ magFilter: 'linear', minFilter: 'linear' });
      const fallback = device.createTexture({
        size: [1, 1],
        format: 'r8uint',
        usage: GPUTextureUsage.TEXTURE_BINDING | GPUTextureUsage.COPY_DST
      });

      return { device, format, pipeline, sampler, fallback, lost: device.lost, dispose: () => device.destroy() };
    } catch (error) {
      device.destroy();
      throw error;
    }
  }

  #context(canvas: HTMLCanvasElement, resources: Resources): GPUCanvasContext {
    const existing = this.#contexts.get(canvas);
    if (existing) return existing;
    const context = canvas.getContext('webgpu');
    if (!context) throw new Error('The canvas has no WebGPU context.');
    context.configure({ device: resources.device, format: resources.format, alphaMode: 'premultiplied' });
    this.#contexts.set(canvas, context);
    return context;
  }

  #image(resources: Resources, id: string): GpuImage {
    const found = this.#images.get(id);
    if (found) return found;
    const image: GpuImage = {
      uniform: resources.device.createBuffer({
        size: Renderer.#UNIFORM_FLOATS * 4,
        usage: GPUBufferUsage.UNIFORM | GPUBufferUsage.COPY_DST
      }),
      lut: resources.device.createTexture({
        size: [256, 1],
        format: 'rgba8unorm',
        usage: GPUTextureUsage.TEXTURE_BINDING | GPUTextureUsage.COPY_DST
      }),
      lutKey: ''
    };
    this.#images.set(id, image);
    return image;
  }

  // The main canvas and navigator can use different detail levels with the same texture bindings.
  #bindGroup(resources: Resources, image: GpuImage): GPUBindGroup {
    if (image.bindGroup) return image.bindGroup;
    const { overview, detail } = image;
    image.bindGroup = resources.device.createBindGroup({
      layout: resources.pipeline.getBindGroupLayout(0),
      entries: [
        { binding: 0, resource: { buffer: image.uniform } },
        { binding: 1, resource: (overview?.low ?? resources.fallback).createView() },
        { binding: 2, resource: (overview?.high ?? resources.fallback).createView() },
        { binding: 3, resource: (detail?.low ?? resources.fallback).createView() },
        { binding: 4, resource: (detail?.high ?? resources.fallback).createView() },
        { binding: 5, resource: image.lut.createView() },
        { binding: 6, resource: resources.sampler }
      ]
    });
    return image.bindGroup;
  }

  #updateLut(resources: Resources, image: GpuImage, stops: string[]): void {
    const key = stops.join(',');
    if (key === image.lutKey) return;
    const width = image.lut.width;
    const bytes = new Uint8Array(width * 4);
    const colors = stops.map(Renderer.#rgb);
    for (let index = 0; index < width; index++) {
      const at = (index / (width - 1)) * (colors.length - 1);
      const left = Math.floor(at);
      const right = Math.min(colors.length - 1, left + 1);
      const amount = at - left;
      for (let component = 0; component < 3; component++) {
        bytes[index * 4 + component] = Math.round(
          colors[left][component] * (1 - amount) + colors[right][component] * amount
        );
      }
      bytes[index * 4 + 3] = 255;
    }
    resources.device.queue.writeTexture({ texture: image.lut }, bytes, { bytesPerRow: width * 4 }, [width, 1]);
    image.lutKey = key;
  }

  static #destroy(frame?: LayerFrame): void {
    frame?.low.destroy();
    frame?.high.destroy();
  }

  static #rgb(hex: string): [number, number, number] {
    const digits = hex.replace('#', '');
    if (digits.length === 3)
      return [0, 1, 2].map((at) => parseInt(digits[at] + digits[at], 16)) as [number, number, number];
    return [parseInt(digits.slice(0, 2), 16), parseInt(digits.slice(2, 4), 16), parseInt(digits.slice(4, 6), 16)];
  }
}
