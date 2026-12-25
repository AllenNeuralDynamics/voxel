import type { Api } from '$lib/api/client';
import type { Topics } from '$lib/api/feed/topics.svelte';
import type { FolderLayout, InstrumentsViewData, KeyPath } from '$lib/api/generated';
import type { Issue } from '@voxel/kit/failures';
import { ObjectDiff } from '@voxel/kit/object-diff';

import type { MetadataSchema, MetadataSchemaChoice } from '../metadata';
import { AreaImaging } from './area-camera.svelte';
import { AreaCamera, Device, DiscreteAxis, Laser, Modulator, Shutter } from './device';
import type { Instrument } from './instrument.svelte';
import { Quantity } from './quantity';
import type { RenderedTimeline, Timeline, TuningField } from './signals';
import { Stage } from './stage.svelte';
import {
  followPosition,
  type PositionRule,
  type Power,
  type PowerMode,
  type Profile,
  type ProfileDeviceFields,
  type ProfileFields,
  type StorageSpec,
  type TuningView
} from './state';

/** Where a run writes under the storage root: its own folder, and each task's folder, which starts with it. */
export interface AcquisitionFolders {
  run: string;
  tasks: Record<string, string>;
}

/** Something wrong with the running instrument now, since `since`. It ends by itself when the state changes back. */
export type Alert = Issue & { since: string };

/** A kind of activity can add fields. */
export interface ActivityInfo {
  kind: string;
  [field: string]: unknown;
}

/** Null when there is none. */
export interface HistoryState {
  undo_label: string | null;
  redo_label: string | null;
}

/** A laser with the modulators and shutters only its light passes. */
export interface Beam {
  source: Laser;
  own: (Modulator | Shutter)[];
  reaches: boolean;
  blockedBy: Modulator | Shutter | undefined;
}

/**
 * The running instrument's session, read from `session.instrument.*` topics. State edits go through `edits` in order;
 * hardware steps, such as turning the lasers off, are sent at once.
 */
export class InstrumentSession<I extends Instrument = Instrument> {
  /** New each time an instrument opens. */
  readonly id: string;
  readonly instrument: I;
  readonly edits = new TaskChain();
  readonly stage = new Stage(this);
  readonly #imaging: AreaImaging;
  readonly #api: Api;
  readonly #topics: Topics;
  readonly #path: InstrumentsViewData['path'];
  readonly #devices = new Map<string, Device>();

  constructor(api: Api, topics: Topics, stationId: string, id: string, instrument: I) {
    this.id = id;
    this.instrument = instrument;
    this.#api = api;
    this.#topics = topics;
    this.#path = { station_id: stationId, session_id: id };
    this.#imaging = new AreaImaging(this, topics, stationId);
  }

