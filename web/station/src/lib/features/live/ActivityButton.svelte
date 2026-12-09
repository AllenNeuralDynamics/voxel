<script module lang="ts">
  let open = $state(false);

  /** Whether the question before an acquisition stops is open. */
  export class StopConfirm {
    static get open(): boolean {
      return open;
    }

    static set open(value: boolean) {
      open = value;
    }
  }
</script>

<script lang="ts">
  import { getVoxelStation } from '$lib/context.svelte';
  import { SpimSession } from '$lib/core/spim.svelte';
  import { shortcutText, useShortcut } from '$lib/ui/shortcuts';
  import { Button, Dialog } from '@voxel/kit';
  import { reportFailure } from '@voxel/kit/failures';

  /** Starts or stops a SPIM preview or acquisition. Sized to its longest label so the bar does not shift. */
  const station = getVoxelStation();
  const spim = $derived(station.sessionOf(SpimSession));
  const acquisition = $derived(spim?.acquisition);

  useShortcut('startLive', () => {
    if (spim && !acquisition && !spim.previewing) reportFailure(spim.startPreview());
  });
  // Live stops at once. An acquisition asks first, with the focus on its stop button, so Enter confirms.
  useShortcut('stop', () => {
    if (acquisition) StopConfirm.open = !acquisition.stopping;
    else if (spim?.previewing) reportFailure(spim.stopPreview());
  });

  function stopAcquisition(): void {
    StopConfirm.open = false;
    reportFailure(spim?.stopAcquisition());
  }
</script>

{#if spim}
  {#if acquisition}
    <Button
      variant="danger"
      size="md"
      class="w-42 shrink-0 whitespace-nowrap"
      disabled={acquisition.stopping}
      title={`Stop acquisition (${shortcutText('stop')})`}
      onclick={() => (StopConfirm.open = true)}
    >
      {acquisition.stopping ? 'Stopping…' : 'Stop acquisition'}
    </Button>
  {:else if spim.previewing}
    <Button
      variant="danger"
      size="md"
      class="w-42 shrink-0 whitespace-nowrap"
      title={`Stop (${shortcutText('stop')})`}
      onclick={() => spim.stopPreview()}>Stop</Button
    >
  {:else}
    <Button
      size="md"
      class="w-42 shrink-0 whitespace-nowrap"
      title={`Start preview (${shortcutText('startLive')})`}
      onclick={() => spim.startPreview()}>Preview</Button
    >
  {/if}

  <Dialog.Root bind:open={StopConfirm.open}>
    <Dialog.Content
      size="sm"
      showCloseButton={false}
      onOpenAutoFocus={(event) => {
        event.preventDefault();
        document.getElementById('stop-acquisition-confirm')?.focus();
      }}
    >
      <Dialog.Header>
        <Dialog.Title>Stop acquisition</Dialog.Title>
      </Dialog.Header>
      <Dialog.Footer>
        <Button variant="secondary" onclick={() => (StopConfirm.open = false)}>Cancel</Button>
        <Button id="stop-acquisition-confirm" variant="danger" onclick={stopAcquisition}>Stop acquisition</Button>
      </Dialog.Footer>
    </Dialog.Content>
  </Dialog.Root>
{/if}
