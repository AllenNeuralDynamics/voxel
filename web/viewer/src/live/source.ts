import {
  imageAtStage,
  specimenPosition,
  unionBounds,
  type ImageBounds,
  type ImagingPlane,
  type PlanePoint,
  type XYZ
} from '../geometry/plane.ts';
import type { Image, Images } from './images.ts';

export interface Source {
  readonly images: Images;
  /** Omit for uncalibrated images in one pixel plane. An empty list means no available planes. */
  readonly planes?: readonly ImagingPlane[];
  readonly stage?: XYZ | null;
  requestViewport?(plane: ImagingPlane, box: ImageBounds | null): void;
}

export type Layout = 'overlay' | 'split';
export type Columns = 'auto' | 1 | 2 | 3 | 4;

export function pixelPlane(images: Images): ImagingPlane {
  const pictures: ImagingPlane['pictures'] = {};
  for (const id of images.channels.keys()) {
    const image = images.get(id);
    const frame = image.overview ?? image.detail;
    if (!frame) continue;
    pictures[id] = {
      corner: [0, 0],
      width: [frame.width / frame.region.width, 0],
      height: [0, frame.height / frame.region.height]
    };
  }
  return { right: { x: 1, y: 0, z: 0 }, down: { x: 0, y: 1, z: 0 }, pictures };
}

export function pictureAtStage(source: Source, plane: ImagingPlane, camera: string) {
  const picture = plane.pictures[camera];
  const image = source.images.get(camera);
  if (image.channel?.active !== false) return picture;
  const taken = image.overview?.position ?? image.detail?.position;
  return taken && source.stage ? imageAtStage(plane, picture, taken, source.stage) : picture;
}

/** Freeze the selection before the cursor, stage, or channels change. */
export interface MenuTarget {
  readonly point: PlanePoint;
  readonly position: XYZ | null;
  readonly images: readonly Pick<Image, 'id' | 'label'>[];
}

export function menuTarget(
  source: Source,
  plane: ImagingPlane,
  cameras: readonly string[],
  point: PlanePoint
): MenuTarget {
  const images = [];
  for (const id of cameras) {
    const image = source.images.get(id);
    if (!image.available) continue;
    // Invert the signed camera edges, as in the live shader. A detail crop can be the only available frame.
    const {
      corner,
      width: [a, b],
      height: [c, d]
    } = pictureAtStage(source, plane, id);
    const det = a * d - b * c;
    if (!det) continue;
    const x = point[0] - corner[0];
    const y = point[1] - corner[1];
    const u = (x * d - y * c) / det;
    const v = (a * y - b * x) / det;
    if (
      [image.overview, image.detail].some((frame) => {
        if (!frame) return false;
        const { left, top, width, height } = frame.region;
        return u >= left && u < left + width && v >= top && v < top + height;
      })
    )
      images.push({ id, label: image.label });
  }
  return {
    point,
    position: source.planes && source.stage ? specimenPosition(plane, point, source.stage) : null,
    images
  };
}

/** Split hides stopped cameras only when a camera on this plane is active. */
export function cameraIds(geometry: ImagingPlane, images: Images, layout: Layout) {
  const channels = images.channels;
  const ids = [...channels.keys()].filter((id) => Object.hasOwn(geometry.pictures, id));
  if (layout === 'overlay') return ids;
  const active = ids.filter((id) => channels.get(id)?.active);
  return active.length ? active : ids;
}

/** A feed revision can replace every object without changing any calibration. */
export function geometryKey(plane: ImagingPlane) {
  const { right, down, pictures } = plane;
  return JSON.stringify([
    right.x,
    right.y,
    right.z,
    down.x,
    down.y,
    down.z,
    Object.keys(pictures)
      .sort()
      .map((id) => {
        const { corner, width, height } = pictures[id];
        return [id, corner, width, height];
      })
  ]);
}

/** Maximize the smallest fitted picture. Prefer fewer rows within 4% of the best fit. */
export function autoColumns(aspects: number[], width: number, height: number): number {
  if (aspects.length <= 1 || width <= 0 || height <= 0) return 1;
  const choices = aspects.map((_, index) => {
    const columns = index + 1;
    const rows = Math.ceil(aspects.length / columns);
    const [w, h] = [width / columns, height / rows];
    return { columns, rows, size: Math.min(...aspects.map((aspect) => Math.min(w, h * aspect))) };
  });
  const best = Math.max(...choices.map((choice) => choice.size));
  return choices.filter((choice) => choice.size >= best * 0.96).toSorted((a, b) => a.rows - b.rows)[0].columns;
}

// The producer can supply one detail layer per camera. Zoomed readers share its footprint.
const requests = new WeakMap<Source, WeakMap<ImagingPlane, Map<symbol, ImageBounds>>>();

/** Each viewer reports its crop here and releases it with null on fit or unmount. */
export function viewportRequest(source: Source, plane: ImagingPlane) {
  const id = Symbol();
  let planes = requests.get(source);
  if (!planes) requests.set(source, (planes = new WeakMap()));
  let boxes = planes.get(plane);
  if (!boxes) planes.set(plane, (boxes = new Map()));
  return (box: ImageBounds | null) => {
    if (box) boxes.set(id, box);
    else if (!boxes.delete(id)) return;
    source.requestViewport?.(plane, unionBounds(boxes.values()));
  };
}
