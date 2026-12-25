<script lang="ts">
  import { onDestroy, tick } from 'svelte';

  import { afterNavigate, goto } from '$app/navigation';
  import { page } from '$app/state';
  import { SpimSession } from '$lib/models/instrument/spim.svelte';
  import { useFailures } from '$lib/ui/diagnostics/failures.svelte';
  import LevelIcon from '$lib/ui/diagnostics/LevelIcon.svelte';
  import LogPanel from '$lib/ui/diagnostics/LogPanel.svelte';
  import { Linger } from '$lib/ui/linger.svelte';
  import { LiveDock } from '$lib/ui/live/live-dock.svelte';
  import LivePane from '$lib/ui/live/LivePane.svelte';
  import { Prefs } from '$lib/ui/prefs';
  import { provideAppBar, AppBar } from '$lib/ui/shell/app-bar/app-bar.svelte';
  import StationAppBar from '$lib/ui/shell/app-bar/StationAppBar.svelte';
  import { describeConnection } from '$lib/ui/shell/connection';
  import ConnectionCell from '$lib/ui/shell/ConnectionCell.svelte';
  import { useHub, useStation } from '$lib/ui/shell/context';
  import { LAYOUT, useStageBar } from '$lib/ui/shell/layout';
  import LogoMenu from '$lib/ui/shell/LogoMenu.svelte';
  import OperatorDialog from '$lib/ui/shell/OperatorDialog.svelte';
  import * as Rail from '$lib/ui/shell/rail';
  import { useInstrumentSelection } from '$lib/ui/shell/selection.svelte';
  import StationFooter from '$lib/ui/shell/StationFooter.svelte';
  import { useShortcut } from '$lib/ui/shortcuts';
  import { shortTime, time } from '$lib/ui/time';
  import { Button, Dialog, IssueMessage } from '@voxel/kit';
  import { cn } from '@voxel/kit/cn';
  import { errorMessage, reportFailure } from '@voxel/kit/failures';
  import { displayName } from '@voxel/kit/format';
  import {
    Cable,
    Activity,
    Ban,
    ChartNoAxesColumn,
    ChevronUp,
    Cpu,
    FileCog,
    Loader,
    Maximize2,
    Minimize2,
    Play,
    Route,
    Video,
    X
  } from '@voxel/kit/icons';
  import { AutoSplit, createPaneSize, Pane, PaneDivider, PaneGroup } from '@voxel/kit/pane';

  import type { LayoutProps } from './$types';
  import { provideNextRun, NextRun } from './next-run.svelte';

  let { children, params }: LayoutProps = $props();

  const station = useStation();
  const hub = useHub();
  const selection = useInstrumentSelection();
  const appBar = provideAppBar(new AppBar());
  const live = new LiveDock(() => params.stationId);
  const stageBar = useStageBar('station');
  onDestroy(() => live.dispose());
  // Kept here, so a return to the Run pages shows the last answers at once.
  provideNextRun(new NextRun(() => station.sessionOf(SpimSession) ?? undefined));

  const home = $derived(`/stations/${params.stationId}`);
  const places = [
    { place: 'run', label: 'Run', icon: Play },
    { place: 'profiles', label: 'Profiles', icon: ChartNoAxesColumn },
    { place: 'timing', label: 'Timing', icon: Activity },
    { place: 'light', label: 'Light', icon: Route },
    { place: 'wires', label: 'Wires', icon: Cable },
    { place: 'devices', label: 'Devices', icon: Cpu },
    { place: 'config', label: 'Config', icon: FileCog }
  ];

  const openName = $derived(station.session?.instrument.name ?? null);

  let frameRef = $state<HTMLElement | null>(null);
  const pagePane = createPaneSize(() => frameRef, {
    min: LAYOUT.page.min,
    get default() {
      const rem = parseFloat(getComputedStyle(document.documentElement).fontSize);
      return Math.min(LAYOUT.page.startMax, (frameRef?.getBoundingClientRect().width ?? 0) / rem - LAYOUT.live.min);
    },
    fallback: { min: 30, default: 60 },
    persist: 'page'
  });
  const livePane = createPaneSize(() => frameRef, { min: LAYOUT.live.min, fallback: { min: 30 } });

  // While disconnected, station actions are inert; navigation still works.
  const connected = $derived(station.feed.state === 'connected');
  const unavailable = $derived(params.instrument && !selection.session && selection.inspection.isError);
  const connection = $derived(describeConnection(station.feed, 'station'));

  // Config can show the raw files. Devices and Wires only require a readable rig.
  const needsConfig = $derived.by(() => {
    if (!params.instrument || selection.session || !selection.inspection.isSuccess || selection.place === 'config')
      return false;
    if (!selection.instrument) return true;
    return !['devices', 'wires'].includes(selection.place) && !selection.instrument.state.fields.length;
  });

  let pageColumnEl = $state<HTMLElement | null>(null);
  let pageRef = $state<Pane | undefined>(undefined);
  let diagnosticsRef = $state<Pane | undefined>(undefined);
  const pageSize = createPaneSize(() => pageColumnEl, {
    collapsed: 0,
    get min() {
      const rem = parseFloat(getComputedStyle(document.documentElement).fontSize);
      return (pageColumnEl?.getBoundingClientRect().height ?? 0) / rem / 2;
    },
    fallback: { collapsed: 0, min: 50 }
  });
  const diagnosticsSize = createPaneSize(() => pageColumnEl, {
    collapsed: 0,
    min: LAYOUT.dock.min,
    default: LAYOUT.dock.start,
    fallback: { collapsed: 0, min: 15, default: 30 },
    persist: 'page-footer',
    startCollapsed: true
  });
  const diagnosticsOpen = $derived(diagnosticsRef ? !diagnosticsRef.isCollapsed() : false);
  const diagnosticsFull = $derived(pageRef ? pageRef.isCollapsed() : false);
  let openBeforeFull = false;

  function toggleDiagnostics(): void {
    if (!diagnosticsRef) return;
    if (diagnosticsFull) pageRef?.expand();
    diagnosticsSize.toggle(diagnosticsRef);
  }

  useShortcut('diagnostics', toggleDiagnostics);

  function toggleDiagnosticsFull(): void {
    if (!pageRef || !diagnosticsRef) return;
    if (diagnosticsFull) {
      pageRef.expand();
      if (!openBeforeFull) diagnosticsRef.collapse();
      return;
    }
    openBeforeFull = diagnosticsOpen;
    if (!diagnosticsOpen) diagnosticsSize.toggle(diagnosticsRef);
    pageRef.collapse();
  }

  afterNavigate(() => {
    if (diagnosticsFull) toggleDiagnosticsFull();
    const place = page.url.pathname.slice(`/stations/${station.id}/`.length);
    if (params.instrument && !page.error) {
      selection.navigation.remember(params.instrument, selection.place);
      Prefs.stationPlaces.set({ ...Prefs.stationPlaces.get(), [station.id]: place });
    }
  });

  // An acquisition locks the state, so undo and redo wait for it.
  for (const [id, action] of [
    ['undo', 'undo'],
    ['redo', 'redo'],
    ['redoWithY', 'redo']
  ] as const) {
    useShortcut(
      id,
      (event) => {
        if (event.defaultPrevented || event.isComposing || event.repeat) return;
        const session = station.session;
        const running = station.sessionOf(SpimSession)?.acquisition !== undefined;
        if (!session || running || session.history[`${action}_label`] === null) return;
        event.preventDefault();
        reportFailure(session[action]());
      },
      // The browser keeps its own undo when the app has nothing to undo.
      { preventDefault: false, stopPropagation: false }
    );
  }

  const alerts = $derived(station.session?.alerts ?? []);
  const alertRows = $derived(alerts.map((alert) => ({ problem: alert, place: selection.placeOf(alert.loc) })));
  const failureList = useFailures();
  const failures = $derived(failureList.entries);
  // The Diagnostics button in a failure's toast opens Diagnostics at the failure.
  $effect(() =>
    failureList.onReveal((key) => {
      if (!diagnosticsOpen) toggleDiagnostics();
      void tick().then(() =>
        document.querySelector(`[data-failure="${CSS.escape(key)}"]`)?.scrollIntoView({ block: 'nearest' })
      );
    })
  );
  // What went wrong when a session did not close. A faulted station cannot recover without a restart.
  const stationFault = $derived(station.status === 'faulted' ? station.fault : null);
  const issueCount = $derived(alertRows.length + failures.length + (stationFault ? 1 : 0));
  const worstIssueLevel = $derived(
    stationFault || failures.length > 0 || alertRows.some(({ problem }) => problem.level !== 'warning')
      ? 'error'
      : 'warning'
  );
  // Stacked, the list is on top, so a new failure is not below the log.
  let split = $state<{ layout(): 'horizontal' | 'vertical' }>();
  const splitOrder = $derived(
    split?.layout() === 'vertical' ? (['issues', 'log'] as const) : (['log', 'issues'] as const)
  );
  // As tall as the log's header, so the 2 line up side by side.
  const issueHeading = 'sticky top-0 z-10 flex h-10 items-center bg-pane px-2 text-sm font-medium text-fg-muted';
  // Held 1 s so a quick operation or run step does not flash in the bar.
  const runningOperation = new Linger(() => {
    if (station.session?.operation) return station.session.operation;
    const acquisition = station.sessionOf(SpimSession)?.acquisition;
    if (!acquisition) return null;
    const step = acquisition.stopping ? 'stopping' : station.runStep(acquisition.visit);
    return step ? `Volume ${acquisition.visit} of ${acquisition.visits}: ${displayName(step)}` : null;
  }, 1000);
  // Skips debug lines, which would flicker past.
  const newestLogLine = $derived(station.log.findLast((line) => line.level >= 20) ?? null);
  // Clear hides the lines up to the newest, in this view only.
  let clearedThrough = $state(0);
  const logShown = $derived(station.log.filter((line) => line.seq > clearedThrough));
