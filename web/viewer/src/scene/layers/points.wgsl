struct Marker {
  @builtin(position) position: vec4f,
  @location(0) local: vec2f,
  @location(1) color: vec4f,
  @location(2) stroke: f32,
}

@vertex fn vertex(@builtin(vertex_index) vertexIndex: u32,
                  @location(0) rect: vec4f, @location(1) color: vec4f,
                  @location(2) stroke: f32) -> Marker {
  let corner = array<vec2f,6>(vec2f(-1,-1),vec2f(1,-1),vec2f(1,1),
                              vec2f(-1,-1),vec2f(1,1),vec2f(-1,1))[vertexIndex];
  return Marker(vec4f(rect.xy + corner*rect.zw,0,1),corner,color,stroke);
}

@fragment fn fragment(marker: Marker) -> @location(0) vec4f {
  let p = abs(marker.local);
  let distance = select(length(p)-1.,min(p.x,p.y)-marker.stroke,marker.stroke>0.);
  let alpha = clamp(0.5-distance/max(fwidth(distance),0.00001),0.,1.);
  return vec4f(marker.color.rgb,marker.color.a*alpha);
}
