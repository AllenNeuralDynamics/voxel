import type { ImageBounds, PlanePoint } from '../geometry/plane.ts';

export type Ruler = readonly [start: PlanePoint, end: PlanePoint];

export const toolKeys = { pan: 'P', measure: 'M' } as const;

export function toolShortcut(event: KeyboardEventInit) {
  if (event.ctrlKey || event.metaKey || event.altKey || event.isComposing || event.repeat) return;
  const key = event.key?.toUpperCase();
  if (key === toolKeys.pan) return 'pan';
  if (key === toolKeys.measure) return 'measure';
}

/** The plane basis is orthonormal, even on an oblique instrument. */
export function rulerLabel([a, b]: Ruler, calibrated: boolean): string {
  const distance = Math.hypot(b[0] - a[0], b[1] - a[1]);
  return Number(distance.toPrecision(4)) + (calibrated ? ' µm' : ' px');
}

export function project(point: PlanePoint, box: ImageBounds, scale: number): PlanePoint {
  return [(point[0] - box.left) / scale, (point[1] - box.top) / scale];
}

/** One sensor sample per backing pixel at 100%, independent of the preview downsampling. */
export function magnification(edge: PlanePoint, sensorWidth: number, scale: number, ratio: number) {
  return (Math.hypot(...edge) * ratio) / (sensorWidth * scale);
}
