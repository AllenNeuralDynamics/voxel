import type { ErrorInfo, Issue } from '@voxel/kit/failures';

import type { Timeline, TuningField } from './signals';

export type StreamTier = 'fast' | 'normal' | 'slow';

export interface PropertyInfo {
  name: string;
  label: string;
  desc?: string | null;
  dtype: string;
  access: 'ro' | 'rw';
  units: string;
  stream: StreamTier | null;
}

export interface OperationInfo {
  name: string;
  label: string;
  desc?: string | null;
  intent: 'create' | 'update' | 'delete' | 'query' | 'action' | 'failsafe';
  resource?: string | null;
  key?: string | null;
  verb?: string | null;
  params: Record<string, unknown>;
  returns: Record<string, unknown>;
}

/** An operation argument as a form needs it. `other` is a shape with no fields of its own, such as a list. */
export interface OperationParam {
  name: string;
  required: boolean;
  type: 'integer' | 'number' | 'boolean' | 'string' | 'object' | 'other';
  default?: unknown;
  options?: (string | number)[];
  fields?: OperationParam[];
}

/** A `{name}` in the path is the argument `name`. */
export interface HttpOperationInfo extends OperationInfo {
  method: 'GET' | 'POST' | 'PATCH' | 'DELETE';
  path: string;
}

export interface HttpInstrumentInterface {
  id: string;
  kind: string;
  operations: Record<string, HttpOperationInfo>;
  view: Record<string, unknown>;
}

export interface DeviceInterface {
  id: string;
  kind: string;
  streaming: Record<StreamTier, number>;
  operations: Record<string, OperationInfo>;
  props: Record<string, PropertyInfo>;
}

export type PropResult = { ok: true; value: unknown } | { ok: false; error: unknown };

export interface PropResults {
  results: Record<string, PropResult>;
}

/** Passes light to the next node, to several at once, or to 1 node per position. */
export interface OpticalElement {
  to: string | string[] | Record<string, string | string[]>;
}

/** A camera. `width` and `height` are its frame's side directions in specimen axes. */
export interface Detector {
  width: Partial<Record<SpecimenAxis, number>>;
  height: Partial<Record<SpecimenAxis, number>>;
}

/** A node is a device, a part, or `specimen`. */
export type OpticalGraph = Record<string, OpticalElement | Detector>;

export type SpecimenAxis = 'x' | 'y' | 'z';

/** A place or a direction in a plane, in µm: how far right, then how far down. */
export type PlanePoint = [right: number, down: number];

/** Where 1 camera's picture sits in its plane, in µm from the stage position. The point at (s, t), each from 0 to 1,
 * is at `corner + s * width + t * height`. */
export interface LivePicture {
  corner: PlanePoint;
  width: PlanePoint;
  height: PlanePoint;
}

/** `right` and `down` are the plane's screen directions, as unit vectors in the specimen's axes. */
export interface LivePlane {
  right: Record<SpecimenAxis, number>;
  down: Record<SpecimenAxis, number>;
  pictures: Record<string, LivePicture>;
}

/** The instrument's `view.live`. `stream_revision` goes up whenever older frames are no longer valid. */
export interface LiveViewInfo {
  planes: LivePlane[];
  stream_revision: number;
}

export type Span = [low: number, high: number];

/** A rig part that is not a device. `target` names a subclass that adds fields, such as a filter's `band`. */
export interface Part {
  kind: string;
  target?: string;
  details?: Record<string, unknown>;
  [field: string]: unknown;
}

/** `band` is text such as `500 nm`. A null end is open, as for a long-pass filter. */
export interface Filter extends Part {
  kind: 'filter';
  band: [low: string | null, high: string | null];
}

/** In nm. A null end is open. */
export type PassBand = [low: number | null, high: number | null];

/** 1 objective may stand for the objective and its tube lens together. */
export interface Objective extends Part {
  kind: 'objective';
  magnification: number;
}

/** `target` is the driver class and `init` its arguments. `streaming` is seconds between sends per stream tier. */
export interface DeviceConfig {
  target: string;
  init: Record<string, unknown>;
  defaults: Record<string, unknown> | null;
  streaming: Partial<Record<StreamTier, number>>;
  details: Record<string, unknown>;
}

/** A process apart from the station's own. */
export interface NodeConfig {
  kind: 'subprocess' | 'remote';
  address: string | null;
  devices: Record<string, DeviceConfig>;
}

/** `specimen` is the part of the travel where the specimen is. */
export interface StageAxis {
  device: string;
  specimen: Span | null;
}

/** Pins are written `device/pin`. */
export interface DigitalWire {
  pin: string;
  to: string[];
  kind: 'digital';
  off: string | null;
  on: string | null;
  on_time: string | null;
  off_time: string | null;
  repeat_time: string | null;
}

/** `scales` convert between units; `limits` bound each unit. */
export interface AnalogWire {
  pin: string;
  to: string[];
  kind: 'analog';
  unit: string;
  scales: Record<string, Record<string, number[]>>;
  limits: Record<string, Span>;
  park: string;
  travel_time: string | null;
  jerk_time: string | null;
}

export type Wiring = Record<string, Record<string, DigitalWire | AnalogWire>>;

/**
 * As in `rig.yaml`. `autosave` names, per device, the properties a manual change saves into the active profile: a list,
 * or `*` for every writable one.
 */
