<script lang="ts">
  import { getLiveView } from '$lib/context.svelte';
  import { displayName } from '@voxel/kit/format';

  import ChannelDisplayMenu from './ChannelDisplayMenu.svelte';
  import LevelsPlot from './LevelsPlot.svelte';

  /** 1 camera's card on the image: its levels plot, and its display menu under its name. */
  let { camera }: { camera: string } = $props();
  const liveView = getLiveView();

  const channel = $derived(liveView.channel(camera));
  const name = $derived(displayName(channel));
</script>

<div class={['card bg-image-card min-w-0 rounded-[2px] px-1.5 pt-1.5 pb-1', !liveView.inPreview(camera) && 'off']}>
  {#if liveView.profileId}
    <ChannelDisplayMenu
      profileId={liveView.profileId}
      {channel}
      {camera}
      label="{name}, {displayName(camera)}"
      side="top"
      triggerClass="name mb-1 flex w-full min-w-0 cursor-pointer items-center px-0.5 text-left text-on-image-muted transition-colors hover:text-on-image aria-expanded:text-on-image"
    >
      <span class="truncate" title={displayName(camera)}>{name}</span>
    </ChannelDisplayMenu>
  {/if}
  <LevelsPlot {camera} />
</div>

<style>
  .card {
    box-shadow: inset 0 0 0 1px #ffffff26;
    font-size: 0.8125rem;
  }
  .off :global(.name) {
    color: #f2f2f259;
  }
</style>
