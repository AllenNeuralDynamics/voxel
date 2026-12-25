import type { StreamTier } from './device';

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

export const SPECIMEN_AXES = ['x', 'y', 'z'] as const;
export type SpecimenAxis = (typeof SPECIMEN_AXES)[number];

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

/** 1 pin of 1 device. */
export interface Port {
  device: string;
  pin: string;
}

/** 1 wire of the rig: from a pin of a signal generator to the device pins it drives. */
export interface Wire {
  name: string;
  from: Port;
  to: Port[];
  config: DigitalWire | AnalogWire;
}

/** The wires of a rig, as `rig.yaml`'s `wiring` gives them, and what connects to what. */
export class Wires {
  readonly all: Wire[];

  constructor(wiring: Wiring) {
    this.all = Object.entries(wiring).flatMap(([generator, outputs]) =>
      Object.entries(outputs).map(([name, config]) => ({
        name,
        from: { device: generator, pin: config.pin },
        to: config.to.map(Wires.#port),
        config
      }))
    );
  }

  /** The wires that go out of a generator. */
  from(generator: string): Wire[] {
    return this.all.filter((wire) => wire.from.device === generator);
  }

  /** The wires that drive a pin of `device`. */
  into(device: string): Wire[] {
    return this.all.filter((wire) => wire.to.some((port) => port.device === device));
  }

  /** The pins at the other end of the wires on 1 pin: the device pins a generator pin drives, or the generator pin
   * that drives a device pin. */
  ends(device: string, pin: string): Port[] {
    return this.all.flatMap((wire) => {
      if (wire.from.device === device && wire.from.pin === pin) return wire.to;
      return wire.to.some((port) => port.device === device && port.pin === pin) ? [wire.from] : [];
    });
  }

  /** Written `device/pin` in the file. */
  static #port(text: string): Port {
    const at = text.indexOf('/');
    return { device: text.slice(0, at), pin: text.slice(at + 1) };
  }
}
