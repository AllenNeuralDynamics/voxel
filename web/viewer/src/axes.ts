// The standard view of each stage plane has its named axes pointing right and up.
export const stageAxes = [
  { name: 'X', plane: 'YZ', vector: [1, 0, 0], positive: true },
  { name: 'Y', plane: 'XZ', vector: [0, 1, 0], positive: false },
  { name: 'Z', plane: 'XY', vector: [0, 0, 1], positive: true }
] as const;

type Axis = (typeof stageAxes)[number];
export type Plane = Axis['plane'];
export type Face = `${'+' | '-'}${Axis['name']}`;

export function faceOf(axis: Axis, positive: boolean): Face {
  return ((positive ? '+' : '-') + axis.name) as Face;
}
