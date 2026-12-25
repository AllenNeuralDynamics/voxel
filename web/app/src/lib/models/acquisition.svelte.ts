import type { AcquisitionDetail } from '$lib/api/generated';

import {
  imageProgress,
  indexVisits,
  issuesOf,
  progressOf,
  recordedFolders,
  samplesOf,
  scanAxisOf,
  taskSummaries,
  volumeOf
} from './acquisition';
import { recordedInstrument } from './instrument/factory';

/** One revision of a saved acquisition. Compute only the parts a consumer reads. */
export class Acquisition {
  readonly record: AcquisitionDetail['acquisition'];
  readonly report: AcquisitionDetail['report'];
  readonly instrumentName: string | null;
  readonly taskSummaries;

  constructor(
    detail: Pick<AcquisitionDetail, 'acquisition' | 'report'> &
      Partial<Pick<AcquisitionDetail, 'tasks' | 'instrument_name'>>
  ) {
    this.record = detail.acquisition;
    this.report = detail.report;
    this.instrumentName = detail.instrument_name ?? null;
    this.taskSummaries = $derived(taskSummaries(detail.tasks ?? [], this.record.visits));
    this.progress = $derived(progressOf(detail));
    this.volumes = $derived(
      this.record.visits.map((visit, index) => volumeOf(visit, this.report.visits[index], index))
    );
  }

  readonly progress;
  readonly volumes;
  readonly images = $derived.by(() => imageProgress(this.report));
  readonly issues = $derived.by(() => issuesOf(this.record));
  readonly storage = $derived.by(() => recordedFolders(this.record));
  readonly instrument = $derived.by(() => recordedInstrument(this.record));
  readonly plan = $derived(this.instrument.state.get('plan') ?? []);
  readonly samples = $derived.by(() => samplesOf(this.taskSummaries));
  readonly metadata = $derived(this.instrument.metadataType);
  readonly scanAxis = $derived.by(() => scanAxisOf(this.record));

  readonly #index = $derived.by(() => indexVisits(this.record.visits));
  readonly tasks = $derived([...new Set([...this.#index.tasks, ...this.plan.map((task) => task.id)])]);
  readonly profiles = $derived.by(() => {
    const ids = new Set([...this.#index.byProfile.keys(), ...this.instrument.state.profileIds]);
    return new Map(
      [...ids].flatMap((id) => {
        const profile = this.instrument.state.profile(id);
        return profile ? [[id, { profile, volumes: this.#index.byProfile.get(id) ?? [] }] as const] : [];
      })
    );
  });
}
