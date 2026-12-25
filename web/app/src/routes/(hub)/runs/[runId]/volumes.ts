import type { AcquisitionSummary, FrameCoverage, Visit, VisitStatus } from '$lib/api/generated';

import type { Volume } from '../../../../lib/models/acquisition.ts';

export type Choice = { kind: 'task'; task: string } | { kind: 'volume'; index: number };

export type Outcome = FrameCoverage | VisitStatus | 'write failed' | 'writing';

export type VolumeFilter = { tasks: readonly string[]; statuses: readonly Outcome[] };
export const unfiltered: VolumeFilter = { tasks: [], statuses: [] };
export const presets: { label: string; statuses: readonly Outcome[] }[] = [
  { label: 'All volumes', statuses: [] },
  { label: 'Needs review', statuses: ['failed', 'partial', 'gaps', 'write failed', 'interrupted'] },
  { label: 'In progress', statuses: ['collecting', 'writing', 'running'] }
];

function matches(values: Outcome[], statuses: readonly Outcome[]) {
  return !statuses.length || values.some((value) => statuses.includes(value));
}

// A completed visit can still contain a partial image or a failed write. Keep the
// individual outcomes searchable, but only count the visit once for each status.
function volumeOutcomes(volume: Volume): Outcome[] {
  const states = new Set<Outcome>([volume.report.status]);
  for (const { image, report } of volume.images) {
    // Completed refers to the visit. A complete image can still fail to save.
    if (report.coverage !== 'completed') states.add(report.coverage);
    if (!image.file) continue;
    if (report.storage === 'failed') states.add('write failed');
    if (report.storage === 'writing') states.add('writing');
  }
  return [...states];
}

function countsOf(volumes: Volume[], tasks: readonly string[]) {
  const counts = new Map<Outcome, number>();
  const presetCounts = new Map<string, number>();
  const scope = new Set(tasks);
  for (const volume of volumes) {
    const values = volumeOutcomes(volume);
    const included = !scope.size || scope.has(volume.visit.task);
    for (const value of values) counts.set(value, (counts.get(value) ?? 0) + Number(included));
    if (!included) continue;
    for (const { label, statuses } of presets) {
      if (matches(values, statuses)) presetCounts.set(label, (presetCounts.get(label) ?? 0) + 1);
    }
  }
  return { counts, presetCounts };
}

function groupsOf(tasks: string[], volumes: Volume[], statuses: readonly Outcome[]) {
  const groups = new Map(tasks.map((task) => [task, [] as Volume[]]));
  for (const volume of volumes) {
    if (!statuses.length || matches(volumeOutcomes(volume), statuses)) groups.get(volume.visit.task)?.push(volume);
  }
  return Array.from(groups, ([task, volumes]) => ({ task, volumes })).filter(
    (group) => !statuses.length || group.volumes.length
  );
}

export type TaskGroup = ReturnType<typeof groupsOf>[number];

/** Each menu counts matches for the other menu, so additional choices remain discoverable. */
export function filterVolumes(tasks: string[], volumes: Volume[], filter: VolumeFilter) {
  const byStatus = groupsOf(tasks, volumes, filter.statuses);
  const taskCounts = new Map(tasks.map((task) => [task, 0]));
  for (const group of byStatus) taskCounts.set(group.task, group.volumes.length);
  const scope = new Set(filter.tasks);
  const groups = scope.size ? byStatus.filter((group) => scope.has(group.task)) : byStatus;
  const matching = new Set(groups.flatMap((group) => group.volumes.map((volume) => volume.index)));
  // A task can recur later in the run. The sequence always moves in acquisition order.
  const order = volumes.filter((v) => matching.has(v.index)).map((v) => v.index);
  return { filter, groups, taskCounts, matching, order, ...countsOf(volumes, filter.tasks) };
}

