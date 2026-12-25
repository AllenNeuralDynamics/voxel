import type { Issue } from '@voxel/kit/failures';

import type { InstrumentConfig, SpecimenAxis } from './config';
import type { AreaROI } from './device';
import { Instrument } from './instrument.svelte';
import {
  SpimPlan,
  tiledAxes,
  type CameraFootprint,
  type OutlineKind,
  type PlanEdit,
  type PlanLayout,
  type PlannedTask,
  type Point,
  type SpimTask,
  type SpimTaskFields,
  type TaskDefaults
} from './plan';
import { InstrumentSession, type ActivityInfo } from './session.svelte';
import type { InstrumentState, PositionRule, Profile, ProfileFields } from './state';

export interface AcquisitionInfo extends ActivityInfo {
  kind: 'acquisition';
  acquisition_id: string;
  visit: number;
  visits: number;
  stopping: boolean;
}

/**
 * `axis` is the scanned stage axis; the other 2 are tiled. `pacer` is the device whose clock sets the rhythm, or
 * `software`. `margin` is how much slower a sweep runs than its spacing asks, such as `5 %`.
 */
export interface Scan {
  axis: SpecimenAxis;
  motion: 'step' | 'sweep';
  pacer: string;
  margin: string | null;
}

export interface SpimConfig extends InstrumentConfig {
  scan: Scan;
}

/** `spacing` is in µm along the scan axis. A camera missing from `fov` reads its whole sensor. */
export interface SpimProfile extends Profile {
  spacing: number;
  fov: Record<string, AreaROI>;
}

export type Compression = 'none' | 'gzip' | 'zstd' | 'lz4' | 'blosc.lz4' | 'blosc.zstd';

export type DownscaleType = 'gaussian' | 'mean' | 'min' | 'max';

/** How each camera writes its images. `max_level` is the highest pyramid level, 0 to 7. */
export interface WriterSettings {
  max_level: number;
  shard_frame_chunks: number;
  batch_frames: number;
  compression: Compression;
  downscale_type: DownscaleType;
  target_shard_gb: number;
}

/** `task` holds the settings a new task starts with. */
export interface SpimState extends InstrumentState {
  profiles: Record<string, SpimProfile>;
  plan: SpimTask[];
  task: TaskDefaults;
  writer: WriterSettings;
}

export interface SpimProfileFields extends ProfileFields {
  spacing?: number;
}

/** Adds nothing; exists so code can test whether an instrument is a SPIM. */
export class SpimInstrument extends Instrument<SpimConfig, SpimState> {}

/**
 * What a run puts on 1 disk of 1 computer: the images' bytes without compression, and the most they fill the disk at
 * once. `disk` is null and `free_bytes` -1 when the cameras write straight to an object store.
 */
export interface StorageSpace {
  host: string;
  disk: string | null;
  cameras: string[];
  raw_bytes: number;
  needed_bytes: number;
  free_bytes: number;
}

export class SpimSession extends InstrumentSession<SpimInstrument> {
  // A new task's depth on the scan axis when no other task gives one.
  static readonly #DEPTH_UM = 100;

  override updateProfile(id: string, fields: SpimProfileFields): Promise<void> {
    return super.updateProfile(id, fields);
  }

  /** Whether or not a preview runs. */
  override get previewChannels(): string[] {
    return this.view<string[]>('preview_channels') ?? [];
  }

  override expectsFrames(camera: string): boolean {
    return this.acquisition !== undefined || (this.previewing && this.previewChannels.includes(camera));
  }

  get previewing(): boolean {
    return this.activity('preview') !== undefined;
  }

  get acquisition(): AcquisitionInfo | undefined {
    return this.activity<AcquisitionInfo>('acquisition');
  }

  /**
   * The plan of a task, or the issue that says why it has none, such as `task.plan.sensor_missing`, at
   * `['plan', <index>]`. Undefined until the feed sends it. An issue has a `code`, a plan has none.
   */
  planned(taskId: string): PlannedTask | Issue | undefined {
    return this.view<PlannedTask | Issue>(`planned_tasks.${taskId}`);
  }

  footprint(id: string): CameraFootprint | undefined {
    return this.view<CameraFootprint>(`footprints.${id}`);
  }

  /** What the plan needs on each disk of the storage, as the instrument last worked it out. */
  get storageSpace(): StorageSpace[] {
    return this.view<StorageSpace[]>('storage_space') ?? [];
  }

  /** Null while a task has no plan. Start compares it with the plan it runs. */
  get planFingerprint(): string | null {
    return this.view<string | null>('plan_fingerprint') ?? null;
  }

  /** The span, in µm, that 1 capture of the active profile covers on each tiled axis with the stage at 0. */
  get newTaskTile(): Partial<Record<SpecimenAxis, [number, number]>> | null {
    return this.view<Partial<Record<SpecimenAxis, [number, number]>> | null>('new_task_tile_um') ?? null;
  }

  readonly plan = $derived.by(
    () => new SpimPlan(this.instrument.config?.scan.axis ?? 'z', this.instrument.state.get('plan') ?? [], this)
  );

  previewPlan(edit: PlanEdit): Promise<PlanLayout> {
    return this.query('preview_plan', edit);
  }

  /** Applied as 1 edit, to the settings every later run writes with. */
  updateWriterSettings(fields: Partial<WriterSettings>): Promise<void> {
    return this.edits.run(() => this.command('update_writer_settings', fields));
  }

