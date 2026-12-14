import { TaskChain } from '$lib/core/utils/task-chain.svelte';
import { ObjectDiff } from '@voxel/kit/object-diff';

import type { Client } from './client.svelte';
import { Device, DiscreteAxis, Laser, LinearAxis, Modulator, Shutter } from './device.svelte';
import type { Instrument } from './instrument.svelte';
import type { RenderedTimeline, Timeline, TuningField } from './signals';
import type { Topics } from './topics.svelte';
import type {
  AcquisitionFolders,
  ActivityInfo,
  Alert,
  ExperimentChoice,
  HistoryState,
  HttpInstrumentInterface,
  KeyPath,
  LiveViewInfo,
  MetadataSchema,
  MetadataSchemaChoice,
  PowerMode,
  StageFollowRule,
  TuningView,
  ProfileDeviceFields,
  ProfileFields,
  SpecimenAxis,
  StorageSpec
} from './types';

/** A laser with the modulators and shutters only its light passes. */
export interface Beam {
  source: Laser;
  own: (Modulator | Shutter)[];
  reaches: boolean;
  blockedBy: Modulator | Shutter | undefined;
}

/**
 * The running instrument's session, read from `instrument.*` topics. State edits go through `edits` in order; hardware
 * steps, such as turning the lasers off, are sent at once.
 */
export class InstrumentSession<I extends Instrument = Instrument> {
  /** New each time an instrument opens. */
  readonly id: string;
  readonly instrument: I;
  readonly edits = new TaskChain();
  readonly #client: Client;
  readonly #topics: Topics;
  readonly #base: string;
  readonly #devices = new Map<string, Device>();
  readonly #loaded: Promise<HttpInstrumentInterface>;

  /** Undefined until loaded. */
  interface = $state.raw<HttpInstrumentInterface | undefined>(undefined);

  constructor(client: Client, topics: Topics, base: string, id: string, instrument: I) {
    this.id = id;
    this.instrument = instrument;
    this.#client = client;
    this.#topics = topics;
    this.#base = base;
    // The interface is fixed for the session's lifetime.
    this.#loaded = this.#client
      .get<HttpInstrumentInterface>(`${base}/interface`)
      .then((loaded) => (this.interface = loaded));
  }

