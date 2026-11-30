// 1 camera's picture in 1 panel. A screen pixel is a point of the plane, in µm from the stage position; the picture's
// edges turn that point into fractions (s, t) of the camera's read-out frame, which pick the pixel of the detail
// layer where it covers the point, else of the overview. Each layer has its own corner, since its frame was taken at
// its own stage position.
struct Uniforms {
  surface: vec4f,          // canvas width, height; the view's left and top in µm
  scale: vec4f,            // µm per canvas pixel; the largest value; black and white levels as fractions of it
  edges: vec4f,            // the picture's width then height, as vectors in µm
  corners: vec4f,          // the overview's corner, then the detail's
  overview_rect: vec4f,
  overview_flags: vec4f,   // width and height in pixels; 1 when there is a frame
  detail_rect: vec4f,
  detail_flags: vec4f,
}

@group(0) @binding(0) var<uniform> uniforms: Uniforms;
@group(0) @binding(1) var overview_low: texture_2d<u32>;
@group(0) @binding(2) var overview_high: texture_2d<u32>;
@group(0) @binding(3) var detail_low: texture_2d<u32>;
@group(0) @binding(4) var detail_high: texture_2d<u32>;
@group(0) @binding(5) var color_lut: texture_2d<f32>;
@group(0) @binding(6) var color_sampler: sampler;

struct VertexOutput {
  @builtin(position) position: vec4f,
}

@vertex
fn vertex_main(@builtin(vertex_index) vertex_index: u32) -> VertexOutput {
  let positions = array<vec2f, 3>(vec2f(-1.0, -1.0), vec2f(3.0, -1.0), vec2f(-1.0, 3.0));
  var output: VertexOutput;
  output.position = vec4f(positions[vertex_index], 0.0, 1.0);
  return output;
}

fn frame_fraction(point: vec2f, corner: vec2f) -> vec2f {
  let w = uniforms.edges.xy;
  let h = uniforms.edges.zw;
  let d = point - corner;
  let det = w.x * h.y - w.y * h.x;
  return vec2f((d.x * h.y - d.y * h.x) / det, (w.x * d.y - w.y * d.x) / det);
}

fn inside(point: vec2f, rect: vec4f) -> bool {
  return all(point >= rect.xy) && all(point < rect.xy + rect.zw);
}

fn texel(st: vec2f, rect: vec4f, size: vec2f) -> vec2i {
  let uv = clamp((st - rect.xy) / rect.zw, vec2f(0.0), vec2f(0.999999));
  return vec2i(min(vec2u(uv * size), vec2u(size) - vec2u(1u)));
}

@fragment
fn fragment_main(input: VertexOutput) -> @location(0) vec4f {
  let point = uniforms.surface.zw + input.position.xy * uniforms.scale.x;
  var raw: u32;
  let detail = frame_fraction(point, uniforms.corners.zw);
  let overview = frame_fraction(point, uniforms.corners.xy);
  if (uniforms.detail_flags.z > 0.5 && inside(detail, uniforms.detail_rect)) {
    let pixel = texel(detail, uniforms.detail_rect, uniforms.detail_flags.xy);
    raw = textureLoad(detail_low, pixel, 0).r | (textureLoad(detail_high, pixel, 0).r << 8u);
  } else if (uniforms.overview_flags.z > 0.5 && inside(overview, uniforms.overview_rect)) {
    let pixel = texel(overview, uniforms.overview_rect, uniforms.overview_flags.xy);
    raw = textureLoad(overview_low, pixel, 0).r | (textureLoad(overview_high, pixel, 0).r << 8u);
  } else {
    return vec4f(0.0);
  }

  let value = f32(raw) / uniforms.scale.y;
  let width = max(uniforms.scale.w - uniforms.scale.z, 1.0 / uniforms.scale.y);
  let mapped = clamp((value - uniforms.scale.z) / width, 0.0, 1.0);
  if (mapped <= 0.0) {
    return vec4f(0.0, 0.0, 0.0, 1.0);
  }
  let color = textureSampleLevel(color_lut, color_sampler, vec2f(mapped, 0.5), 0.0);
  return vec4f(color.rgb, 1.0);
}
