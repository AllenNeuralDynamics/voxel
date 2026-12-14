<script lang="ts">
  import { page } from '$app/state';
  import { Station } from '$lib/core/station.svelte';
  import type { InstrumentConfig } from '$lib/core/types';
  import ProfileView from '$lib/features/profiles/ProfileView.svelte';
  import FactTable from '$lib/ui/FactTable.svelte';
  import { Label, Section, Select } from '@voxel/kit';
  import { displayName } from '@voxel/kit/format';

  import { getShownAcquisition } from '../acquisition';

  const shown = getShownAcquisition();
  const record = $derived(shown.record);
  const name = $derived(page.params.instrument ?? '');
  // The instrument as the run saved it.
  const past = $derived(
    Station.instrumentOf(name, record.instrument_config as unknown as InstrumentConfig, record.instrument_state, {})
  );
  const profiles = $derived([...new Set(record.visits.map((visit) => visit.profile))]);
  let pickedProfile = $state<string | null>(null);
  const profileId = $derived(
    pickedProfile !== null && profiles.includes(pickedProfile) ? pickedProfile : (profiles[0] ?? '')
  );
</script>

{#if past}
  <!-- The run's own profiles, as it saved them; a value that is different today shows "now" and today's. -->
  <div class="flex items-center justify-between gap-3">
    <Label for="run-profile" class="text-base">Profile</Label>
    <Select
      id="run-profile"
      size="md"
      class="w-56 max-w-full"
      value={profileId}
      options={profiles}
      formatLabel={(id) => past.state.profile(id)?.label || id}
      onChange={(id) => (pickedProfile = id)}
    />
  </div>
  <ProfileView instrument={past} {profileId} shown="run" />
  <Section heading="Writer">
    <FactTable
      rows={Object.entries(record.instrument_state.writer ?? {}).map(([key, value]) => [
        displayName(key),
        String(value)
      ])}
    />
  </Section>
{/if}
