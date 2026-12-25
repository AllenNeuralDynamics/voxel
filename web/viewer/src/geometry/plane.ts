import type { Rect, Vec3 } from '../scene/geometry';

/** Plane distances are micrometres, with +u right and +v down. */
export type PlanePoint = [u: number, v: number];
export type XYZ = { x: number; y: number; z: number };

export interface ImageBounds {
  left: number;
  top: number;
  width: number;
  height: number;
}

/** The point at image fractions (s, t) is corner + s * width + t * height in the plane.
 * Signed edges preserve rotations, mirroring and crop offsets. */
export interface ImagePlacement {
  corner: PlanePoint;
  width: PlanePoint;
  height: PlanePoint;
}

/** Unit directions in specimen coordinates and camera placements relative to the stage. */
export interface ImagingPlane {
  right: XYZ;
  down: XYZ;
  pictures: Record<string, ImagePlacement>;
}

function planeVector({ right, down }: ImagingPlane, [u, v]: PlanePoint): Vec3 {
  return [u * right.x + v * down.x, u * right.y + v * down.y, u * right.z + v * down.z];
}

/** Specimen coordinates in micrometres of a point under the cursor. */
export function specimenPosition(plane: ImagingPlane, point: PlanePoint, stage: XYZ): XYZ {
  const [x, y, z] = planeVector(plane, point);
  return { x: stage.x + x, y: stage.y + y, z: stage.z + z };
}

/** Detector rectangle at stage zero, with the same signed edges as the live image. */
export function imageRect(plane: ImagingPlane, { corner, width, height }: ImagePlacement): Rect {
  return {
    center: planeVector(plane, [corner[0] + (width[0] + height[0]) / 2, corner[1] + (width[1] + height[1]) / 2]),
    edges: [planeVector(plane, width), planeVector(plane, height)]
  };
}

/** Project the stage displacement into the plane to keep a frozen picture anchored to the specimen. */
export function imageAtStage(plane: ImagingPlane, picture: ImagePlacement, taken: XYZ, now: XYZ): ImagePlacement {
  const along = (axis: XYZ) => (taken.x - now.x) * axis.x + (taken.y - now.y) * axis.y + (taken.z - now.z) * axis.z;
  const [u, v] = picture.corner;
  return { ...picture, corner: [u + along(plane.right), v + along(plane.down)] };
}

export function unionBounds(boxes: Iterable<ImageBounds>): ImageBounds | null {
  let left = Infinity,
    top = Infinity,
    right = -Infinity,
    bottom = -Infinity;
  for (const box of boxes) {
    left = Math.min(left, box.left);
    top = Math.min(top, box.top);
    right = Math.max(right, box.left + box.width);
    bottom = Math.max(bottom, box.top + box.height);
  }
  return left < right && top < bottom ? { left, top, width: right - left, height: bottom - top } : null;
}

/** Axis-aligned bounds of all the signed image placements, with a unit box for an empty plane. */
export function imageExtent(pictures: readonly ImagePlacement[]): ImageBounds {
  const boxes = pictures.map(({ corner: [x, y], width: [a, b], height: [c, d] }) => ({
    left: x + Math.min(0, a) + Math.min(0, c),
    top: y + Math.min(0, b) + Math.min(0, d),
    width: Math.abs(a) + Math.abs(c),
    height: Math.abs(b) + Math.abs(d)
  }));
  return unionBounds(boxes) ?? { left: 0, top: 0, width: 1, height: 1 };
}

/** Whether a normalized detail region covers the visible part of a placed picture.
 * Invert the signed edges to express all four viewport corners in image fractions. */
export function regionCovers(region: ImageBounds, picture: ImagePlacement, box: ImageBounds): boolean {
  const {
    corner,
    width: [w1, w2],
    height: [h1, h2]
  } = picture;
  const det = w1 * h2 - w2 * h1;
  if (!det) return false;
  const s: number[] = [];
  const t: number[] = [];
  for (const x of [box.left, box.left + box.width]) {
    for (const y of [box.top, box.top + box.height]) {
      const dx = x - corner[0];
      const dy = y - corner[1];
      s.push((dx * h2 - dy * h1) / det);
      t.push((w1 * dy - w2 * dx) / det);
    }
  }
  const clamp = (value: number) => Math.min(1, Math.max(0, value));
  const { left, top, width, height } = region;
  const epsilon = 1e-6;
  return (
    left <= clamp(Math.min(...s)) + epsilon &&
    top <= clamp(Math.min(...t)) + epsilon &&
    left + width + epsilon >= clamp(Math.max(...s)) &&
    top + height + epsilon >= clamp(Math.max(...t))
  );
}

export function centerOf(box: ImageBounds): PlanePoint {
  return [box.left + box.width / 2, box.top + box.height / 2];
}

export function clampCenter([x, y]: PlanePoint, { left, top, width, height }: ImageBounds): PlanePoint {
  return [Math.min(left + width, Math.max(left, x)), Math.min(top + height, Math.max(top, y))];
}

/** Keep the point under the cursor in place when changing the zoom. */
export function zoomCenter([x, y]: PlanePoint, [cx, cy]: PlanePoint, factor: number): PlanePoint {
  return [x + (cx - x) / factor, y + (cy - y) / factor];
}
