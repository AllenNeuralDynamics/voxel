import type { StagePosition } from '$lib/api/feed/frames';
import type { SampleChoice, Transform } from '$lib/api/generated';
import type { Issue } from '@voxel/kit/failures';

import { footprint } from '../geometry.ts';
import { SPECIMEN_AXES, type Span, type SpecimenAxis } from './config.ts';
import type { PositionRule, StageFollowRule } from './state.ts';

export interface Task {
  id: string;
  profiles: string[];
  sample: SampleChoice | null;
  metadata: Record<string, unknown>;
}

/** A point of an outline, in µm, on the 2 tiled axes. */
export type Point = Partial<Record<SpecimenAxis, number>>;

export type OutlineKind = 'bounding_box' | 'convex_hull' | 'explicit_points';

/** `bounds` is the span, in µm, on the axis the outline does not name. */
export interface Region {
  outline: { kind: OutlineKind; points: Point[] };
  bounds: [number, number];
}

/** `forward` always starts from the same end; `alternate` goes back and forth. */
export type AxisPath = 'forward' | 'alternate';

/** The end of an axis that a path starts from: its lowest or its highest value. */
export type AxisEnd = 'low' | 'high';

/**
 * A grid's axes are fastest first; `start` gives the end each starts from (low when left out). Explicit points always
 * run in the order they are listed.
 */
export type TileOrder =
  | { kind: 'grid'; axes: Partial<Record<SpecimenAxis, AxisPath>>[]; start?: Partial<Record<SpecimenAxis, AxisEnd>> }
  | { kind: 'nearest_neighbor' }
  | { kind: 'optimized' }
  | { kind: 'as_given' };

export type Iteration = 'position_major' | 'profile_major';

/** The settings a task can take from the defaults. `overlap` is per tiled axis, such as `10 %`. */
export interface TaskDefaults {
  overlap: Partial<Record<SpecimenAxis, string>>;
  path: { scan: Partial<Record<SpecimenAxis, AxisPath>>; tiles: TileOrder };
  iteration: Iteration;
}

export interface SpimTask extends Task, TaskDefaults {
  region: Region;
  /** Only replacements. An omitted device inherits the instrument's current rule. */
  positions: Record<string, PositionRule>;
}

export type SpimTaskFields = Partial<Omit<SpimTask, 'id' | 'metadata'>>;

/** Resolve each device independently. A task can replace a fixed position with a rule or vice versa. */
export function followThresholds(positions: Record<string, PositionRule>, overrides: SpimTask['positions'] = {}) {
  return Object.entries(positions).flatMap(([device, base]) => {
    const override = overrides[device];
    const rule = override ?? base;
    if (typeof rule !== 'object') return [];
    return rule.at.map((at, index) => ({ device, rule, index, at, overridden: override !== undefined }));
  });
}

export type FollowThreshold = ReturnType<typeof followThresholds>[number];

/** Match the position cards' 1 µm spacing. Other devices can cross or share this coordinate. */
export function thresholdRange(rule: StageFollowRule, index: number, travel?: Span): Span {
  return [
    Math.max(travel?.[0] ?? -Infinity, (rule.at[index - 1] ?? -Infinity) + 1),
    Math.min(travel?.[1] ?? Infinity, (rule.at[index + 1] ?? Infinity) - 1)
  ];
}

/** Keep the thresholds when taking over a rule. On a new axis, space them across its specimen range. */
export function followAxis(
  axis: SpecimenAxis,
  current: string | StageFollowRule,
  labels: string[],
  [low, high]: Span
): StageFollowRule {
  if (typeof current === 'object' && current.axis === axis) return current;
  // Start with two slots, including the current one, in hardware order.
  const order =
    typeof current === 'string' ? [labels[0], labels.indexOf(current) > 0 ? current : labels[1]] : current.order;
  const step = (high - low) / order.length;
  const at = order.slice(1).map((_, i) => (step >= 1 ? Math.round(low + (i + 1) * step) : low + (i + 1) * step));
  return { axis, order, at, margin: typeof current === 'string' ? 0 : current.margin };
}

