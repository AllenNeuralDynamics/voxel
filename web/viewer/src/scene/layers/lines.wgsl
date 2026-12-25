struct Edge {
  @builtin(position) position: vec4f,
  @location(0) local: vec2f,
  @location(1) color: vec4f,
  @location(2) @interpolate(flat) dash: vec2f,
}

@vertex fn vertex(@builtin(vertex_index) index: u32, @location(0) along: vec4f,
                  @location(1) across: vec4f, @location(2) color: vec4f) -> Edge {
  var corner = array<vec2f,6>(vec2f(-1,-1), vec2f(1,-1), vec2f(1,1),
                              vec2f(-1,-1), vec2f(1,1), vec2f(-1,1))[index];
  // The dash count also tags dots (-1) and arrows (-2). Collapse the forward edge to a tip.
  if (across.z == -2. && corner.x > 0.) { corner.y = 0.; }
  let xy = along.xy + corner.x * along.zw + corner.y * across.xy;
  return Edge(vec4f(xy, 0, 1), corner, color, across.zw);
}

@fragment fn fragment(edge: Edge) -> @location(0) vec4f {
  // End-on segments become dots, independent of the dash pattern.
  if (edge.dash.x == -1. && length(edge.local) > 1.) { discard; }
  if (edge.dash.x > 0. && fract((edge.local.x + 1.) * 0.5 * edge.dash.x) >= edge.dash.y) { discard; }
  return edge.color;
}
