<script lang="ts">
  import { DiscreteAxis, LinearAxis } from '$lib/models/instrument/device';
  import { followAxis, thresholdRange, tiledAxes, type SpimTask } from '$lib/models/instrument/plan';
  import type { PositionRule, StageFollowRule } from '$lib/models/instrument/state';
  import { Prefs } from '$lib/ui/prefs';
  import StageNumericField from '$lib/ui/spatial/StageNumericField.svelte';
  import { SPATIAL_UNITS } from '$lib/ui/spatial/units';
  import { deviceName } from '$lib/ui/spatial/zone-dividers';
  import { Badge, Button, buttonVariants, Field, NumberBox, Popover, Section, Select } from '@voxel/kit';
  import { reportFailure } from '@voxel/kit/failures';
  import { ChevronDown, Minus, Plus } from '@voxel/kit/icons';

  import { usePlan } from './plan.svelte';

  let { task }: { task?: SpimTask } = $props();

  const plan = usePlan();
  const { session, readOnly: disabled } = $derived(plan);
  const devices = $derived(Object.entries(plan.instrument?.state.get('positions') ?? {}));
  const axes = $derived(tiledAxes(plan.scanAxis));
  const unit = $derived(SPATIAL_UNITS[Prefs.spatialUnit.get()]);

  function save(id: string, rule?: PositionRule) {
    if (!session || disabled) return;
    if (!task) return rule === undefined ? undefined : session.setPositionRule(id, rule);
    return session.setTaskPosition(task, id, rule);
  }

  function label(rule: string | StageFollowRule) {
    return typeof rule === 'string' ? rule : 'Follow ' + rule.axis.toUpperCase();
  }

  function source(option: string) {
    return option === 'instrument' ? 'Instrument' : 'Override';
  }

  function key(rule: string | StageFollowRule) {
    return typeof rule === 'string' ? 'slot:' + rule : rule.axis;
  }

  function choices(base: string | StageFollowRule, rule: string | StageFollowRule, slots: string[]) {
    const options = new Map<string, string | StageFollowRule>();
    if (task) options.set('instrument', base);
    for (const slot of slots) options.set(key(slot), slot);
    if (slots.length >= 2) {
      for (const axis of axes) {
        const range = session?.stage.specimen[axis];
        const start = typeof base === 'object' && base.axis === axis ? base : rule;
        if (range) options.set(axis, followAxis(axis, start, slots, range));
      }
    }
    // Keep the saved value visible when the instrument is closed or a slot has gone away.
    options.set(key(rule), rule);
    return options;
  }

  function reorder(rule: StageFollowRule, index: number, slot: string): StageFollowRule {
    // Choosing a slot already in the order swaps the two, preserving every change point.
    const order = rule.order.with(index, slot);
    const other = rule.order.indexOf(slot);
    if (other >= 0) order[other] = rule.order[index];
    return { ...rule, order };
  }

  function append(rule: StageFollowRule, slot: string): StageFollowRule {
    const last = rule.at.at(-1)!;
    const end = session?.stage.specimen[rule.axis]?.[1] ?? last;
    const point = Math.max(last + 1, Math.round((last + end) / 2));
    return { ...rule, order: [...rule.order, slot], at: [...rule.at, point] };
  }
</script>