/** Where 1 camera's pixels land with the stage at 0. Pixel row `r`, column `c` is at `origin + r * row + c * column`. */
export interface CameraFootprint {
  camera: string;
  origin_um: Record<SpecimenAxis, number>;
  row_um: Record<SpecimenAxis, number>;
  column_um: Record<SpecimenAxis, number>;
  size_px: { rows: number; columns: number };
}

/** The resolved positions of devices that can vary across the plan, and the camera footprints at those positions. */
export interface Zone {
  devices: Record<string, string | number>;
  cameras: Record<string, Record<string, string>>;
}

/**
 * `stops` are in run order, each the index into the values of the 1st and 2nd tiled axis and its zone's index. The
 * visits are the stops times the task's profiles, in the order of the task's `iteration`.
 */
export interface PlannedTask {
  scan: {
    start_um: number;
    reverse_start_um: Record<string, number>;
    frames: Record<string, number>;
    spacing_um: Record<string, number>;
  };
  overlap: Record<string, Partial<Record<SpecimenAxis, number>>>;
  zones: Zone[];
  axis_values_um: Partial<Record<SpecimenAxis, number[]>>;
  stops: [number, number, number][];
}

export function tiledAxes(scan: SpecimenAxis) {
  return SPECIMEN_AXES.filter((axis) => axis !== scan);
}

/** One stop in a task. Its visits need not be contiguous in acquisition order. */
export interface PlannedStop {
  task: string;
  index: number;
  at: StagePosition;
  zone: Zone;
  volumes: number[];
}

export interface PlannedVolume {
  task: string;
  profile: string;
  stop: number;
  /** The stop's reference position at the forward scan start, independent of travel direction. */
  at: StagePosition;
  /** Resolved stage coordinate of exposure zero, including reverse move rounding. */
  first: number;
  frames: number;
  /** Signed frame spacing in µm. */
  spacing: number;
}

export interface PathSegment {
  kind: 'scan' | 'next-profile' | 'next-stop' | 'next-task';
  /** Visit indices. A scan starts and ends in the same visit. */
  from: number;
  to: number;
  start: StagePosition;
  end: StagePosition;
}

function transition(previous: PlannedVolume, next: PlannedVolume) {
  if (previous.task !== next.task) return 'next-task';
  return previous.stop !== next.stop ? 'next-stop' : 'next-profile';
}

type TaskOrder = Pick<SpimTask, 'id' | 'profiles' | 'iteration' | 'path'>;

interface PlanSource {
  planned(taskId: string): PlannedTask | Issue | undefined;
  footprint(id: string): CameraFootprint | undefined;
}

export type PlanEdit =
  | { task_id: string; region: Region }
  | { task_id?: string; positions: Record<string, StageFollowRule> };

/** Only the tasks affected by a proposed edit, in the same format as the live feed. */
export interface PlanLayout {
  tasks: Record<string, PlannedTask | Issue>;
  footprints: Record<string, CameraFootprint>;
}

export function previewSource(source: PlanSource, layout: PlanLayout): PlanSource {
  return {
    planned: (id) => (Object.hasOwn(layout.tasks, id) ? layout.tasks[id] : source.planned(id)),
    footprint: (id) => layout.footprints[id] ?? source.footprint(id)
  };
}

/** The plan sent by the instrument, indexed both by physical stop and by visit order. */
export class SpimPlan {
  readonly scan: SpecimenAxis;
  readonly stops: PlannedStop[] = [];
  readonly volumes: PlannedVolume[] = [];
  readonly #source: PlanSource;