export interface InstrumentConfig {
  id: string;
  name: string;
  model: string | null;
  target: string;
  parts: Record<string, Part>;
  devices: Record<string, DeviceConfig>;
  nodes: Record<string, NodeConfig>;
  stage: Record<SpecimenAxis, StageAxis>;
  wiring: Wiring;
  optics: OpticalGraph;
  autosave: Record<string, '*' | string[]>;
}

/** Something wrong with the running instrument now, since `since`. It ends by itself when the state changes back. */
export type Alert = Issue & { since: string };

/** `level` is a Python logging level, such as 20. */
export interface LogEntry {
  seq: number;
  emitted_at: string;
  recorded_at: string;
  level: number;
  logger: string;
  message: string;
  node_id: string | null;
  attributes: Record<string, unknown>;
  /** The chain of the error logged with the line, outermost first. Empty when none was. */
  cause: ErrorInfo[];
  /** That error's traceback. A cut one ends with the line "[The traceback is cut here.]". */
  detail: string | null;
}

/** A kind of activity can add fields. */
export interface ActivityInfo {
  kind: string;
  [field: string]: unknown;
}

export interface PropValue<T = unknown> {
  kind: string;
  value: T | null;
  minimum: number | null;
  maximum: number | null;
  step: number | null;
  options: T[] | null;
}

export type ControlMode = 'software' | 'digital' | 'analog' | 'mixed';

export interface StreamInfo {
  frame_index: number;
  input_buffer_size: number;
  output_buffer_size: number;
  dropped_frames: number;
  frame_rate_fps: number;
  data_rate_mbs: number;
  payload_mbs: number | null;
}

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

/** Where a run writes under the storage root: its own folder, and each task's folder, which starts with it. */
export interface AcquisitionFolders {
  run: string;
  tasks: Record<string, string>;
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

/** `at` is in µm; within `margin` of a point the device keeps its position. */
export interface StageFollowRule {
  axis: SpecimenAxis;
  order: string[];
  at: number[];
  margin: number;
}

/** 1 field of a metadata type's JSON Schema. `$ref` points into the schema's `$defs` for a group of fields.
 * `x-voxel-editable` marks a field that stays editable after imaging, such as notes. */
export interface MetadataField {
  type?: 'string' | 'number' | 'integer' | 'boolean' | 'array' | 'object';
  title?: string;
  default?: unknown;
  enum?: string[];
  items?: { type?: string };
  properties?: Record<string, MetadataField>;
  $ref?: string;
  'x-voxel-editable'?: boolean;
}

/** The JSON Schema of the metadata type version that each task's metadata has. */
export interface MetadataSchema extends MetadataField {
  $defs?: Record<string, MetadataField>;
}

/** 1 version of a metadata type of the lab. */
export interface MetadataSchemaRef {
  type_id: string;
  version: number;
}

/** The metadata type version that each task's metadata fits, with its JSON Schema, as a window chose it. The instrument keeps this copy. */
export interface MetadataSchemaChoice extends MetadataSchemaRef {
  body: MetadataSchema;
}

/** 1 metadata type of the lab, with its newest version. */
export interface MetadataType {
  id: string;
  applies_to: 'project' | 'experiment' | 'specimen' | 'procedure';
  name: string;
  version: number;
}

/** How a run names its folders, as path templates: the run's folder, and each task's folder inside it. */
export interface FolderLayout {
  id: string;
  name: string;
  run_folder: string;
  task_folder: string;
  created_at: number;
  created_by: string;
  archived_at: number | null;
}

/** 1 experiment of the lab, with the folder layout of its project. */
export interface Experiment {
  id: string;
  project_id: string;
  name: string;
  folder_layout: FolderLayout;
}

/** The experiment that the runs are for, as a window chose it. The instrument keeps this copy. */
export interface ExperimentChoice {
  id: string;
  name: string;
  folder_layout: FolderLayout;
}

/** The specimen that a task images, as a window chose it. The instrument keeps this copy. */
export interface SpecimenChoice {
  id: string;
  name: string;
}

/** 1 specimen of an experiment. `pending` while the station's outbox has not sent it to the lab yet. */
export interface Specimen {
  id: string;
  experiment_id: string;
  name: string;
  pending: boolean;
}

/** `specimen` is the specimen of the task's experiment that the task images, if any. */
export interface Task {
  id: string;
  profiles: string[];
  specimen: SpecimenChoice | null;
  metadata: Record<string, unknown>;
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

/** `positions` are the same for every profile: 1 position, or a stage-follow rule. `storage` is where the next run writes. */
export interface InstrumentState {
  experiment: ExperimentChoice;
  metadata_schema: MetadataSchemaChoice;
  profiles: Record<string, Profile>;
  positions: Record<string, number | string | StageFollowRule>;
  plan: Task[];
  storage: StorageSpec;
}

/** Null when there is none. */
export interface HistoryState {
  undo_label: string | null;
  redo_label: string | null;
}

export interface ProfileFields {
  label?: string | null;
  desc?: string;
  tuning_knobs?: TuningKnob[];
}

/** In sensor pixels. */
export interface AreaROI {
  x: number;
  y: number;
  w: number;
  h: number;
}

export interface CameraSensor {
  pixel_um: { x: number; y: number };
  size_px: { x: number; y: number };
}

/** `h` is widths and `v` heights. Offsets share the step. */
export interface ROIGrid {
  h: { min: number; max: number; step: number };
  v: { min: number; max: number; step: number };
}

/** Such as `['profiles', 'gfp']`. A path of 1 key is a whole field. */
export type KeyPath = (string | number)[];