{#snippet orderEditor(id: string, rule: StageFollowRule, slots: string[], locked: boolean)}
  {@const order = rule.order.join(' → ')}
  {@const next = slots.find((slot) => !rule.order.includes(slot))}
  <Popover.Root>
    <Popover.Trigger
      class={buttonVariants({ variant: 'secondary', size: 'sm', class: 'w-full shrink justify-between font-normal' })}
      aria-label={'Order for ' + deviceName(id) + ', ' + order}
      title={order}
      disabled={locked || slots.length < 2}
    >
      <span class="truncate">{order}</span>
      <ChevronDown class="size-2.5 opacity-50" aria-hidden="true" />
    </Popover.Trigger>
    <Popover.Content align="end" class="flex w-55 flex-col gap-2 p-2.5">
      <div class="flex items-center gap-1">
        <span class="flex-1 text-sm text-fg-muted">Order along {rule.axis.toUpperCase()}</span>
        <Button
          variant="ghost"
          size="icon-sm"
          aria-label="Remove last position"
          title="Remove last position"
          disabled={locked || rule.order.length <= 2}
          onclick={() => reportFailure(save(id, { ...rule, order: rule.order.slice(0, -1), at: rule.at.slice(0, -1) }))}
          ><Minus class="size-3.5" aria-hidden="true" /></Button
        >
        <Button
          variant="ghost"
          size="icon-sm"
          aria-label="Add position"
          title="Add position"
          disabled={locked || next === undefined}
          onclick={() => next !== undefined && reportFailure(save(id, append(rule, next)))}
          ><Plus class="size-3.5" aria-hidden="true" /></Button
        >
      </div>
      {#each rule.order as slot, i (i)}
        <Select
          value={slot}
          options={slots}
          prefix={String(i + 1)}
          disabled={locked}
          aria-label={'Position ' + (i + 1)}
          onChange={(value) => save(id, reorder(rule, i, value))}
        />
      {/each}
    </Popover.Content>
  </Popover.Root>
{/snippet}

{#snippet positionValue(value: string)}
  <span class="position-value truncate text-fg" title={value}>{value}</span>
{/snippet}

{#snippet named(
  id: string,
  base: string | StageFollowRule,
  rule: string | StageFollowRule,
  slots: string[],
  inherited: boolean
)}
  {@const options = choices(base, rule, slots)}
  {@const locked = disabled || inherited}
  <Field.Row label="Position">
    <Select
      aria-label={'Position for ' + deviceName(id)}
      value={inherited ? 'instrument' : key(rule)}
      options={[...options.keys()]}
      formatLabel={(option) => (task ? source(option) : label(options.get(option)!))}
      disabled={disabled || !slots.length}
      onChange={(option) => save(id, option === 'instrument' ? undefined : options.get(option))}
    >
      {#snippet trailing(option)}
        {#if task}
          {@render positionValue(label(options.get(option)!))}
        {/if}
      {/snippet}
    </Select>
  </Field.Row>
  {#if typeof rule === 'object'}
    <Field.Row label="Order">
      {@render orderEditor(id, rule, slots, locked)}
    </Field.Row>
    {#each rule.at as point, i (i)}
      {@const change = rule.at.length === 1 ? 'Threshold' : rule.order[i] + ' → ' + rule.order[i + 1]}
      {@const [low, high] = thresholdRange(rule, i)}
      <Field.Row label={change}>
        <StageNumericField
          aria-label={change + ' for ' + deviceName(id)}
          position={session?.stage.position[rule.axis]}
          {unit}
          value={point}
          disabled={locked}
          min={Number.isFinite(low) ? low : null}
          max={Number.isFinite(high) ? high : null}
          onEditStart={plan.holdEdit}
          onChange={(value) => reportFailure(save(id, { ...rule, at: rule.at.with(i, value) }))}
        />
      </Field.Row>
    {/each}
    <Field.Row label="Margin">
      <NumberBox
        aria-label={'Margin for ' + deviceName(id)}
        value={rule.margin}
        min={0}
        suffix={unit.label}
        {...unit.input}
        disabled={locked}
        onEditStart={plan.holdEdit}
        onChange={(margin) => save(id, { ...rule, margin })}
      />
    </Field.Row>
  {/if}
{/snippet}

{#each devices as [id, base] (id)}
  {@const override = task?.positions?.[id]}
  {@const rule = override ?? base}
  {@const inherited = !!task && override === undefined}
  {@const slots = session?.device(id, DiscreteAxis)?.labels ?? []}
  <Section variant="raised">
    {#snippet heading()}
      <span title={id}>{deviceName(id)}</span>
    {/snippet}
    {#snippet trailing()}
      <Badge>{task ? 'Task' : 'Instrument'}</Badge>
    {/snippet}
    {#key task?.id}
      <Field.Rows class="grid-cols-[min(36%,9rem)_minmax(0,1fr)] wrap-anywhere">
        {#if typeof rule === 'number'}
          {@const device = session?.device(id, LinearAxis)}
          {#if task}
            <Field.Row label="Source">
              <Select
                aria-label={'Source for ' + deviceName(id)}
                value={inherited ? 'instrument' : 'override'}
                options={['instrument', 'override']}
                formatLabel={source}
                {disabled}
                onChange={(value) => save(id, value === 'override' ? rule : undefined)}
              >
                {#snippet trailing(option)}
                  {@const value = option === 'instrument' ? base : rule}
                  {@render positionValue(`${value} ${device?.positionUnit ?? ''}`.trim())}
                {/snippet}
              </Select>
            </Field.Row>
          {/if}
          <Field.Row label="Position">
            <NumberBox
              aria-label={'Position for ' + deviceName(id)}
              value={rule}
              suffix={device?.positionUnit}
              step={device?.prop<number>('position')?.step}
              min={device?.limits?.[0]}
              max={device?.limits?.[1]}
              disabled={disabled || inherited}
              onEditStart={plan.holdEdit}
              onChange={(value) => save(id, value)}
            />
          </Field.Row>
        {:else if typeof base !== 'number'}
          {@render named(id, base, rule, slots, inherited)}
        {/if}
      </Field.Rows>
    {/key}
  </Section>
{/each}

<style>
  :global([role='combobox']):has(.position-value),
  :global([role='option']):has(.position-value) {
    color: var(--fg-muted);
  }

  :global([role='combobox']) .position-value {
    max-width: 6rem;
  }
</style>
