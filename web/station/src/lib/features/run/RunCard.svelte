<script lang="ts">
  import { page } from '$app/state';
  import { getInstrumentSelection, getNextRun, getVoxelStation } from '$lib/context.svelte';
  import {
    type Compression,
    type DownscaleType,
    SpimInstrument,
    SpimSession,
    type WriterSettings
  } from '$lib/core/spim.svelte';
  import type { Alert, KeyPath, MetadataField, MetadataSchema, SpecimenAxis, StorageSpec } from '$lib/core/types';
  import { StopConfirm } from '$lib/features/live/ActivityButton.svelte';
  import { SPATIAL_UNITS } from '$lib/features/run/StageNumericField.svelte';
  import { LEVEL_ICONS } from '$lib/ui/levels';
  import { Prefs } from '$lib/ui/prefs';
  import { Button, Checkbox, Dialog, Field, NumberBox, RadioList, Section, Select, Spinner, TextBox } from '@voxel/kit';
  import { reportFailure } from '@voxel/kit/failures';
  import { displayName } from '@voxel/kit/format';
  import { Check, ChevronDown, Folder, RefreshCw } from '@voxel/kit/icons';

  const AXES: SpecimenAxis[] = ['x', 'y', 'z'];
  const LOCAL = 'local';
  const COMPRESSIONS: Compression[] = ['blosc.lz4', 'blosc.zstd', 'zstd', 'lz4', 'gzip', 'none'];
  const DOWNSCALES: DownscaleType[] = ['gaussian', 'mean', 'min', 'max'];
  const LEVELS = [0, 1, 2, 3, 4, 5, 6, 7];
  // The label column is as wide as its longest label; the last column holds the chevrons of rows that open a dialog.
  const FACT_LIST = '-mx-1.5 grid grid-cols-[fit-content(12rem)_minmax(0,1fr)_auto] gap-x-3 gap-y-0.5 text-sm';
  const FACTS = 'col-span-full grid grid-cols-subgrid px-1.5 py-0.5 [&>:last-child]:col-span-2';
  // From 48rem wide, the button moves to the right of the facts, at the bottom.
  const BODY = 'grid gap-2 @[48rem]/run-card:grid-cols-[minmax(0,1fr)_14rem] @[48rem]/run-card:gap-x-6';
  const LEFT = 'flex min-w-0 flex-col gap-2';

  const station = getVoxelStation();
  const selection = getInstrumentSelection();
  const name = $derived(page.params.instrument ?? '');
  const spim = $derived(selection.instrument instanceof SpimInstrument ? selection.instrument : undefined);
  const session = $derived(selection.session instanceof SpimSession ? selection.session : undefined);
  const tasks = $derived(spim?.state.get('plan') ?? []);
  const writer = $derived(spim?.state.get('writer'));
  const acquisition = $derived(session?.acquisition);
  const unit = $derived(SPATIAL_UNITS[Prefs.spatialUnit.get()]);
  const stores = $derived(station.stores);

  const next = getNextRun();
  let open = $state<'destination' | 'format' | 'metadata' | null>(null);
  let starting = $state(false);
  // The station's metadata forms by name, and the operator and form as the Metadata dialog holds them until Save.
  let forms = $state<Record<string, { path: string; schema: MetadataSchema }>>({});
  let formPick = $state('');
  let operatorDraft = $state('');
  const formPath = $derived(spim?.metadataForm ?? '');
  const nameOf = (path: string): string =>
    Object.entries(forms).find(([, form]) => form.path === path)?.[0] ?? path.split('.').at(-1) ?? '–';
  const formName = $derived(nameOf(formPath));

  // Each field that holds a value, as `group.field` inside a group, with its title and default.
  const leavesOf = (schema: MetadataSchema | undefined): Map<string, { title: string; default: unknown }> => {
    const found = new Map<string, { title: string; default: unknown }>();
    const resolve = (field: MetadataField): MetadataField =>
      field.$ref ? (schema?.$defs?.[field.$ref.split('/').at(-1) ?? ''] ?? field) : field;
    for (const [key, raw] of Object.entries(schema?.properties ?? {})) {
      const field = resolve(raw);
      if (!field.properties) found.set(key, { title: field.title ?? key, default: field.default });
      else
        for (const [inner, innerField] of Object.entries(field.properties))
          found.set(`${key}.${inner}`, {
            title: `${displayName(key)}, ${innerField.title ?? displayName(inner)}`,
            default: innerField.default
          });
    }
    return found;
  };
  // What the picked form changes: the fields it drops, with how many tasks hold a value in each, and those it adds.
  const formChange = $derived.by(() => {
    const now = leavesOf(session?.metadataSchema);
    const next = leavesOf(Object.values(forms).find((form) => form.path === formPick)?.schema);
    const valueAt = (metadata: Record<string, unknown>, path: string): unknown =>
      path.split('.').reduce<unknown>((at, key) => (at as Record<string, unknown> | undefined)?.[key], metadata);
    const filled = (value: unknown): boolean =>
      value !== undefined && value !== null && value !== '' && !(Array.isArray(value) && value.length === 0);
    return {
      dropped: [...now]
        .filter(([path]) => !next.has(path))
        .map(([path, field]): [string, string] => {
          const count = tasks.filter((task) => filled(valueAt(task.metadata, path))).length;
          return [field.title, count === 1 ? '1 task has a value' : `${count} tasks have a value`];
        }),
      added: [...next]
        .filter(([path]) => !now.has(path))
        .map(([, field]): [string, string] => [
          field.title,
          field.default === undefined ? '–' : JSON.stringify(field.default)
        ])
    };
  });
  $effect(() => {
    void station.metadataForms().then((found) => (forms = found), reportFailure);
  });

  function openMetadata(): void {
    formPick = formPath;
    operatorDraft = Prefs.operator.get();
    open = 'metadata';
  }

  async function saveMetadata(): Promise<void> {
    open = null;
    Prefs.operator.set(operatorDraft.trim());
    if (formPick && formPick !== formPath) await reportFailure(session?.setMetadataForm(formPick));
  }

  const storage = $derived(next.storage);
  const store = $derived(storage.remote?.store ?? LOCAL);
  const roots = $derived(stores[store]?.roots ?? {});
  const pick = (spec: StorageSpec): void => {
    reportFailure(session?.setStorage(spec));
  };
  const storageAlerts = $derived(session?.alertsUnder(['storage']) ?? []);
  const checking = $derived(session?.storageChecking ?? false);
  const spaces = $derived(session?.storageSpace ?? []);
  const sizeText = (bytes: number): string =>
    bytes >= 1e12 ? `${(bytes / 1e12).toFixed(2)} TB` : `${(bytes / 1e9).toFixed(1)} GB`;
  const dataBytes = $derived(spaces.reduce((total, space) => total + space.raw_bytes, 0));
  const tooBig = $derived(storageAlerts.some((alert) => alert.code === 'storage.space'));

  function checkStorage(): void {
    reportFailure(session?.refreshStorageCheck());
  }

  const run = $derived(station.lastRun);

  const volumes = $derived(session?.plannedVolumes.length ?? 0);
  // What stops Start: the alerts at error or worse, no tasks, and no operator. A task's alert names that task, with
  // its id taken off the front of the message. `loc` is where the problem is fixed.
  const problems = $derived.by((): { task?: string; loc: KeyPath; text: string; level: Alert['level'] }[] => {
    if (!session) return [];
    const tasks = session.instrument.state.get('plan') ?? [];
    return [
      ...(tasks.length === 0 ? [{ loc: ['plan'], text: 'No tasks planned', level: 'error' as const }] : []),
      ...session.alerts
        .filter((alert) => alert.level !== 'warning')
        .map((alert) => {
          const task =
            alert.loc[0] === 'plan' && typeof alert.loc[1] === 'number' ? tasks[alert.loc[1]]?.id : undefined;
          const text = task && alert.msg.startsWith(`${task}: `) ? alert.msg.slice(task.length + 2) : alert.msg;
          return { task, loc: alert.loc, text, level: alert.level };
        }),
      ...(Prefs.operator.get().trim()
        ? []
        : [{ loc: ['operator'], text: 'Operator is empty', level: 'error' as const }])
    ];
  });
  const storageLabel = (spec: StorageSpec | undefined, folder?: string): string => {
    if (!spec) return '–';
    const place = spec.remote ? `${spec.remote.store}:${spec.remote.root}` : 'Local';
    return folder ? `${place}/${folder}` : place;
  };
  const ready = $derived(session !== undefined && problems.length === 0 && session.planFingerprint != null);
  // A task's problems show on its card, and the operator's at its box; the card lists the rest.
  const otherProblems = $derived(problems.filter((problem) => !problem.task && problem.loc[0] !== 'operator'));
  const noOperator = $derived(Prefs.operator.get().trim() === '');
  const RESULTS = { completed: 'Completed', cancelled: 'Stopped', interrupted: 'Interrupted', failed: 'Failed' };

  // A check shows on the copy button for a moment after a copy.
  let copied = $state(false);
  let copiedTimer: ReturnType<typeof setTimeout> | undefined;
  function copyPath(path: string): void {
    void navigator.clipboard.writeText(path);
    copied = true;
    clearTimeout(copiedTimer);
    copiedTimer = setTimeout(() => (copied = false), 1500);
  }

  /** The stage position of the visit that runs now: its stop on the tiled axes and its task's span on the scan axis. */
  const position = $derived.by(() => {
    const volume = acquisition ? session?.plannedVolumes[acquisition.visit] : undefined;
    const task = tasks.find((candidate) => candidate.id === volume?.task);
    const scan = spim?.config?.scan.axis;
    if (!volume || !task) return '–';
    const shown = (value: number) => (value / unit.scale).toFixed(unit.decimals);
    const parts = AXES.map((axis) =>
      axis === scan
        ? `${axis.toUpperCase()} ${shown(task.region.bounds[0])} to ${shown(task.region.bounds[1])}`
        : `${axis.toUpperCase()} ${shown(volume.at[axis] ?? 0)}`
    );
    return `${parts.join(', ')} ${unit.label}`;
  });

  function setWriter(fields: Partial<WriterSettings>): void {
    reportFailure(session?.updateWriterSettings(fields));
  }

  async function start(): Promise<void> {
    if (!session) return;
    starting = true;
    try {
      await session.startAcquisition(Prefs.operator.get().trim(), next.name.trim() || null, session.planFingerprint);
      next.name = '';
    } catch (error) {
      reportFailure(error);
    } finally {
      starting = false;
    }
  }
