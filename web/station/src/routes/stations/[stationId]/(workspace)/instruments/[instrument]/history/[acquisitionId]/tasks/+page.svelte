<script lang="ts">
  import { OUTLINE_LABELS, type SpimTask } from '$lib/core/spim.svelte';
  import type { MetadataSchemaChoice, SpecimenAxis } from '$lib/core/types';
  import { SPATIAL_UNITS } from '$lib/features/run/StageNumericField.svelte';
  import FactTable from '$lib/ui/FactTable.svelte';
  import { Prefs } from '$lib/ui/prefs';
  import { Section } from '@voxel/kit';
  import { displayName } from '@voxel/kit/format';

  import { getShownAcquisition } from '../acquisition';

  const shown = getShownAcquisition();
  const record = $derived(shown.record);
  const plan = $derived((record.instrument_state.plan ?? []) as SpimTask[]);
  const metadataType = $derived(record.instrument_state.metadata_schema as MetadataSchemaChoice | undefined);
  const scanAxis = $derived((record.instrument_config.scan as { axis?: string } | undefined)?.axis ?? 'z');
  const unit = $derived(SPATIAL_UNITS[Prefs.spatialUnit.get()]);
  const span = (values: number[]): string =>
    `${(Math.min(...values) / unit.scale).toFixed(unit.decimals)} to ${(Math.max(...values) / unit.scale).toFixed(unit.decimals)} ${unit.label}`;
  // A task's rows: its specimen, region and overlap, then each metadata field, with "–" when it has no value.
  const factsOf = (task: SpimTask): [string, unknown][] => {
    const points = task.region.outline.points;
    const axes = [...new Set(points.flatMap((point) => Object.keys(point) as SpecimenAxis[]))];
    return [
      ['Specimen', task.specimen?.name ?? '–'],
      ['Outline', OUTLINE_LABELS[task.region.outline.kind]],
      ...axes.map((axis): [string, string] => [axis.toUpperCase(), span(points.map((point) => point[axis] ?? 0))]),
      [scanAxis.toUpperCase(), span(task.region.bounds)],
      [
        'Overlap',
        Object.entries(task.overlap)
          .map(([axis, value]) => `${axis.toUpperCase()} ${value}`)
          .join(', ')
      ],
      ...Object.entries(task.metadata).map(([field, value]): [string, unknown] => [
        metadataType?.body.properties?.[field]?.title ?? displayName(field),
        value === '' || value == null ? '–' : value
      ])
    ];
  };

  // A fact that every task has with the same value shows 1 time, above the tasks.
  const taskFacts = $derived.by(() => {
    const each = plan.map((task) => ({ id: task.id, facts: factsOf(task) }));
    const text = (value: unknown): string => JSON.stringify(value);
    const shared = ([label, value]: [string, unknown]): boolean =>
      each.length > 1 &&
      each.every(({ facts }) => facts.some(([other, found]) => other === label && text(found) === text(value)));
    return {
      shared: each[0]?.facts.filter(shared) ?? [],
      tasks: each.map(({ id, facts }) => ({ id, facts: facts.filter((fact) => !shared(fact)) }))
    };
  });
</script>

<!-- What each task imaged, and what was written about it. -->
{#if taskFacts.shared.length > 0}
  <Section heading="All tasks"><FactTable rows={taskFacts.shared} /></Section>
{/if}
{#each taskFacts.tasks as task (task.id)}
  <!-- Section's look, with a heading that wraps: a task name can be long. -->
  <section class="flex flex-col gap-1.5">
    <h2 class="text-sm wrap-anywhere text-fg-muted">{task.id}</h2>
    {#if task.facts.length > 0}
      <FactTable rows={task.facts} />
    {:else}
      <p class="frame-tinted px-3 py-2 text-sm text-fg-muted">The facts of all tasks only</p>
    {/if}
  </section>
{/each}
