<script lang="ts">
  import { ObjectView } from '@voxel/kit';

  import { useRun } from '../../run.svelte';
  const run = useRun();
</script>

<ObjectView data={run.acquisition.record.instrument_config} expandDepth={2} />
