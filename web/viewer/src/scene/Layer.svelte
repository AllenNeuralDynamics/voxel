<script lang="ts">
  import type { Snippet } from 'svelte';

  import { getViewer, provideLayer, type LayerContext } from './context';

  let {
    id,
    label,
    count,
    shortcut,
    grid,
    visible = $bindable(),
    opacity = $bindable(),
    settings,
    children
  }: {
    /** Unique within this viewer. Also identifies the layer in hits, framing and preferences. */
    id: string;
    /** Omit the label to keep this layer out of the built-in menus. */
    label?: string;
    /** Optional count of logical items, independent of the number of shapes. */
    count?: number;
    /** Key hint for a shortcut handled by the layer. */
    shortcut?: string;
    grid?: Snippet;
    visible?: boolean;
    opacity?: number;
    settings?: LayerContext['settings'];
    children?: Snippet;
  } = $props();

  const viewer = getViewer();
  const state = $derived(viewer.view.layer(id));
  const entry = provideLayer({
    get id() {
      return id;
    },
    get label() {
      return label;
    },
    get count() {
      return count;
    },
    get shortcut() {
      return shortcut;
    },
    get grid() {
      return grid;
    },
    get settings() {
      return settings;
    },
    get visible() {
      return visible ?? state.visible;
    },
    set visible(value) {
      if (visible === undefined) state.visible = value;
      else visible = value;
    },
    get opacity() {
      return opacity ?? state.opacity;
    },
    set opacity(value) {
      if (opacity === undefined) state.opacity = value;
      else opacity = value;
    },
    pref: (name, initial, check) => state.pref(name, initial, check)
  });
  $effect(() => viewer.registerLayer(entry));
</script>

{@render children?.()}
