import type { Range } from './images.ts';

/** Plain scrolling belongs to the surrounding palette or popover. */
export function histogramWheelDelta(event: WheelEventInit) {
  if (!event.shiftKey) return 0;
  // Some browsers translate Shift + wheel into horizontal motion.
  const delta = event.deltaY || event.deltaX || 0;
  return Math.max(-40, Math.min(40, delta * (event.deltaMode === 1 ? 16 : 1)));
}

/** Keep the intensity under the pointer fixed until the range hits a sensor limit. */
export function zoomHistogram(range: Range, maximum: number, share: number, delta: number): Range {
  const size = range[1] - range[0];
  const span = Math.round(Math.min(maximum, Math.max(1, maximum / 1000, size * Math.exp(delta * 0.002))));
  const low = Math.round(Math.max(0, Math.min(maximum - span, range[0] + (size - span) * share)));
  return [low, low + span];
}

/** Rebin the full sensor histogram into plot columns. A square root keeps the faint tail visible. */
export function histogramPath(bins: readonly number[] | null | undefined, maximum: number, low: number, high: number) {
  if (!bins?.length || high <= low || maximum < 1) return '';
  const columns = 72;
  const counts = new Float64Array(columns);
  const step = (maximum + 1) / bins.length;
  // Weight partially covered bins when zoomed further than the camera histogram's resolution.
  for (let i = 0; i < columns; i++) {
    const from = (low + ((high - low) * i) / columns) / step;
    const to = (low + ((high - low) * (i + 1)) / columns) / step;
    for (let bin = Math.max(0, Math.floor(from)); bin < Math.min(bins.length, Math.ceil(to)); bin++) {
      counts[i] += bins[bin] * (Math.min(bin + 1, to) - Math.max(bin, from));
    }
  }
  const top = Math.max(...counts);
  if (!top) return '';
  let path = 'M0 40';
  for (let i = 0; i < columns; i++) path += 'L' + (i * 2 + 1) + ' ' + (40 - 38 * Math.sqrt(counts[i] / top)).toFixed(2);
  return path + 'L144 40Z';
}
