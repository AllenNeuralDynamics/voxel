<script lang="ts">
  import type { ComponentProps } from 'svelte';

  import Readout from '../controls/Readout.svelte';
  import Coordinates from './Coordinates.svelte';
  import Gizmo from './Gizmo.svelte';
  import ScaleBar from './ScaleBar.svelte';
  import Toolbar from './Toolbar.svelte';

  let {
    fitGroups,
    actions,
    readout,
    hoverInfo,
    coordinates
  }: Pick<ComponentProps<typeof Toolbar>, 'fitGroups' | 'actions'> & {
    /** Format the hovered row without rebuilding geometry when live values change. */
    readout?: ComponentProps<typeof Readout>['format'];
    /** Supply structured tooltip content using the hit and its default label. */
    hoverInfo?: ComponentProps<typeof Readout>['children'];
    /** Opt in with true for µm or supply a display unit. */
    coordinates?: boolean | ComponentProps<typeof Coordinates>['unit'];
  } = $props();
</script>

<Toolbar {fitGroups} {actions} />
<Gizmo />
<ScaleBar />
{#if coordinates}<Coordinates align="end" unit={coordinates === true ? undefined : coordinates} />{/if}
<Readout format={readout} children={hoverInfo} />
