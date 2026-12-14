<script lang="ts">
  import DocsHeader from '$lib/DocsHeader.svelte';
  import {
    Button,
    Checkbox,
    Dialog,
    Field,
    type FieldProblem,
    NumberBox,
    RadioBar,
    RadioList,
    Select,
    Slider,
    Switch,
    TagInput,
    TextArea,
    TextBox
  } from '@voxel/kit';
  import { displayName } from '@voxel/kit/format';
  import { Plus } from '@voxel/kit/icons';

  import { styles } from '../guide-styles';

  const BINNINGS = ['1×1', '2×2', '4×4'];
  const TRIGGERS = ['internal', 'external'];
  const TEMPLATES = ['simulated-exaspim', 'simulated-hybrid', 'simulated-local'];

  let name = $state('Camera 1');
  let exposure = $state(10);
  let binning = $state('1×1');
  let trigger = $state('internal');

  let subject = $state('');
  let people = $state(['Ana']);
  let immersed = $state(true);
  let notes = $state('');
  let power = $state(40);
  let live = $state(false);
  let save = $state(false);
  let low = $state(4.9);
  let high = $state(16.7);

  const LEVELS: { name: string; problem: FieldProblem | null }[] = [
    { name: 'None', problem: null },
    { name: 'Warning', problem: { level: 'warning', msg: 'Longer than the camera can hold' } },
    { name: 'Error', problem: { level: 'error', msg: 'Subject ID is empty' } },
    { name: 'Fatal', problem: { level: 'fatal', msg: 'No such device' } }
  ];
  const MARKS = ['error', 'warning'] as const;
  const CONTROLS = [
    'TextBox',
    'TextArea',
    'NumberBox',
    'Select',
    'RadioBar',
    'Slider, bar',
    'Switch',
    'TagInput',
    'Checkbox',
    'RadioList'
  ] as const;

  let dialogOpen = $state(false);
  let template = $state('simulated-exaspim');
  let instrument = $state('');
  let created = $state<string | null>(null);

  function create(event: SubmitEvent): void {
    event.preventDefault();
    created = instrument.trim().toLowerCase().replace(/\s+/g, '-') || template;
    dialogOpen = false;
  }
</script>

