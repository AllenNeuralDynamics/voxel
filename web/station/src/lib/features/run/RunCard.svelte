<script lang="ts">
  import { page } from '$app/state';
  import { getInstrumentSelection, getNextRun, getVoxelStation } from '$lib/context.svelte';
  import { Operator } from '$lib/core/operator.svelte';
  import {
    type Compression,
    type DownscaleType,
    SpimInstrument,
    SpimSession,
    type WriterSettings
  } from '$lib/core/spim.svelte';
  import type { RemoteStore } from '$lib/core/station.svelte';
  import type {
    Alert,
    Experiment,
    KeyPath,
    MetadataField,
    MetadataSchema,
    MetadataType,
    SpecimenAxis,
    StorageSpec
  } from '$lib/core/types';
  import { StopConfirm } from '$lib/features/live/ActivityButton.svelte';
  import { SPATIAL_UNITS } from '$lib/features/run/StageNumericField.svelte';
  import LevelIcon from '$lib/ui/LevelIcon.svelte';
  import { OperatorName } from '$lib/ui/operator.svelte';
  import { Prefs } from '$lib/ui/prefs';
  import {
    Button,
    Checkbox,
    CopyButton,
    Dialog,
    Field,
    IssueMessage,
    NumberBox,
    RadioList,
    Section,
    Select,
    Spinner,
    TextBox
  } from '@voxel/kit';
  import { reportFailure } from '@voxel/kit/failures';
  import { displayName } from '@voxel/kit/format';
  import { Check, ChevronDown, RefreshCw } from '@voxel/kit/icons';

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
  // The lab's stores, each with its address, which a pick copies into the storage.
  let stores = $state<RemoteStore[]>([]);
  const storeNamed = (name: string): RemoteStore | undefined => stores.find((found) => found.name === name);

  const next = getNextRun();
  let open = $state<'destination' | 'format' | 'experiment' | 'metadata' | null>(null);
  let starting = $state(false);
  // The procedure types that the station offers, and the type as the Metadata dialog holds it until Save, with its
  // newest version's schema. The tasks' metadata follows the version in the state, which may be older.
  let types = $state<MetadataType[]>([]);
  let typePick = $state('');
  let pickedSchema = $state<MetadataSchema>();
  const typeRef = $derived(spim?.metadataType);
  const nameOf = (id: string): string => types.find((type) => type.id === id)?.name ?? id;
  const newest = (id: string): MetadataType | undefined => types.find((type) => type.id === id);
  const typeName = $derived.by(() => {
    if (!typeRef) return '–';
    const name = nameOf(typeRef.type_id);
    return newest(typeRef.type_id)?.version === typeRef.version ? name : `${name}, version ${typeRef.version}`;
  });
  const typeChanged = $derived.by(() => {
    const picked = newest(typePick);
    return picked !== undefined && (picked.id !== typeRef?.type_id || picked.version !== typeRef.version);
  });
  $effect(() => {
    const picked = newest(typePick);
    pickedSchema = undefined;
    if (picked)
      void station.metadataSchema({ type_id: picked.id, version: picked.version }).then((found) => {
        if (typePick === picked.id) pickedSchema = found;
      }, reportFailure);
  });

  // The lab's experiments, and the experiment as the Experiment dialog holds it until Save.
  let experiments = $state<Experiment[]>([]);
  let experimentPick = $state('');
  const experimentId = $derived(spim?.experimentId ?? '');
  const experimentName = (id: string): string => experiments.find((found) => found.id === id)?.name ?? id;
  const specimenCount = $derived(tasks.filter((task) => task.specimen !== null).length);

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
    const next = leavesOf(pickedSchema);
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
  // The lab's lists, loaded again when a dialog opens or closes: a pick sees what another window or the CLI added
  $effect(() => {
    if (open === 'format') return;
    void station.metadataTypes().then((found) => (types = found), reportFailure);
    void station.experiments().then((found) => (experiments = found), reportFailure);
    void station.stores().then((found) => (stores = found), reportFailure);
  });

  function openMetadata(): void {
    typePick = typeRef?.type_id ?? '';
    open = 'metadata';
  }

  async function saveMetadata(): Promise<void> {
    open = null;
    const picked = newest(typePick);
    if (!picked || !typeChanged) return;
    const ref = { type_id: picked.id, version: picked.version };
    await reportFailure(station.metadataSchema(ref).then((body) => session?.setMetadataType({ ...ref, body })));
  }

  function openExperiment(): void {
    experimentPick = experimentId;
    open = 'experiment';
  }

  async function saveExperiment(): Promise<void> {
    open = null;
    const picked = experiments.find((found) => found.id === experimentPick);
    if (!picked || picked.id === experimentId) return;
    const { id, name, folder_layout } = picked;
    await reportFailure(session?.setExperiment({ id, name, folder_layout }));
  }

  const storage = $derived(next.storage);
  const store = $derived(storage.remote?.store ?? LOCAL);
  const roots = $derived(storeNamed(store)?.roots ?? {});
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
  /** What stops Start that no alert says, such as no tasks. It has no code: the card finds it. */
  type Missing = { loc: KeyPath; level: 'error'; msg: string };
  // What stops Start: the alerts at error or worse, no tasks, and no operator. `loc` is where the problem is fixed.
  const problems = $derived.by((): (Alert | Missing)[] => {
    if (!session) return [];
    const tasks = session.instrument.state.get('plan') ?? [];
    return [
      ...(tasks.length === 0 ? [{ loc: ['plan'], level: 'error' as const, msg: 'No tasks planned' }] : []),
      ...session.alerts.filter((alert) => alert.level !== 'warning'),
      ...(Operator.id ? [] : [{ loc: ['operator'], level: 'error' as const, msg: 'No name given' }])
    ];
  });
  const storageLabel = (spec: StorageSpec | undefined, folder?: string): string => {
    if (!spec) return '–';
    const place = spec.remote ? `${spec.remote.store}:${spec.remote.root}` : 'Local';
    return folder ? `${place}/${folder}` : place;
  };
  const ready = $derived(session !== undefined && problems.length === 0 && session.planFingerprint != null);
  const ACCESS_LINE = 'relative py-[calc((var(--ui-sm)-1lh)/2)]';
  const ACCESS_ICON = 'absolute top-0 right-full mr-3 flex h-ui-sm items-center';

  // A task's problems show on its card, and the operator's and the storage's under their rows; the card lists the rest.
  const otherProblems = $derived(
    problems.filter(
      ({ loc: [area, index] }) =>
        !(area === 'plan' && typeof index === 'number' && tasks[index]) && area !== 'operator' && area !== 'storage'
    )
  );
  const RESULTS = { completed: 'Completed', cancelled: 'Stopped', interrupted: 'Interrupted', failed: 'Failed' };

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
      await session.startAcquisition(next.name.trim() || null, session.planFingerprint);
      next.name = '';
    } catch (error) {
      reportFailure(error);
    } finally {
      starting = false;
    }
  }