export function selectionOf(groups: TaskGroup[], choice?: Choice) {
  const volumes = groups.flatMap((group) => group.volumes);

  const task = choice?.kind === 'task' ? groups.find((group) => group.task === choice.task) : undefined;
  const picked = choice?.kind === 'volume' ? volumes.find((volume) => volume.index === choice.index) : undefined;
  const volume = task
    ? undefined
    : (picked ??
      volumes.find((volume) => volume.report.status === 'running') ??
      volumes.find((volume) => ['failed', 'interrupted'].includes(volume.report.status)) ??
      volumes[0]);
  const group = task ?? groups.find((group) => group.task === volume?.visit.task) ?? groups[0];
  const kind: Choice['kind'] = volume ? 'volume' : 'task';
  const highlighted = new Set(volume ? [volume.index] : group?.volumes.map((v) => v.index));
  return { group, volume, kind, highlighted };
}

type Selection = ReturnType<typeof selectionOf>;

export function stepVolume(order: number[], selected: Selection, direction: -1 | 1) {
  if (!selected.volume) {
    const members = selected.group?.volumes;
    return members?.length ? members.at(direction === 1 ? 0 : -1)?.index : order.at(direction === 1 ? 0 : -1);
  }
  const at = order.indexOf(selected.volume.index);
  return at < 0 ? undefined : order[at + direction];
}

export function navigate(groups: TaskGroup[], from: Selection, key: string): Choice | undefined {
  const { group, volume } = from;
  if (!group) return;
  function next<T>(items: T[], item: T) {
    if (key === 'Home') return items[0];
    if (key === 'End') return items.at(-1);
    if (key === 'ArrowUp') return items[items.indexOf(item) - 1];
    if (key === 'ArrowDown') return items[items.indexOf(item) + 1];
  }
  if (!volume) {
    if (key === 'ArrowRight' && group.volumes.length) return { kind: 'volume', index: group.volumes[0].index };
    const target = next(groups, group);
    return target && { kind: 'task', task: target.task };
  }
  if (key === 'ArrowLeft') return { kind: 'task', task: group.task };
  const target = next(
    groups.flatMap((g) => g.volumes),
    volume
  );
  return target && { kind: 'volume', index: target.index };
}

export function noImages(status: VisitStatus) {
  switch (status) {
    case 'pending':
      return 'Waiting for acquisition';
    case 'running':
      return 'No images recorded yet';
    case 'skipped':
      return 'Volume skipped';
    case 'interrupted':
      return 'Acquisition interrupted before any images were recorded';
    case 'cancelled':
      return 'Volume cancelled';
    default:
      return 'No images recorded';
  }
}

/** Say what the numerator measures even when the run failed, was cancelled or is still running. */
export function progressLabel({
  status,
  visits,
  completed
}: Pick<AcquisitionSummary, 'status' | 'completed' | 'visits'>) {
  const total = visits.toLocaleString() + (visits === 1 ? ' volume' : ' volumes');
  if (status === 'preparing') return total + ' planned';
  if (visits === 0) return 'No volumes';
  if (status === 'completed' && completed === visits) return total;
  return completed.toLocaleString() + ' of ' + total + ' completed';
}

/** Only coalesce like neighbours. Filtering never changes the positions or the extent of a task. */
export function volumeStrip(
  visits: Pick<Visit, 'task'>[],
  statuses: { status: VisitStatus }[],
  matching: ReadonlySet<number>
) {
  const spans: {
    start: number;
    count: number;
    status: VisitStatus;
    task: string;
    matched: boolean;
    boundary: boolean;
  }[] = [];
  visits.forEach(({ task }, index) => {
    const status = statuses[index].status;
    const matched = matching.has(index);
    const last = spans.at(-1);
    const boundary = index > 0 && visits[index - 1].task !== task;
    if (visits.length > 96 && last && !boundary && last.status === status && last.matched === matched) last.count++;
    else spans.push({ start: index, count: 1, status, task, matched, boundary });
  });
  return spans;
}

/** Pointer capture can take the pointer beyond the ends of the strip. */
export function sequenceIndex(fraction: number, length: number) {
  if (!length || !Number.isFinite(fraction)) return;
  return Math.max(0, Math.min(length - 1, Math.floor(fraction * length)));
}