  /** The instrument kind defines the arguments and result of each named operation. */
  query<T>(name: string, args?: Record<string, unknown>): Promise<T> {
    return this.#api.instruments.query({
      path: { ...this.#path, name },
      query: { args: JSON.stringify(args) }
    }) as Promise<T>;
  }

  command<T = void>(name: string, body: Record<string, unknown> = {}): Promise<T> {
    return this.#api.instruments.command({ path: { ...this.#path, name }, body }) as Promise<T>;
  }

  protected view<T>(name: string): T | undefined {
    return this.#topics.whole<T>(name);
  }

  get activeProfile(): string | undefined {
    return this.#topics.get<string>('active_profile');
  }

  get operation(): string | null {
    return this.#topics.get<string>('operation') ?? null;
  }

  get powerMode(): PowerMode | undefined {
    return this.#topics.get<PowerMode>('power_mode');
  }

  get alerts(): Alert[] {
    return this.#topics.get<Alert[]>('alerts') ?? [];
  }

  /** Whether the instrument is checking that each camera of the plan can write to the storage. */
  get storageChecking(): boolean {
    return this.#topics.get<boolean>('storage_checking') ?? false;
  }

  /** The alerts at `loc` or inside it, such as `['plan', 2]` for 1 task. */
  alertsUnder(loc: KeyPath): Alert[] {
    return this.alerts.filter((alert) => loc.every((key, at) => alert.loc[at] === key));
  }

  /** The form of each task's metadata. */
  get metadataSchema(): MetadataSchema | undefined {
    return this.instrument.metadataType?.body;
  }

  /** Camera interfaces arrive before the sensor geometry needed for the first picture. */
  get areaImaging(): AreaImaging | undefined {
    return this.#imaging.cameras.length ? this.#imaging : undefined;
  }

  /** Instruments without a preview selection include every camera. */
  get previewChannels(): readonly string[] | undefined {
    return undefined;
  }

  /** An instrument can predict participation before the first frame arrives. */
  expectsFrames(camera: string): boolean {
    return this.device(camera, AreaCamera)?.streamInfo !== undefined;
  }

  /** The number each tuning knob of the active profile turns now. */
  get tuning(): TuningView {
    return this.#topics.whole<TuningView>('tuning') ?? {};
  }

  get activities(): ActivityInfo[] {
    return this.#topics.get<ActivityInfo[]>('activities') ?? [];
  }

  activity<T extends ActivityInfo = ActivityInfo>(kind: T['kind']): T | undefined {
    return this.activities.find((activity) => activity.kind === kind) as T | undefined;
  }

  /** Undo and redo of the saved state, not past runs. */
  get history(): HistoryState {
    return this.#topics.get<HistoryState>('history') ?? { undo_label: null, redo_label: null };
  }

  /** A device is built once the feed has its interface, and kept while its id stays. */
  readonly devices: Device[] = $derived.by(() => {
    const ids = this.#topics.names('devices');
    for (const id of this.#devices.keys()) if (!ids.includes(id)) this.#devices.delete(id);
    const devices: Device[] = [];
    for (const id of ids) {
      const topics = this.#topics.scope(`devices.${id}`);
      if (!this.#devices.has(id) && topics.has('interface')) {
        this.#devices.set(id, Device.of(this.#api, topics, this.#path, id));
      }
      const device = this.#devices.get(id);
      if (device) devices.push(device);
    }
    return devices;
  });

  /**
   * In wavelength order. The light reaches the sample when the laser is on and, on 1 of its paths, every modulator is
   * on and every shutter open; otherwise `blockedBy` is the first device that stops it.
   */
  readonly beams: Beam[] = $derived.by(() => {
    const gates = new Map(
      this.devices.flatMap((device): [string, Modulator | Shutter][] =>
        device instanceof Modulator || device instanceof Shutter ? [[device.id, device]] : []
      )
    );
    const stops = (gate: Modulator | Shutter): boolean => !(gate instanceof Shutter ? gate.isOpen : gate.isOn);
    return this.devicesOf(Laser)
      .toSorted((a, b) => (a.wavelength ?? 0) - (b.wavelength ?? 0))
      .map((source) => {
        const ways = this.instrument.lightPaths
          .from(source.id)
          .map((path) => path.nodes.flatMap((node) => gates.get(node) ?? []));
        const blockers = ways.map((way) => way.find(stops));
        const open = ways.length === 0 || blockers.some((blocker) => blocker === undefined);
        const own = [...new Set(ways.flat())].filter(
          (gate) => this.instrument.lightPaths.serves(gate.id)?.ends.length === 1
        );
        return { source, own, reaches: source.isOn && open, blockedBy: source.isOn && !open ? blockers[0] : undefined };
      });
  });

  /** Modulators and shutters passed by more than 1 laser, in path order. */
  readonly sharedGates: (Modulator | Shutter)[] = $derived.by(() =>
    this.devices.filter(
      (device): device is Modulator | Shutter =>
        (device instanceof Modulator || device instanceof Shutter) &&
        (this.instrument.lightPaths.serves(device.id)?.ends.length ?? 0) > 1
    )
  );

  devicesOf<T extends Device>(type: new (...args: never[]) => T): T[] {
    return this.devices.filter((device): device is T => device instanceof type);
  }

  /** With `type`, also undefined when the device is not of that class. */
  device(id: string): Device | undefined;
  device<T extends Device>(id: string, type: new (...args: never[]) => T): T | undefined;
  device<T extends Device>(id: string, type?: new (...args: never[]) => T): Device | T | undefined {
    const device = this.devices.find((found) => found.id === id);
    return !type || device instanceof type ? device : undefined;
  }

  /** Nodes on the profile's light paths that the routers currently connect. */
  routedNodes(profile: Profile): Set<string> {
    const paths = this.instrument.lightPaths.channels(profile).flatMap((channel) => channel.paths);
    const connected = paths.filter((path) =>
      Object.entries(path.positions).every(([router, label]) => this.device(router, DiscreteAxis)?.position === label)
    );
    return new Set(connected.flatMap((path) => path.nodes));
  }

  /** Profile power in the device's unit for the current mode and router position. */
  powerOf(power: Power): number | undefined {
    const setting = this.powerMode === 'dim' && power.dim !== null ? power.dim : power.full;
    if (typeof setting === 'string') return Quantity.parse(setting)?.number;
    const position = power.router && this.device(power.router, DiscreteAxis)?.position;
    const value = position ? setting[position] : undefined;
    return value === undefined ? undefined : Quantity.parse(value)?.number;
  }

  previewMetadataType(choice: MetadataSchemaChoice): Promise<{ tasks: number; fields: Record<string, number> }> {
    return this.query('preview_metadata_schema', { metadata_schema: choice });
  }

  /** Each task keeps the metadata that fits the new metadata type version. */
  setMetadataType(choice: MetadataSchemaChoice): Promise<void> {
    return this.edits.run(() => this.command('set_metadata_schema', { metadata_schema: choice }));
  }

  setFolderLayout(folder_layout: FolderLayout): Promise<void> {
    return this.edits.run(() => this.command('set_folder_layout', { folder_layout }));
  }

  /** Where the next run writes. The instrument checks it in the background; each failure is an alert. */
  setStorage(storage: StorageSpec): Promise<void> {
    return this.edits.run(() => this.command('set_storage', { storage }));
  }

  /** Checks the storage again, for example after a computer got new keys. Returns once the alerts show the result. */
  refreshStorageCheck(): Promise<void> {
    return this.command('refresh_storage_check', {});
  }

  selectProfile(id: string): Promise<void> {
    return this.edits.run(() => this.command('select_profile', { profile_id: id }));
  }

  /** Applied as 1 edit. */
  updateProfile(id: string, fields: ProfileFields): Promise<void> {
    return this.edits.run(() => this.command('update_profile', { profile_id: id, ...fields }));
  }

  /**
   * Also saved into the active profile. A timeline that does not fit is refused before the generator changes. Not
   * undoable.
   */
  setGeneratorTimeline(generator: string, timeline: Timeline): Promise<void> {
    return this.edits.run(() => this.command('set_generator_timeline', { generator, timeline }));
  }

  /** The samples of each wire in the timeline that a profile gives a signal generator, and its problems. */
  /** `span` is the part of 1 cycle to send, in s; without it, the whole cycle. In at most `points` groups. */
  renderTimeline(
    generator: string,
    profileId: string,
    part: { span?: [number, number]; points: number }
  ): Promise<RenderedTimeline> {
    return this.query<RenderedTimeline>('render_timeline', { generator, profile_id: profileId, ...part });
  }

  /** `value` is in the fixed unit of `field`. Returns the value the instrument took. Not undoable. */
  setTuningKnob(generator: string, wire: string, field: TuningField, value: number): Promise<number> {
    return this.edits.run(() => this.command<number>('set_tuning_knob', { generator, wire, field, value }));
  }

  /**
   * Applied as 1 edit. Keys missing from the defaults are left as they are. No paths restores every defaultable field.
   * Refused as a whole when the result would have a problem.
   */
  restoreDefaultState(paths?: KeyPath[]): Promise<void> {
    return this.edits.run(() => this.command('restore_default_state', paths ? { paths } : {}));
  }

  /**
   * Keys missing from the state are left as they are. No paths saves every defaultable field. Refused as a whole when
   * the defaults would have a problem. Not undoable.
   */
  saveAsDefaultState(paths?: KeyPath[]): Promise<void> {
    return this.edits.run(() => this.command('save_as_default_state', paths ? { paths } : {}));
  }

  /** How the device gets its position for every profile: always 1 position, or by following the stage. */
  setPositionRule(device: string, rule: PositionRule): Promise<void> {
    return this.edits.run(() => this.command('set_position_rule', { device_id: device, rule }));
  }

  /**
   * The position the instrument puts the device `id` at now: the active profile's, else the one for every profile, or
   * the pick of its stage rule at the stage's position. Undefined when the instrument places it nowhere.
   */
  expectedPosition(id: string): string | number | undefined {
    const profile = this.activeProfile ? this.instrument.state.profile(this.activeProfile) : undefined;
    if (profile && id in profile.positions) return profile.positions[id];
    const rule = this.instrument.state.value.positions?.[id];
    if (rule === undefined || typeof rule !== 'object') return rule;
    const position = this.stage.position[rule.axis];
    if (position === undefined) return undefined;
    const now = this.device(id);
    return followPosition(rule, position, now instanceof DiscreteAxis ? now.position : undefined);
  }

  saved(id: string): Record<string, unknown> {
    const profile = this.activeProfile ? this.instrument.state.profile(this.activeProfile) : undefined;
    const kept: Record<string, unknown> = { ...profile?.props[id] };
    if (profile && id in profile.positions) kept.position = profile.positions[id];
    return kept;
  }

  differing(id: string): string[] {
    const device = this.device(id);
    if (!device) return [];
    return Object.entries(this.saved(id))
      .filter(([name, kept]) => device.value(name) !== undefined && !ObjectDiff.same(device.value(name), kept))
      .map(([name]) => name);
  }

  /** Applied as 1 edit. No device changes. */
  saveToProfile(id: string, properties: string[]): Promise<void> {
    return this.edits.run(() => this.command('save_to_profile', { device_id: id, properties }));
  }

  /** Any profile, applied as 1 edit. No device changes. */
  updateProfileDevice(profileId: string, id: string, fields: ProfileDeviceFields): Promise<void> {
    return this.edits.run(() =>
      this.command('update_profile_device', { profile_id: profileId, device_id: id, ...fields })
    );
  }

  /** Sets the devices to the active profile again, such as after a device was changed by hand. Not undoable. */
  applyProfile(): Promise<void> {
    return this.command('apply_profile');
  }

  /** Not undoable. */
  restoreFromProfile(id: string, properties: string[]): Promise<void> {
    return this.command('restore_from_profile', { device_id: id, properties });
  }

  /** The folder of each task, by task id, under the storage root, if a run named `name` started now. */
  acquisitionFolders(name: string | null): Promise<AcquisitionFolders> {
    return this.query<AcquisitionFolders>('acquisition_folders', name ? { name } : {});
  }

  undo(): Promise<void> {
    return this.edits.run(() => this.command('undo'));
  }

  redo(): Promise<void> {
    return this.edits.run(() => this.command('redo'));
  }

  stop(): Promise<void> {
    return this.command('stop');
  }

  /** A running preview goes dark and keeps running. */
  lasersOff(): Promise<void> {
    return this.command('lasers_off');
  }

  /** A laser blocked further along may stay on. A running preview keeps running. */
  lightsOff(): Promise<void> {
    return this.command('lights_off');
  }

  /** A running preview changes at once. */
  /** Sets the full power of a laser or a modulator in the active profile, in the device's own unit, as 1 edit. */
  setPower(device: string, value: number): Promise<void> {
    return this.edits.run(() => this.command('set_power', { device, value }));
  }

  /** Sets the dim power, as `setPower` does. */
  setDimPower(device: string, value: number): Promise<void> {
    return this.edits.run(() => this.command('set_dim_power', { device, value }));
  }

  setPowerMode(mode: PowerMode): Promise<void> {
    return this.command('set_power_mode', { mode });
  }

  dispose(): void {
    this.#imaging.dispose();
    this.edits.dispose();
  }
}

