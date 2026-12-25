import { vec3d, type Quatd } from 'wgpu-matrix';

import { projectAxes } from '../../controls/gizmo/geometry.ts';

export function gizmoAxes(rotation: Quatd) {
  return projectAxes((vector) => {
    const [x, up, depth] = vec3d.transformQuat(vector, rotation);
    return [x, -up, depth];
  });
}
