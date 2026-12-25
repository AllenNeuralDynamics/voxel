<script lang="ts" generics="T">
  import { registerPrimitive, useLayer } from '../../context';
  import { identity, read, type Box } from '../../geometry';
  import { drawOrder, itemRows, highlightRows, interactionMask, primitiveEvents } from '../../layer';
  import { boxGeometry } from './geometry';
  import { boxPrimitive, boxStyles, boxStyle, type BoxProps } from './layer';

  const layer = useLayer();
  let {
    data,
    geometry,
    itemId,
    itemLabel,
    visible = true,
    opacity = 1,
    interactive,
    color,
    fill,
    stroke,
    priority,
    highlighted = $bindable(),
    highlight,
    placement,
    ...events
  }: BoxProps<T> = $props();

  const shapes = $derived(
    boxGeometry(
      data.map((item, index) => {
        const { center, edges } = read(geometry, item, index) ?? (item as Box);
        return { ...identity(item, index, itemId, itemLabel), center, edges };
      })
    )
  );
  const styles = $derived(boxStyles(data, { color, fill, stroke }));
  const rows = $derived(itemRows(shapes));
  const order = $derived(drawOrder(data, priority));
  const highlights = $derived(
    highlight === false
      ? undefined
      : highlightRows(rows, highlighted, (i) => {
          const base = styles.items[i];
          if (highlight) return boxStyle(data[i], i, highlight, base);
          return {
            ...base,
            width: base.width ? base.width + 0.5 : 0,
            fillOpacity: Math.min(1, base.fillOpacity * 1.5)
          };
        })
  );
  const mask = $derived(interactionMask(data, interactive));
  const display = $derived({
    placement,
    interactive: mask,
    visible: layer.visible && visible,
    opacity: layer.opacity * opacity
  });
  const primitive = boxPrimitive({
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
