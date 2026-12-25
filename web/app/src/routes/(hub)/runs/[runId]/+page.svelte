<script lang="ts">
  import Inspector from './Inspector.svelte';
  import RunProgress from './RunProgress.svelte';
  import VolumeMap from './VolumeMap.svelte';
</script>

<article class="acquisition grid h-full min-w-0 overflow-auto">
  <section class="visual @container flex min-h-0 min-w-0 flex-col" aria-label="Acquisition canvas">
    <div class="relative min-h-0 flex-1 overflow-hidden bg-canvas">
      <VolumeMap />
    </div>
    <RunProgress />
  </section>
  <aside class="inspector @container/inspector relative min-h-0 min-w-0" aria-label="Run inspector">
    <Inspector />
  </aside>
</article>

<style>
  .acquisition {
    grid-template-columns: minmax(0, 1fr);
    grid-template-rows: minmax(19rem, 1.1fr) minmax(18rem, 1fr);
  }
  .inspector {
    border-top: 1px solid var(--line);
  }
  @container run (width >= 55rem) {
    .acquisition {
      grid-template-columns: minmax(0, 1fr) clamp(24rem, 29cqi, 28rem);
      grid-template-rows: minmax(20rem, 1fr);
    }
    .inspector {
      border-top: none;
      border-left: 1px solid var(--line);
    }
  }
</style>
