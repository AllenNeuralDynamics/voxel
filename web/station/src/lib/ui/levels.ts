import type { AcquisitionStatus, ImageStatus, LocationStatus, VisitStatus } from '$lib/core/records';
import type { Issue } from '@voxel/kit/failures';
import { CircleAlert, OctagonX, TriangleAlert } from '@voxel/kit/icons';

/** The icon of each issue level: a stop sign for fatal, which refuses the open; a circle for an error, which refuses
 * a start; a triangle for a warning, which refuses nothing. Fatal and error share the danger color. */
export const LEVEL_ICONS = { fatal: OctagonX, error: CircleAlert, warning: TriangleAlert } satisfies Record<
  Issue['level'],
  unknown
>;

/** The dot color of each acquisition, volume, image and file status. */
export const STATUS_TONES: Readonly<Record<string, string>> = {
  pending: 'bg-fg-faint',
  preparing: 'bg-fg-faint',
  running: 'bg-accent-fg',
  collecting: 'bg-accent-fg',
  writing: 'bg-accent-fg',
  completed: 'bg-success-fg',
  available: 'bg-success-fg',
  gaps: 'bg-warning-fg',
  partial: 'bg-warning-fg',
  interrupted: 'bg-warning-fg',
  failed: 'bg-danger-fg',
  cancelled: 'bg-fg-faint',
  skipped: 'bg-fg-faint'
} satisfies Record<AcquisitionStatus | VisitStatus | ImageStatus | LocationStatus, string>;