  /**
   * A `{name}` in the path takes that argument. `GET` sends the rest as query parameters (a list as 1 per item); other
   * methods send them as the body. A call made before the interface loads waits for it.
   */
  async call<T = unknown>(name: string, args: Record<string, unknown> = {}): Promise<T> {
    const operation = (this.interface ?? (await this.#loaded)).operations[name];
    if (!operation) throw new Error(`The instrument has no operation '${name}'.`);
    const rest = { ...args };
    const path = operation.path.replace(/\{(\w+)\}/g, (_, key: string) => {
      const value = rest[key];
      delete rest[key];
      return encodeURIComponent(String(value));
    });
    const at = `${this.#base}${path}`;
    switch (operation.method) {
      case 'GET': {
        // An object, or a list with objects in it, goes as 1 JSON value; the server decodes it by its schema.
        const query = new URLSearchParams();
        for (const [key, value] of Object.entries(rest)) {
          const isObject = (item: unknown): boolean => typeof item === 'object' && item !== null;
          const structured = Array.isArray(value) ? value.some(isObject) : isObject(value);
          if (structured) query.append(key, JSON.stringify(value));
          else for (const item of Array.isArray(value) ? value : [value]) query.append(key, String(item));
        }
        const search = query.toString();
        return this.#client.get<T>(search ? `${at}?${search}` : at);
      }
      case 'POST':
        return this.#client.post<T>(at, rest);
      case 'PATCH':
        return this.#client.patch<T>(at, rest);
      case 'DELETE':
        return this.#client.del<T>(at);
    }
  }

  protected view<T>(name: string): T | undefined {
    return this.#topics.get<T>(name);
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

  /** Where each camera's live picture lies. */
  get live(): LiveViewInfo | undefined {
    return this.#topics.get<LiveViewInfo>('live');
  }

  /** The number each tuning knob of the active profile turns now. */
  get tuning(): TuningView {
    return this.#topics.get<TuningView>('tuning') ?? {};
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
        this.#devices.set(id, Device.of(this.#client, topics, this.#base, id));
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

  /** Each task keeps the metadata that fits the new metadata type version. */
  setMetadataType(choice: MetadataSchemaChoice): Promise<void> {
    return this.edits.run(() => this.call('set_metadata_schema', { metadata_schema: choice }));
  }

  /** The tasks lose their specimens, which were of the old experiment. */
  setExperiment(experiment: ExperimentChoice): Promise<void> {
    return this.edits.run(() => this.call('set_experiment', { experiment }));
  }

  /** Where the next run writes. The instrument checks it in the background; each failure is an alert. */
  setStorage(storage: StorageSpec): Promise<void> {
    return this.edits.run(() => this.call('set_storage', { storage }));
  }

  /** Checks the storage again, for example after a computer got new keys. Returns once the alerts show the result. */
  refreshStorageCheck(): Promise<void> {
    return this.call('refresh_storage_check', {});
  }

  selectProfile(id: string): Promise<void> {
    return this.edits.run(() => this.call('select_profile', { profile_id: id }));
  }

  /** Applied as 1 edit. */
  updateProfile(id: string, fields: ProfileFields): Promise<void> {
    return this.edits.run(() => this.call('update_profile', { profile_id: id, ...fields }));
  }

  /**
   * Also saved into the active profile. A timeline that does not fit is refused before the generator changes. Not
   * undoable.
   */
  setGeneratorTimeline(generator: string, timeline: Timeline): Promise<void> {
    return this.edits.run(() => this.call('set_generator_timeline', { generator, timeline }));
  }

  /** The samples of each wire in the timeline that a profile gives a signal generator, and its problems. */
  /** `span` is the part of 1 cycle to send, in s; without it, the whole cycle. In at most `points` groups. */
  renderTimeline(
    generator: string,
    profileId: string,
    part: { span?: [number, number]; points: number }
  ): Promise<RenderedTimeline> {
    return this.call<RenderedTimeline>('render_timeline', { generator, profile_id: profileId, ...part });
  }

  /** `value` is in the fixed unit of `field`. Returns the value the instrument took. Not undoable. */
  setTuningKnob(generator: string, wire: string, field: TuningField, value: number): Promise<number> {
    return this.edits.run(() => this.call<number>('set_tuning_knob', { generator, wire, field, value }));
  }

  /**
   * Applied as 1 edit. Keys missing from the defaults are left as they are. No paths restores every defaultable field.
   * Refused as a whole when the result would have a problem.
   */
  restoreDefaultState(paths?: KeyPath[]): Promise<void> {
    return this.edits.run(() => this.call('restore_default_state', paths ? { paths } : {}));
  }

  /**
   * Keys missing from the state are left as they are. No paths saves every defaultable field. Refused as a whole when
   * the defaults would have a problem. Not undoable.
   */
  saveAsDefaultState(paths?: KeyPath[]): Promise<void> {
    return this.edits.run(() => this.call('save_as_default_state', paths ? { paths } : {}));
  }

  /** How the device gets its position for every profile: always 1 position, or by following the stage. */
  setPositionRule(device: string, rule: string | number | StageFollowRule): Promise<void> {
    return this.edits.run(() => this.call('set_position_rule', { device_id: device, rule }));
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
    const stage = this.device(this.instrument.config?.stage[rule.axis]?.device ?? '');
    if (!(stage instanceof LinearAxis) || stage.position === undefined) return undefined;
    const now = this.device(id);
    return InstrumentSession.#follow(rule, stage.position, now instanceof DiscreteAxis ? now.position : undefined);
  }

  /** As the backend's `StageFollowRule.position`: next to `previous`, it stays until the margin is passed. */
  static #follow(rule: StageFollowRule, coordinate: number, previous: string | undefined): string {
    let index = rule.at.filter((point) => point <= coordinate).length;
    const before = previous === undefined ? -1 : rule.order.indexOf(previous);
    if (before >= 0 && Math.abs(index - before) === 1) {
      const point = rule.at[Math.min(index, before)];
      const stays = index > before ? coordinate < point + rule.margin : coordinate >= point - rule.margin;
      if (stays) index = before;
    }
    return rule.order[index];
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
    return this.edits.run(() => this.call('save_to_profile', { device_id: id, properties }));
  }

  /** Any profile, applied as 1 edit. No device changes. */
  updateProfileDevice(profileId: string, id: string, fields: ProfileDeviceFields): Promise<void> {
    return this.edits.run(() =>
      this.call('update_profile_device', { profile_id: profileId, device_id: id, ...fields })
    );
  }

  /** Sets the devices to the active profile again, such as after a device was changed by hand. Not undoable. */
  applyProfile(): Promise<void> {
    return this.call('apply_profile');
  }

  /** Not undoable. */
  restoreFromProfile(id: string, properties: string[]): Promise<void> {
    return this.call('restore_from_profile', { device_id: id, properties });
  }

  /** Refused, with no axis moved, when a position is outside the limits of its axis. */
  moveStage(position: Partial<Record<SpecimenAxis, number>>): Promise<void> {
    return this.call('move_stage', position);
  }

  /** Zooms the live image of `cameras`, which lie in 1 plane, to `box`: left, top, width and height in µm from the
   * stage position. `null` shows each whole picture. */
  updateViewport(cameras: string[], box: [number, number, number, number] | null): Promise<void> {
    return this.call('update_viewport', { cameras, box });
  }

  /** The folder of each task, by task id, under the storage root, if a run named `name` started now. */
  acquisitionFolders(name: string | null): Promise<AcquisitionFolders> {
    return this.call<AcquisitionFolders>('acquisition_folders', name ? { name } : {});
  }

  undo(): Promise<void> {
    return this.edits.run(() => this.call('undo'));
  }

  redo(): Promise<void> {
    return this.edits.run(() => this.call('redo'));
  }

  stop(): Promise<void> {
    return this.call('stop');
  }

  /** A running preview goes dark and keeps running. */
  lasersOff(): Promise<void> {
    return this.call('lasers_off');
  }

  /** A laser blocked further along may stay on. A running preview keeps running. */
  lightsOff(): Promise<void> {
    return this.call('lights_off');
  }

  /** A running preview changes at once. */
  /** Sets the full power of a laser or a modulator in the active profile, in the device's own unit, as 1 edit. */
  setPower(device: string, value: number): Promise<void> {
    return this.edits.run(() => this.call('set_power', { device, value }));
  }

  /** Sets the dim power, as `setPower` does. */
  setDimPower(device: string, value: number): Promise<void> {
    return this.edits.run(() => this.call('set_dim_power', { device, value }));
  }

  setPowerMode(mode: PowerMode): Promise<void> {
    return this.call('set_power_mode', { mode });
  }

  dispose(): void {
    this.edits.dispose();
  }
}