</script>

{#snippet row(
  label: string,
  value: string,
  onclick: () => void,
  disabled = false,
  problem = '',
  path = false,
  busy = ''
)}
  <button
    type="button"
    class="col-span-full grid w-full cursor-pointer grid-cols-subgrid items-start rounded-sm px-1.5 py-0.5 text-left hover:bg-element-hover focus-visible:outline-2 focus-visible:outline-focus disabled:cursor-default disabled:hover:bg-transparent"
    title={problem || undefined}
    {disabled}
    {onclick}
  >
    <span class="flex items-center justify-between gap-1.5 text-fg-muted">
      {label}
      {#if busy}
        <Spinner class="size-3" aria-label={busy} />
      {:else if problem}
        {@const Icon = LEVEL_ICONS.error}
        <Icon class="size-3 text-danger-fg" aria-hidden="true" />
        <span class="sr-only">{problem}</span>
      {/if}
    </span>
    <span class={['min-w-0 wrap-anywhere', path && 'font-mono']}
      >{#each value.split(/(?<=[/_])/) as part, i (i)}{part}<wbr />{/each}</span
    >
    <ChevronDown class="size-3.5 -rotate-90 self-center text-fg-muted" aria-hidden="true" />
  </button>
{/snippet}

{#snippet squares(states: string[])}
  <ol class="flex flex-wrap gap-0.75" aria-label="Volumes">
    {#each states as state, index (index)}
      <li class={['size-2.5 rounded-xs', state]}></li>
    {/each}
  </ol>
{/snippet}

{#snippet destination()}
  <Field.Rows>
    <Field.Row label="Store">
      <Select
        aria-label="Store"
        value={store}
        options={[LOCAL, ...Object.keys(stores)]}
        formatLabel={(option) => (option === LOCAL ? 'Local' : option)}
        onChange={(option) =>
          pick({
            remote:
              option === LOCAL
                ? null
                : {
                    store: option,
                    root: Object.values(stores[option]?.roots ?? {})[0] ?? '',
                    stage: storage.remote?.stage ?? false
                  }
          })}
      />
    </Field.Row>
    {#if store !== LOCAL}
      <Field.Row label="Root">
        <Select
          aria-label="Root"
          value={storage.remote?.root ?? ''}
          options={Object.values(roots)}
          formatLabel={(value) => Object.keys(roots).find((label) => roots[label] === value) ?? value}
          onChange={(value) => storage.remote && pick({ remote: { ...storage.remote, root: value } })}
        />
      </Field.Row>
      <Field.Row label="Stage upload" controlsClass="min-h-ui-sm items-center *:grow-0 *:basis-auto">
        <Checkbox
          value={storage.remote?.stage ?? false}
          onChange={(value) => storage.remote && pick({ remote: { ...storage.remote, stage: value } })}
          aria-label="Stage upload"
        />
      </Field.Row>
    {/if}
    <Field.Row label="Name">
      <TextBox
        live
        aria-label="Run name"
        value={next.name}
        placeholder="None"
        onChange={(value) => (next.name = value)}
      />
    </Field.Row>
    <Field.Row label="Folder">
      <!-- A break may come after each _, and anywhere in a part that is still too long. -->
      <span class="min-w-0 py-0.5 font-mono wrap-anywhere text-fg-muted">
        {#each (next.folders?.run ?? '').split(/(?<=_)/) as part, i (i)}{part}<wbr />{/each}
      </span>
    </Field.Row>
    <!-- Always shown, so a check that starts or ends does not change the dialog's height. -->
    <Field.Row label="Access" controlsClass="flex-nowrap">
      <div class="flex items-start gap-1">
        <ul class="flex min-w-0 flex-1 flex-col">
          {#if checking}
            <li class="flex min-h-ui-sm items-center gap-2 text-fg-muted">
              <Spinner class="size-3.5 shrink-0" aria-hidden="true" />
              Checking…
            </li>
          {:else if storageAlerts.length === 0}
            <li class="flex min-h-ui-sm items-center gap-2">
              <Check class="size-3.5 shrink-0 text-success-fg" aria-hidden="true" />
              No problems found
            </li>
          {:else}
            {#each storageAlerts as alert, index (index)}
              {@const Icon = LEVEL_ICONS[alert.level]}
              <li class="flex min-h-ui-sm items-center gap-2 text-danger-fg">
                <Icon class="size-3.5 shrink-0" aria-hidden="true" />
                <span class="min-w-0 flex-1">{alert.msg}</span>
              </li>
            {/each}
          {/if}
        </ul>
        <Button
          variant="quiet"
          size="icon-sm"
          class="shrink-0"
          title="Check again"
          aria-label="Check again"
          disabled={checking}
          onclick={checkStorage}
        >
          <RefreshCw class="size-3.5" aria-hidden="true" />
        </Button>
      </div>
    </Field.Row>
  </Field.Rows>
{/snippet}

{#snippet format()}
  {#if writer}
    <Field.Rows>
      <Field.Row label="Compression">
        <Select
          aria-label="Compression"
          value={writer.compression}
          options={COMPRESSIONS}
          onChange={(compression) => setWriter({ compression })}
        />
      </Field.Row>
      <Field.Row label="Downscale">
        <Select
          aria-label="Downscale"
          value={writer.downscale_type}
          options={DOWNSCALES}
          onChange={(downscale_type) => setWriter({ downscale_type })}
        />
      </Field.Row>
      <Field.Row label="Pyramid level">
        <Select
          aria-label="Pyramid level"
          value={writer.max_level}
          options={LEVELS}
          formatLabel={(level) => `L${level}`}
          onChange={(max_level) => setWriter({ max_level })}
        />
      </Field.Row>
      <Field.Row label="Shard Z chunks">
        <NumberBox
          aria-label="Shard Z chunks"
          value={writer.shard_frame_chunks}
          min={1}
          step={1}
          decimals={0}
          onChange={(shard_frame_chunks) => setWriter({ shard_frame_chunks })}
        />
      </Field.Row>
      <Field.Row label="Batch frames">
        <NumberBox
          aria-label="Batch frames"
          value={writer.batch_frames}
          min={1}
          step={1}
          decimals={0}
          onChange={(batch_frames) => setWriter({ batch_frames })}
        />
      </Field.Row>
      <Field.Row label="Target shard">
        <NumberBox
          aria-label="Target shard"
          value={writer.target_shard_gb}
          min={0}
          step={0.1}
          suffix="GB"
          onChange={(target_shard_gb) => setWriter({ target_shard_gb })}
        />
      </Field.Row>
    </Field.Rows>
  {/if}
{/snippet}

<div class="@container/run-card">
  <Section heading="Run">
    {#snippet trailing()}
      {#if acquisition}
        <span class="text-sm text-accent-fg">Running</span>
      {:else if run?.result}
        {@const finished = run.visits.filter((visit) => visit.result === 'completed').length}
        <a
          href={selection.href(name, `history/${run.id}`)}
          class="-mr-1 flex min-w-0 items-center gap-1 rounded-sm px-1 text-sm text-fg-muted hover:bg-element-hover hover:text-fg"
        >
          <span class="truncate tabular-nums"
            >Last acquisition: {RESULTS[run.result]}, {finished}/{run.visits.length} volumes</span
          >
          <ChevronDown class="size-3.5 shrink-0 -rotate-90" aria-hidden="true" />
        </a>
      {/if}
    {/snippet}

    <div class="frame-raised p-2.5">
      {#if acquisition}
        {@const volume = session?.plannedVolumes[acquisition.visit]}
        {@const step = station.runStep(acquisition.visit)}
        {@const frames = station.lastRun?.visits[acquisition.visit]?.progress}
        <div class={BODY}>
          <div class={LEFT}>
            {@render squares(
              Array.from({ length: acquisition.visits }, (_, i) =>
                i < acquisition.visit
                  ? 'bg-success-fg'
                  : i === acquisition.visit
                    ? 'bg-accent-fg'
                    : 'bg-element-selected'
              )
            )}
            <div class={FACT_LIST}>
              <div class={FACTS}>
                <span class="text-fg-muted">Volume</span>
                <span class="tabular-nums"
                  >{Math.min(acquisition.visit + 1, acquisition.visits)} of {acquisition.visits}</span
                >
              </div>
              <div class={FACTS}>
                <span class="text-fg-muted">Task</span>
                <span class="truncate">{volume ? `${volume.task}, ${volume.profile}` : '–'}</span>
              </div>
              <div class={FACTS}>
                <span class="text-fg-muted">Step</span>
                <span class="flex min-w-0 justify-between gap-2">
                  <span class="shrink-0">{acquisition.stopping ? 'Stopping' : (step ?? '–')}</span>
                  {#if step === 'Scanning' && !acquisition.stopping && frames}
                    <span class="truncate whitespace-nowrap text-fg-muted tabular-nums"
                      >{frames[0].toLocaleString()} of {frames[1].toLocaleString()} frames</span
                    >
                  {/if}
                </span>
              </div>
              <div class={FACTS}>
                <span class="text-fg-muted">Position</span>
                <span class="truncate tabular-nums">{position}</span>
              </div>
              <div class={FACTS}>
                <span class="text-fg-muted">Time left</span>
                <span>–</span>
              </div>
              <div class={FACTS}>
                <span class="text-fg-muted">Writes to</span>
                {#if run?.id === acquisition.acquisition_id}
                  {@const where = storageLabel(run.storage, run.folder)}
                  <span class="flex min-w-0 items-center gap-1">
                    <span class="truncate font-mono" title={where}>{where}</span>
                    <button
                      type="button"
                      class="grid size-ui-xs shrink-0 place-items-center rounded-sm text-fg-muted hover:bg-element-hover hover:text-fg"
                      title="Copy path"
                      aria-label="Copy path"
                      onclick={() => copyPath(where)}
                    >
                      {#if copied}
                        <Check class="size-3.5 text-success-fg" aria-hidden="true" />
                      {:else}
                        <Folder class="size-3.5" aria-hidden="true" />
                      {/if}
                    </button>
                  </span>
                {:else}
                  <span>–</span>
                {/if}
              </div>
            </div>
          </div>
          <Button
            variant="danger"
            class="w-full self-end"
            disabled={acquisition.stopping}
            onclick={() => (StopConfirm.open = true)}
          >
            {acquisition.stopping ? 'Stopping…' : 'Stop acquisition'}
          </Button>
        </div>
      {:else}
        <div class={BODY}>
          <div class={LEFT}>
            <div class={FACT_LIST}>
              <div class={FACTS}>
                <span class="text-fg-muted">Volumes</span>
                <span class="tabular-nums">{volumes}</span>
              </div>
              <div class={FACTS}>
                <span class="text-fg-muted">Data</span>
                <span class={['tabular-nums', tooBig && 'text-danger-fg']}
                  >{spaces.length > 0 ? `≤ ${sizeText(dataBytes)}` : '–'}</span
                >
              </div>
              {@render row(
                'Writes to',
                next.folders === undefined ? '' : storageLabel(storage, next.folders.run),
                () => (open = 'destination'),
                false,
                storageAlerts[0]?.msg ?? '',
                true,
                checking ? 'Checking storage' : ''
              )}
              {@render row('Format', writer?.compression ?? '–', () => (open = 'format'), !session || !writer)}
              {@render row('Metadata', formName, openMetadata, !session, noOperator ? 'Enter an operator' : '')}
            </div>
            {#if otherProblems.length > 0}
              <ul class="flex flex-col gap-0.5 border-t border-line-faint pt-2 text-sm">
                {#each otherProblems as problem, index (index)}
                  {@const Icon = LEVEL_ICONS[problem.level]}
                  <li class="flex items-center gap-2 text-danger-fg">
                    <Icon class="size-3.5 shrink-0" aria-hidden="true" />
                    <span class="min-w-0 flex-1">{problem.text}</span>
                  </li>
                {/each}
              </ul>
            {/if}
          </div>
          <Button class="w-full self-end" disabled={!ready || !session || starting} onclick={start}>
            {#if !session || problems.length === 0}
              Start acquisition
            {:else}
              Fix {problems.length} {problems.length === 1 ? 'problem' : 'problems'} to start
            {/if}
          </Button>
        </div>
      {/if}
    </div>
  </Section>
</div>

{#each [['destination', 'Writes to', destination] as const, ['format', 'Format', format] as const] as [key, title, body] (key)}
  <Dialog.Root bind:open={() => open === key, (shown) => (open = shown ? key : null)}>
    <Dialog.Content size="sm" showCloseButton={false}>
      <Dialog.Header>
        <Dialog.Title>{title}</Dialog.Title>
      </Dialog.Header>
      {@render body()}
      <Dialog.Footer>
        <Button onclick={() => (open = null)}>Done</Button>
      </Dialog.Footer>
    </Dialog.Content>
  </Dialog.Root>
{/each}

<Dialog.Root bind:open={() => open === 'metadata', (shown) => (open = shown ? 'metadata' : null)}>
  <Dialog.Content
    size="sm"
    showCloseButton={false}
    onOpenAutoFocus={(event) => {
      event.preventDefault();
      document.getElementById('run-operator')?.focus();
    }}
  >
    {@const options = Object.values(forms).map((form) => form.path)}
    {@const changed = (formPick !== '' && formPick !== formPath) || operatorDraft.trim() !== Prefs.operator.get()}
    <Dialog.Header>
      <Dialog.Title>Metadata</Dialog.Title>
    </Dialog.Header>
    <Field.Rows>
      <Field.Row
        label="Operator"
        problem={operatorDraft.trim() === '' ? { level: 'error', msg: 'Enter a name' } : null}
      >
        <TextBox
          id="run-operator"
          live
          value={operatorDraft}
          placeholder="Your name"
          aria-label="Operator"
          onChange={(value) => (operatorDraft = value)}
        />
      </Field.Row>
      <Field.Row label="Form">
        {#if options.length >= 2 && options.length <= 4}
          <RadioList
            aria-label="Form"
            value={formPick}
            {options}
            display={nameOf}
            onChange={(path) => (formPick = path)}
          />
        {:else}
          <Select
            aria-label="Form"
            value={formPick}
            {options}
            formatLabel={nameOf}
            onChange={(path) => (formPick = path)}
          />
        {/if}
      </Field.Row>
    </Field.Rows>
    {#if formPick && formPick !== formPath}
      {#each [['Dropped', formChange.dropped] as const, ['Added', formChange.added] as const] as [heading, rows] (heading)}
        <div class="flex flex-col gap-1">
          <span class="text-sm text-fg-muted">{heading}</span>
          {#if rows.length > 0}
            <div class="frame-tinted">
              <table class="table-lined table-fixed [&_td:first-child]:w-[45%]">
                <tbody>
                  {#each rows as [title, detail] (title)}
                    <tr><td>{title}</td><td class="text-fg-muted">{detail}</td></tr>
                  {/each}
                </tbody>
              </table>
            </div>
          {:else}
            <p class="frame-tinted px-3 py-2 text-sm text-fg-muted">None</p>
          {/if}
        </div>
      {/each}
    {/if}
    <Dialog.Footer>
      <Button variant="secondary" onclick={() => (open = null)}>Cancel</Button>
      <Button disabled={!changed} onclick={saveMetadata}>Save</Button>
    </Dialog.Footer>
  </Dialog.Content>
</Dialog.Root>
