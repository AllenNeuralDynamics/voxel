<script lang="ts">
  import { createMutation, createQuery } from '@tanstack/svelte-query';

  import type { SampleChoice } from '$lib/api/generated';
  import { mutations, queries } from '$lib/api/queries';
  import { useStation } from '$lib/ui/shell/context';
  import { Combobox } from '@voxel/kit';

  let {
    sample,
    disabled,
    onChange
  }: {
    sample: SampleChoice | null;
    disabled: boolean;
    onChange: (sample: SampleChoice | null) => void;
  } = $props();

  const station = useStation();
  const directory = createQuery(() => queries.stationSamples(station.id));
  const register = createMutation(() => mutations.stationSample);
  const samples = $derived(new Map(directory.data?.map((row) => [row.id, row])));
  const current = $derived(sample && samples.get(sample.id));
  const options = $derived((directory.data ?? []).filter((row) => row.registration !== 'refused').map((row) => row.id));
  const counts = $derived.by(() => {
    const names = new Map<string, number>();
    for (const row of samples.values()) names.set(row.name, (names.get(row.name) ?? 0) + 1);
    return names;
  });

  function label(id: string) {
    const row = samples.get(id);
    if (!row) return id;
    const suffix = (counts.get(row.name) ?? 0) > 1 ? ' (' + id.slice(-6) + ')' : '';
    const pending =
      row.registration === 'waiting' ? ' (not sent yet)' : row.registration === 'syncing' ? ' (syncing)' : '';
    return row.name + suffix + pending;
  }

  // Only the chosen ID and name belong to the task, even if the station is offline.
  function pick(row: SampleChoice | undefined) {
    if (!disabled) onChange(row ? { id: row.id, name: row.name } : null);
  }

  function add(name: string) {
    if (disabled || register.isPending) return;
    register.mutate({ path: { station_id: station.id }, body: { name } }, { onSuccess: pick });
  }
</script>

<div
  class="grid min-w-0 gap-1"
  onfocusin={() => {
    if (directory.isStale && !directory.isFetching) void directory.refetch();
  }}
>
  <Combobox
    size="sm"
    value={sample?.id ?? ''}
    {options}
    formatLabel={label}
    placeholder={sample?.name || 'Type a name'}
    aria-label="Sample"
    disabled={disabled || register.isPending}
    onChange={(id) => pick(samples.get(id))}
    onCreate={add}
  />
  {#if current?.registration === 'refused'}
    <p class="text-sm text-danger-fg">Registration refused. {current.refusal ?? ''}</p>
  {/if}
</div>
