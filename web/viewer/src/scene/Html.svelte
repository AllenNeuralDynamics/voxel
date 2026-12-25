<script lang="ts">
  import { onMount } from 'svelte';

  import { getViewer } from './context';
  import type { HtmlAnchor } from './html';

  let { position, placement, offset, priority, pinned, onplace, children }: HtmlAnchor = $props();
  const viewer = getViewer();

  onMount(() =>
    viewer.registerHtml({
      get position() {
        return position;
      },
      get placement() {
        return placement;
      },
      get offset() {
        return offset;
      },
      get priority() {
        return priority;
      },
      get pinned() {
        return pinned;
      },
      get onplace() {
        return onplace;
      },
      get children() {
        return children;
      }
    })
  );
</script>
