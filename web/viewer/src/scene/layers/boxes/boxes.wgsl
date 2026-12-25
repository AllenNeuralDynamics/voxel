struct Camera {
  view: mat4x4f,
  // Clip-space units per µm, and the device pixel ratio.
  scale: vec4f,
  pixelsPerUm: f32,
  size: vec2f,
}

struct Box {
  // The low and high plane offsets for axis i use corners[i].w and normals[i].w.
  corners: array<vec4f, 8>,
  normals: array<vec4f, 3>,
}

struct Paint {
  fill: vec4f,
  stroke: vec4f,
  // Width, on and off dash lengths, planar-only fill.
  line: vec4f,
}

struct Display {
  opacity: f32,
  background: f32,
  planar: f32,
  light: f32,
  instances: array<vec2u>,
}

@group(0) @binding(0) var<uniform> camera: Camera;
@group(0) @binding(1) var<storage, read> boxes: array<Box>;
@group(0) @binding(2) var<storage, read> display: Display;
@group(0) @binding(3) var<storage, read> paint: array<Paint>;

fn paintColor(rgb: vec3f) -> vec3f {
  return select(rgb, vec3f(1. - display.light), rgb.r < 0.);
}

const quad = array<vec2u, 6>(
  vec2u(0, 0), vec2u(1, 0), vec2u(1, 1),
  vec2u(0, 0), vec2u(1, 1), vec2u(0, 1)
);

// Background corners are already camera-relative, so only rotate them.
fn viewPoint(index: u32, mask: u32) -> vec3f {
  return (camera.view * vec4f(boxes[index].corners[mask].xyz, 1. - display.background)).xyz;
}

fn clip(point: vec3f) -> vec4f {
  let p = point * camera.scale.xyz;
  return vec4f(p.xy, select(0.5 - p.z, 0.5, display.background > 0.), 1.);
}

// Plane normals point outwards for both positive and negative sweeps.
fn facePlane(index: u32, axis: u32, upper: bool) -> vec4f {
  let normal = boxes[index].normals[axis];
  let n = (camera.view * vec4f(normal.xyz, 0.)).xyz;
  let distance = select(boxes[index].corners[axis].w, normal.w, upper);
  return vec4f(n, distance + dot(n, camera.view[3].xyz)) * select(-1., 1., upper);
}

struct Pixel {
  @location(0) color: vec4f,
  @builtin(frag_depth) depth: f32,
}

// Adjacent triangles can interpolate slightly different depths. Evaluate the
// same plane at the pixel for both the surface and its explicit edge strokes.
fn depth(plane: vec4f, position: vec4f) -> f32 {
  if (abs(plane.z) < 1e-7 || display.background > 0.) { return position.z; }
  let xy = (2. * position.xy / camera.size - 1.) * vec2f(1., -1.);
  let z = (plane.w - dot(plane.xy, xy / camera.scale.xy)) / plane.z;
  return clamp(0.5 - z * camera.scale.z, 0., 1.);
}

struct Face {
  @builtin(position) position: vec4f,
  @location(0) @interpolate(flat) color: vec4f,
  @location(1) @interpolate(flat) plane: vec4f,
}

@vertex
fn faceVertex(@builtin(vertex_index) vertex: u32, @builtin(instance_index) instance: u32) -> Face {
  let item = display.instances[instance];
  let index = select(item.x, item.y, display.background > 0.);
  let style = paint[index];
  if (style.fill.a <= 0. || style.line.w > display.planar) {
    // A transparent or outline-only item must never occlude another volume.
    return Face(vec4f(0., 0., 0., 1.), vec4f(0.), vec4f(0.));
  }
  let axis = vertex / 12u;
  let upper = vertex % 12u >= 6u;
  // Wind opposite faces in opposite directions. A translucent background
  // draws one side of the shell, including when a basis vector is reversed.
  let q = quad[vertex % 6u];
  let uv = select(q.yx, q, upper);
  let mask = (select(0u, 1u, upper) << axis) |
             (uv.x << ((axis + 1u) % 3u)) | (uv.y << ((axis + 2u) % 3u));
  let plane = facePlane(index, axis, upper);
  let light = abs(dot(plane.xyz, normalize(vec3f(-0.32, 0.75, 0.68))));
  let shade = select(0.16 + 0.24 * light, 1., display.background > 0.);
  let color = mix(vec3f(display.light), paintColor(style.fill.rgb), shade);
  return Face(clip(viewPoint(index, mask)), vec4f(color, style.fill.a * display.opacity), plane);
}

