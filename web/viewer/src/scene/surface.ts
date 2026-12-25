import { mat4d, vec3d } from 'wgpu-matrix';

import { requestDevice } from '../gpu/device';
import type { Frame, Viewport } from './camera/camera';

const DEPTH_FORMAT = 'depth24plus' as const;
const SAMPLES = 4;
const MAX_PIXELS = 5_000_000;
const CAMERA_FLOATS = 24; // Camera in boxes.wgsl, mat4 followed by two vec4s.

export type Surface = Awaited<ReturnType<typeof createSurface>>;

/** One canvas owns its WebGPU device, shared camera and multisample targets. */
export async function createSurface(canvas: HTMLCanvasElement) {
  const device = await requestDevice();
  try {
    const format = navigator.gpu.getPreferredCanvasFormat();
    const uniforms = new Float32Array(CAMERA_FLOATS);
    const cameraBuffer = device.createBuffer({
      size: uniforms.byteLength,
      usage: GPUBufferUsage.UNIFORM | GPUBufferUsage.COPY_DST
    });
    const context = canvas.getContext('webgpu');
    if (!context) throw new Error('WebGPU canvas unavailable');
    context.configure({ device, format, alphaMode: 'premultiplied' });
    let depth: GPUTexture;
    let color: GPUTexture;

    function resize({ width, height }: Viewport) {
      const ratio = Math.min(
        window.devicePixelRatio,
        device.limits.maxTextureDimension2D / Math.max(width, height),
        Math.sqrt(MAX_PIXELS / (width * height))
      );
      const w = Math.max(1, Math.round(width * ratio));
      const h = Math.max(1, Math.round(height * ratio));
      if (!color || canvas.width !== w || canvas.height !== h) {
        canvas.width = w;
        canvas.height = h;
        color?.destroy();
        depth?.destroy();
        const options = { size: [w, h], sampleCount: SAMPLES, usage: GPUTextureUsage.RENDER_ATTACHMENT };
        color = device.createTexture({ ...options, format });
        depth = device.createTexture({ ...options, format: DEPTH_FORMAT });
      }
      return ratio;
    }

    return {
      device,
      format,
      cameraBuffer,
      samples: SAMPLES,
      depthFormat: DEPTH_FORMAT,
      draw(frame: Frame, origin: readonly number[], extent: number, encode: (pass: GPURenderPassEncoder) => void) {
        const { camera, width, height } = frame;
        const ratio = resize(frame);
        const delta = vec3d.subtract(origin, camera.center);
        const view = mat4d.translate(mat4d.fromQuat(camera.rotation), delta);
        uniforms.set(view);
        uniforms.set(
          [(2 * camera.scale) / width, (2 * camera.scale) / height, 0.49 / (extent + Math.abs(view[14])), ratio],
          16
        );
        uniforms[20] = camera.scale;
        uniforms[22] = canvas.width;
        uniforms[23] = canvas.height;
        device.queue.writeBuffer(cameraBuffer, 0, uniforms);
        const encoder = device.createCommandEncoder();
        const pass = encoder.beginRenderPass({
          colorAttachments: [
            {
              view: color.createView(),
              resolveTarget: context.getCurrentTexture().createView(),
              loadOp: 'clear',
              clearValue: [0, 0, 0, 0],
              storeOp: 'discard'
            }
          ],
          depthStencilAttachment: {
            view: depth.createView(),
            depthClearValue: 1,
            depthLoadOp: 'clear',
            depthStoreOp: 'discard'
          }
        });
        encode(pass);
        pass.end();
        device.queue.submit([encoder.finish()]);
      },
      dispose() {
        context.unconfigure();
        device.destroy();
      }
    };
  } catch (error) {
    device.destroy();
    throw error;
  }
}
