import type { Topics } from '$lib/api/feed/topics.svelte';
import type { FolderLayout } from '$lib/api/generated';

import type { MetadataSchemaChoice } from '../metadata';
import type { Span, SpecimenAxis } from './config';
import type { Task } from './plan';
import type { Timeline, TuningField } from './signals';

export type PowerMode = 'full' | 'dim';

/**
 * Text in the device's own unit, such as `100 mW`. Each is 1 value, or 1 per position of `router`. Without `dim`,
 * `full` holds.
 */
export interface Power {
  full: string | Record<string, string>;
  dim: string | Record<string, string> | null;
  router: string | null;
}

/** `field` of the signal on `wire` of `generator`. */
export interface TuningKnob {
  label: string;
  generator: string;
  wire: string;
  field: TuningField;
}

/** The number a tuning knob turns now, its unit, the bounds the generator can play and its step; a null step only clamps. */
export interface Tuned {
  value: number;
  unit: string;
  bounds: Span;
  step: number | null;
}

/** Why a tuning knob turns no number now. A reason of the saved state is an alert instead. */
export interface Untuned {
  reason: string;
}

/** The active profile's tuning knobs by generator, wire and field. A knob with a saved problem is left out. */
export type TuningView = Record<string, Record<string, Partial<Record<TuningField, Tuned | Untuned>>>>;

export interface OperationRequest {
  attr: string;
  args: unknown[];
  kwargs: Record<string, unknown>;
}

/** The saved entries of 1 device in a profile that an update replaces: an empty value or a null position removes it. */
export interface ProfileDeviceFields {
  props?: Record<string, unknown>;
  position?: number | string | null;
  setup?: OperationRequest[];
}

/** What is on at the same moment. `setup` holds the commands each device gets when the profile starts. */
export interface Profile {
  channels: Record<string, Record<string, string>>;
  positions: Record<string, number | string>;
  power: Record<string, Power>;
  props: Record<string, Record<string, unknown>>;
  setup: Record<string, OperationRequest[]>;
  timelines: Record<string, Timeline>;
  tuning_knobs: TuningKnob[];
  desc: string;
  label: string | null;
}

export interface ProfileFields {
  label?: string | null;
  desc?: string;
  tuning_knobs?: TuningKnob[];
}

/** Where an S3 store is: both null for AWS. */
export interface StoreAddress {
  endpoint: string | null;
  region: string | null;
}

/**
 * An object store and a root in it, with the store's address, which the window copies from the lab's stores. With
 * `stage`, each computer writes to its own disk first and copies after.
 */
export interface RemoteTarget {
  store: string;
  root: string;
  stage: boolean;
  address: StoreAddress | null;
}

/** Where a run writes: each computer's own storage root, or `remote`. The run's folders come from its templates. */
export interface StorageSpec {
  remote?: RemoteTarget | null;
}

/** `at` is in µm; within `margin` of a point the device keeps its position. */
export interface StageFollowRule {
  axis: SpecimenAxis;
  order: string[];
  at: number[];
  margin: number;
}

export type PositionRule = number | string | StageFollowRule;

/** A live device can stay within the margin of its previous position. A zone has no previous position. */
export function followPosition(rule: StageFollowRule, coordinate: number, previous?: string): string {
  const index = rule.at.filter((point) => point <= coordinate).length;
  const before = previous === undefined ? -1 : rule.order.indexOf(previous);
  if (before >= 0 && Math.abs(index - before) === 1) {
    const point = rule.at[Math.min(index, before)];
    const stays = index > before ? coordinate < point + rule.margin : coordinate >= point - rule.margin;
    if (stays) return rule.order[before];
  }
  return rule.order[index];
}

/** `positions` are the same for every profile: 1 position, or a stage-follow rule. `storage` is where the next run writes. */
export interface InstrumentState {
  folder_layout: FolderLayout;
  metadata_schema: MetadataSchemaChoice;
  profiles: Record<string, Profile>;
  positions: Record<string, PositionRule>;
  plan: Task[];
  storage: StorageSpec;
}

/**
 * The saved or default state. The feed sends each field and each key of a mapping apart, so reads track only what they
 * touch.
 */
export class State<S extends InstrumentState = InstrumentState> {
  readonly #topics: Topics;

  constructor(topics: Topics) {
    this.#topics = topics;
  }

  get fields(): string[] {
    return this.#topics.names();
  }

  /** The whole field: `profiles` reads every profile. */
  get<K extends keyof S & string>(field: K): S[K] | undefined {
    return this.#topics.whole<S[K]>(field);
  }

  get profileIds(): string[] {
    return this.#topics.names('profiles');
  }

  profile(id: string): S['profiles'][string] | undefined {
    return this.#topics.get<S['profiles'][string]>(`profiles.${id}`);
  }

  /** Reads every field. */
  get value(): Partial<S> {
    return Object.fromEntries(this.fields.map((field) => [field, this.get(field as keyof S & string)])) as Partial<S>;
  }
}
