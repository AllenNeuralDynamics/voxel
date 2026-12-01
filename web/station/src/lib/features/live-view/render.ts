import type { LivePicture } from '$lib/core/types';

import SHADER from './live-view.wgsl?raw';
import type { DecodedLiveFrame, LiveLayer, LiveSourceHeader } from './protocol';

/** 1 camera to draw: where its picture shows, its levels in counts, and its colormap from black up. */
export interface LiveDraw {
  camera: string;
  picture: LivePicture;
  levels: [black: number, white: number];
  stops: string[];
}

/** The part of a plane a canvas shows: its top left corner in µm from the stage position, and µm per canvas pixel. */
export interface LiveViewBox {
  left: number;
  top: number;
  umPerPx: number;
}

interface LayerFrame {
  low: GPUTexture;
  high: GPUTexture;
  header: LiveSourceHeader;
  seq: number;
}

interface GpuCamera {
  overview?: LayerFrame;
  viewport?: LayerFrame;
  uniform: GPUBuffer;
  lut: GPUTexture;
  lutKey: string;
  bindGroup?: GPUBindGroup;
  /** The detail frame the bind group holds; `null` for none. */
  bound?: LayerFrame | null;
  stale: boolean;
}

interface Resources {
  device: GPUDevice;
  format: GPUTextureFormat;
  pipeline: GPURenderPipeline;
  sampler: GPUSampler;
  fallback: GPUTexture;
}

/** The live frames on the GPU, kept by camera and layer, and drawn into any number of canvases. */
export class LiveGpuRenderer {
  static readonly #UNIFORM_FLOATS = 32;
  static readonly #EPSILON = 1e-6;

  readonly #cameras = new Map<string, GpuCamera>();
  readonly #contexts = new WeakMap<HTMLCanvasElement, GPUCanvasContext>();
  readonly #onError: (message: string) => void;
  #resources: Promise<Resources>;
  #generation = 0;

  constructor(onError: (message: string) => void) {
    this.#onError = onError;
    this.#resources = this.#create();
    this.#resources.catch((error: unknown) => onError(error instanceof Error ? error.message : String(error)));
  }