  constructor(scan: SpecimenAxis, tasks: readonly TaskOrder[], source: PlanSource) {
    this.scan = scan;
    this.#source = source;
    const [a, b] = tiledAxes(scan);
    for (const task of tasks) {
      const planned = source.planned(task.id);
      if (!planned || 'code' in planned) continue;
      // A partial layout cannot supply physical coordinates or a reliable visit order.
      const sweep = planned.scan;
      const alternate = task.path.scan[scan] === 'alternate';
      const aa = planned.axis_values_um[a];
      const bb = planned.axis_values_um[b];
      if (
        !aa ||
        !bb ||
        !Number.isFinite(sweep.start_um) ||
        planned.stops.some(([i, j, z]) => !Number.isFinite(aa[i]) || !Number.isFinite(bb[j]) || !planned.zones[z]) ||
        task.profiles.some(
          (id) =>
            !(sweep.frames[id] > 0) ||
            !(sweep.spacing_um[id] > 0) ||
            (alternate && planned.stops.length > 1 && !Number.isFinite(sweep.reverse_start_um?.[id]))
        )
      )
        continue;
      const stops = planned.stops.map(([i, j, zone], stop): PlannedStop => {
        const at = { [a]: aa[i], [b]: bb[j], [scan]: sweep.start_um } as StagePosition;
        const entry = { task: task.id, index: stop, at, zone: planned.zones[zone], volumes: [] };
        this.stops.push(entry);
        return entry;
      });

      // The instrument alternates by stop number, even for profile-major plans.
      const visit = (stop: PlannedStop, profile: string) => {
        const reverse = alternate && stop.index % 2 === 1;
        const spacing = sweep.spacing_um[profile];
        stop.volumes.push(this.volumes.length);
        this.volumes.push({
          task: task.id,
          stop: stop.index,
          at: stop.at,
          profile,
          first: reverse ? sweep.reverse_start_um[profile] : sweep.start_um,
          frames: sweep.frames[profile],
          spacing: reverse ? -spacing : spacing
        });
      };
      if (task.iteration === 'position_major') {
        for (const stop of stops) for (const profile of task.profiles) visit(stop, profile);
      } else {
        for (const profile of task.profiles) for (const stop of stops) visit(stop, profile);
      }
    }
  }

  /** Stage positions at the first and last exposure of each visit, in acquisition order. */
  *path(): Generator<PathSegment> {
    let previous: StagePosition | undefined;
    for (const [to, volume] of this.volumes.entries()) {
      const { at, first, spacing, frames } = volume;
      const start = { ...at, [this.scan]: first };
      const end = { ...at, [this.scan]: first + spacing * (frames - 1) };
      if (previous) {
        const kind = transition(this.volumes[to - 1], volume);
        yield { kind, from: to - 1, to, start: previous, end: start };
      }
      yield { kind: 'scan', from: to, to, start, end };
      previous = end;
    }
  }

  /** Resolve footprints only for consumers of geometry. A late camera never changes visit numbering. */
  *images(stop: PlannedStop) {
    for (const index of stop.volumes) {
      const volume = this.volumes[index];
      for (const [camera, id] of Object.entries(stop.zone?.cameras[volume.profile] ?? {})) {
        const frame = this.#source.footprint(id);
        if (!frame) continue;
        yield { index, camera, transform: this.#transform(volume, frame) };
      }
    }
  }

  /** Project the planned images onto each physical axis, preserving gaps between stacks. */
  coverage(): Record<SpecimenAxis, Span[]> {
    const spans: Record<SpecimenAxis, Span[]> = { x: [], y: [], z: [] };
    for (const stop of this.stops) {
      for (const { transform } of this.images(stop)) {
        const { center, edges } = footprint(transform);
        // With tilted cameras, all three edges can contribute to the same axis.
        for (const [i, axis] of SPECIMEN_AXES.entries()) {
          const half = edges.reduce((width, edge) => width + Math.abs(edge[i]), 0) / 2;
          spans[axis].push([center[i] - half, center[i] + half]);
        }
      }
    }
    for (const axis of SPECIMEN_AXES) {
      const merged: Span[] = [];
      for (const span of spans[axis].sort((a, b) => a[0] - b[0])) {
        const last = merged.at(-1);
        if (last && span[0] <= last[1]) last[1] = Math.max(last[1], span[1]);
        else merged.push(span);
      }
      spans[axis] = merged;
    }
    return spans;
  }

  #transform(volume: PlannedVolume, frame: CameraFootprint): Transform {
    const { at, frames, spacing } = volume;
    const origin = {
      x: at.x + frame.origin_um.x,
      y: at.y + frame.origin_um.y,
      z: at.z + frame.origin_um.z
    };
    origin[this.scan] = volume.first + frame.origin_um[this.scan];
    const step = { x: 0, y: 0, z: 0 };
    step[this.scan] = spacing;
    return {
      origin,
      shape: [frames, frame.size_px.rows, frame.size_px.columns],
      steps: [step, frame.row_um, frame.column_um]
    };
  }
}