  /**
   * A new task of `kind` at the stage position `at`, with the defaults' settings, the active profile and a free
   * `task_<n>` id. A bounding box starts as 1 capture of the active profile around `at` when that fits in the specimen
   * range, and every other outline as `at` alone. The scan axis starts at `at`, as deep as the last task. Undefined
   * until the state and a profile are known, and when `at` lies outside the specimen range.
   */
  draftTask(kind: OutlineKind, at: Partial<Record<SpecimenAxis, number>>): Omit<SpimTask, 'metadata'> | undefined {
    const state = this.instrument.state;
    const config = this.instrument.config;
    const defaults = state.get('task');
    const profile = this.activeProfile ?? state.profileIds[0];
    if (!config || !defaults || profile === undefined) return undefined;
    const scan = config.scan.axis;
    const [a, b] = tiledAxes(scan);
    const [atA, atB, start] = [at[a], at[b], at[scan]];
    if (atA === undefined || atB === undefined || start === undefined) return undefined;
    const fits = (point: Point) =>
      [a, b].every((axis) => {
        const range = this.stage.specimen[axis];
        const value = point[axis] ?? 0;
        return !range || (value >= Math.min(...range) && value <= Math.max(...range));
      });
    const center = { [a]: atA, [b]: atB };
    if (!fits(center)) return undefined;
    const [spanA, spanB] = [this.newTaskTile?.[a], this.newTaskTile?.[b]];
    const box =
      spanA && spanB
        ? [
            { [a]: atA + spanA[0], [b]: atB + spanB[0] },
            { [a]: atA + spanA[1], [b]: atB + spanB[1] }
          ]
        : undefined;
    const points = kind === 'bounding_box' && box?.every(fits) ? box : [center];
    const plan = state.get('plan') ?? [];
    const last = plan.at(-1)?.region.bounds;
    const depth = last ? Math.abs(last[1] - last[0]) : SpimSession.#DEPTH_UM;
    const taken = new Set(plan.map((task) => task.id));
    let n = taken.size + 1;
    while (taken.has(`task_${n}`)) n += 1;
    return {
      ...defaults,
      id: `task_${n}`,
      profiles: [profile],
      positions: {},
      sample: null,
      region: { outline: { kind, points }, bounds: [start, start + depth] }
    };
  }

  /** Added at the end of the plan, as 1 edit. */
  addTask(task: Omit<SpimTask, 'metadata'> & { metadata?: Record<string, unknown> }): Promise<void> {
    return this.edits.run(() => this.command('add_task', { task }));
  }

  /** Applied as 1 edit. The task keeps its place. */
  updateTask(id: string, fields: SpimTaskFields): Promise<void> {
    return this.edits.run(() => this.command('update_task', { task_id: id, ...fields }));
  }

  /** The command replaces the entire map. Resetting one device keeps the other overrides. */
  setTaskPosition(task: SpimTask, device: string, rule?: PositionRule): Promise<void> {
    const positions = { ...task.positions };
    if (rule === undefined) delete positions[device];
    else positions[device] = rule;
    return this.updateTask(task.id, { positions });
  }

  /** Applied as 1 edit. */
  /** The task keeps its place in the plan. */
  renameTask(id: string, newId: string): Promise<void> {
    return this.edits.run(() => this.command('rename_task', { task_id: id, new_id: newId }));
  }

  /** A group changes field by field: `{ chamber: { medium: 'water' } }` keeps the group's other fields. */
  updateTaskMetadata(id: string, fields: Record<string, unknown>): Promise<void> {
    return this.edits.run(() => this.command('update_task_metadata', { task_id: id, fields }));
  }

  removeTasks(ids: string[]): Promise<void> {
    return this.edits.run(() => this.command('remove_tasks', { task_ids: ids }));
  }

  /** `ids` names each task 1 time. Applied as 1 edit. */
  reorderTasks(ids: string[]): Promise<void> {
    return this.edits.run(() => this.command('reorder_tasks', { task_ids: ids }));
  }

  /**
   * Runs into the instrument's storage, with this browser's name as its operator. Refused when the plan is no longer the one `fingerprint` names. `name` is the
   * run's own, which its folder can carry. Returns the new acquisition's id.
   */
  startAcquisition(name: string | null, fingerprint: string | null): Promise<string> {
    return this.command<string>('start_acquisition', { name, plan_fingerprint: fingerprint });
  }

  /** A running preview restarts. */
  setPreviewChannels(cameras: string[]): Promise<void> {
    return this.command('set_preview_channels', { channels: cameras });
  }

  /**
   * Null selects the whole sensor. Returns the region the camera took. Kept in the profile when the camera is one of
   * its channels. Not undoable.
   */
  setCameraRegion(camera: string, region: AreaROI | null): Promise<AreaROI> {
    return this.edits.run(() => this.command<AreaROI>('set_camera_region', { camera, region }));
  }

  /** No-op while a preview runs. */
  startPreview(): Promise<void> {
    return this.command('start_preview');
  }

  /** No-op when none runs. */
  stopPreview(): Promise<void> {
    return this.command('stop_preview');
  }

  /** Finished volumes stay on disk. No-op when none runs. */
  stopAcquisition(): Promise<void> {
    return this.command('stop_acquisition');
  }
}
