<script lang="ts">
  import './layout.css';
  // Applies the saved theme before any page renders.
  import '@voxel/kit/style';

  import { QueryClientProvider } from '@tanstack/svelte-query';

  import { api, queryClient } from '$lib/api/client';
  import { Hub } from '$lib/models/hub.svelte';
  import { FailureList, provideFailures } from '$lib/ui/diagnostics/failures.svelte';
  import { provideHub } from '$lib/ui/shell/context';
  import favicon from '$lib/ui/shell/favicon.svg';
  import { exposeGoto } from '$lib/ui/shell/windows.svelte';
  import { provideMarks, Marks } from '$lib/ui/spatial/marks.svelte';
  import { Toaster, Tooltip } from '@voxel/kit';
  import { handleFailures } from '@voxel/kit/failures';

  const { children } = $props();
  const failures = provideFailures(new FailureList(api, queryClient));
  handleFailures((error, options) => failures.report(error, options));
  provideHub(new Hub());
  provideMarks(new Marks());
  exposeGoto();
</script>

<svelte:head>
  <title>Voxel</title>
  <link rel="icon" href={favicon} />
</svelte:head>

<QueryClientProvider client={queryClient}>
  <Tooltip.Provider delayDuration={300}>
    {@render children()}
  </Tooltip.Provider>
</QueryClientProvider>

<Toaster position="top-center" />
