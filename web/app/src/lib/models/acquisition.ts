import type {
  Acquisition,
  AcquisitionDetail,
  AcquisitionReport,
  AcquisitionSummary,
  AcquisitionTask,
  Failure,
  FrameRange,
  ImageFile,
  ImageLocation,
  SampleChoice,
  Visit,
  VisitReport
} from '$lib/api/generated';
import type { StorageSpec } from '$lib/models/instrument/state';

/** TopicModel omits null fields and splits ordered visits into numeric topic keys.
 * Only publish a complete pairing. Never compact sparse rows into new visit numbers. */
export function feedAcquisition(record: Acquisition | undefined, report: AcquisitionReport | undefined) {
  if (!record?.instrument_state?.metadata_schema || !record.visits || !report?.visits) return;
  const size = Object.keys(record.visits).length;
  if (!size || Object.keys(report.visits).length !== size) return;
  const visits: Visit[] = [];
  for (let i = 0; i < size; i++) {
    const visit = record.visits[i];
    const state = report.visits[i];
    if (!visit?.channels || !state?.images) return;
    for (const cameras of Object.values(visit.channels)) {
      if (Object.keys(cameras).some((camera) => !state.images[camera])) return;
    }
    visits.push({
      ...visit,
      started_at: visit.started_at ?? null,
      ended_at: visit.ended_at ?? null,
      result: visit.result ?? null
    });
  }
  return {
    acquisition: {
      ...record,
      name: record.name ?? null,
      result: record.result ?? null,
      started_at: record.started_at ?? null,
      ended_at: record.ended_at ?? null,
      interruption_detected_at: record.interruption_detected_at ?? null,
      record_root: record.record_root ?? null,
      visits
    },
    report: { ...report, visits: Object.values(report.visits) }
  };
}

// A lab-specific instrument can record a scan even when its target is unknown to this client.
export function scanAxisOf({ instrument_config: { scan } }: Acquisition) {
  return scan && typeof scan === 'object' && 'axis' in scan && typeof scan.axis === 'string' ? scan.axis : undefined;
}

export function droppedFrameCount(ranges: readonly FrameRange[]) {
  return ranges.reduce((total, r) => total + r.last - r.first + 1, 0);
}

/** The configured target can be known before any image has a recorded path. */
export function remoteTargetOf({ instrument_state }: Pick<Acquisition, 'instrument_state'>) {
  return (instrument_state.storage as StorageSpec | undefined)?.remote;
}

function folderPath(root: ImageLocation) {
  return root.kind === 'local' ? `${root.host}:${root.path}` : `${root.store}/${root.bucket}/${root.key}`;
}

/** File roots are indices into the original acquisition, including roots without images. */
export function recordedFolders({ roots, visits }: Pick<Acquisition, 'roots' | 'visits'>) {
  const counts = roots.map(() => 0);
  for (const visit of visits) {
    for (const cameras of Object.values(visit.channels)) {
      for (const { file } of Object.values(cameras)) {
        if (!file || roots[file.root].role === 'staging') continue;
        counts[file.root]++;
      }
    }
  }

  return roots.flatMap((root, key) => (counts[key] ? [{ key, root, path: folderPath(root), count: counts[key] }] : []));
}

export function imageCounts(rows: readonly AcquisitionImage[]) {
  const counts = new Map<number, number>();
  for (const { image } of rows) {
    const { file } = image;
    if (file) counts.set(file.root, (counts.get(file.root) ?? 0) + 1);
  }
  return counts;
}

export function imagePath(folder: { key: number; path: string } | undefined, file: ImageFile | null) {
  return folder && file?.root === folder.key ? folder.path + '/' + file.path : undefined;
}

