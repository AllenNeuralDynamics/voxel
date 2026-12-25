<script lang="ts" generics="T">
  import { registerPrimitive, useLayer } from '../context';
  import {
    identity,
    itemColor,
    read,
    type PointItem,
    type DataProps,
    type Vec3,
    type Accessor,
    type RGB
  } from '../geometry';
  import {
    createPrimitive,
    drawOrder,
    itemRows,
    highlightRows,
    interactionMask,
    primitiveEvents,
    type PrimitiveProps
  } from '../layer';
  import { pointGeometry, type PointStyle } from './points';

  interface PointAppearance<T> {
    color?: Accessor<T, RGB>;
    marker?: Accessor<T, NonNullable<PointStyle['marker']>>;
    size?: Accessor<T, number>;
  }

  const layer = useLayer();
  let {
    data,
    geometry,
    itemId,
    itemLabel,
    interactive,
    color,
    marker = 'circle',
    visible = true,
    opacity = 1,
    priority,
    highlighted = $bindable(),
    highlight,
    size = 8,
    ...events
  }: PrimitiveProps<T> &
    DataProps<T, Vec3, { position: Vec3 }> &
    PointAppearance<T> & { highlight?: PointAppearance<T> | false } = $props();

  const styles = $derived(
    data.map((item, index) => ({
      marker: read(marker, item, index),
      size: read(size, item, index),
      color: itemColor(item, index, color)
    }))
  );
  const shapes = $derived(
    pointGeometry(
      data.map((item, index) => ({
        ...identity(item, index, itemId, itemLabel),
        position: read(geometry, item, index) ?? (item as PointItem).position
      })),
      (i) => styles[i].size
    )
  );
  const rows = $derived(itemRows(shapes));
  const order = $derived(drawOrder(data, priority, true));
  const highlights = $derived(
    highlight === false
      ? undefined
      : highlightRows(rows, highlighted, (i) => {
          const base = styles[i];
          if (!highlight) return { ...base, size: base.size + 2 };
          return {
            marker: read(highlight.marker, data[i], i) ?? base.marker,
            size: read(highlight.size, data[i], i) ?? base.size,
            color: read(highlight.color, data[i], i) ?? base.color
          };
        })
  );
  const mask = $derived(interactionMask(data, interactive));
  const display = $derived({
    interactive: mask,
    visible: layer.visible && visible,
    opacity: layer.opacity * opacity
  });
  const primitive = createPrimitive({
    kind: 'points',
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
