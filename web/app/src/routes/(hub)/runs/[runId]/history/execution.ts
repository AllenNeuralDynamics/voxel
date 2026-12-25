import type { Acquisition, Visit } from '$lib/api/generated';
import type { TaskSummary } from '$lib/models/acquisition';

type Event =
  | { at: string; kind: 'started' | 'ended' | 'detected' }
  | { at: string; kind: 'task'; row: TaskSummary }
  | { at: string; kind: 'failure'; volume: number };

type RecordTimes = Pick<Acquisition, 'started_at' | 'ended_at' | 'interruption_detected_at'> & {
  visits: readonly Pick<Visit, 'ended_at' | 'result'>[];
};

/** Task spans can overlap. Keep volume numbers in acquisition order, even when times sort differently. */
export function execution(run: RecordTimes, tasks: TaskSummary[]) {
  const events: Event[] = [];
  if (run.started_at) events.push({ at: run.started_at, kind: 'started' });
  for (const row of tasks) {
    if (row.started_at) events.push({ at: row.started_at, kind: 'task', row });
  }
  run.visits.forEach((visit, volume) => {
    if (visit.result === 'failed' && visit.ended_at) events.push({ at: visit.ended_at, kind: 'failure', volume });
  });
  if (run.ended_at) events.push({ at: run.ended_at, kind: 'ended' });
  else if (run.interruption_detected_at) events.push({ at: run.interruption_detected_at, kind: 'detected' });
  return events.sort((a, b) => Date.parse(a.at) - Date.parse(b.at));
}
