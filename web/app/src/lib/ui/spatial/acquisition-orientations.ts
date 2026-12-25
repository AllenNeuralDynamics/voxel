import type { Box, Scene } from '@voxel/viewer';

type Direction = Scene.CustomOrientation['eye'];

const stage: Direction[] = [
  [1, 0, 0],
  [0, 1, 0],
  [0, 0, 1]
];
const samePlane = Math.cos(Math.PI / 180);

function dot(a: Direction, b: Direction) {
  return a[0] * b[0] + a[1] * b[1] + a[2] * b[2];
}

function cross([x, y, z]: Direction, [a, b, c]: Direction): Direction {
  return [y * c - z * b, z * a - x * c, x * b - y * a];
}

function unit([x, y, z]: Direction): Direction | undefined {
  const length = Math.hypot(x, y, z);
  if (!Number.isFinite(length) || length < 1e-10) return;
  return [x / length, y / length, z / length];
}

function project(vector: Direction, normal: Direction): Direction {
  const [x, y, z] = vector;
  const d = dot(vector, normal);
  return [x - d * normal[0], y - d * normal[1], z - d * normal[2]];
}

// Match Station Live's _screen_axes in src/vxl/instrument/live.py.
// The strongest two stage axes set right and down in X, Y, Z order, even
// for cameras looking through a mirror or mounted at different rotations.
function imagePlane(normal: Direction) {
  const flat = stage.map((axis, index) => {
    const vector = project(axis, normal);
    return { index, vector, length: Math.round(Math.hypot(...vector) * 1e6) };
  });
  const [first, second] = flat
    .sort((a, b) => b.length - a.length)
    .slice(0, 2)
    .sort((a, b) => a.index - b.index);
  const right = unit(first.vector)!;
  const [x, y, z] = unit(project(second.vector, right))!;
  const up: Direction = [-x, -y, -z];
  return { eye: cross(right, up), up };
}

// Look along the detector, with successive frames extending to the right.
// Oblique sweeps reveal their in-plane displacement vertically. A reverse
// pass through the same stack must not turn the view upside down.
function scanProfile(normal: Direction, sweep: Direction, fallbackUp: Direction) {
  const dominant = sweep.reduce((a, b) => (Math.abs(a) >= Math.abs(b) ? a : b));
  const [x, y, z] = sweep;
  const scan: Direction = dominant < 0 ? [-x, -y, -z] : sweep;
  const right: Direction = dot(scan, normal) < 0 ? [-normal[0], -normal[1], -normal[2]] : normal;
  const up = unit(project(scan, right)) ?? fallbackUp;
  return { eye: cross(right, up), up };
}

/** Footprints keep the transform's signed frame, row and column edges. */
export function acquisitionOrientations(boxes: readonly Box[]): Scene.Orientation[] {
  const planes: { normal: Direction; sweep?: Direction }[] = [];
  for (const box of boxes) {
    const [frames, rows, columns] = box.edges;
    const normal = unit(cross(columns, rows));
    if (!normal) continue;
    let plane = planes.find((p) => Math.abs(dot(p.normal, normal)) > samePlane);
    if (!plane) {
      plane = { normal };
      planes.push(plane);
    }
    plane.sweep ??= unit(frames);
  }
  // From +X the oblique detector is almost edge-on. View the strips from
  // the opposite end so their tilted end faces are visible in Overview.
  // Anchor every physical grid at specimen zero. Neither selection nor the order of tiles
  // should shift the reference plane's origin.
  const origin: Direction = [0, 0, 0];
  const orientations: Scene.Orientation[] = [
    { id: 'overview', label: 'Overview', eye: [-0.85, -1.35, 1], up: [0, 0, 1] }
  ];
  planes.forEach(({ normal, sweep }, index) => {
    const suffix = planes.length > 1 ? ' ' + (index + 1) : '';
    const image = imagePlane(normal);
    orientations.push({ id: 'image-' + index, label: 'Image plane' + suffix, origin, ...image });
    if (sweep)
      orientations.push({
        id: 'profile-' + index,
        label: 'Scan profile' + suffix,
        origin,
        ...scanProfile(normal, sweep, image.up)
      });
  });
  return [...orientations, 'XY', 'XZ', 'YZ'];
}
