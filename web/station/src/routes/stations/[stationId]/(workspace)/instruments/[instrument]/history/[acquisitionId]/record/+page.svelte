<script lang="ts">
  import type { ExperimentChoice, MetadataSchemaChoice } from '$lib/core/types';
  import FactTable from '$lib/ui/FactTable.svelte';
  import { moment } from '$lib/ui/time';
  import { ObjectView, Section } from '@voxel/kit';

  import { getShownAcquisition } from '../acquisition';

  const shown = getShownAcquisition();
  const record = $derived(shown.record);
  const experiment = $derived(record.instrument_state.experiment as ExperimentChoice | undefined);
  const metadataType = $derived(record.instrument_state.metadata_schema as MetadataSchemaChoice | undefined);
</script>

<!-- The record as it is saved. -->
<FactTable
  rows={[
    ['ID', record.id],
    ['Revision', record.revision],
    ['Host', record.host],
    ['Created', moment(record.created_at)],
    ['Ended', moment(record.ended_at)],
    ['Metadata type', metadataType ? `${metadataType.body.title}, version ${metadataType.version}` : '–'],
    ['Folder layout', experiment?.folder_layout.name ?? '–']
  ]}
/>
<Section heading="State">
  <ObjectView data={record.instrument_state} expandDepth={1} />
</Section>
<Section heading="Config">
  <ObjectView data={record.instrument_config} expandDepth={1} />
</Section>
