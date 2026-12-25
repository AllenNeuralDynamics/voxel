import type { SampleEnvelope } from '$lib/models/instrument/signals';

export const BASE_POINTS = 4096;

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

/** The parts of 1 cycle in view, when the base is coarser than 1 group a pixel: 1 part, or 2 across a cycle start. */
export function detailParts(
  rate: number,
  duration: number,
  view: { a: number; b: number },
  pixels: number
): { span: [number, number]; points: number }[] {
  const samples = Math.round(rate * duration);
  const shownSamples = (view.b - view.a) * rate;
  if (!rate || !duration || Math.ceil(samples / BASE_POINTS) <= shownSamples / pixels) return [];
  const [first, last] = [Math.floor(view.a / duration), Math.floor(view.b / duration)];
  const [a, b] = [view.a - first * duration, view.b - last * duration];
  const spans: [number, number][] =
    first === last
      ? [[a, b]]
      : [
          [a, duration],
          [0, b]
        ];
  return spans.map(([low, high]) => ({
    span: [low, high],
    points: Math.max(1, Math.ceil((2 * pixels * (high - low)) / (view.b - view.a)))
  }));
}

/** The line of 1 lane in its box, in columns: held steps, or each column's lowest and highest value when zoomed out. */
export function tracePath(
  trace: Trace,
  rate: number,
  { shown, columns, span }: { shown: { a: number; b: number }; columns: number; span: number },
  yOf: (value: number) => number
): { d: string; from: number; to: number } {
  if (!rate) return { d: '', from: 0, to: 0 };
  const dt = 1 / rate;
  const xOf = (t: number): number => ((t - shown.a) / (shown.b - shown.a)) * columns;
  const tOf = (x: number): number => shown.a + (x / columns) * (shown.b - shown.a);
  const k0 = Math.floor(Math.max(0, shown.a) / dt);
  const k1 = Math.ceil(Math.min(shown.b, span) / dt);
  const parts: string[] = [];
  const move = (): string => (parts.length ? 'L' : 'M');
  if ((shown.b - shown.a) / dt / columns <= 2) {
    for (let k = k0; k < k1; k++) {
      const range = trace.between(k, k + 1);
      if (!range) continue;
      const [x0, x1] = [xOf(k * dt).toFixed(1), xOf((k + 1) * dt).toFixed(1)];
      parts.push(`${move()}${x0},${yOf(range[1]).toFixed(1)}L${x1},${yOf(range[1]).toFixed(1)}`);
      if (range[0] !== range[1]) parts.push(`L${x1},${yOf(range[0]).toFixed(1)}`);
    }
  } else {
    const last = Math.ceil(xOf(k1 * dt));
    for (let x = Math.floor(xOf(k0 * dt)); x < last; x++) {
      const from = Math.max(k0, Math.floor(tOf(x) / dt));
      const to = Math.min(k1, Math.max(from + 1, Math.floor(tOf(x + 1) / dt)));
      const range = trace.between(from, to);
      if (range) parts.push(`${move()}${x},${yOf(range[1]).toFixed(1)}L${x},${yOf(range[0]).toFixed(1)}`);
    }
  }
  return { d: parts.join(''), from: xOf(k0 * dt), to: xOf(k1 * dt) };
}
