<script lang="ts">
  import type { ComponentProps } from 'svelte';

  import * as Overlay from '../../overlay';
  import { moveFocus } from '../controls/display.svelte';
  import Display from '../controls/DisplayControls.svelte';
  import DragMode from '../controls/DragMode.svelte';
  import Framing from '../controls/Framing.svelte';
  import Orientation from '../controls/Orientation.svelte';

  let {
    fitGroups,
    actions,
    edge = 'top',
    align = 'start',
    ...item
  }: Overlay.IntrinsicItemProps & ComponentProps<typeof Framing> = $props();
</script>

<Overlay.Item id="toolbar" label="toolbar" {edge} {align} {...item}>
  <div
    class="groups"
    role="toolbar"
    aria-label="Viewer controls"
    tabindex="-1"
    onkeydown={(event) => moveFocus(event, event.currentTarget, true)}
  >
    <Display>
      <Framing {fitGroups} {actions} />
    </Display>
    <DragMode />
    <Orientation />
  </div>
</Overlay.Item>

<style>
  .groups {
    max-width: 100%;
    display: flex;
    flex-wrap: wrap;
    justify-content: var(--overlay-x);
    align-items: flex-start;
    gap: calc(1.5 * var(--spacing));
    pointer-events: none;
  }
</style>
