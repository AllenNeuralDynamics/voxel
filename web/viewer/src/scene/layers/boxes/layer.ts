import { itemColor, read, type Accessor, type Box, type DataProps, type RGB } from '../../geometry.ts';
import { createPrimitive, type PrimitiveDisplay, type PrimitiveProps, type Content } from '../../layer.ts';
import type { BoxGeometry } from './geometry';

export interface Fill {
  color?: RGB;
  opacity?: number;
  planarOnly?: boolean;
}

/** Width and dash lengths are in CSS pixels, independent of zoom. */
export interface Stroke {
  color?: RGB;
  opacity?: number;
  width?: number;
  dash?: readonly [number, number];
}

export interface BoxDisplay<Interactive = boolean | readonly boolean[]> extends PrimitiveDisplay<Interactive> {
  /** Background geometry draws first and never writes to the scene depth buffer. */
  placement?: 'background' | 'scene';
}

export interface Appearance<T> {
  color?: Accessor<T, RGB>;
  fill?: Accessor<T, false | Fill>;
  stroke?: Accessor<T, false | Stroke>;
}

export type BoxProps<T, Shape = Box> = DataProps<T, Shape> &
  PrimitiveProps<T> & { placement?: BoxDisplay['placement']; highlight?: Appearance<T> | false } & Appearance<T>;

export interface BoxStyle {
  fill?: RGB;
  fillOpacity: number;
  planarOnly?: boolean;
  stroke?: RGB;
  strokeOpacity: number;
  width: number;
  dash?: readonly [number, number];
}

export function boxStyle<T>(item: T, index: number, paint: Appearance<T>, base?: BoxStyle): BoxStyle {
  const color = read(paint.color, item, index);
  const fill = read(paint.fill, item, index);
  const stroke = read(paint.stroke, item, index);
  const fallback = base ? undefined : itemColor(item, index);
  const face = (fill ? fill.color : undefined) ?? color ?? base?.fill ?? fallback;
  const edge = (stroke ? stroke.color : undefined) ?? color ?? base?.stroke ?? fallback;
  // Explicit highlight paint can turn a disabled channel back on. Omitted paint inherits it.
  const faceBase = fill && !base?.fillOpacity ? undefined : base;
  const edgeBase = stroke && !base?.width ? undefined : base;
  const dash = stroke && stroke.dash !== undefined ? stroke.dash : base?.dash;
  return {
    fill: face ? [...face] : undefined,
    fillOpacity: fill === false ? 0 : (fill?.opacity ?? faceBase?.fillOpacity ?? 1),
    planarOnly: fill ? (fill.planarOnly ?? base?.planarOnly) : base?.planarOnly,
    stroke: edge ? [...edge] : undefined,
    strokeOpacity: stroke === false ? 0 : (stroke?.opacity ?? edgeBase?.strokeOpacity ?? 1),
    width: stroke === false ? 0 : (stroke?.width ?? edgeBase?.width ?? 1),
    dash: dash && [...dash]
  };
}

export function boxStyles<T>(data: readonly T[], paint: Appearance<T> = {}) {
  const items = data.map((item, index) => boxStyle(item, index, paint));
  return {
    items,
    filled: items.some((item) => item.fillOpacity > 0),
    outlined: items.some((item) => item.strokeOpacity > 0 && item.width > 0)
  };
}

export interface BoxContent extends Content {
  geometry: BoxGeometry;
  highlights?: ReadonlyMap<number, BoxStyle>;
  styles?: ReturnType<typeof boxStyles>;
  display?: BoxDisplay;
}

export function boxPrimitive(content: BoxContent) {
  return createPrimitive({ kind: 'boxes', content });
}
