<script lang="ts">
  import { getVoxelStation } from '$lib/context.svelte';
  import { SpimSession } from '$lib/core/spim.svelte';
  import { Button, Dialog } from '@voxel/kit';

  /** Starts or stops a SPIM preview or acquisition. Sized to its longest label so the bar does not shift. */
  const station = getVoxelStation();
  const spim = $derived(station.sessionOf(SpimSession));
  const acquisition = $derived(spim?.acquisition);
  let asking = $state(false);

  async function stopAcquisition(): Promise<void> {
    asking = false;
    await spim?.stopAcquisition();
  }
</script>

{#if spim}
  {#if acquisition}
    <Button
      variant="danger"
      size="md"
      class="w-42 shrink-0 whitespace-nowrap"
      disabled={acquisition.stopping}
      onclick={() => (asking = true)}
    >
      {acquisition.stopping ? 'Stopping…' : 'Stop acquisition'}
    </Button>
  {:else if spim.previewing}
    <Button variant="danger" size="md" class="w-42 shrink-0 whitespace-nowrap" onclick={() => spim.stopPreview()}
      >Stop</Button
    >
  {:else}
    <Button size="md" class="w-42 shrink-0 whitespace-nowrap" onclick={() => spim.startPreview()}>Preview</Button>
  {/if}

  <Dialog.Root bind:open={asking}>
    <Dialog.Content size="sm" showCloseButton={false}>
      <Dialog.Header>
        <Dialog.Title>Stop acquisition</Dialog.Title>
      </Dialog.Header>
      <Dialog.Footer>
        <Button variant="secondary" onclick={() => (asking = false)}>Cancel</Button>
        <Button variant="danger" onclick={stopAcquisition}>Stop acquisition</Button>
      </Dialog.Footer>
    </Dialog.Content>
  </Dialog.Root>
{/if}
