export const SPATIAL_UNIT_IDS = ['mm', 'um'] as const;
export type SpatialUnitId = (typeof SPATIAL_UNIT_IDS)[number];
export type SpatialUnit = ReturnType<typeof unit>;

const UM_PER_MM = 1000;

/** Coordinates and NumberBox steps stay in µm. Only the displayed values change units. */
function unit(label: string, scale: number, decimals: number) {
  return {
    label,
    input: { displayScale: scale, decimals, step: 1, bigStep: 100 },
    format: (um: number) => (um / scale).toFixed(decimals)
  };
}

export const SPATIAL_UNITS: Record<SpatialUnitId, SpatialUnit> = {
  mm: unit('mm', UM_PER_MM, 3),
  um: unit('µm', 1, 1)
};