</script>

<!-- A row's problems show under it, where they are fixed: the list under the rows leaves them out. -->
{#snippet row(
  label: string,
  value: string,
  onclick: () => void,
  disabled = false,
  problems: (Alert | Missing)[] = [],
  path = false,
  busy = '',
  note = ''
)}
  <button
    type="button"
    class="col-span-full grid w-full cursor-pointer grid-cols-subgrid items-start rounded-sm px-1.5 py-0.5 text-left hover:bg-element-hover focus-visible:outline-2 focus-visible:outline-focus disabled:cursor-default disabled:hover:bg-transparent"
    {disabled}
    {onclick}
  >
    <span class="flex items-center justify-between gap-1.5 text-fg-muted">
      {label}
      {#if busy}
        <Spinner class="size-3" aria-label={busy} />
      {/if}
    </span>
    <span class="flex min-w-0 flex-col">
      <!-- A muted line above the value, such as Staged before the place a run uploads to -->
      {#if note}<span class="text-fg-muted">{note}</span>{/if}
      <span class={['wrap-anywhere', path && 'font-mono']}
        >{#each value.split(/(?<=[/_])/) as part, i (i)}{part}<wbr />{/each}</span
      >
    </span>
    <ChevronDown class="size-3.5 -rotate-90 self-center text-fg-muted" aria-hidden="true" />
  </button>
  <!-- Out of the button, which cannot hold the disclosure of an issue. The icon hangs at the end of the label column,
       so the message lines up with the values. -->
  {#if problems.length > 0}
    <ul class="col-span-full grid grid-cols-subgrid gap-y-0.5 px-1.5 pb-0.5 text-sm">
      {#each problems as problem, index (index)}
        <li
          class={[
            'col-span-full grid grid-cols-subgrid',
            problem.level === 'warning' ? 'text-warning-fg' : 'text-danger-fg'
          ]}
        >
          <span class="flex justify-end"><LevelIcon level={problem.level} /></span>
          {#if 'code' in problem}
            <IssueMessage issue={problem} class="col-span-2" />
          {:else}
            <p class="col-span-2 min-w-0">{problem.msg}</p>
          {/if}
        </li>
      {/each}
    </ul>
  {/if}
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
        options={[LOCAL, ...stores.map((found) => found.name)]}
        formatLabel={(option) => (option === LOCAL ? 'Local' : option)}
        onChange={(option) => {
          const found = storeNamed(option);
          pick({
            remote: found
              ? {
                  store: found.name,
                  root: Object.values(found.roots)[0] ?? '',
                  stage: storage.remote?.stage ?? false,
                  address: { endpoint: found.endpoint, region: found.region }
                }
              : null
          });
        }}
      />
    </Field.Row>
    <Field.Row label="Root" hidden={store === LOCAL}>
      <Select
        aria-label="Root"
        value={storage.remote?.root ?? ''}
        options={Object.values(roots)}
        formatLabel={(value) => Object.keys(roots).find((label) => roots[label] === value) ?? value}
        onChange={(value) => storage.remote && pick({ remote: { ...storage.remote, root: value } })}
      />
    </Field.Row>
    <Field.Row
      label="Stage upload"
      hidden={store === LOCAL}
      controlsClass="min-h-ui-sm items-center *:grow-0 *:basis-auto"
    >
      <Checkbox
        value={storage.remote?.stage ?? false}
        onChange={(value) => storage.remote && pick({ remote: { ...storage.remote, stage: value } })}
        aria-label="Stage upload"
      />
    </Field.Row>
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
    <!-- Always shown, so a check that starts or ends does not change the dialog's height. Like in the run card, each
         line's icon hangs at the end of the label column (mr-3 is the gap of Field.Rows), so the text lines up with
         the controls above. Each line's first line sits in the middle of a control's height, like the label. -->
    <Field.Row label="Access" controlsClass="flex-nowrap">
      <div class="flex items-start gap-1">
        <ul class="flex min-w-0 flex-1 flex-col">
          {#if checking}
            <li class={ACCESS_LINE}>
              <span class={ACCESS_ICON}><Spinner class="size-3.5 text-fg-muted" aria-hidden="true" /></span>
              <span class="text-fg-muted">Checking…</span>
            </li>
          {:else if storageAlerts.length === 0}
            <li class={ACCESS_LINE}>
              <span class={ACCESS_ICON}><Check class="size-3.5 text-success-fg" aria-hidden="true" /></span>
              No problems found
            </li>
          {:else}
            {#each storageAlerts as alert, index (index)}
              <li class={[ACCESS_LINE, alert.level === 'warning' ? 'text-warning-fg' : 'text-danger-fg']}>
                <span class={ACCESS_ICON}><LevelIcon level={alert.level} /></span>
                <IssueMessage issue={alert} />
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
                  >{Math.min(acquisition.visit, acquisition.visits - 1)} of {acquisition.visits}</span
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
                    <CopyButton text={where} label="Copy path" />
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
                storageAlerts,
                true,
                checking ? 'Checking storage' : '',
                storage.remote?.stage ? 'Staged' : ''
              )}
              {@render row(
                'Format',
                writer ? `OME-Zarr, ${writer.compression}` : '–',
                () => (open = 'format'),
                !session || !writer
              )}
              {@render row(
                'Operator',
                Operator.name || '–',
                () => OperatorName.show(),
                false,
                Operator.name ? [] : [{ loc: ['operator'], level: 'error', msg: 'No name given' }]
              )}
              {@render row('Experiment', experimentName(experimentId), openExperiment, !session)}
              {@render row('Metadata', typeName, openMetadata, !session)}
            </div>
            {#if otherProblems.length > 0}
              <ul class="flex flex-col gap-0.5 border-t border-line-faint pt-2 text-sm">
                {#each otherProblems as problem, index (index)}
                  <li class="flex items-start gap-2 text-danger-fg">
                    <LevelIcon level={problem.level} />
                    {#if 'code' in problem}
                      <IssueMessage issue={problem} class="flex-1" />
                    {:else}
                      <span class="min-w-0 flex-1">{problem.msg}</span>
                    {/if}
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
  <Dialog.Content size="sm" showCloseButton={false}>
    {@const options = types.map((type) => type.id)}
    <Dialog.Header>
      <Dialog.Title>Metadata</Dialog.Title>
    </Dialog.Header>
    <Field.Rows>
      <Field.Row label="Type">
        {#if options.length >= 2 && options.length <= 4}
          <RadioList aria-label="Type" value={typePick} {options} display={nameOf} onChange={(id) => (typePick = id)} />
        {:else}
          <Select
            aria-label="Type"
            value={typePick}
            {options}
            formatLabel={nameOf}
            onChange={(id) => (typePick = id)}
          />
        {/if}
      </Field.Row>
    </Field.Rows>
    {#if typeChanged && pickedSchema}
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
      <Button disabled={!typeChanged} onclick={saveMetadata}>Save</Button>
    </Dialog.Footer>
  </Dialog.Content>
</Dialog.Root>

<Dialog.Root bind:open={() => open === 'experiment', (shown) => (open = shown ? 'experiment' : null)}>
  <Dialog.Content size="sm" showCloseButton={false}>
    {@const changed = experimentPick !== '' && experimentPick !== experimentId}
    <Dialog.Header>
      <Dialog.Title>Experiment</Dialog.Title>
    </Dialog.Header>
    <Field.Rows>
      <Field.Row label="Experiment">
        <Select
          aria-label="Experiment"
          value={experimentPick}
          options={experiments.map((found) => found.id)}
          formatLabel={experimentName}
          onChange={(id) => (experimentPick = id)}
        />
      </Field.Row>
    </Field.Rows>
    {#if changed && specimenCount > 0}
      <p class="frame-tinted px-3 py-2 text-sm text-fg-muted">
        {specimenCount === 1 ? '1 task loses its specimen' : `${specimenCount} tasks lose their specimens`}
      </p>
    {/if}
    <Dialog.Footer>
      <Button variant="secondary" onclick={() => (open = null)}>Cancel</Button>
      <Button disabled={!changed} onclick={saveExperiment}>Save</Button>
    </Dialog.Footer>
  </Dialog.Content>
</Dialog.Root>
