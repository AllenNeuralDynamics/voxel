<script lang="ts">
  import { SpimSession } from '$lib/models/instrument/spim.svelte';
  import { useStation, useStopConfirmation } from '$lib/ui/shell/context';
  import { shortcutText, useShortcut } from '$lib/ui/shortcuts';
  import { Button, Dialog, Select } from '@voxel/kit';
  import { reportFailure } from '@voxel/kit/failures';

  // Shown once per window, in Live or in the Station app bar when Live is detached.
  const station = useStation();
  const confirmation = useStopConfirmation();
  const confirmId = $props.id();
  const session = $derived(station.session);
  const spim = $derived(station.sessionOf(SpimSession));
  const acquisition = $derived(spim?.acquisition);
  const confirming = $derived(
    !!acquisition && !acquisition.stopping && confirmation.acquisitionId === acquisition.acquisition_id
  );

  function askToStop() {
    if (acquisition && !acquisition.stopping) confirmation.acquisitionId = acquisition.acquisition_id;
  }

  function cancelStop() {
    confirmation.acquisitionId = null;
  }

  useShortcut('startLive', () => {
    if (spim && !acquisition && !spim.previewing) reportFailure(spim.startPreview());
  });
  // Live stops at once. An acquisition asks first, with the focus on its stop button, so Enter confirms.
  useShortcut('stop', () => {
    if (acquisition) askToStop();
    else if (spim?.previewing) reportFailure(spim.stopPreview());
  });

  function stopAcquisition(): void {
    if (!confirming || !spim) return;
    cancelStop();
    reportFailure(spim.stopAcquisition());
  }
</script>

{#if session}
  <Select
    size="md"
    class="w-56 max-w-full shrink"
    prefix="Profile"
    aria-label="Profile"
    value={session.activeProfile}
    options={session.instrument.state.profileIds}
    formatLabel={(id) => session.instrument.state.profile(id)?.label || id}
    onChange={(id) => session.selectProfile(id)}
  />
{/if}

{#if spim}
  {#if acquisition}
    <Button
      variant="danger"
      size="md"
      class="w-42 shrink-0 whitespace-nowrap"
      disabled={acquisition.stopping}
      title={`Stop acquisition (${shortcutText('stop')})`}
      onclick={askToStop}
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

  <Dialog.Root open={confirming} onOpenChange={(open) => !open && cancelStop()}>
    <Dialog.Content
      size="sm"
      showCloseButton={false}
      onOpenAutoFocus={(event) => {
        event.preventDefault();
        document.getElementById(confirmId)?.focus();
      }}
    >
      <Dialog.Header>
        <Dialog.Title>Stop acquisition</Dialog.Title>
      </Dialog.Header>
      <Dialog.Footer>
        <Button variant="secondary" onclick={cancelStop}>Cancel</Button>
        <Button id={confirmId} variant="danger" onclick={stopAcquisition}>Stop acquisition</Button>
      </Dialog.Footer>
    </Dialog.Content>
  </Dialog.Root>
{/if}
