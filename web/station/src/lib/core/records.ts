import type { Issue } from '@voxel/kit/failures';

import type { ImageTransform } from './station.svelte';
import type { StorageSpec } from './types';

export type AcquisitionStatus = 'preparing' | 'running' | 'completed' | 'failed' | 'cancelled' | 'interrupted';
export type VisitStatus = 'pending' | 'running' | 'completed' | 'failed' | 'cancelled' | 'interrupted' | 'skipped';
export type ImageStatus = 'pending' | 'collecting' | 'completed' | 'gaps' | 'partial' | 'failed' | 'skipped';
export type LocationStatus = 'writing' | 'available' | 'failed';

/** 1 page of a list. `next_cursor` is null at the end. */
export interface Page<T> {
  items: T[];
  next_cursor: string | null;
}

/** What a list of acquisitions shows of 1 acquisition. */
export interface AcquisitionSummary {
  id: string;
  revision: number;
  instrument: string;
  status: AcquisitionStatus;
  created_at: string;
  operator?: string;
  tasks?: string[];
  visits?: number;
  completed?: number;
}

/** A filter left out matches every acquisition. The times are ISO 8601. */
export interface AcquisitionQuery {
  instrument?: string;
  status?: AcquisitionStatus;
  created_from?: string;
  created_to?: string;
  limit?: number;
  cursor?: string;
}

/** 1 place where an image is: a path on a computer, or a key in an object store. */
export type ImageLocation = { role: string; host: string; status?: LocationStatus } & (
  | { kind: 'local'; path: string }
  | { kind: 'object'; store: string; bucket: string; key: string }
);

export interface ImageRecord {
  format: string;
  transform: ImageTransform;
  locations: ImageLocation[];
  frames_collected: number;
  dropped: { start: number; count: number }[];
  closed_at: string | null;
  status?: ImageStatus;
}

/** `progress` is the frames done and planned, for the camera furthest behind. */
export interface VisitRecord {
  task: string;
  profile: string;
  /** Its task's folder inside the run's folder. */
  folder: string;
  started_at: string | null;
  ended_at: string | null;
  result: string | null;
  failures: Issue[];
  channels: Record<string, Record<string, ImageRecord>>;
  status?: VisitStatus;
  progress?: [done: number, planned: number];
}

/** The record of 1 acquisition, as `acquisition.json` holds it. A record saved before statuses were stored has none
 * on its visits and images. */
export interface AcquisitionRecord {
  schema: string;
  id: string;
  revision: number;
  /** Who started it: an id, `local:<name>` or `lab:<name>` until people log in, and the name a person reads. */
  operator: { id: string; name: string };
  host: string;
  created_at: string;
  started_at: string | null;
  ended_at: string | null;
  result: string | null;
  failures: Issue[];
  name?: string | null;
  storage: StorageSpec;
  /** The run's own folder under the storage root. */
  folder: string;
  instrument_config: Record<string, unknown>;
  instrument_state: Record<string, unknown>;
  visits: VisitRecord[];
  status: AcquisitionStatus;
}

export const statusOf = (visit: VisitRecord): string =>
  visit.status ?? visit.result ?? (visit.started_at ? 'running' : 'pending');
export const whereOf = (location: ImageLocation): string =>
  location.kind === 'local'
    ? `${location.host}:${location.path}`
    : `${location.store}/${location.bucket}/${location.key}`;
export const imagesOf = (visit: VisitRecord) =>
  Object.entries(visit.channels).flatMap(([channel, cameras]) =>
    Object.entries(cameras).map(([camera, image]) => ({ channel, camera, image }))
  );
/** The run's folder: in the remote store, or else on each computer that wrote images. */
export const folderOf = (record: AcquisitionRecord): string => {
  const remote = record.storage.remote;
  return remote ? `${remote.store}/${remote.root}/${record.folder}` : record.folder;
};