{#snippet control(name: (typeof CONTROLS)[number], invalid: boolean)}
  {@const mark = invalid ? ('true' as const) : undefined}
  {#if name === 'TextBox'}
    <TextBox value={subject} onChange={(text) => (subject = text)} aria-label="Subject" aria-invalid={mark} />
  {:else if name === 'TextArea'}
    <TextArea value={notes} onChange={(text) => (notes = text)} aria-label="Notes" aria-invalid={mark} />
  {:else if name === 'NumberBox'}
    <NumberBox
      value={exposure}
      onChange={(value) => (exposure = value)}
      suffix="ms"
      aria-label="Exposure"
      aria-invalid={mark}
    />
  {:else if name === 'Select'}
    <Select
      value={binning}
      options={BINNINGS}
      onChange={(next) => (binning = next)}
      aria-label="Binning"
      aria-invalid={mark}
    />
  {:else if name === 'RadioBar'}
    <RadioBar
      value={trigger}
      options={TRIGGERS}
      display={displayName}
      onChange={(next) => (trigger = next)}
      aria-label="Trigger"
      aria-invalid={mark}
    />
  {:else if name === 'Slider, bar'}
    <Slider
      variant="bar"
      value={power}
      min={0}
      max={100}
      onChange={(next) => (power = next)}
      aria-label="Power"
      aria-invalid={mark}
    />
  {:else if name === 'Switch'}
    <Switch value={live} onChange={(on) => (live = on)} aria-label="Live" aria-invalid={mark} />
  {:else if name === 'TagInput'}
    <TagInput value={people} onChange={(tags) => (people = tags)} aria-invalid={mark} />
  {:else if name === 'Checkbox'}
    <Checkbox value={save} onChange={(on) => (save = on)} aria-label="Save" aria-invalid={mark} />
  {:else}
    <RadioList
      value={trigger}
      options={TRIGGERS}
      display={displayName}
      onChange={(next) => (trigger = next)}
      aria-label="Trigger"
      aria-invalid={mark}
    />
  {/if}
{/snippet}

<DocsHeader title="Forms" />

<div class={styles.body}>
  <div class="grid grid-cols-2 items-start gap-x-6">
    <section class={styles.section}>
      <h2 class={styles.heading}>Field.Stack</h2>
      <div class="grid gap-3 frame-raised p-4">
        <Field.Stack label="Name" id="forms-name">
          <TextBox id="forms-name" value={name} onChange={(text) => (name = text)} />
        </Field.Stack>
        <Field.Stack label="Exposure" id="forms-exposure">
          <NumberBox
            id="forms-exposure"
            value={exposure}
            onChange={(value) => (exposure = value)}
            min={0}
            step={0.1}
            suffix="ms"
          />
        </Field.Stack>
        <Field.Stack label="Binning" id="forms-binning">
          <Select id="forms-binning" value={binning} options={BINNINGS} onChange={(next) => (binning = next)} />
        </Field.Stack>
        <Field.Stack label="Trigger">
          <RadioBar
            value={trigger}
            options={TRIGGERS}
            display={displayName}
            onChange={(next) => (trigger = next)}
            aria-label="Trigger"
          />
        </Field.Stack>
      </div>
    </section>

    <section class={styles.section}>
      <h2 class={styles.heading}>Field.Rows and Field.Row</h2>
      <div class="frame-raised p-4">
        <Field.Rows>
          <Field.Row label="Name">
            <TextBox value={name} onChange={(text) => (name = text)} aria-label="Name" />
          </Field.Row>
          <Field.Row label="Experimenters">
            <TagInput value={people} onChange={(tags) => (people = tags)} />
          </Field.Row>
          <Field.Row label="Minimum" controlsClass="flex-nowrap *:basis-0">
            <NumberBox value={low} onChange={(value) => (low = value)} prefix="X" suffix="mm" aria-label="Minimum X" />
            <NumberBox
              value={high}
              onChange={(value) => (high = value)}
              prefix="Y"
              suffix="mm"
              aria-label="Minimum Y"
            />
          </Field.Row>
          <Field.Row label="Immersed" controlsClass="min-h-ui-sm items-center *:grow-0 *:basis-auto">
            <Checkbox value={immersed} onChange={(value) => (immersed = value)} aria-label="Immersed" />
          </Field.Row>
          <!-- Hidden, the row keeps its label's width, so the controls above do not move. -->
          <Field.Row label="Refractive index" hidden={!immersed}>
            <NumberBox value={1.33} onChange={() => {}} step={0.01} decimals={2} aria-label="Refractive index" />
          </Field.Row>
        </Field.Rows>
      </div>
    </section>
  </div>

  <section class={styles.section}>
    <h2 class={styles.heading}>Problem levels</h2>
    <div class="frame-raised px-3 py-1">
      <table class={styles.table}>
        <thead class={styles.thead}>
          <tr>
            <th class={styles.th}>Level</th>
            <th class={styles.th}>Field.Stack</th>
            <th class={styles.th}>Field.Row</th>
          </tr>
        </thead>
        <tbody class={styles.tbody}>
          {#each LEVELS as level (level.name)}
            <tr>
              <td class={[styles.td, styles.code]}>{level.problem?.level ?? '-'}</td>
              <td class={[styles.td, 'w-[22rem]']}>
                <Field.Stack label="Subject ID" problem={level.problem}>
                  <TextBox value={subject} onChange={(text) => (subject = text)} aria-label="Subject ID" />
                </Field.Stack>
              </td>
              <td class={styles.td}>
                <Field.Rows>
                  <Field.Row label="Subject ID" problem={level.problem}>
                    <TextBox value={subject} onChange={(text) => (subject = text)} aria-label="Subject ID" />
                  </Field.Row>
                </Field.Rows>
              </td>
            </tr>
          {/each}
        </tbody>
      </table>
    </div>
  </section>

  <section class={styles.section}>
    <h2 class={styles.heading}>Controls with a problem</h2>
    <div class="frame-raised px-3 py-1">
      <table class={styles.table}>
        <thead class={styles.thead}>
          <tr>
            <th class={styles.th}>Control</th>
            <th class={styles.th}>In a field, error</th>
            <th class={styles.th}>In a field, warning</th>
            <th class={styles.th}>aria-invalid, no field</th>
          </tr>
        </thead>
        <tbody class={styles.tbody}>
          {#each CONTROLS as name (name)}
            <tr>
              <td class={[styles.td, styles.code]}>{name}</td>
              {#each MARKS as mark (mark)}
                <td class={[styles.td, 'w-[16rem]']} data-problem={mark}>{@render control(name, false)}</td>
              {/each}
              <td class={[styles.td, 'w-[16rem]']}>{@render control(name, true)}</td>
            </tr>
          {/each}
        </tbody>
      </table>
    </div>
  </section>

  <div class="grid grid-cols-2 items-start gap-x-6">
    <section class={styles.section}>
      <h2 class={styles.heading}>Label column, --field-label-max: 6rem</h2>
      <div class="frame-raised p-4">
        <Field.Rows class="[--field-label-max:6rem]">
          <Field.Row label="Name">
            <TextBox value={name} onChange={(text) => (name = text)} aria-label="Name" />
          </Field.Row>
          <Field.Row label="Anatomical directions">
            <Select value={binning} options={BINNINGS} onChange={(next) => (binning = next)} aria-label="Directions" />
          </Field.Row>
        </Field.Rows>
      </div>
    </section>

    <section class={styles.section}>
      <h2 class={styles.heading}>A form in a dialog</h2>
      <div class="flex items-center gap-3 frame-raised p-4">
        <Button variant="secondary" onclick={() => (dialogOpen = true)}>
          <Plus class="size-3.5" />New instrument
        </Button>
        {#if created}<span class="text-base text-fg-muted">Created {created}</span>{/if}
      </div>
    </section>
  </div>
</div>

<Dialog.Root bind:open={dialogOpen}>
  <Dialog.Content size="sm">
    <Dialog.Header>
      <Dialog.Title>New instrument on Bench 1</Dialog.Title>
    </Dialog.Header>
    <form class="grid gap-3" onsubmit={create}>
      <Field.Stack label="Template" id="forms-template">
        <Select
          id="forms-template"
          value={template}
          options={TEMPLATES}
          formatLabel={displayName}
          onChange={(value) => (template = value)}
          size="lg"
        />
      </Field.Stack>
      <Field.Stack label="Name" id="forms-instrument">
        <TextBox
          live
          size="lg"
          id="forms-instrument"
          value={instrument}
          onChange={(text) => (instrument = text)}
          placeholder={template}
        />
      </Field.Stack>
      <Dialog.Footer>
        <Button type="button" variant="secondary" size="sm" onclick={() => (dialogOpen = false)}>Cancel</Button>
        <Button type="submit" size="sm">Create</Button>
      </Dialog.Footer>
    </form>
  </Dialog.Content>
</Dialog.Root>
