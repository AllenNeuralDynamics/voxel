import type { Problem } from './station.svelte';
import type { Span } from './types';

/** A quantity is text with its unit, such as `25 ms` or `3.13 V`. */

export type EdgeName = 'start' | 'end';

export interface TimelineEdge {
  timeline: EdgeName;
  offset: string;
}

/** An edge placed relative to another signal in the same timeline. */
export interface SignalEdge {
  signal: string;
  edge: EdgeName;
  offset: string;
}

export type Edge = TimelineEdge | SignalEdge;

/** Rows of `[wanted, sent]` in the wire's unit, rising in both columns. */
export interface Correction {
  rows: [wanted: string, sent: string][];
}

export interface DigitalOn {
  kind: 'on';
  start: Edge;
  end: Edge;
}

export interface DigitalOff {
  kind: 'off';
}

export interface AnalogConstant {
  kind: 'constant';
  value: string;
  correction: Correction | null;
}

/** A dip has `active` below `idle`. */
export interface AnalogPulse {
  kind: 'pulse';
  start: Edge;
  end: Edge;
  idle: string;
  active: string;
  correction: Correction | null;
}

export interface AnalogStaircase {
  kind: 'staircase';
  start: Edge;
  end: Edge;
  first: string;
  last: string;
  steps: number;
  correction: Correction | null;
}

/** Time runs from `0 %` to `100 %` of the window. */
export interface AnalogPoints {
  kind: 'points';
  start: Edge;
  end: Edge;
  points: [time: string, value: string][];
  correction: Correction | null;
}

/** `split` is the rising part of each period; `1` is a sawtooth. */
export interface AnalogWave {
  kind: 'wave';
  start: Edge;
  end: Edge;
  shape: 'triangle' | 'sine' | 'square';
  center: string;
  amplitude: string;
  cycles: number;
  phase: string;
  split: number;
  correction: Correction | null;
}

/** Another wire's volts * `scale` + `offset`, `delay` later. */
export interface AnalogFollow {
  kind: 'follow';
  source: string;
  scale: number;
  offset: string;
  delay: string;
}

/** A digital wire takes `on` and `off`; an analog wire the other kinds. */
export type Signal =
  | DigitalOn
  | DigitalOff
  | AnalogConstant
  | AnalogPulse
  | AnalogStaircase
  | AnalogPoints
  | AnalogWave
  | AnalogFollow;

/** `start` and `end` are the offset of that edge. */
export type TuningField =
  | 'start'
  | 'end'
  | 'delay'
  | 'phase'
  | 'cycles'
  | 'split'
  | 'scale'
  | 'value'
  | 'idle'
  | 'active'
  | 'first'
  | 'last'
  | 'center'
  | 'amplitude'
  | 'offset';

/** A wire with no signal rests: off if digital, at its park value if analog. */
export interface Timeline {
  sample_rate: string;
  duration: string;
  signals: Record<string, Signal>;
}

/**
 * Samples `start` up to `start + step * low.length` of a longer run, in groups of `step`: the lowest and the highest
 * value of each group. With `step` 1, `low` and `high` are the samples themselves.
 */
export interface SampleEnvelope {
  start: number;
  step: number;
  low: number[];
  high: number[];
}

/** What a generator plays, for reading: its sample rate, its length, and each pin's volts as an envelope. */
export interface CycleView {
  sample_rate: string;
  samples: number;
  volts: Record<string, SampleEnvelope>;
}

/** 1 wire in the asked part of a cycle: `ideal` and `smooth` in the wire's unit (in V for a follow), `volts` on its pin. */
export interface RenderedWire {
  ideal: SampleEnvelope;
  smooth: SampleEnvelope;
  volts: SampleEnvelope;
}

/**
 * 1 wire's samples over a cycle of `samples` that repeats, read from the envelopes that were sent: where several hold a
 * sample, the finest one answers. Sample numbers may run past 1 cycle.
 */
export class Trace {
  readonly samples: number;
  readonly #parts: SampleEnvelope[];

  constructor(parts: SampleEnvelope[], samples: number) {
    this.samples = samples;
    this.#parts = parts.filter((part) => part.low.length > 0).toSorted((a, b) => a.step - b.step);
  }

  /** The lowest and highest value that was sent, or null when nothing was. */
  get range(): [number, number] | null {
    let [low, high] = [Infinity, -Infinity];
    for (const part of this.#parts) {
      for (const value of part.low) low = Math.min(low, value);
      for (const value of part.high) high = Math.max(high, value);
    }
    return low <= high ? [low, high] : null;
  }

  /** The lowest and highest value of samples `from` up to `to`, or null when none of them was sent. */
  between(from: number, to: number): [number, number] | null {
    let [low, high] = [Infinity, -Infinity];
    for (let k = from; k < to;) {
      const found = this.#group(k);
      if (!found) {
        k++;
        continue;
      }
      low = Math.min(low, found.low);
      high = Math.max(high, found.high);
      k += found.left;
    }
    return low <= high ? [low, high] : null;
  }

  /** Sample `k` itself, when it was sent 1 by 1; else null. */
  sample(k: number): number | null {
    const found = this.#group(k);
    return found && found.step === 1 ? found.low : null;
  }

  /** The finest group that holds sample `k`, and how many samples of it are left from `k` on. */
  #group(k: number): { low: number; high: number; step: number; left: number } | null {
    const n = this.samples;
    const index = ((k % n) + n) % n;
    for (const part of this.#parts) {
      const group = Math.floor((index - part.start) / part.step);
      if (index < part.start || group >= part.low.length) continue;
      const end = Math.min(n, part.start + (group + 1) * part.step);
      return { low: part.low[group], high: part.high[group], step: part.step, left: Math.max(1, end - index) };
    }
    return null;
  }
}

/** `windows` are each signal's start and end in s. Problem `loc`s start inside the timeline. */
export interface RenderedTimeline {
  wires: Record<string, RenderedWire>;
  windows: Record<string, Span>;
  problems: Problem[];
}
