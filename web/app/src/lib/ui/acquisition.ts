import type { Acquisition, FrameRange, Image, ImageReport } from '$lib/api/generated';
import type { OutlineKind } from '$lib/models/instrument/plan';

import {
  droppedFrameCount,
  imageCounts,
  type AcquisitionImage,
  type Volume,
  type recordedFolders,
  remoteTargetOf
} from '../models/acquisition.ts';

/** Qualify the execution result without rewriting it as an image outcome. */
export function describeVolume({ report, images, frames }: Volume) {
  const issues = new Set<string>();
  for (const { image, report: state } of images) {
    if (state.coverage === 'gaps') issues.add('frame gaps');
    if (state.coverage === 'failed' && report.status === 'completed') issues.add('missing frames');
    if (state.coverage === 'partial') issues.add('partial coverage');
    if (image.file && state.storage === 'failed') issues.add('write failed');
  }
  const status =
    report.status === 'running' ? `running, ${frames.collected} / ${frames.planned} frames` : report.status;
  return { label: [status, ...issues].join(', '), warning: report.status === 'completed' && issues.size > 0 };
}

export const OUTLINE_LABELS: Record<OutlineKind, string> = {
  bounding_box: 'Bounding box',
  convex_hull: 'Convex hull',
  explicit_points: 'Points'
};

function droppedFrames(ranges: readonly FrameRange[]) {
  return {
    count: droppedFrameCount(ranges),
    indices: ranges.map(({ first, last }) => (first === last ? String(first) : first + '–' + last)).join(', ')
  };
}

export function imageDetails(image: Image, status: ImageReport) {
  const dropped = droppedFrames(image.dropped);
  // A camera that never opened its writer also has an unclosed file status.
  const file = image.file
    ? { available: 'Saved', writing: 'Writing', failed: 'Write failed' }[status.storage]
    : undefined;
  return { file, dropped };
}

export function storageFacts(run: Pick<Acquisition, 'folder' | 'instrument_state'>) {
  const remote = remoteTargetOf(run);
  const rows: [string, string][] = [
    ['Run folder', run.folder || '–'],
    ['Destination', remote?.store ?? 'Local']
  ];
  if (remote) rows.push(['Root', remote.root || '–'], ['Local staging', remote.stage ? 'Yes' : 'No']);
  return rows;
}

/** The folder list follows the record. Only the picker uses alphabetical order and shortened names. */
export function describeStorage(data: ReturnType<typeof recordedFolders>) {
  const folders = data.map(({ key, root, path, count }) => ({
    key,
    count,
    path,
    root,
    role: root.role,
    name: root.kind === 'local' ? root.host : root.store,
    fullName: root.kind === 'local' ? root.host : root.store + '/' + root.bucket
  }));

  const storage = folders
    .map(({ key, name, fullName, path, role, root }) => {
      const ambiguous = folders.some((other) => other.key !== key && other.name === name);
      const label = ambiguous ? fullName : name;
      const displayPath = root.kind === 'local' ? root.path : ambiguous ? root.key : root.bucket + '/' + root.key;
      const duplicate = folders.some((other) => other.key !== key && other.fullName === fullName);
      return { key, name: fullName, role, label: duplicate ? path : label, path, displayPath };
    })
    .sort((a, b) => a.name.localeCompare(b.name));
  return { folders, storage };
}

type Storage = ReturnType<typeof describeStorage>['storage'][number];

export function volumeStorage(stores: Storage[], rows: readonly AcquisitionImage[], preferred?: number) {
  const counts = imageCounts(rows);
  // Keep an explicit choice even if none of this volume's images were written there.
  const selected = stores.find((s) => s.key === preferred) ?? stores.find((s) => counts.has(s.key)) ?? stores[0];
  return { selected, counts };
}

export function runTitle(item: Pick<Acquisition, 'name' | 'folder' | 'id'>) {
  return item.name || item.folder.split('/').pop() || item.id;
}

/** Keep the date visible even on a run that started today. Show both dates across midnight. */
export function interval(
  item: Pick<Acquisition, 'created_at' | 'started_at' | 'ended_at'>,
  now: Date,
  estimate: Date | null
) {
  const start = item.started_at && new Date(item.started_at);
  const end = item.ended_at ? new Date(item.ended_at) : estimate;
  const seconds = start && end && !estimate && end.getTime() - start.getTime() < 60_000;
  const format = (date: Date, day = true) =>
    date.toLocaleString([], {
      year: day && date.getFullYear() !== now.getFullYear() ? 'numeric' : undefined,
      month: day ? 'short' : undefined,
      day: day ? 'numeric' : undefined,
      hour: '2-digit',
      minute: '2-digit',
      second: seconds ? '2-digit' : undefined,
      hourCycle: 'h23'
    });
  if (!start) return end ? 'Ended ' + format(end) : 'Created ' + format(new Date(item.created_at));
  if (!end) return 'Started ' + format(start);
  return format(start) + (estimate ? ' – ~' : ' – ') + format(end, start.toDateString() !== end.toDateString());
}
