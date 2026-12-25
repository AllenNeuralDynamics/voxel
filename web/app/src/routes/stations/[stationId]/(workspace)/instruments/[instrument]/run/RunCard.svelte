<script lang="ts">
  import { createQuery } from '@tanstack/svelte-query';

  import type { KeyPath } from '$lib/api/generated';
  import { Operator } from '$lib/api/operator.svelte';
  import { queries } from '$lib/api/queries';
  import { SPECIMEN_AXES } from '$lib/models/instrument/config';
  import type { Alert } from '$lib/models/instrument/session.svelte';
  import type { Compression, DownscaleType, WriterSettings } from '$lib/models/instrument/spim.svelte';
  import type { StorageSpec } from '$lib/models/instrument/state';
  import LevelIcon from '$lib/ui/diagnostics/LevelIcon.svelte';
  import { OperatorName } from '$lib/ui/operator.svelte';
  import { Prefs } from '$lib/ui/prefs';
  import { useStation, useStopConfirmation } from '$lib/ui/shell/context';
  import { HUB_WINDOW, windowLink } from '$lib/ui/shell/windows.svelte';
  import { SPATIAL_UNITS } from '$lib/ui/spatial/units';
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

  import { useNextRun } from '../../../next-run.svelte';
  import { usePlan } from './plan.svelte';

  const LOCAL = 'local';
  const COMPRESSIONS: Compression[] = ['blosc.lz4', 'blosc.zstd', 'zstd', 'lz4', 'gzip', 'none'];
  const DOWNSCALES: DownscaleType[] = ['gaussian', 'mean', 'min', 'max'];
  const LEVELS = [0, 1, 2, 3, 4, 5, 6, 7];
  // The label column is as wide as its longest label; the last column holds the chevrons of rows that open a dialog.
  const FACT_LIST = '-mx-1.5 grid grid-cols-[fit-content(12rem)_minmax(0,1fr)_auto] gap-x-3 gap-y-0.5 text-sm';
  const FACTS = 'col-span-full grid grid-cols-subgrid px-1.5 py-0.5 *:last:col-span-2';
  // From 48rem wide, the button moves to the right of the facts, at the bottom.
  const BODY = 'grid gap-2 @[48rem]/run-card:grid-cols-[minmax(0,1fr)_14rem] @[48rem]/run-card:gap-x-6';
  const LEFT = 'flex min-w-0 flex-col gap-2';

  const station = useStation();
  const confirmation = useStopConfirmation();
  const plan = usePlan();
  const { instrument: spim, session, tasks } = $derived(plan);
  const writer = $derived(spim?.state.get('writer'));
  const acquisition = $derived(session?.acquisition);
  const run = $derived(acquisition ? station.activeAcquisition : station.latestAcquisition);
  const unit = $derived(SPATIAL_UNITS[Prefs.spatialUnit.get()]);
  const next = useNextRun();
  let open = $state<'destination' | 'format' | 'layout' | 'metadata' | null>(null);
  let starting = $state(false);
  // Only the destination dialog needs the stores. The card shows layout and type names.
  const destinations = createQuery(() => ({ ...queries.stores(), enabled: open === 'destination' }));
  const folders = createQuery(() => ({ ...queries.folderLayouts(), enabled: !!spim }));
  const procedures = createQuery(() => ({ ...queries.procedureTypes(station.id), enabled: !!spim }));
  const stores = $derived(destinations.data ?? []);
  const layouts = $derived(folders.data ?? []);
  const types = $derived(procedures.data ?? []);
  const storeNamed = (name: string) => stores.find((found) => found.name === name);
  const layoutId = $derived(spim?.layoutId ?? '');
  const layoutName = (id: string) => layouts.find((found) => found.id === id)?.name ?? id;
  let layoutPick = $state('');

  // The instrument retains its pinned schema until Apply, even when the station offers a newer one.
  let typePick = $state('');
  const typeRef = $derived(spim?.metadataType);
  const newest = (id: string) => types.find((type) => type.id === id);
  const nameOf = (id: string) => newest(id)?.name ?? id;
  const typeName = $derived.by(() => {
    if (!typeRef) return '–';
    const name = nameOf(typeRef.type_id);
    return newest(typeRef.type_id)?.version === typeRef.version ? name : `${name}, version ${typeRef.version}`;
  });
  const picked = $derived(newest(typePick));
  const typeChanged = $derived(
    picked !== undefined && (picked.id !== typeRef?.type_id || picked.version !== typeRef.version)
  );
  const preview = createQuery(() => {
    const target = session;
    const type = picked;
    const enabled = open === 'metadata' && typeChanged && !!target;
    // An edit from another window can change which values this switch would replace.
    const values = enabled ? tasks.map((task) => task.metadata) : null;
    return {
      queryKey: ['metadata-preview', target?.id, typeRef?.type_id, typeRef?.version, type?.id, type?.version, values],
      enabled,
      gcTime: 0,
      queryFn: async ({ client }) => {
        if (!target || !type) return null;
        const ref = { type_id: type.id, version: type.version };
        const body = await client.query(queries.metadataSchema(ref));
        const choice = { ...ref, body };
        return { choice, ...(await target.previewMetadataType(choice)) };
      }
    };
  });
  const canApply = $derived(typeChanged && !!session && !!preview.data && !preview.isFetching && !preview.isError);

  function openMetadata() {
    if (procedures.isStale && !procedures.isFetching) void procedures.refetch();
    typePick = typeRef?.type_id ?? '';
    open = 'metadata';
  }

  function saveMetadata() {
    if (!canApply || !session || !preview.data) return;
    reportFailure(session.setMetadataType(preview.data.choice));
    open = null;
  }

  function openLayout() {
    if (folders.isStale && !folders.isFetching) void folders.refetch();
    layoutPick = layoutId;
    open = 'layout';
  }

  function saveLayout() {
    const layout = layouts.find((found) => found.id === layoutPick);
    if (layout && layout.id !== layoutId) reportFailure(session?.setFolderLayout(layout));
    open = null;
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

  const volumes = $derived(session?.plan.volumes.length ?? 0);
  /** What stops Start that no alert says, such as no tasks. It has no code: the card finds it. */
  type Missing = { loc: KeyPath; level: 'error'; msg: string };
  // What stops Start: the alerts at error or worse, no tasks, and no operator. `loc` is where the problem is fixed.
  const problems = $derived.by((): (Alert | Missing)[] => {
    if (!session) return [];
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
  // A preview can outlive the save request until the Station publishes the new plan.
  const ready = $derived(
    !plan.readOnly &&
      !starting &&
      !plan.draft &&
      !plan.previewing &&
      !session?.edits.pending &&
      session?.planFingerprint != null &&
      problems.length === 0
  );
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
    const volume = acquisition ? session?.plan.volumes[acquisition.visit] : undefined;
    const task = tasks.find((candidate) => candidate.id === volume?.task);
    const scan = spim?.config?.scan.axis;
    if (!volume || !task) return '–';
    const parts = SPECIMEN_AXES.map((axis) =>
      axis === scan
        ? `${axis.toUpperCase()} ${unit.format(task.region.bounds[0])} to ${unit.format(task.region.bounds[1])}`
        : `${axis.toUpperCase()} ${unit.format(volume.at[axis] ?? 0)}`
    );
    return `${parts.join(', ')} ${unit.label}`;
  });

  function setWriter(fields: Partial<WriterSettings>): void {
    reportFailure(session?.updateWriterSettings(fields));
  }

  async function start(): Promise<void> {
    if (!session || !ready) return;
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
    class="col-span-full grid w-full cursor-pointer grid-cols-subgrid items-start gap-y-0.5 rounded-sm px-1.5 py-0.5 text-left hover:bg-element-hover focus-visible:outline-2 focus-visible:outline-focus disabled:cursor-default disabled:hover:bg-transparent"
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
    <!-- Only each problem's sentence: the dialog the row opens shows it in full. In the button, so a click on it opens
         the dialog too. The sentence lines up with the value, and the icon with the chevron. -->
    {#each problems as problem, index (index)}
      <span
        class={[
          'col-span-full grid grid-cols-subgrid',
          problem.level === 'warning' ? 'text-warning-fg' : 'text-danger-fg'
        ]}
      >
        <span class="col-start-2 min-w-0">{problem.msg}</span>
        <span class="flex justify-center [&_svg]:size-3"><LevelIcon level={problem.level} /></span>
      </span>
    {/each}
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
        options={[LOCAL, ...stores.map((found) => found.name)]}
        formatLabel={(option) => (option === LOCAL ? 'Local' : option)}
        onChange={(option) => {
          const found = storeNamed(option);
          pick({
            remote: found
              ? {
                  store: found.name,
                  root: Object.values(found.roots ?? {})[0] ?? '',
                  stage: storage.remote?.stage ?? false,
                  address: { endpoint: found.endpoint ?? null, region: found.region ?? null }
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
      <!-- The run that runs now, or the last one, opens on its page in the hub tab. -->
      {#if run && (acquisition || run.record.result)}
        {@const { id, result } = run.record}
        {@const label =
          acquisition || !result
            ? 'Running'
            : `Last acquisition: ${RESULTS[result]}, ${run.progress.completed}/${run.progress.visits} volumes`}
        <a
          {...windowLink(HUB_WINDOW, `/runs/${id}`)}
          class={[
            '-mr-1 flex min-w-0 items-center gap-1 rounded-sm px-1 text-sm hover:bg-element-hover',
            acquisition ? 'text-accent-fg' : 'text-fg-muted hover:text-fg'
          ]}
        >
          <span class="truncate tabular-nums">{label}</span>
          <ChevronDown class="size-3.5 shrink-0 -rotate-90" aria-hidden="true" />
        </a>
      {/if}
    {/snippet}

    <div class="frame-raised p-2.5">
      {#if acquisition}
        {@const volume = session?.plan.volumes[acquisition.visit]}
        {@const step = station.runStep(acquisition.visit)}
        {@const frames = run?.report.visits[acquisition.visit]?.progress}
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
                  <span class="shrink-0">{acquisition.stopping ? 'Stopping' : step ? displayName(step) : '–'}</span>
                  {#if step === 'scanning' && !acquisition.stopping && frames}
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
                {#if run}
                  {@const where = storageLabel(run.instrument.state.get('storage'), run.record.folder)}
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
            onclick={() => (confirmation.acquisitionId = acquisition.acquisition_id)}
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
              {@render row('Layout', layoutName(layoutId), openLayout, !session)}
              {@render row('Metadata', typeName, openMetadata, !session)}
            </div>
            {#if otherProblems.length > 0}
              <!-- Only each problem's sentence: Diagnostics shows it in full. -->
              <ul class="flex flex-col gap-0.5 border-t border-line-faint pt-2 text-sm">
                {#each otherProblems as problem, index (index)}
                  <li class="flex items-start gap-2 text-danger-fg">
                    <LevelIcon level={problem.level} />
                    <span class="min-w-0 flex-1">{problem.msg}</span>
                  </li>
                {/each}
              </ul>
            {/if}
          </div>
          <Button class="w-full self-end" disabled={!ready} onclick={start}>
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
    {#if typeChanged && preview.isError}
      <p class="text-sm text-danger-fg">{preview.error.message}</p>
      <Button variant="secondary" onclick={() => preview.refetch()}>Retry preview</Button>
    {:else if typeChanged && (preview.isPending || preview.isFetching)}
      <p role="status" class="text-sm text-fg-muted">Checking task values…</p>
    {:else if typeChanged && preview.data?.tasks}
      {@const count = preview.data.tasks}
      <p class="text-sm">This change will clear or reset values in {count} {count === 1 ? 'task' : 'tasks'}.</p>
      <dl class="grid grid-cols-[1fr_auto] gap-x-3 gap-y-1 frame-tinted p-2 text-sm">
        {#each Object.entries(preview.data.fields) as [label, affected] (label)}
          <dt class="wrap-anywhere">{label}</dt>
          <dd class="text-right text-fg-muted">{affected} {affected === 1 ? 'task' : 'tasks'}</dd>
        {/each}
      </dl>
    {/if}
    <Dialog.Footer>
      <Button variant="secondary" onclick={() => (open = null)}>Cancel</Button>
      <Button disabled={!canApply} onclick={saveMetadata}>Apply</Button>
    </Dialog.Footer>
  </Dialog.Content>
</Dialog.Root>

<Dialog.Root bind:open={() => open === 'layout', (shown) => (open = shown ? 'layout' : null)}>
  <Dialog.Content size="sm" showCloseButton={false}>
    {@const changed = layoutPick !== '' && layoutPick !== layoutId}
    <Dialog.Header>
      <Dialog.Title>Layout</Dialog.Title>
    </Dialog.Header>
    <Field.Rows>
      <Field.Row label="Layout">
        <Select
          aria-label="Layout"
          value={layoutPick}
          options={layouts.map((found) => found.id)}
          formatLabel={layoutName}
          onChange={(id) => (layoutPick = id)}
        />
      </Field.Row>
    </Field.Rows>
    <Dialog.Footer>
      <Button variant="secondary" onclick={() => (open = null)}>Cancel</Button>
      <Button disabled={!changed} onclick={saveLayout}>Save</Button>
    </Dialog.Footer>
  </Dialog.Content>
</Dialog.Root>