</script>

<svelte:head>
  <title>{connection.prefix}Voxel</title>
</svelte:head>

<!-- Below the panes' minimum widths, the window scrolls sideways. -->
<div class="h-screen w-screen overflow-x-auto overflow-y-hidden" data-connection={connection.tone}>
  <div
    class="flex h-full overflow-hidden text-fg"
    style:min-width={`calc(var(--rail-width) + ${live.docked ? LAYOUT.page.min + LAYOUT.live.min : LAYOUT.page.min}rem)`}
  >
    <div class="grid shrink-0 grid-rows-[auto_minmax(0,1fr)_auto]">
      <div class="app-bar w-rail justify-center border-r px-1.5">
        <LogoMenu
          station={{
            show: live.docked ? undefined : { label: 'Show live profile', icon: Video, onclick: () => live.show() },
            settings: { onclick: () => goto(`${home}/settings`) },
            docked: live.docked,
            onDock: (docked) => (docked ? live.dock() : live.undock()),
            stageBar,
            diagnostics: { open: diagnosticsOpen, toggle: toggleDiagnostics }
          }}
        />
      </div>
      <Rail.Root aria-label="Places">
        <Rail.Group>
          {#if selection.selected}
            {#each places as { place, label, icon } (place)}
              <Rail.Item
                {label}
                {icon}
                below={selection.href(selection.selected, place)}
                href={selection.resumeHref(selection.selected, place)}
              />
            {/each}
          {/if}
        </Rail.Group>
        <ul class="mt-auto flex flex-col"><OperatorDialog {station} /></ul>
      </Rail.Root>
      <ConnectionCell
        feed={station.feed}
        of="station"
        name={station.name}
        host={hub.stations.find((listed) => listed.id === station.id)?.host}
      />
    </div>
    <PaneGroup direction="horizontal" bind:ref={frameRef} class="h-full min-w-0 flex-1 bg-shell text-fg">
      <Pane
        {...pagePane}
        id="page"
        order={1}
        class="grid min-w-0 grid-cols-[minmax(0,1fr)] grid-rows-[auto_minmax(0,1fr)_auto]"
      >
        <StationAppBar content={appBar.content} {live} />
        <PaneGroup direction="vertical" bind:ref={pageColumnEl} class="min-h-0">
          <Pane bind:this={pageRef} {...pageSize} collapsible class="min-h-0">
            <main class="flex h-full min-h-0 min-w-0 flex-col overflow-hidden bg-pane" inert={!connected}>
              {#if unavailable}
                <div class="page-body flex flex-col items-start gap-3">
                  <h1 class="page-title">{selection.missing ? 'Instrument not found' : 'Instrument unavailable'}</h1>
                  <p class="text-sm text-fg-muted">
                    {selection.missing
                      ? `“${params.instrument}” isn’t installed on ${station.name}.`
                      : errorMessage(selection.inspection.error)}
                  </p>
                  <Button
                    size="sm"
                    variant="secondary"
                    disabled={selection.inspection.isFetching}
                    onclick={() => selection.inspection.refetch()}>Retry</Button
                  >
                </div>
              {:else if needsConfig && params.instrument}
                <div class="page-body flex flex-col items-start gap-3">
                  <h1 class="page-title">Configuration unavailable</h1>
                  <a class="text-sm text-accent-fg hover:underline" href={selection.problemsHref(params.instrument)}
                    >View problems</a
                  >
                </div>
              {:else}
                {@render children()}
              {/if}
            </main>
          </Pane>
          <PaneDivider ondblclick={() => diagnosticsRef && diagnosticsSize.toggle(diagnosticsRef)} />
          <Pane bind:this={diagnosticsRef} {...diagnosticsSize} collapsible class="min-h-0 bg-pane">
            <div class="grid h-full min-h-0 grid-rows-[auto_minmax(0,1fr)]">
              <div
                class="flex h-ui-md items-center gap-1 border-b border-line-faint pr-[calc(var(--inset)-0.15rem)] pl-inset"
              >
                <h2 class="flex-1 text-sm font-medium text-fg-muted">Diagnostics</h2>
                <button
                  type="button"
                  class={cn(
                    'grid size-ui-xs place-items-center rounded-sm text-fg-muted hover:bg-tint hover:text-fg',
                    diagnosticsFull && 'bg-tint text-fg'
                  )}
                  title={diagnosticsFull ? 'Back to the page' : 'Fill the page'}
                  aria-label={diagnosticsFull ? 'Back to the page' : 'Fill the page'}
                  aria-pressed={diagnosticsFull}
                  onclick={toggleDiagnosticsFull}
                >
                  {#if diagnosticsFull}
                    <Minimize2 class="size-3" aria-hidden="true" />
                  {:else}
                    <Maximize2 class="size-3" aria-hidden="true" />
                  {/if}
                </button>
                <button
                  type="button"
                  class="grid size-ui-xs place-items-center rounded-sm text-fg-muted hover:bg-tint hover:text-fg"
                  title="Close"
                  aria-label="Close"
                  onclick={toggleDiagnostics}
                >
                  <X class="size-3.5" aria-hidden="true" />
                </button>
              </div>
              {#if issueCount > 0}
                <AutoSplit
                  bind:this={split}
                  persist="dock"
                  order={splitOrder}
                  panes={{
                    log: { horizontal: { min: 40 }, vertical: { min: 6 } },
                    issues: { horizontal: { min: 16, default: 20, max: 32 }, vertical: { min: 3, default: 6 } }
                  }}
                >
                  {#snippet issues()}
                    <!-- An issue's level, by its icon's shape and color, and its name for screen readers. -->
                    {#snippet levelMark(level: 'fatal' | 'error' | 'warning')}
                      <span
                        class={level === 'warning' ? 'text-warning-fg' : 'text-danger-fg'}
                        role="img"
                        aria-label={{ fatal: 'Fatal', error: 'Error', warning: 'Warning' }[level]}
                      >
                        <LevelIcon {level} />
                      </span>
                    {/snippet}
                    <div class="h-full min-h-0 overflow-y-auto px-2 pb-2 text-sm">
                      {#if stationFault || alertRows.length > 0}
                        <section aria-labelledby="alerts-heading">
                          <h3 id="alerts-heading" class={issueHeading}>Alerts</h3>
                          <ul>
                            {#if stationFault}
                              <li class="grid grid-cols-[auto_minmax(0,1fr)] items-start gap-2 px-2 py-1">
                                {@render levelMark('fatal')}
                                <div class="min-w-0">
                                  <p>Station faulted. Restart the station.</p>
                                  <IssueMessage issue={stationFault} class="text-fg-muted" />
                                </div>
                              </li>
                            {/if}
                            {#each alertRows as { problem: alert, place } (`${alert.code}:${alert.loc.join('.')}`)}
                              <li class="grid grid-cols-[auto_minmax(0,1fr)] items-start gap-2 px-2 py-1">
                                {@render levelMark(alert.level)}
                                <IssueMessage issue={alert} {place} />
                              </li>
                            {/each}
                          </ul>
                        </section>
                      {/if}
                      {#if failures.length > 0}
                        <section aria-labelledby="failures-heading">
                          <div class={issueHeading}>
                            <h3 id="failures-heading" class="flex-1">Failures</h3>
                            <button
                              type="button"
                              class="rounded-sm px-1 font-normal hover:bg-tint hover:text-fg"
                              onclick={() => failureList.clear()}>Dismiss all</button
                            >
                          </div>
                          <ul>
                            {#each failures as failure (failure.key)}
                              <!-- A refused request shows its issues. The title goes above them only when the report
                                   named what the person tried: then the error's text is the detail. -->
                              {@const titled = failure.issues.length === 0 || failure.detail !== undefined}
                              {#snippet dismiss()}
                                <button
                                  type="button"
                                  class="grid size-ui-xs place-items-center rounded-sm text-fg-muted hover:bg-tint hover:text-fg"
                                  title="Dismiss"
                                  aria-label="Dismiss"
                                  onclick={() => failureList.remove(failure.key)}
                                >
                                  <X class="size-3.5" aria-hidden="true" />
                                </button>
                              {/snippet}
                              <li
                                data-failure={failure.key}
                                class="grid scroll-mt-ui-sm grid-cols-[auto_minmax(0,1fr)] items-start gap-2 px-2 py-1"
                              >
                                {@render levelMark('error')}
                                <!-- Dismiss sits on the first line, where an issue puts it, left of the chevrons. -->
                                <div class="relative flex min-w-0 flex-col gap-1 wrap-break-word">
                                  {#if titled}
                                    <p class="pr-[calc(var(--ui-xs)+var(--spacing)*7.5)]">{failure.title}</p>
                                    <span class="absolute top-[calc(0.5lh-var(--ui-xs)/2)] right-6.5 flex"
                                      >{@render dismiss()}</span
                                    >
                                  {/if}
                                  {#each failure.issues as issue, index (index)}
                                    <IssueMessage
                                      {issue}
                                      action={titled || index > 0 ? undefined : dismiss}
                                      class={failure.detail === undefined ? undefined : 'text-fg-muted'}
                                    />
                                  {:else}
                                    {#if failure.detail}<p class="text-fg-muted">{failure.detail}</p>{/if}
                                    {#if failure.cause}<p class="text-fg-muted">{failure.cause}</p>{/if}
                                  {/each}
                                  <p class="text-fg-muted">
                                    {failure.count > 1 ? `${failure.count} times, last at` : 'At'}
                                    <time
                                      datetime={new Date(failure.last).toISOString()}
                                      title={new Date(failure.last).toLocaleString()}
                                      >{shortTime(new Date(failure.last))}</time
                                    >
                                  </p>
                                </div>
                              </li>
                            {/each}
                          </ul>
                        </section>
                      {/if}
                    </div>
                  {/snippet}
                  {#snippet log()}{@render logLines()}{/snippet}
                </AutoSplit>
              {:else}
                {@render logLines()}
              {/if}
            </div>
          </Pane>
        </PaneGroup>
        <StationFooter {stageBar} lasers={!live.docked}>
          <button
            type="button"
            class={cn(
              'flex h-full min-w-0 flex-1 cursor-pointer items-center gap-2 pr-0.5 pl-inset text-left text-sm whitespace-nowrap hover:bg-tint',
              diagnosticsOpen && 'bg-tint'
            )}
            aria-label="Diagnostics"
            aria-expanded={diagnosticsOpen}
            onclick={toggleDiagnostics}
          >
            <span class="flex min-w-0 flex-1 items-center gap-3">
              {#if runningOperation.current}
                <span class="flex min-w-0 items-center gap-1.5">
                  <Loader class="size-3 shrink-0 animate-spin text-accent-fg" aria-hidden="true" />
                  <span class="truncate text-fg first-letter:uppercase">{runningOperation.current}…</span>
                </span>
              {:else if newestLogLine}
                <time
                  class="hidden shrink-0 font-mono text-fg-faint @min-[42rem]:inline"
                  datetime={newestLogLine.emitted_at}>{time(new Date(newestLogLine.emitted_at))}</time
                >
                <span class="truncate text-fg-faint">{newestLogLine.message}</span>
              {/if}
            </span>
            {#if station.session || issueCount > 0}
              <span
                class={cn(
                  'shrink-0',
                  issueCount === 0
                    ? 'text-fg-faint'
                    : ['font-medium', worstIssueLevel === 'error' ? 'text-danger-fg' : 'text-warning-fg']
                )}
              >
                {issueCount}
                {issueCount === 1 ? 'problem' : 'problems'}
              </span>
            {/if}
            <ChevronUp
              class={cn('size-3 shrink-0 text-fg-muted', diagnosticsOpen && 'rotate-180')}
              aria-hidden="true"
            />
          </button>
        </StationFooter>
      </Pane>
      {#if live.docked}
        <PaneDivider />
        <Pane {...livePane} id="live" order={2} role="region" aria-label="Live profile" class="min-w-0">
          <LivePane {connected} pageLink={(path) => ({ href: selection.href(openName ?? '', path) })}>
            {#snippet start()}
              <h2 class="flex min-w-0 items-center gap-1.5 pl-inset font-medium whitespace-nowrap">
                {#if openName && openName !== selection.selected}
                  <button
                    type="button"
                    class="truncate font-normal text-fg-muted hover:text-fg hover:underline"
                    onclick={() => openName && selection.select(openName)}>{openName}</button
                  >
                  <span class="text-fg-faint">/</span>
                {/if}
                Live
              </h2>
            {/snippet}
          </LivePane>
        </Pane>
      {/if}
    </PaneGroup>
  </div>
</div>

{#snippet logLines()}
  <LogPanel
    lines={logShown}
    loadPage={(after) => station.loadLog(after)}
    fileName={station.name}
    emptyText={clearedThrough ? 'Cleared' : undefined}
    class="h-full"
  >
    {#snippet actions()}
      <Button
        variant="secondary"
        size="icon-sm"
        disabled={logShown.length === 0}
        title="Clear the lines shown so far"
        aria-label="Clear the lines shown so far"
        onclick={() => (clearedThrough = station.log.at(-1)?.seq ?? 0)}><Ban class="size-4" /></Button
      >
    {/snippet}
  </LogPanel>
{/snippet}

<Dialog.Root bind:open={() => selection.pending !== null, (open) => !open && !selection.closing && selection.cancel()}>
  <Dialog.Content size="sm" showCloseButton={false}>
    <Dialog.Header>
      <Dialog.Title>Switch instrument</Dialog.Title>
    </Dialog.Header>
    <dl class="grid grid-cols-[auto_minmax(0,1fr)] items-baseline gap-x-4 gap-y-1.5 frame-tinted px-3 py-2.5">
      <dt class="text-sm text-fg-muted">Close</dt>
      <dd class="truncate font-medium">{selection.leaving ?? ''}</dd>
      <dt class="text-sm text-fg-muted">Open</dt>
      <dd class="truncate font-medium">{selection.pending ?? ''}</dd>
    </dl>
    {#if selection.failure}
      <p class="note-danger px-3 py-2 text-sm text-danger-fg" role="alert">{selection.failure}</p>
    {/if}
    <Dialog.Footer>
      <Button variant="secondary" disabled={selection.closing} onclick={() => selection.cancel()}>Cancel</Button>
      <Button variant="danger" onclick={() => selection.switch()}>Switch</Button>
    </Dialog.Footer>
  </Dialog.Content>
</Dialog.Root>
