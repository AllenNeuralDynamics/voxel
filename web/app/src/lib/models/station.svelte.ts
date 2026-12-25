import { untrack } from 'svelte';

import { queryClient, type Api } from '$lib/api/client';
import { Feed } from '$lib/api/feed/feed.svelte';
import { feedSocketUrl } from '$lib/api/feed/socket';
import type { Topics } from '$lib/api/feed/topics.svelte';
import type {
  Acquisition as AcquisitionRecord,
  AcquisitionReport,
  ListedStation,
  LogEntry,
  SessionInfo,
  StationStatus
} from '$lib/api/generated';
import { queries } from '$lib/api/queries';
import { instrumentKind } from '$lib/models/instrument/factory';
import type { InstrumentSession } from '$lib/models/instrument/session.svelte';
import type { Issue } from '@voxel/kit/failures';

import { feedAcquisition } from './acquisition';
import { Acquisition } from './acquisition.svelte';
import type { Hub } from './hub.svelte';

const LOG_KEPT = 500;

type StationInfo = Pick<ListedStation, 'id' | 'name'>;

/**
 * 1 station of the hub, as the pages that show it see it: its feed, the instrument session that the feed shows, and
 * its routes at `/api/stations/<id>`. Make it during component init: its feed is open until that component goes.
 */
export class Station {
  readonly id: string;
  readonly feed: Feed;
  readonly #api: Api;

  /** Oldest first, up to 500: from the feed, with gaps filled from the history. */
  log = $state.raw<LogEntry[]>([]);
  readonly #topics: Topics;

  /** A new session object per session, so nothing of a closed one stays. */
  readonly #info: SessionInfo | undefined = $derived(this.topics.get<SessionInfo>('session.info'));
  readonly #sessionId: string | undefined = $derived(this.#info?.id);
  readonly #sessionName: string | undefined = $derived(this.#info?.instrument_name);
  readonly #target: string | undefined = $derived(this.topics.get<string>('session.instrument.config.target'));
  readonly session: InstrumentSession | null = $derived.by(() => {
    if (!this.#sessionId || !this.#sessionName) return null;
    const topics = this.topics.scope('session.instrument');
    return instrumentKind(this.#target).session(this.#api, topics, this.id, this.#sessionId, this.#sessionName);
  });

  /** Station publishes an acquisition and its report at the same feed cursor. */
  readonly latestAcquisition = $derived.by(() => {
    const config = this.session?.instrument.config?.id;
    if (!config || this.topics.get('acquisition.instrument_config.id') !== config) return;
    const detail = feedAcquisition(
      this.topics.whole<AcquisitionRecord>('acquisition'),
      this.topics.whole<AcquisitionReport>('acquisition_report')
    );
    return detail && new Acquisition(detail);
  });

  readonly #activity = $derived(this.session?.activity('acquisition'));
  readonly activeAcquisition = $derived(
    this.latestAcquisition?.record.id === this.#activity?.acquisition_id ? this.latestAcquisition : undefined
  );

  runStep(index: number): 'preparing' | 'scanning' | 'saving' | undefined {
    const volume = this.activeAcquisition?.volumes[index];
    if (!volume || volume.visit.result) return;
    const coverage = volume.images.map(({ report }) => report.coverage);
    if (!coverage.length) return;
    if (coverage.includes('pending')) return 'preparing';
    if (coverage.includes('collecting')) return 'scanning';
    return 'saving';
  }

  constructor(hub: Hub, id: string) {
    this.#api = hub.api;
    this.id = id;
    this.feed = new Feed(hub.api, feedSocketUrl(id, 'state'));
    this.#topics = this.feed.topics.scope(`stations.${id}`);
    $effect(() => {
      // A disconnect can hide folder edits and changes to the local registration outbox.
      let connectedBefore = false;
      const offOpen = this.feed.onOpen(() => {
        if (connectedBefore) {
          for (const { queryKey } of [queries.instruments(id), queries.stationPeople(id), queries.stationSamples(id)]) {
            void queryClient.invalidateQueries({ queryKey });
          }
        }
        connectedBefore = true;
      });
      this.feed.open();
      return () => {
        offOpen();
        this.feed.close();
      };
    });
    $effect(() => {
      const session = this.session;
      if (!session) return;
      const stopTracking = session.stage.trackTargets();
      return () => {
        stopTracking();
        session.dispose();
      };
    });
    // The feed sends only the newest log line, so the lines are collected as they come.
    $effect(() => {
      const entry = this.topics.get<LogEntry>('log');
      if (entry) untrack(() => void this.#addLog(entry));
    });
  }

  /** Names without the `stations.<id>.` prefix. */
  get topics(): Topics {
    return this.#topics;
  }

  sessionOf<T extends InstrumentSession>(type: new (...args: never[]) => T): T | null {
    const session = this.session;
    return session instanceof type ? session : null;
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

  /** 1 page of the station's log: the lines after `afterSeq`, oldest first. */
  loadLog(afterSeq: number) {
    return this.#api.stations.logs({ path: { station_id: this.id }, query: { after_seq: afterSeq, limit: LOG_KEPT } });
  }

  /** After a gap, such as at start or after a reconnect, the missed lines come first. */
  async #addLog(entry: LogEntry): Promise<void> {
    const last = this.log.at(-1)?.seq ?? 0;
    if (entry.seq <= last) return;
    let missed: LogEntry[] = [];
    if (entry.seq > last + 1) {
      const after = Math.max(last, entry.seq - LOG_KEPT);
      try {
        missed = (await this.loadLog(after)).items;
      } catch {
        // Without the history, the log starts at this line.
      }
    }
    const bySeq = new Map([...this.log, ...missed, entry].map((line) => [line.seq, line]));
    this.log = [...bySeq.values()].sort((a, b) => a.seq - b.seq).slice(-LOG_KEPT);
  }

  launch(name: string): Promise<SessionInfo> {
    return this.#api.sessions.create({ path: { station_id: this.id }, body: { instrument: name } });
  }

  async close(sessionId: string): Promise<void> {
    await this.#api.sessions.close({ path: { station_id: this.id, session_id: sessionId } });
  }
}
