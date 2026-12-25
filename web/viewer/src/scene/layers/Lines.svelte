<script lang="ts" generics="T">
  import { registerPrimitive, useLayer } from '../context';
  import { identity, itemColor, read, type LineSource, type DataProps, type Accessor, type RGB } from '../geometry';
  import {
    createPrimitive,
    drawOrder,
    itemRows,
    highlightRows,
    interactionMask,
    primitiveEvents,
    type PrimitiveProps
  } from '../layer';
  import type { Stroke } from './boxes/layer';
  import { lineGeometry, type LineMarker } from './lines';

  interface LineAppearance<T> {
    color?: Accessor<T, RGB>;
    stroke?: Accessor<T, Stroke | false>;
    /** Measured along each independent segment or the entire connected polyline. */
    markers?: Accessor<T, readonly LineMarker[] | false>;
  }

  const layer = useLayer();
  let {
    data,
    geometry,
    itemId,
    itemLabel,
    interactive,
    color,
    stroke,
    markers,
    visible = true,
    opacity = 1,
    priority,
    highlighted = $bindable(),
    highlight,
    ...events
  }: PrimitiveProps<T> &
    DataProps<T, LineSource> &
    LineAppearance<T> & { highlight?: LineAppearance<T> | false } = $props();

  const styles = $derived(
    data.map((item, index) => {
      const style = read(stroke, item, index);
      if (style === false) return false;
      return { color: itemColor(item, index, color), ...style, markers: read(markers, item, index) };
    })
  );
  const shapes = $derived(
    lineGeometry(
      data.map((item, index) => {
        const shape = read(geometry, item, index) ?? (item as LineSource);
        return { ...shape, ...identity(item, index, itemId, itemLabel) };
      }),
      (i) => {
        const style = styles[i];
        return style && (style.opacity ?? 1) > 0 ? (style.width ?? 1) : 0;
      }
    )
  );
  const rows = $derived(itemRows(shapes));
  const order = $derived(drawOrder(data, priority, true));
  const highlights = $derived(
    highlight === false
      ? undefined
      : highlightRows(rows, highlighted, (i) => {
          const base = styles[i];
          if (!highlight) return base && { ...base, width: (base.width ?? 1) + 0.5 };
          const stroke = read(highlight.stroke, data[i], i);
          if (stroke === false || (!base && !stroke)) return false;
          const color = read(highlight.color, data[i], i);
          const markers = read(highlight.markers, data[i], i);
          return { ...base, ...(color && { color }), ...stroke, ...(markers !== undefined && { markers }) };
        })
  );
  const mask = $derived(interactionMask(data, interactive));
  const display = $derived({
    interactive: mask,
    visible: layer.visible && visible,
    opacity: layer.opacity * opacity
  });
  const primitive = createPrimitive({
    kind: 'lines',
    content: {
      get layerId() {
        return layer.id;
      },
      get geometry() {
        return shapes;
      },
      get styles() {
        return styles;
      },
      get order() {
        return order;
      },
      get highlights() {
        return highlights;
      },
      get display() {
        return display;
      }
    }
  });
  registerPrimitive(
    primitive,
    primitiveEvents(
      () => data,
      () => events,
      { get: () => highlighted, set: (id) => (highlighted = id) }
    )
  );
</script>