/** The visit number is scoped to this acquisition. Keep camera identity even at coincident positions. */
export function volumeOf(visit: Visit, report: VisitReport, index: number) {
  // The report's conservative progress can compare two different cameras. For the
  // Frames column, count actual exposures across all images of this visit.
  const frames = { collected: 0, planned: 0 };
  const images = Object.entries(visit.channels).flatMap(([channel, cameras]) =>
    Object.entries(cameras).map(([camera, image]) => {
      frames.collected += image.frames_collected;
      frames.planned += image.transform.shape[0];
      return { channel, camera, image, report: report.images[camera] };
    })
  );
  return { index, visit, report, images, frames };
}

export type Volume = ReturnType<typeof volumeOf>;
export type AcquisitionImage = Volume['images'][number];

/** Preserve acquisition order even when tasks and profiles recur. */
export function indexVisits(visits: readonly Pick<Visit, 'task' | 'profile'>[]) {
  const byProfile = new Map<string, number[]>();
  const tasks = new Set<string>();
  visits.forEach(({ profile, task }, index) => {
    const indices = byProfile.get(profile);
    if (indices) indices.push(index);
    else byProfile.set(profile, [index]);
    tasks.add(task);
  });
  return { byProfile, tasks };
}

/** The recorder resolves cancellations between visits and tasks without any visits. */
export function taskSummaries(tasks: AcquisitionTask[], visits: readonly Pick<Visit, 'result'>[]) {
  return tasks.map((task) => ({
    ...task,
    completed: task.visits.filter((index) => visits[index].result === 'completed').length,
    total: task.visits.length
  }));
}

export type TaskSummary = ReturnType<typeof taskSummaries>[number];

export function samplesOf(tasks: readonly Pick<AcquisitionTask, 'sample' | 'started_at'>[]) {
  const samples = new Map<string, SampleChoice>();
  for (const { sample, started_at } of tasks) {
    if (started_at && sample && !samples.has(sample.id)) samples.set(sample.id, sample);
  }
  return [...samples.values()];
}

export function progressOf({ acquisition, report }: Pick<AcquisitionDetail, 'acquisition' | 'report'>) {
  return {
    status: report.status,
    started_at: acquisition.started_at,
    visits: acquisition.visits.length,
    completed: acquisition.visits.filter((visit) => visit.result === 'completed').length
  };
}

export function imageProgress({ visits }: AcquisitionDetail['report']) {
  let completed = 0;
  let total = 0;
  for (const visit of visits) {
    for (const image of Object.values(visit.images)) {
      total++;
      if (image.coverage === 'completed') completed++;
    }
  }
  return { total, completed };
}

export const isLive = (item: Pick<AcquisitionSummary, 'status'>): boolean =>
  item.status === 'preparing' || item.status === 'running';

/** Estimate from the mean elapsed time per completed visit. */
export function estimatedEnd(progress: ReturnType<typeof progressOf>, now: Date): Date | null {
  const { started_at, completed, visits } = progress;
  if (!isLive(progress) || !started_at || completed === 0 || completed >= visits) return null;
  const start = Date.parse(started_at);
  return new Date(start + ((now.getTime() - start) * visits) / completed);
}

type IssueGroup = {
  message: string;
  level: Failure['level'];
  diagnostics: { issue: Failure; volume?: number }[];
  volumes: Set<number>;
};

/** Match repeated run and visit failures without losing their separate codes or diagnostics. */
export function issuesOf(run: { failures: Failure[]; visits: Pick<Visit, 'failures'>[] }) {
  const issues = new Map<string, IssueGroup>();
  function add(issue: Failure, volume?: number) {
    const key = issue.level + ':' + issue.msg;
    let entry = issues.get(key);
    if (!entry) {
      entry = { message: issue.msg, level: issue.level, diagnostics: [], volumes: new Set() };
      issues.set(key, entry);
    }
    entry.diagnostics.push({ issue, volume });
    if (volume !== undefined) entry.volumes.add(volume);
  }
  run.visits.forEach((visit, i) => visit.failures.forEach((issue) => add(issue, i)));
  run.failures.forEach((issue) => add(issue));
  return [...issues.values()];
}
