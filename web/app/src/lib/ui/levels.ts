import type { AcquisitionStatus, FrameCoverage, LocationStatus, VisitStatus } from '$lib/api/generated';
import type { Issue } from '@voxel/kit/failures';
import { CircleAlert, OctagonX, TriangleAlert } from '@voxel/kit/icons';

/** The icon of each issue level: a stop sign for fatal, which refuses the open; a circle for an error, which refuses
 * a start; a triangle for a warning, which refuses nothing. Fatal and error share the danger color. */
export const LEVEL_ICONS = { fatal: OctagonX, error: CircleAlert, warning: TriangleAlert } satisfies Record<
  Issue['level'],
  unknown
>;

/** The color of each acquisition, volume, image and file status, as a text color: its word takes it, and its dot or
 * bar fills with it (`bg-current`). */
export const STATUS_TONES: Readonly<Record<string, string>> = {
  pending: 'text-fg-faint',
  preparing: 'text-fg-faint',
  running: 'text-accent-fg',
  collecting: 'text-accent-fg',
  writing: 'text-accent-fg',
  completed: 'text-success-fg',
  available: 'text-success-fg',
  gaps: 'text-warning-fg',
  partial: 'text-warning-fg',
  interrupted: 'text-warning-fg',
  failed: 'text-danger-fg',
  cancelled: 'text-fg-faint',
  skipped: 'text-fg-faint'
} satisfies Record<AcquisitionStatus | VisitStatus | FrameCoverage | LocationStatus, string>;
