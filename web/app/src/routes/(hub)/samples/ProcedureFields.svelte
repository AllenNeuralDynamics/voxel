<script lang="ts">
  import { createQuery } from '@tanstack/svelte-query';
  import { untrack } from 'svelte';

  import type { NewProcedure, SampleChoice } from '$lib/api/generated';
  import { Operator } from '$lib/api/operator.svelte';
  import { queries } from '$lib/api/queries';
  import { Button, Combobox, Field, Select } from '@voxel/kit';
  import { displayName } from '@voxel/kit/format';

  import Properties from './Properties.svelte';
  import SampleChoices from './SampleChoices.svelte';

  let { sample }: { sample: SampleChoice } = $props();
  const people = createQuery(() => queries.people());
  const operators = $derived(
    new Map(people.data?.filter((p) => !p.merged_into && !p.left_at).map((p) => [p.id, p.name]))
  );
  let operator = $state(Operator.id);
  const now = new Date();
  const local = new Date(now.getTime() - now.getTimezoneOffset() * 60_000).toISOString().slice(0, 16);
  let start = $state(local);
  let end = $state('');
  let outcome = $state<NewProcedure['status']>('completed');
  let inputs = $state<SampleChoice[]>([untrack(() => sample)]);
  let outputs = $state<SampleChoice[]>([]);
  let properties = $state<Properties>();
  const inputIds = $derived(inputs.map((s) => s.id));
  const outputIds = $derived(outputs.map((s) => s.id));
  const included = $derived(inputIds.includes(sample.id) || outputIds.includes(sample.id));

  export function ready() {
    return properties?.ready() && operators.has(operator) && !!start && included;
  }

  export function read(): NewProcedure {
    const started_at = new Date(start).getTime() * 1000;
    const ended_at = end ? new Date(end).getTime() * 1000 : null;
    if (ended_at !== null && ended_at < started_at) throw new Error('The end time must be at or after the start.');
    return {
      ...properties!.read(),
      performed_by: operator,
      performed_by_name: operators.get(operator)!,
      status: outcome,
      started_at,
      ended_at,
      inputs: inputIds,
      outputs: outputIds
    };
  }
</script>

<Field.Rows class="@max-[23rem]:*:[[role=group]]:grid-cols-1">
  <Properties kind="procedure" bind:this={properties} />
  <Field.Row label="Performed by">
    {#if people.isLoadingError}
      <Button type="button" variant="secondary" onclick={() => people.refetch()}>Retry loading operators</Button>
    {:else}
      <Combobox
        aria-label="Performed by"
        value={operator}
        options={[...operators.keys()]}
        formatLabel={(id) => operators.get(id) ?? id}
        onChange={(id) => (operator = id)}
      />
    {/if}
  </Field.Row>
  <Field.Row label="Started">
    <input type="datetime-local" aria-label="Started" required bind:value={start} />
  </Field.Row>
  <Field.Row label="Ended">
    <input type="datetime-local" aria-label="Ended" min={start} bind:value={end} />
  </Field.Row>
  <Field.Row label="Outcome">
    <Select
      aria-label="Outcome"
      value={outcome}
      options={['completed', 'failed', 'cancelled'] as const}
      formatLabel={displayName}
      onChange={(status) => (outcome = status)}
    />
  </Field.Row>
  <Field.Row label="Inputs">
    <SampleChoices label="Inputs" bind:selected={inputs} exclude={outputIds} />
  </Field.Row>
  <Field.Row label="Outputs">
    <SampleChoices label="Outputs" bind:selected={outputs} exclude={inputIds} />
  </Field.Row>
</Field.Rows>
{#if !included}<p class="text-sm wrap-anywhere text-fg-muted">Include {sample.name} as an input or output.</p>{/if}

<style>
  input {
    min-height: var(--ui-sm);
    padding-inline: 0.4rem;
    border: 1px solid var(--control-line);
    border-radius: var(--radius-sm);
    background: var(--element-bg);
  }
</style>