@fragment
fn surface(face: Face) -> Pixel {
  return Pixel(face.color, depth(face.plane, face.position));
}

struct Stroke {
  @builtin(position) position: vec4f,
  @location(0) distance: f32,
  @location(1) @interpolate(flat) color: vec4f,
  @location(2) @interpolate(flat) first: vec4f,
  @location(3) @interpolate(flat) second: vec4f,
  @location(4) @interpolate(flat) dash: vec2f,
}

// Four parallel edges per axis. Extrude each segment in screen space, so
// thickness and dash lengths stay in CSS pixels across zoom and HiDPI.
@vertex
fn edgeVertex(@builtin(vertex_index) vertex: u32, @builtin(instance_index) instance: u32) -> Stroke {
  let item = display.instances[instance];
  let index = item.y;
  let edge = vertex / 6u;
  let axis = edge / 4u;
  let a = (axis + 1u) % 3u;
  let b = (axis + 2u) % 3u;
  let mask = ((edge & 1u) << a) | (((edge >> 1u) & 1u) << b);
  let start = viewPoint(index, mask);
  let end = viewPoint(index, mask | (1u << axis));
  let delta = end.xy - start.xy;
  let span = length(delta);
  var out: Stroke;
  // Culled edges emit a degenerate quad with a valid homogeneous position.
  out.position.w = 1.;
  let style = paint[index];
  if (span * camera.pixelsPerUm < 1e-5 || style.stroke.a <= 0. || style.line.x <= 0.) { return out; }
  // In a face-on view keep the nearer of two coincident edges, including
  // single-frame images where one basis vector is zero.
  for (var i = 1u; i <= 2u; i++) {
    let bit = 1u << ((axis + i) % 3u);
    let other = viewPoint(index, mask ^ bit);
    if (length(other.xy - start.xy) * camera.pixelsPerUm < 1e-4 &&
        (other.z > start.z || (other.z == start.z && (mask & bit) != 0u))) { return out; }
  }
  let q = quad[vertex % 6u];
  let point = select(start, end, q.x == 1u);
  let normal = vec2f(-delta.y, delta.x) / span;
  let width = style.line.x;
  let color = paintColor(style.stroke.rgb);
  // Square caps meet at corners even when adjacent segments are drawn separately.
  let cap = (f32(q.x) - 0.5) * width;
  let offset = (normal * (f32(q.y) - 0.5) * width + delta / span * cap) / camera.pixelsPerUm;
  out.position = clip(point + vec3f(offset, 0.));
  out.distance = f32(q.x) * span * camera.pixelsPerUm + cap;
  out.color = vec4f(color, style.stroke.a * display.opacity);
  out.dash = style.line.yz;
  out.first = facePlane(index, a, (edge & 1u) != 0u);
  out.second = facePlane(index, b, (edge & 2u) != 0u);
  return out;
}

@fragment
fn stroke(edge: Stroke) -> Pixel {
  let period = edge.dash.x + edge.dash.y;
  if (period > 0. && edge.distance % period >= edge.dash.x) { discard; }
  // Where two front faces meet, the farther plane at this pixel bounds the box.
  var z = edge.position.z;
  if (edge.first.z > 1e-7) { z = depth(edge.first, edge.position); }
  if (edge.second.z > 1e-7) {
    let d = depth(edge.second, edge.position);
    z = select(d, max(z, d), edge.first.z > 1e-7);
  }
  return Pixel(edge.color, z);
}