  /** False when the frame is older than the one kept, or came before a `clear`. */
  async upload(frame: DecodedLiveFrame): Promise<boolean> {
    const generation = this.#generation;
    const resources = await this.#resources;
    if (generation !== this.#generation) return false;
    const stored = this.#camera(resources, frame.camera);
    const kept = stored[frame.layer];
    if (kept && kept.header.source_stream_id === frame.source.source_stream_id && kept.seq >= frame.seq) return false;
    const next = LiveGpuRenderer.#textures(resources.device, frame);
    LiveGpuRenderer.#destroy(kept);
    stored[frame.layer] = next;
    stored.stale = true;
    return true;
  }

  /** The newest frame header of a camera's layer. */
  header(camera: string, layer: LiveLayer): LiveSourceHeader | undefined {
    return this.#cameras.get(camera)?.[layer]?.header;
  }

  /** Drops 1 layer of a camera, and the camera once it has no layer left. */
  remove(camera: string, layer: LiveLayer): void {
    const stored = this.#cameras.get(camera);
    if (!stored) return;
    LiveGpuRenderer.#destroy(stored[layer]);
    stored[layer] = undefined;
    if (stored.overview || stored.viewport) return;
    stored.uniform.destroy();
    stored.lut.destroy();
    this.#cameras.delete(camera);
  }

  clear(): void {
    this.#generation++;
    for (const camera of this.#cameras.values()) {
      LiveGpuRenderer.#destroy(camera.overview);
      LiveGpuRenderer.#destroy(camera.viewport);
      camera.uniform.destroy();
      camera.lut.destroy();
    }
    this.#cameras.clear();
  }

  dispose(): void {
    this.clear();
  }

  /** Draws each camera's picture into `canvas`, added together. */
  async render(canvas: HTMLCanvasElement, draws: readonly LiveDraw[], view: LiveViewBox): Promise<void> {
    if (canvas.width <= 0 || canvas.height <= 0) return;
    const resources = await this.#resources;
    const context = this.#context(canvas, resources);
    const encoder = resources.device.createCommandEncoder({ label: 'live-view' });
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
    const box = {
      left: view.left,
      top: view.top,
      width: canvas.width * view.umPerPx,
      height: canvas.height * view.umPerPx
    };
    for (const draw of draws) {
      const stored = this.#cameras.get(draw.camera);
      if (!stored || (!stored.overview && !stored.viewport)) continue;
      this.#updateLut(resources, stored, draw.stops);
      const overview = stored.overview;
      const detail =
        stored.viewport &&
        (!overview || stored.viewport.header.source_stream_id === overview.header.source_stream_id) &&
        LiveGpuRenderer.#covers(stored.viewport.header, draw.picture, box)
          ? stored.viewport
          : undefined;
      const maxValue = 2 ** (overview?.header.valid_bits ?? detail?.header.valid_bits ?? 16) - 1;
      const uniforms = new Float32Array(LiveGpuRenderer.#UNIFORM_FLOATS);
      uniforms.set([
        canvas.width,
        canvas.height,
        view.left,
        view.top,
        view.umPerPx,
        maxValue,
        draw.levels[0] / maxValue,
        draw.levels[1] / maxValue,
        ...draw.picture.width,
        ...draw.picture.height,
        ...draw.picture.corner,
        ...draw.picture.corner,
        ...LiveGpuRenderer.#rect(overview?.header),
        overview?.header.width ?? 1,
        overview?.header.height ?? 1,
        overview ? 1 : 0,
        0,
        ...LiveGpuRenderer.#rect(detail?.header),
        detail?.header.width ?? 1,
        detail?.header.height ?? 1,
        detail ? 1 : 0,
        0
      ]);
      resources.device.queue.writeBuffer(stored.uniform, 0, uniforms);
      pass.setBindGroup(0, this.#bindGroup(resources, stored, detail));
      pass.draw(3);
    }
    pass.end();
    resources.device.queue.submit([encoder.finish()]);
  }

  async #create(): Promise<Resources> {
    if (!navigator.gpu) throw new Error('This browser has no WebGPU, so it cannot show the live image.');
    const adapter = await navigator.gpu.requestAdapter();
    if (!adapter) throw new Error('No GPU adapter was found for the live image.');
    const device = await adapter.requestDevice();
    void device.lost.then((info) => {
      if (info.reason === 'destroyed') return;
      this.clear();
      this.#resources = this.#create();
      this.#onError('The GPU was lost; the live image starts again.');
    });
    const format = navigator.gpu.getPreferredCanvasFormat();
    const module = device.createShaderModule({ label: 'live-view', code: SHADER });
    const pipeline = device.createRenderPipeline({
      label: 'live-view',
      layout: 'auto',
      vertex: { module, entryPoint: 'vertex_main' },
      fragment: {
        module,
        entryPoint: 'fragment_main',
        // The cameras of a panel add up, so overlaid channels mix their colors.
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
    return { device, format, pipeline, sampler, fallback };
  }

  #context(canvas: HTMLCanvasElement, resources: Resources): GPUCanvasContext {
    let context = this.#contexts.get(canvas);
    if (!context) {
      const created = canvas.getContext('webgpu');
      if (!created) throw new Error('The canvas has no WebGPU context.');
      context = created;
      this.#contexts.set(canvas, context);
    }
    context.configure({ device: resources.device, format: resources.format, alphaMode: 'premultiplied' });
    return context;
  }

  #camera(resources: Resources, id: string): GpuCamera {
    const found = this.#cameras.get(id);
    if (found) return found;
    const camera: GpuCamera = {
      uniform: resources.device.createBuffer({
        size: LiveGpuRenderer.#UNIFORM_FLOATS * 4,
        usage: GPUBufferUsage.UNIFORM | GPUBufferUsage.COPY_DST
      }),
      lut: LiveGpuRenderer.#lutTexture(resources.device, ['#000000', '#ffffff']),
      lutKey: '',
      stale: true
    };
    this.#cameras.set(id, camera);
    return camera;
  }

  #bindGroup(resources: Resources, camera: GpuCamera, detail: LayerFrame | undefined): GPUBindGroup {
    if (camera.bindGroup && !camera.stale && camera.bound === (detail ?? null)) return camera.bindGroup;
    const { overview } = camera;
    camera.bindGroup = resources.device.createBindGroup({
      layout: resources.pipeline.getBindGroupLayout(0),
      entries: [
        { binding: 0, resource: { buffer: camera.uniform } },
        { binding: 1, resource: (overview?.low ?? resources.fallback).createView() },
        { binding: 2, resource: (overview?.high ?? resources.fallback).createView() },
        { binding: 3, resource: (detail?.low ?? resources.fallback).createView() },
        { binding: 4, resource: (detail?.high ?? resources.fallback).createView() },
        { binding: 5, resource: camera.lut.createView() },
        { binding: 6, resource: resources.sampler }
      ]
    });
    camera.bound = detail ?? null;
    camera.stale = false;
    return camera.bindGroup;
  }

  #updateLut(resources: Resources, camera: GpuCamera, stops: string[]): void {
    const key = stops.join(',');
    if (key === camera.lutKey) return;
    camera.lut.destroy();
    camera.lut = LiveGpuRenderer.#lutTexture(resources.device, stops);
    camera.lutKey = key;
    camera.stale = true;
  }

  /** Whether the frame's region holds all of `box` that the picture holds, so it can stand in for the overview. */
  static #covers(
    header: LiveSourceHeader,
    picture: LivePicture,
    box: { left: number; top: number; width: number; height: number }
  ): boolean {
    const { corner } = picture;
    const [[w1, w2], [h1, h2]] = [picture.width, picture.height];
    const det = w1 * h2 - w2 * h1;
    const s: number[] = [];
    const t: number[] = [];
    for (const [x, y] of [
      [box.left, box.top],
      [box.left + box.width, box.top],
      [box.left, box.top + box.height],
      [box.left + box.width, box.top + box.height]
    ]) {
      const dx = x - corner[0];
      const dy = y - corner[1];
      s.push((dx * h2 - dy * h1) / det);
      t.push((w1 * dy - w2 * dx) / det);
    }
    const clamp = (value: number) => Math.min(1, Math.max(0, value));
    const [left, top, width, height] = LiveGpuRenderer.#rect(header);
    const e = LiveGpuRenderer.#EPSILON;
    return (
      left <= clamp(Math.min(...s)) + e &&
      top <= clamp(Math.min(...t)) + e &&
      left + width + e >= clamp(Math.max(...s)) &&
      top + height + e >= clamp(Math.max(...t))
    );
  }

