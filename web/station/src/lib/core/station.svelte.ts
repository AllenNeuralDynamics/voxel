import { untrack } from 'svelte';

import type { Issue } from '@voxel/kit/failures';

import { Client, type ClientOptions, type Unsub } from './client.svelte';
import { Instrument } from './instrument.svelte';
import type { AcquisitionQuery, AcquisitionRecord, AcquisitionSummary, ImageStatus, Page } from './records';
import { InstrumentSession } from './session.svelte';
import { SpimInstrument, SpimSession } from './spim.svelte';
import { Topics } from './topics.svelte';
import type {
  Experiment,
  InstrumentConfig,
  LogEntry,
  MetadataSchema,
  MetadataSchemaRef,
  MetadataType,
  Specimen,
  StorageSpec
} from './types';

export type RunResult = 'completed' | 'failed' | 'cancelled' | 'interrupted';

/** Where each pixel of an image sat, in specimen µm: pixel [frame, row, column] is at `origin` plus each index times
 * its step. */
export interface ImageTransform {
  origin: Record<'x' | 'y' | 'z', number>;
  steps: [Record<'x' | 'y' | 'z', number>, Record<'x' | 'y' | 'z', number>, Record<'x' | 'y' | 'z', number>];
  shape: [number, number, number];
}

/** 1 profile of 1 task at 1 place, with the image of each camera of each channel. */
export interface RunVisit {
  task: string;
  profile: string;
  result?: 'completed' | 'failed' | 'cancelled' | 'interrupted' | 'skipped' | null;
  channels: Record<string, Record<string, { transform: ImageTransform; status?: ImageStatus }>>;
  /** The frames done and planned, for the camera furthest behind. */
  progress?: [done: number, planned: number];
}

/** A run as the station's `acquisition.*` topics give it. */
export interface RunRecord {
  id: string;
  result?: RunResult;
  storage?: StorageSpec;
  folder?: string;
  visits: RunVisit[];
}

interface Kind {
  instrument: new (name: string, topics: Topics) => Instrument;
  session: new (client: Client, topics: Topics, base: string, id: string, instrument: never) => InstrumentSession;
}

/** Keyed by the config's `target`. */
const KINDS: Record<string, Kind> = {
  'vxl_spim.Microscope': { instrument: SpimInstrument, session: SpimSession }
};
const PLAIN: Kind = { instrument: Instrument, session: InstrumentSession };

const LOG_KEPT = 500;

export type StationStatus = 'idle' | 'opening' | 'active' | 'closing' | 'faulted' | 'closed';

export interface StationInfo {
  id: string;
  name: string;
}

export interface SessionInfo {
  id: string;
  instrument_name: string;
}

/** The first key of a problem's `loc`. */
export type FolderFileName = 'rig' | 'default' | 'state';

/**
 * `model` is the content with defaults filled in, null until it passes its checks. Content with no model and no problem
 * of its own was not checked because the rig has a problem. No content and no problem means the file is not on disk.
 */
export interface FolderFile {
  data: unknown;
  model: unknown;
}

/**
 * An S3 store of the station's lab. `roots` maps a label to a bucket or `bucket/prefix`. Each camera's computer gives
 * its own keys for it.
 */
export interface RemoteStore {
  name: string;
  endpoint: string | null;
  region: string | null;
  roots: Record<string, string>;
}

/** An instrument folder checked without hardware. It can open when no problem is an error. */
export interface InstrumentInspection {
  problems: Issue[];
  files?: Record<FolderFileName, FolderFile>;
}

export class Station {
  readonly #client: Client;
  #stationId = $state('');

  instruments = $state.raw<Record<string, InstrumentInspection>>({});
  /** Full inspections that pages asked for. */
  inspections = $state.raw<Record<string, InstrumentInspection>>({});
  /** Oldest first, up to 500: from the feed, with gaps filled from the history. */
  log = $state.raw<LogEntry[]>([]);
  #unsubs: Unsub[] = [];

