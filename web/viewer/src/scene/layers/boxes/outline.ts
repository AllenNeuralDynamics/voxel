import { project } from '../../camera/camera.ts';
import { foreground, type RenderFrame } from '../../layer';
import { boxCorners, type IndexedBox } from './geometry.ts';
import { boxStyles, type BoxContent } from './layer.ts';

// Each pair differs by exactly one bit. Draw each of the twelve edges once.
const segments = Array.from({ length: 8 }, (_, i) =>
  [1, 2, 4].filter((bit) => !(i & bit)).map((bit) => [i, i | bit])
).flat();

const faces = [
  [0, 1, 3, 2],
  [4, 5, 7, 6],
  [0, 1, 5, 4],
  [2, 3, 7, 6],
  [0, 2, 6, 4],
  [1, 3, 7, 5]
];

export function outlines(
  ctx: CanvasRenderingContext2D,
  content: BoxContent,
  frame: RenderFrame,
  boxes: readonly IndexedBox[] = content.geometry.data
) {
  const { geometry, display } = content;
  const background = display?.placement === 'background';
  const opacity = display?.opacity ?? 1;
  const ink = foreground(frame);
  const styles = content.styles ?? boxStyles(geometry.data);
  ctx.lineCap = 'square';
  for (let i = boxes.length - 1; i >= 0; i--) {
    const box = boxes[content.order?.indices[i] ?? i];
    const points = boxCorners(box).map((corner) => project(frame, corner));
    const style = content.highlights?.get(box.index) ?? styles.items[box.index];
    const stroke = style.stroke ?? ink;
    const width = style.width;
    ctx.beginPath();
    // Keep the outline fallback legible, including items with only a fill.
    if (
      (background || !style.strokeOpacity || !style.width) &&
      style.fillOpacity &&
      (!style.planarOnly || frame.planar)
    ) {
      // The orthographic silhouette is the union of the projected faces.
      // Trace each face with the same winding to blend the fill just once.
      for (const [a, b, c, d] of faces) {
        const [x, y] = points[a];
        const ccw = (points[b][0] - x) * (points[d][1] - y) > (points[b][1] - y) * (points[d][0] - x);
        ctx.moveTo(x, y);
        ctx.lineTo(...points[ccw ? b : d]);
        ctx.lineTo(...points[c]);
        ctx.lineTo(...points[ccw ? d : b]);
        ctx.closePath();
      }
      ctx.fillStyle = 'rgb(' + (style.fill ?? ink).map((x) => 255 * x).join(' ') + ')';
      ctx.globalAlpha = style.fillOpacity * opacity;
      ctx.fill();
    }
    if (!style.strokeOpacity || !style.width || !width) continue;
    ctx.strokeStyle = 'rgb(' + stroke.map((x) => 255 * x).join(' ') + ')';
    ctx.lineWidth = width;
    ctx.setLineDash(style.dash ? [...style.dash] : []);
    ctx.beginPath();
    for (const [start, end] of segments) {
      ctx.moveTo(...points[start]);
      ctx.lineTo(...points[end]);
    }
    ctx.globalAlpha = style.strokeOpacity * opacity;
    ctx.stroke();
  }
}