  /** The frame's region as fractions of the read-out frame. */
  static #rect(header?: LiveSourceHeader): [number, number, number, number] {
    if (!header) return [0, 0, 1, 1];
    const rect = header.source_rect_px;
    return [
      rect.x / header.sensor_width,
      rect.y / header.sensor_height,
      rect.width / header.sensor_width,
      rect.height / header.sensor_height
    ];
  }

  static #textures(device: GPUDevice, frame: DecodedLiveFrame): LayerFrame {
    const { source: header } = frame;
    const pixels = header.width * header.height;
    const bytes = new Uint8Array(frame.shuffled);
    const create = () =>
      device.createTexture({
        size: [header.width, header.height],
        format: 'r8uint',
        usage: GPUTextureUsage.TEXTURE_BINDING | GPUTextureUsage.COPY_DST
      });
    const low = create();
    const high = create();
    const layout = { bytesPerRow: header.width, rowsPerImage: header.height };
    device.queue.writeTexture({ texture: low }, bytes.subarray(0, pixels), layout, [header.width, header.height]);
    device.queue.writeTexture({ texture: high }, bytes.subarray(pixels), layout, [header.width, header.height]);
    return { low, high, header, seq: frame.seq };
  }

  static #destroy(frame?: LayerFrame): void {
    frame?.low.destroy();
    frame?.high.destroy();
  }

  static #lutTexture(device: GPUDevice, stops: string[]): GPUTexture {
    const width = 256;
    const bytes = new Uint8Array(width * 4);
    const colors = stops.map(LiveGpuRenderer.#rgb);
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
    const texture = device.createTexture({
      size: [width, 1],
      format: 'rgba8unorm',
      usage: GPUTextureUsage.TEXTURE_BINDING | GPUTextureUsage.COPY_DST
    });
    device.queue.writeTexture({ texture }, bytes, { bytesPerRow: width * 4 }, [width, 1]);
    return texture;
  }

  static #rgb(hex: string): [number, number, number] {
    const digits = hex.replace('#', '');
    if (digits.length === 3)
      return [0, 1, 2].map((at) => parseInt(digits[at] + digits[at], 16)) as [number, number, number];
    return [parseInt(digits.slice(0, 2), 16), parseInt(digits.slice(2, 4), 16), parseInt(digits.slice(4, 6), 16)];
  }
}
