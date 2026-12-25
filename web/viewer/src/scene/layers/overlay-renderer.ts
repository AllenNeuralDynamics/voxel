import type { RenderFrame, Representation } from '../layer';
import type { Surface } from '../surface';
import { screenLines, type LineContent } from './lines';
import lineSource from './lines.wgsl?raw';
import { markers, type PointContent } from './points';
import pointSource from './points.wgsl?raw';

function pointVertices(content: PointContent, frame: RenderFrame) {
  const data = markers(content, frame);
  const count = data.length / 8;
  const vertices = new Float32Array(9 * count);
  for (let i = 0; i < count; i++) {
    const [x, y, r, stroke, red, green, blue, a] = data.subarray(i * 8, i * 8 + 8);
    vertices.set(
      [
        (2 * x) / frame.width - 1,
        1 - (2 * y) / frame.height,
        (2 * r) / frame.width,
        (2 * r) / frame.height,
        red,
        green,
        blue,
        a,
        stroke / (2 * r)
      ],
      9 * i
    );
  }

  return vertices;
}

// Clip-space center, tangent and normal half-vectors. Keep dash lengths in CSS pixels.
function lineVertices(content: LineContent, frame: RenderFrame) {
  const edges = screenLines(content, frame);
  const data = new Float32Array(12 * edges.length);
  const { width: w, height: h } = frame;
  edges.forEach(({ start: [x, y], end: [u, v], width, color, opacity, dash, arrow }, index) => {
    const span = Math.hypot(u - x, v - y);
    const dx = span ? (u - x) / span : 1,
      dy = span ? (v - y) / span : 0;
    const length = arrow ? span : span + width;
    const period = dash && dash[0] + dash[1];
    data.set(
      [
        (x + u) / w - 1,
        1 - (y + v) / h,
        (dx * length) / w,
        (-dy * length) / h,
        (-dy * width) / w,
        (-dx * width) / h,
        arrow ? -2 : span ? (period ? length / period : 0) : -1,
        period && dash ? dash[0] / period : 1,
        ...color,
        opacity
      ],
      12 * index
    );
  });
  return data;
}

export async function overlayRenderer(
  { device, format, samples, depthFormat }: Surface,
  layer: Exclude<Representation, { kind: 'boxes' }>
) {
  const lines = layer.kind === 'lines';
  const stride = lines ? 12 : 9;
  const module = device.createShaderModule({ code: lines ? lineSource : pointSource, label: layer.kind });
  const pipeline = await device.createRenderPipelineAsync({
    layout: 'auto',
    vertex: {
      module,
      entryPoint: 'vertex',
      buffers: [
        {
          arrayStride: stride * 4,
          stepMode: 'instance',
          attributes: [
            { shaderLocation: 0, offset: 0, format: 'float32x4' },
            { shaderLocation: 1, offset: 16, format: 'float32x4' },
            { shaderLocation: 2, offset: 32, format: lines ? 'float32x4' : 'float32' }
          ]
        }
      ]
    },
    fragment: {
      module,
      entryPoint: 'fragment',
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
    depthStencil: { format: depthFormat, depthWriteEnabled: false, depthCompare: 'always' },
    multisample: { count: samples }
  });
  let buffer: GPUBuffer;
  let count = 0;
  return {
    prepare(frame: RenderFrame) {
      const vertices =
        layer.kind === 'lines' ? lineVertices(layer.content, frame) : pointVertices(layer.content, frame);
      count = vertices.length / stride;
      if (!count) return;
      if (!buffer || buffer.size < vertices.byteLength) {
        buffer?.destroy();
        buffer = device.createBuffer({
          size: vertices.byteLength,
          usage: GPUBufferUsage.VERTEX | GPUBufferUsage.COPY_DST
        });
      }
      device.queue.writeBuffer(buffer, 0, vertices);
    },
    draw(pass: GPURenderPassEncoder) {
      if (!count) return;
      pass.setPipeline(pipeline);
      pass.setVertexBuffer(0, buffer);
      pass.draw(6, count);
    },
    dispose() {
      buffer?.destroy();
    }
  };
}