/** `cause` is the earlier failure. */
class SkippedTaskError extends Error {
  constructor(cause: unknown) {
    super('Not run, because an earlier task failed.', { cause });
    this.name = 'SkippedTaskError';
  }
}

/** Runs async tasks 1 at a time. A failure skips the tasks queued behind it; tasks added after it drains run again. */
class TaskChain {
  #unfinished = $state(0);
  #closed = false;
  #tail: Promise<void> = Promise.resolve();

  get pending(): boolean {
    return this.#unfinished > 0;
  }

  /** Counts as pending until the returned function is called, such as during a drag. */
  hold(): () => void {
    if (this.#closed) throw new Error('Task chain is closed');
    this.#unfinished += 1;
    let released = false;
    return () => {
      if (released) return;
      released = true;
      this.#unfinished -= 1;
    };
  }

  run<T>(operation: () => Promise<T>): Promise<T> {
    if (this.#closed) return Promise.reject(new Error('Task chain is closed'));
    const release = this.hold();
    const result = this.#tail.then(
      () => {
        if (this.#closed) throw new Error('Task chain is closed');
        return operation();
      },
      (failure: unknown) => {
        throw failure instanceof SkippedTaskError ? failure : new SkippedTaskError(failure);
      }
    );
    const next = result.then(() => {});
    this.#tail = next;
    const finish = () => {
      release();
      if (this.#tail === next) this.#tail = Promise.resolve();
    };
    void next.then(finish, finish);
    return result;
  }

  /** Let the active operation finish. Queued and future operations reject without starting. */
  dispose(): void {
    this.#closed = true;
  }
}
