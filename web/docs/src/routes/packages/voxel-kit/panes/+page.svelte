<script lang="ts">
  import { resolve } from '$app/paths';
  import DocsHeader from '$lib/DocsHeader.svelte';
  import { BoxSelect, ChartSpline, Layers, PanelLeft, TriangleAlert } from '@voxel/kit/icons';
  import { Pane, PaneDivider, PaneGroup } from '@voxel/kit/pane';

  import { styles } from '../guide-styles';

  const STATES = [
    ['Current page', 'Rail'],
    ['Issue count', 'Status'],
    ['Muted', 'Overlays']
  ];
</script>

<DocsHeader title="Panes" />

<div class={styles.body}>
  <div class="grid grid-cols-[auto_minmax(0,1fr)] items-start gap-x-10">
    <section class={styles.section}>
      <h2 class={styles.heading}>Panes</h2>
      <figure class="flex flex-col gap-1.5">
        <div class="isolate h-56 overflow-hidden frame-bordered">
          <PaneGroup direction="horizontal" class="h-full">
            <Pane defaultSize={40} minSize={20} class="bg-pane p-3">
              <span class="text-sm text-fg-muted">Content</span>
            </Pane>
            <PaneDivider />
            <Pane defaultSize={60} minSize={20} class="bg-canvas p-3">
              <span class="text-sm text-fg-muted">Viewer</span>
            </Pane>
          </PaneGroup>
        </div>
        <figcaption class="px-1 {styles.code}">PaneGroup direction="horizontal"</figcaption>
      </figure>
      <figure class="flex flex-col gap-1.5">
        <div class="isolate h-56 overflow-hidden frame-bordered">
          <PaneGroup direction="vertical" class="h-full">
            <Pane defaultSize={65} minSize={30} class="bg-canvas p-3">
              <span class="text-sm text-fg-muted">Preview</span>
            </Pane>
            <PaneDivider />
            <Pane defaultSize={35} minSize={20} class="bg-pane p-3">
              <span class="text-sm text-fg-muted">Logs</span>
            </Pane>
          </PaneGroup>
        </div>
        <figcaption class="px-1 {styles.code}">PaneGroup direction="vertical"</figcaption>
      </figure>
    </section>
  </div>
</div>