  /** Names without the `stations.<id>.` prefix. */
  readonly topics: Topics = $derived.by(() => this.#client.topics.scope(`stations.${this.#stationId}`));

  /** A new session object per session, so nothing of a closed one stays. */
  readonly #info: SessionInfo | undefined = $derived(this.topics.get<SessionInfo>('session'));
  readonly #sessionId: string | undefined = $derived(this.#info?.id);
  readonly #sessionName: string | undefined = $derived(this.#info?.instrument_name);
  readonly #target: string | undefined = $derived(this.topics.get<InstrumentConfig>('instrument.config')?.target);
  /** The newest run on the station, when it ran with the open instrument's config. */
  readonly lastRun: RunRecord | undefined = $derived.by(() => {
    const id = this.topics.get<string>('acquisition.id');
    const config = this.topics.get<{ id?: string }>('acquisition.instrument_config');
    const open = this.session?.instrument.config?.id;
    if (id === undefined || open === undefined || config?.id !== open) return undefined;
    return {
      id,
      result: this.topics.get<RunResult>('acquisition.result'),
      storage: this.topics.get<StorageSpec>('acquisition.storage'),
      folder: this.topics.get<string>('acquisition.folder'),
      visits: this.topics
        .names('acquisition.visits')
        .sort((a, b) => Number(a) - Number(b))
        .flatMap((index) => this.topics.get<RunVisit>(`acquisition.visits.${index}`) ?? [])
    };
  });

  /** What volume `index` of the newest run does now: undefined once it ended. */
  runStep(index: number): 'Preparing' | 'Scanning' | 'Saving' | undefined {
    const visit = this.lastRun?.visits[index];
    if (!visit || visit.result) return undefined;
    const statuses = Object.values(visit.channels).flatMap((cameras) =>
      Object.values(cameras).map((image) => image.status)
    );
    if (statuses.includes('pending')) return 'Preparing';
    if (statuses.includes('collecting')) return 'Scanning';
    return 'Saving';
  }
  readonly session: InstrumentSession | null = $derived.by(() => {
    if (!this.#sessionId || !this.#sessionName) return null;
    const kind = KINDS[this.#target ?? ''] ?? PLAIN;
    const topics = this.topics.scope('instrument');
    const instrument = new kind.instrument(this.#sessionName, topics);
    const base = `/stations/${this.#stationId}/instrument`;
    return new kind.session(this.#client, topics, base, this.#sessionId, instrument as never);
  });
  // An instrument that does not run is built once for each inspection of it.
  readonly #closed = new WeakMap<InstrumentInspection, Instrument | null>();

  constructor(options: ClientOptions = {}) {
    this.#client = new Client(options);
    $effect(() => {
      const session = this.session;
      return () => session?.dispose();
    });
    // The feed sends only the newest log line, so the lines are collected as they come.
    $effect(() => {
      const entry = this.topics.get<LogEntry>('log');
      if (entry) untrack(() => void this.#addLog(entry));
    });
  }

  sessionOf<T extends InstrumentSession>(type: new (...args: never[]) => T): T | null {
    const session = this.session;
    return session instanceof type ? session : null;
  }

  /**
   * The running session's instrument, else one built from the inspection that `inspect` loads. Null until then,
   * and when the rig or default has a problem. Without a saved state it uses the defaults.
   */
  instrumentFor(name: string): Instrument | null {
    if (this.session?.instrument.name === name) return this.session.instrument;
    const inspection = this.inspections[name];
    if (!inspection) return null;
    if (!this.#closed.has(inspection)) this.#closed.set(inspection, this.#build(name, inspection));
    return this.#closed.get(inspection) ?? null;
  }

  #build(name: string, inspection: InstrumentInspection): Instrument | null {
    const config = inspection.files?.rig.model as InstrumentConfig | null | undefined;
    const defaults = inspection.files?.default.model as Record<string, unknown> | null | undefined;
    if (!config || !defaults) return null;
    const state = (inspection.files?.state.model as Record<string, unknown> | null | undefined) ?? defaults;
    return Station.instrumentOf(name, config, state, defaults);
  }

  /** An instrument read from files, such as the record of a run: its config, a saved state and a default state. */
  static instrumentOf(
    name: string,
    config: InstrumentConfig,
    state: Record<string, unknown>,
    defaults: Record<string, unknown>
  ): Instrument {
    const kind = KINDS[config.target] ?? PLAIN;
    return new kind.instrument(
      name,
      Topics.of({ config, ...Station.#split('state', state), ...Station.#split('default_state', defaults) })
    );
  }

  /** Splits a state into feed topics: 1 per field and 1 per profile. */
  static #split(prefix: string, state: Record<string, unknown>): Record<string, unknown> {
    const topics: Record<string, unknown> = {};
    for (const [field, value] of Object.entries(state)) {
      if (field !== 'profiles') topics[`${prefix}.${field}`] = value;
      else for (const [id, profile] of Object.entries(value ?? {})) topics[`${prefix}.profiles.${id}`] = profile;
    }
    return topics;
  }

  get client(): Client {
    return this.#client;
  }

  get id(): string {
    return this.#stationId;
  }

  /** Null until the feed sends it. */
  get info(): StationInfo | null {
    return this.topics.get<StationInfo>('station') ?? null;
  }

  get name(): string {
    return this.info?.name ?? '';
  }

  get status(): StationStatus | undefined {
    return this.topics.get<StationStatus>('status');
  }

  /**
   * What went wrong when the last session did not open or close, until the next open. A station that is `faulted`
   * has one, and cannot recover without a restart.
   */
  get fault(): Issue | null {
    return this.topics.get<Issue>('fault') ?? null;
  }

  initialize(stationId: string): void {
    this.#stationId = stationId;
    this.#unsubs.push(this.#client.onOpen(() => void this.loadInstruments()));
    this.#client.connect(stationId);
  }

  dispose(): void {
    for (const unsub of this.#unsubs) unsub();
    this.#unsubs = [];
    this.#client.disconnect();
  }

  async loadInstruments(): Promise<void> {
    this.instruments = await this.#client.get<Record<string, InstrumentInspection>>(
      `/stations/${this.#stationId}/instruments`
    );
  }

  /** The procedure types that the station offers, each with its newest version. None until the station is known. */
  metadataTypes(): Promise<MetadataType[]> {
    if (!this.#stationId) return Promise.resolve([]);
    return this.#client.get<MetadataType[]>(`/stations/${this.#stationId}/metadata-schemas`);
  }

  /** The JSON Schema of 1 version of a metadata type. */
  metadataSchema(ref: MetadataSchemaRef): Promise<MetadataSchema> {
    const path = `${encodeURIComponent(ref.type_id)}/${ref.version}`;
    return this.#client.get<MetadataSchema>(`/stations/${this.#stationId}/metadata-schemas/${path}`);
  }

  /** The S3 stores of the lab that runs can write to. None until the station is known. */
  stores(): Promise<RemoteStore[]> {
    if (!this.#stationId) return Promise.resolve([]);
    return this.#client.get<RemoteStore[]>(`/stations/${this.#stationId}/stores`);
  }

  /** The experiments of the lab, each with its folder layout. None until the station is known. */
  experiments(): Promise<Experiment[]> {
    if (!this.#stationId) return Promise.resolve([]);
    return this.#client.get<Experiment[]>(`/stations/${this.#stationId}/experiments`);
  }

  /** The specimens of 1 experiment, with those that the outbox adds. None until the station is known. */
  specimens(experimentId: string): Promise<Specimen[]> {
    if (!this.#stationId) return Promise.resolve([]);
    const query = new URLSearchParams({ experiment: experimentId });
    return this.#client.get<Specimen[]>(`/stations/${this.#stationId}/specimens?${query}`);
  }

  /** Asks the lab to add a specimen to an experiment. The outbox sends it, so it is pending at first. */
  addSpecimen(experimentId: string, name: string): Promise<Specimen> {
    return this.#client.post<Specimen>(`/stations/${this.#stationId}/specimens`, {
      experiment_id: experimentId,
      name
    });
  }

  /** Reloads with file contents into `inspections`. No-op until the station is known. */
  async inspect(name: string): Promise<void> {
    if (!this.#stationId) return;
    const found = await this.#client.get<InstrumentInspection>(
      `/stations/${this.#stationId}/instruments/${encodeURIComponent(name)}:inspect`
    );
    this.inspections = { ...this.inspections, [name]: found };
  }

  /** After a gap, such as at start or after a reconnect, the missed lines come first. */
  async #addLog(entry: LogEntry): Promise<void> {
    const last = this.log.at(-1)?.seq ?? 0;
    if (entry.seq <= last) return;
    let missed: LogEntry[] = [];
    if (entry.seq > last + 1) {
      const after = Math.max(last, entry.seq - LOG_KEPT);
      try {
        const page = await this.#client.get<{ items: LogEntry[] }>(
          `/stations/${this.#stationId}/logs?after_seq=${after}&limit=${LOG_KEPT}`
        );
        missed = page.items;
      } catch {
        // Without the history, the log starts at this line.
      }
    }
    const bySeq = new Map([...this.log, ...missed, entry].map((line) => [line.seq, line]));
    this.log = [...bySeq.values()].sort((a, b) => a.seq - b.seq).slice(-LOG_KEPT);
  }

  /** Stored acquisitions, newest first, 1 page. */
  listAcquisitions(query: AcquisitionQuery = {}): Promise<Page<AcquisitionSummary>> {
    const asked = new URLSearchParams(
      Object.entries(query).flatMap(([name, value]) => (value === undefined ? [] : [[name, String(value)]]))
    );
    return this.#client.get<Page<AcquisitionSummary>>(`/stations/${this.#stationId}/acquisitions?${asked}`);
  }

  loadAcquisition(id: string): Promise<AcquisitionRecord> {
    // Until the station knows its id, wait: it reads the id here, so a page's effect runs again when it comes.
    if (!this.#stationId) return new Promise(() => {});
    return this.#client.get<AcquisitionRecord>(`/stations/${this.#stationId}/acquisitions/${id}`);
  }

  /** The log lines of 1 acquisition after `afterSeq`, in order, 1 page. `next_after_seq` is null at the end. */
  loadAcquisitionLog(id: string, afterSeq = 0): Promise<{ items: LogEntry[]; next_after_seq: number | null }> {
    if (!this.#stationId) return new Promise(() => {});
    return this.#client.get(`/stations/${this.#stationId}/acquisitions/${id}/log?after_seq=${afterSeq}`);
  }

  launch(name: string): Promise<SessionInfo> {
    return this.#client.post<SessionInfo>(`/stations/${this.#stationId}/session:open`, { instrument: name });
  }

  close(): Promise<void> {
    return this.#client.post(`/stations/${this.#stationId}/session:close`);
  }
}
