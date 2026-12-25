@group(0) @binding(0) var filterMode: sampler;
@group(0) @binding(1) var snapshot: texture_2d<f32>;
@group(0) @binding(2) var<uniform> rect: vec4f;

struct Vertex {
  @builtin(position) position: vec4f,
  @location(0) uv: vec2f
}

@vertex fn vertex(@builtin(vertex_index) i: u32) -> Vertex {
  let uv = vec2f(f32(i & 1u), f32(i >> 1u));
  return Vertex(vec4f(rect.xy + rect.zw * uv, 0, 1), uv);
}

@fragment fn fragment(in: Vertex) -> @location(0) vec4f {
  return textureSample(snapshot, filterMode, in.uv);
}
