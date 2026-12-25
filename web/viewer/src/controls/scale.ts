/** The largest 1, 2 or 5 division that fits a quarter of the pane, up to 110 CSS pixels. */
export function scaleBar(pixelsPerMicron: number, availableWidth: number) {
  const max = Math.max(1, Math.min(110, availableWidth * 0.25)) / pixelsPerMicron;
  const unit = 10 ** Math.floor(Math.log10(max));
  const length = unit * (max >= 5 * unit ? 5 : max >= 2 * unit ? 2 : 1);
  const [factor, suffix] = length >= 1000 ? [1000, 'mm'] : length < 1 ? [0.001, 'nm'] : [1, 'µm'];
  return { pixels: length * pixelsPerMicron, label: Number((length / factor).toPrecision(3)) + ' ' + suffix };
}
