<script lang="ts">
  import { createPaneSize, layoutPrefs, Pane, PaneDivider, PaneGroup } from '@voxel/kit/pane';

  import type { LayoutProps } from './$types';
  import { detailMin, detailWidth, listMin, RUNS } from './navigation';
  import RunList from './RunList.svelte';
  import { provideRuns, RunListState } from './runs.svelte';

  let { children }: LayoutProps = $props();
  const runs = provideRuns(new RunListState());
  const { wide, visible, selected } = $derived(runs);
  const split = $derived(wide && visible);
  const listOnly = $derived(!wide && !selected);
  const detailKey = RUNS.preferenceKey + '-detail';

  let frame = $state<HTMLElement | null>(null);
  const listSize = createPaneSize(() => frame, { min: listMin });
  const detailSize = createPaneSize(() => frame, {
    min: detailMin,
    get default() {
      return detailWidth(runs.room);
    },
    fallback: { min: 40, default: 50 },
    persist: detailKey
  });
</script>

<div class="h-full min-w-0 overflow-hidden" bind:clientWidth={runs.width}>
  <span class="invisible absolute w-[1rem]" bind:clientWidth={runs.rem}></span>
  <PaneGroup direction="horizontal" bind:ref={frame} class="h-full min-w-0">
    <Pane
      {...split ? listSize : { defaultSize: visible ? 100 : 0 }}
      id={RUNS.preferenceKey + '-table'}
      order={1}
      class="min-w-0"
      inert={!visible}
      aria-hidden={!visible}
    >
      <RunList />
    </Pane>
    {#if split}
      <PaneDivider ondblclick={() => layoutPrefs.pref('pane:' + detailKey, {}).reset()} />
    {/if}
    <Pane
      {...split ? detailSize : { defaultSize: visible ? 0 : 100 }}
      id={detailKey}
      order={2}
      class="flex min-w-0 flex-col bg-pane"
      inert={listOnly}
      aria-hidden={listOnly}
      data-sveltekit-noscroll
    >
      {#key selected}
        {@render children()}
      {/key}
    </Pane>
  </PaneGroup>
</div>
