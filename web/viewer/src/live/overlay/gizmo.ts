import { vec3d } from 'wgpu-matrix';

import { projectAxes } from '../../controls/gizmo/geometry.ts';
import type { ImagingPlane } from '../../geometry/plane.ts';

/** The calibrated plane is already in screen coordinates. Its upward direction is −down. */
export function planeAxes({ right, down }: Pick<ImagingPlane, 'right' | 'down'>) {
  const u = [right.x, right.y, right.z];
  const v = [down.x, down.y, down.z];
  const eye = vec3d.cross(v, u);
  return projectAxes((_, i) => [u[i], v[i], eye[i]]);
}
