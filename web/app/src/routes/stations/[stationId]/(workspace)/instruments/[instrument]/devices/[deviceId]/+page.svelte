<script lang="ts">
  import { page } from '$app/state';
  import DevicePanel from '$lib/ui/devices/DevicePanel.svelte';
  import PartPanel from '$lib/ui/devices/PartPanel.svelte';
  import { useAppBar } from '$lib/ui/shell/app-bar/app-bar.svelte';
  import { useInstrumentSelection } from '$lib/ui/shell/selection.svelte';

  const selection = useInstrumentSelection();
  const name = $derived(page.params.instrument ?? '');
  const id = $derived(page.params.deviceId ?? '');

  useAppBar(() => ({
    crumbs: [{ label: 'Devices', href: selection.href(name, 'devices') }, { label: id }]
  }));
</script>

<div class="page-body h-full">
  {#if selection.instrument?.config?.parts[id]}
    <PartPanel {id} />
  {:else}
    <DevicePanel {id} />
  {/if}
</div>
