<script lang="ts">
  import { storageFacts } from '$lib/ui/acquisition';
  import RecordFields from '$lib/ui/RecordFields.svelte';
  import { moment } from '$lib/ui/time';
  import { displayName } from '@voxel/kit/format';

  import { useRun } from '../run.svelte';

  const run = useRun();
  const { record, scanAxis, instrument } = $derived(run.acquisition);
  const writer = $derived(record.instrument_state.writer);
  const cameras = $derived(
    Object.values(instrument.config?.optics ?? {}).filter((part) => 'width' in part && 'height' in part)
  );
</script>

<div class="grid grid-cols-1 gap-6 @min-[43rem]/snapshot:grid-cols-2">
  <div class="grid min-w-0 content-start gap-6">
    <section>
      <h3>Hardware</h3>
      <RecordFields
        rows={[
          ['Station', run.stationName],
          ['Instrument', run.instrumentName],
          ['Scan axis', scanAxis?.toUpperCase() ?? '–'],
          ['Cameras', cameras.length || '–']
        ]}
      />
    </section>
    <section>
      <h3>Storage settings</h3>
      <RecordFields
        rows={[...storageFacts(record), ['Folder layout', instrument.state.get('folder_layout')?.name ?? '–']]}
      />
    </section>
  </div>
  <div class="grid min-w-0 content-start gap-6">
    {#if writer && typeof writer === 'object' && Object.keys(writer).length}
      <section>
        <h3>Writer</h3>
        <RecordFields rows={Object.entries(writer).map(([key, value]) => [displayName(key), value])} />
      </section>
    {/if}
    <section>
      <h3>Recording</h3>
      <RecordFields
        rows={[
          ['Host', record.host],
          ['Created', moment(record.created_at)],
          ['Started', moment(record.started_at)],
          ['Instrument ID', record.instrument_config.id]
        ]}
      />
    </section>
  </div>
</div>

<style>
  h3 {
    margin-bottom: 0.625rem;
    font-weight: 500;
  }
</style>
