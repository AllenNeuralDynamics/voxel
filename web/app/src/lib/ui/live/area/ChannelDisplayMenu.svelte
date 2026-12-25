<script lang="ts">
  import { Popover } from '@voxel/kit';
  import { Live } from '@voxel/viewer';

  let { image }: { image: Live.Image } = $props();
  const choice = $derived(image.colormap);
  const name = $derived(choice ? image.channel?.colormaps?.name(choice) : 'Automatic');
</script>

{#key image.channelKey}
  <Popover.Root>
    <Popover.Trigger
      class="-m-1.5 shrink-0 cursor-pointer rounded-sm p-1.5 hover:bg-tint aria-expanded:bg-tint"
      title="Colormap: {name}"
      aria-label="Display of {image.label}, {image.id} (colormap: {name})"
    >
      <span class="block size-2.5 rounded-full" style:background-color={image.stops.at(-1)}></span>
    </Popover.Trigger>
    <Popover.Content
      class="flex max-h-(--bits-popover-content-available-height) w-[min(22rem,95vw)] flex-col overflow-y-auto p-2.5 data-[state=closed]:pointer-events-none"
      side="left"
      align="start"
      sideOffset={22}
      aria-label="{image.label} display, {image.id}"
    >
      <Live.Controls.ChannelDisplay {image} />
    </Popover.Content>
  </Popover.Root>
{/key}
