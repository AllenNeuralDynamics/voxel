<script lang="ts">
  import { onDestroy } from 'svelte';

  import { afterNavigate, goto } from '$app/navigation';
  import { page } from '$app/state';
  import {
    getFailures,
    getInstrumentSelection,
    getVoxelStation,
    provideAppBar,
    provideNextRun
  } from '$lib/context.svelte';
  import type { ConnectionState } from '$lib/core/client.svelte';
  import { CAP_REACHED_MESSAGE } from '$lib/core/feed-socket';
  import { SpimSession } from '$lib/core/spim.svelte';
  import ActivityButton from '$lib/features/live/ActivityButton.svelte';
  import LasersOff from '$lib/features/live/LasersOff.svelte';
  import { LiveDock } from '$lib/features/live/live-dock.svelte';
  import LiveProfile from '$lib/features/live/LiveProfile.svelte';
  import ProfileSelect from '$lib/features/profiles/ProfileSelect.svelte';
  import AppBar from '$lib/shell/AppBar.svelte';
  import { LAYOUT } from '$lib/shell/layout';
  import LogoMenu from '$lib/shell/LogoMenu.svelte';
  import OperatorDialog from '$lib/shell/OperatorDialog.svelte';
  import * as Rail from '$lib/shell/rail';
  import StationMenu from '$lib/shell/StationMenu.svelte';
  import { Linger } from '$lib/ui/linger.svelte';
  import { Prefs } from '$lib/ui/prefs';
  import { shortcutText, useShortcut } from '$lib/ui/shortcuts';
  import { Button, Dialog, DropdownMenu, Select, TextBox } from '@voxel/kit';
  import { cn } from '@voxel/kit/cn';
  import { reportFailure } from '@voxel/kit/failures';
  import {
    Cable,
    Activity,
    ChartNoAxesColumn,
    Cpu,
    FileCog,
    History,
    Loader,
    Maximize2,
    Minimize2,
    Play,
    Radio,
    RadioOff,
    Redo,
    Route,
    Undo,
    Video,
    WrapText,
    X
  } from '@voxel/kit/icons';
  import { AutoSplit, createPaneSize, Pane, PaneDivider, PaneGroup } from '@voxel/kit/pane';

  import type { LayoutProps } from './$types';

  let { children, params }: LayoutProps = $props();

  const station = getVoxelStation();
  const selection = getInstrumentSelection();
  const appBar = provideAppBar();
  const live = new LiveDock(() => params.stationId);
  onDestroy(() => live.dispose());
  // Kept here, so a return to the Run pages shows the last answers at once.
  const nextRun = provideNextRun(() => station.sessionOf(SpimSession) ?? undefined);
  onDestroy(() => nextRun.dispose());

  const home = $derived(`/stations/${params.stationId}`);
  // Without a selected instrument these pages have no address.
  const places = $derived.by(() => {
    const name = selection.selected;
    if (!name) return [];
    return [
      { href: selection.href(name, 'run'), label: 'Run', icon: Play },
      { href: selection.href(name, 'history'), label: 'History', icon: History },
      { href: selection.href(name, 'profiles'), label: 'Profiles', icon: ChartNoAxesColumn },
      { href: selection.href(name, 'timing'), label: 'Timing', icon: Activity },
      { href: selection.href(name, 'light'), label: 'Light', icon: Route },
      { href: selection.href(name, 'wires'), label: 'Wires', icon: Cable },
      { href: selection.href(name, 'devices'), label: 'Devices', icon: Cpu },
      { href: selection.href(name, 'config'), label: 'Config', icon: FileCog }
    ];
  });

  // Inert while another instrument is shown.
  const livePlaces = ['run'];
  const openName = $derived(station.session?.instrument.name ?? null);
  const notOpen = $derived(
    params.instrument !== undefined &&
      params.instrument !== station.session?.instrument.name &&
      livePlaces.includes(page.route.id?.split('/').at(-1) ?? '')
  );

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
  const connections: Record<ConnectionState, { label: string; tone: string }> = {
    idle: { label: 'Not connected', tone: 'text-fg-muted' },
    connecting: { label: 'Connecting…', tone: 'animate-pulse text-warning-fg' },
    connected: { label: 'Connected to the station', tone: 'text-fg-muted' },
    reconnecting: { label: 'Reconnecting…', tone: 'animate-pulse text-warning-fg' },
    'station-offline': { label: 'Station offline', tone: 'text-danger-fg' },
    'cap-reached': { label: CAP_REACHED_MESSAGE, tone: 'text-danger-fg' },
    'server-down': { label: 'No connection to the server', tone: 'text-danger-fg' }
  };
  const connection = $derived(station.client.state);
  const connected = $derived(connection === 'connected');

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
  // A station problem's loc is in voxel.yaml, not in the instrument, so it has no place to link to.
  const alertRows = $derived([
    ...station.problems.map((problem) => ({ problem, place: null })),
    ...alerts.map((alert) => ({ problem: alert, place: selection.placeOf(alert.loc) }))
  ]);
  const failureList = getFailures();
  const failures = $derived(failureList.entries);
  // A faulted station cannot recover without a restart.
  const stationFault = $derived(
    station.status === 'faulted' ? `Station faulted: ${station.error ?? 'unknown error'}. Restart the station.` : null
  );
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
  const issueHeading = 'sticky top-0 z-10 flex h-ui-sm items-center bg-pane px-2 text-sm font-medium text-fg-muted';
  // Held 1 s so a quick operation or run step does not flash in the bar.
  const runningOperation = new Linger(() => {
    if (station.session?.operation) return station.session.operation;
    const acquisition = station.sessionOf(SpimSession)?.acquisition;
    if (!acquisition) return null;
    const step = acquisition.stopping ? 'Stopping' : station.runStep(acquisition.visit);
    return step ? `Volume ${acquisition.visit + 1} of ${acquisition.visits}: ${step}` : null;
  }, 1000);
  // Skips debug lines, which would flicker past.
  const newestLogLine = $derived(station.log.findLast((line) => line.level >= 20) ?? null);
  const logLineColor = (level: number): string =>
    level >= 40 ? 'text-danger-fg' : level >= 30 ? 'text-warning-fg' : level >= 20 ? 'text-fg' : 'text-fg-faint';
  const logTime = (iso: string): string => new Date(iso).toLocaleTimeString([], { hour12: false });
  const LOG_LEVELS = { 10: 'Debug', 20: 'Info', 30: 'Warning', 40: 'Error' } as const;
  let logSource = $state('');
  let logSearch = $state('');
  const logSources = $derived([...new Set(station.log.map((line) => line.logger))].sort());
  const shownLog = $derived.by(() => {
    const words = logSearch.trim().toLowerCase();
    const lowest = Prefs.logLevel.get();
    return station.log.filter(
      (line) =>
        line.level >= lowest &&
        (!logSource || line.logger === logSource) &&
        (!words || line.message.toLowerCase().includes(words) || line.logger.toLowerCase().includes(words))
    );
  });
  const shortTime = (at: number): string =>
    new Date(at).toLocaleTimeString([], { hour12: false, hour: '2-digit', minute: '2-digit' });
</script>

{#snippet historyBar()}
  <!-- A run locks the state, so undo and redo wait for it. -->
  {@const history = station.session?.history ?? { undo_label: null, redo_label: null }}
  {@const running = station.sessionOf(SpimSession)?.acquisition !== undefined}
  <div
    class="flex h-ui-md shrink-0 items-stretch overflow-hidden rounded-sm border border-control-line bg-element-bg"
    role="group"
    aria-label="Undo and redo"
  >
    <button
      type="button"
      class="grid w-[2.75rem] cursor-pointer place-items-center text-fg-muted hover:bg-element-hover hover:text-fg disabled:pointer-events-none disabled:opacity-40"
      title={`${history.undo_label ? `Undo: ${history.undo_label}` : 'Nothing to undo'} (${shortcutText('undo')})`}
      aria-label="Undo"
      disabled={running || !history.undo_label}
      onclick={() => station.session?.undo()}
    >
      <Undo class="size-4" aria-hidden="true" />
    </button>
    <button
      type="button"
      class="grid w-[2.75rem] cursor-pointer place-items-center text-fg-muted hover:bg-element-hover hover:text-fg disabled:pointer-events-none disabled:opacity-40"
      title={`${history.redo_label ? `Redo: ${history.redo_label}` : 'Nothing to redo'} (${shortcutText('redo')})`}
      aria-label="Redo"
      disabled={running || !history.redo_label}
      onclick={() => station.session?.redo()}
    >
      <Redo class="size-4" aria-hidden="true" />
    </button>
  </div>
{/snippet}

{#snippet historyMenu()}
  {@const history = station.session?.history}
  {@const running = station.sessionOf(SpimSession)?.acquisition !== undefined}
  <DropdownMenu.Item disabled={running || !history?.undo_label} onclick={() => station.session?.undo()}>
    <Undo class="size-4" aria-hidden="true" />
    <span class="min-w-0 flex-1 truncate">{history?.undo_label ? `Undo: ${history.undo_label}` : 'Undo'}</span>
    <DropdownMenu.Shortcut>{shortcutText('undo')}</DropdownMenu.Shortcut>
  </DropdownMenu.Item>
  <DropdownMenu.Item disabled={running || !history?.redo_label} onclick={() => station.session?.redo()}>
    <Redo class="size-4" aria-hidden="true" />
    <span class="min-w-0 flex-1 truncate">{history?.redo_label ? `Redo: ${history.redo_label}` : 'Redo'}</span>
    <DropdownMenu.Shortcut>{shortcutText('redo')}</DropdownMenu.Shortcut>
  </DropdownMenu.Item>
{/snippet}

<!-- Below the panes' minimum widths, the window scrolls sideways. -->
<div class="h-screen w-screen overflow-x-auto overflow-y-hidden">
  <div
    class="flex h-full overflow-hidden text-fg"
    style:min-width={`calc(var(--rail-width) + ${live.docked ? LAYOUT.page.min + LAYOUT.live.min : LAYOUT.page.min}rem)`}
  >
    <div class="grid shrink-0 grid-rows-[auto_minmax(0,1fr)_auto]">
      <div class="app-bar w-rail justify-center border-r px-1.5">
        <LogoMenu
          show={live.docked ? undefined : { label: 'Show live profile', icon: Video, onclick: () => live.show() }}
          settings={{ onclick: () => goto(`${home}/settings`) }}
          docked={live.docked}
          onDock={(docked) => (docked ? live.dock() : live.undock())}
        />
      </div>
      <Rail.Root aria-label="Places">
        <Rail.Group>
          {#each places as place (place.href)}
            <Rail.Item {...place} />
          {/each}
        </Rail.Group>
        <ul class="mt-auto flex flex-col"><OperatorDialog /></ul>
      </Rail.Root>
      <button
        type="button"
        class={cn('status-bar w-rail justify-center border-r hover:bg-element-hover', connections[connection].tone)}
        title={connections[connection].label}
        aria-label={connections[connection].label}
        onclick={() => !connected && station.client.retry()}
      >
        {#if connected}
          <Radio class="size-5 **:stroke-[1.25]" aria-hidden="true" />
        {:else}
          <RadioOff class="size-5 **:stroke-[1.25]" aria-hidden="true" />
        {/if}
      </button>
    </div>
    <PaneGroup direction="horizontal" bind:ref={frameRef} class="h-full min-w-0 flex-1 bg-shell text-fg">
      <Pane
        {...pagePane}
        id="page"
        order={1}
        class="grid min-w-0 grid-cols-[minmax(0,1fr)] grid-rows-[auto_minmax(0,1fr)_auto]"
      >
        <div class="app-bar min-w-0 px-inset">
          <AppBar bar={appBar} history={station.session ? { bar: historyBar, menu: historyMenu } : undefined}>
            {#snippet start()}<StationMenu {selection} />{/snippet}
            {#snippet end()}
              {#if !live.docked}
                <ProfileSelect />
                <ActivityButton />
              {/if}
            {/snippet}
          </AppBar>
        </div>
        <PaneGroup direction="vertical" bind:ref={pageColumnEl} class="min-h-0">
          <Pane bind:this={pageRef} {...pageSize} collapsible class="min-h-0">
            <main class="flex h-full min-h-0 min-w-0 flex-col overflow-hidden bg-pane" inert={!connected || notOpen}>
              {@render children()}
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
                    <div class="h-full min-h-0 overflow-y-auto px-2 pb-2 text-sm">
                      {#if stationFault || alertRows.length > 0}
                        <section aria-labelledby="alerts-heading">
                          <h3 id="alerts-heading" class={issueHeading}>Alerts</h3>
                          <ul>
                            {#if stationFault}
                              <li
                                class="grid grid-cols-[0.5rem_minmax(0,1fr)] items-start gap-2 rounded-sm px-2 py-1 hover:bg-tint"
                              >
                                <span
                                  class="mt-[0.45rem] size-2 rounded-full bg-danger-fg"
                                  aria-label="Fatal"
                                  role="img"
                                ></span>
                                <span class="min-w-0 wrap-break-word">{stationFault}</span>
                              </li>
                            {/if}
                            {#each alertRows as { problem: alert, place } (`${alert.code}:${alert.loc.join('.')}`)}
                              <li
                                class="grid grid-cols-[0.5rem_minmax(0,1fr)] items-start gap-2 rounded-sm px-2 py-1 hover:bg-tint"
                              >
                                <span
                                  class={cn(
                                    'mt-[0.45rem] size-2 rounded-full',
                                    alert.level === 'warning' ? 'bg-warning-fg' : 'bg-danger-fg'
                                  )}
                                  aria-label={alert.level === 'fatal'
                                    ? 'Fatal'
                                    : alert.level === 'error'
                                      ? 'Error'
                                      : 'Warning'}
                                  role="img"
                                ></span>
                                <span class="min-w-0">
                                  {alert.msg}
                                  {#if place}
                                    ·
                                    <a
                                      class="text-fg-muted hover:text-fg hover:underline"
                                      href={place.href}
                                      title={alert.loc.join('.')}>{place.label}</a
                                    >
                                  {/if}
                                </span>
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
                              <li
                                class="grid grid-cols-[0.5rem_minmax(0,1fr)_1.75rem_2.5rem_auto] items-start gap-2 rounded-sm py-1 pr-1 pl-2 hover:bg-tint"
                              >
                                <span
                                  class="mt-[0.45rem] size-2 rounded-full bg-danger-fg"
                                  aria-label="Error"
                                  role="img"
                                ></span>
                                <span class="min-w-0 wrap-break-word">
                                  {failure.title}
                                  {#if failure.detail}<span class="block text-fg-muted">{failure.detail}</span>{/if}
                                </span>
                                <span
                                  class="text-right text-fg-muted tabular-nums"
                                  title="Failed {failure.count} times"
                                >
                                  {#if failure.count > 1}{failure.count}×{/if}
                                </span>
                                <time
                                  class="text-right font-mono text-fg-faint"
                                  datetime={new Date(failure.last).toISOString()}
                                  title={new Date(failure.last).toLocaleString()}>{shortTime(failure.last)}</time
                                >
                                <button
                                  type="button"
                                  class="grid size-ui-xs place-items-center rounded-sm text-fg-muted hover:bg-tint hover:text-fg"
                                  title="Dismiss"
                                  aria-label="Dismiss"
                                  onclick={() => failureList.remove(failure.key)}
                                >
                                  <X class="size-3.5" aria-hidden="true" />
                                </button>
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
        <footer>
          <div class="status-bar">
            <button
              type="button"
              class={cn(
                'flex h-full min-w-0 flex-1 cursor-pointer items-center gap-2 px-inset text-left text-sm whitespace-nowrap hover:bg-tint',
                diagnosticsOpen && 'bg-tint'
              )}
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
                  <time class="w-[5rem] shrink-0 font-mono text-fg-faint" datetime={newestLogLine.emitted_at}
                    >{logTime(newestLogLine.emitted_at)}</time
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
            </button>
            {#if !live.docked}<span class="flex h-full items-center pr-inset pl-1"><LasersOff /></span>{/if}
          </div>
        </footer>
      </Pane>
      {#if live.docked}
        <PaneDivider />
        <Pane {...livePane} id="live" order={2} role="region" aria-label="Live profile" class="min-w-0">
          <LiveProfile
            {connected}
            dock={LAYOUT.dock}
            pageLink={(path) => ({ href: selection.href(openName ?? '', path) })}
          >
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
          </LiveProfile>
        </Pane>
      {/if}
    </PaneGroup>
  </div>
</div>

{#snippet logLines()}
  {@const wrap = Prefs.logWrap.get()}
  <section class="flex h-full min-h-0 flex-col" aria-label="Log">
    <div class="flex h-ui-sm shrink-0 items-center gap-1 px-inset text-sm">
      <h3 class="mr-2 font-medium text-fg-muted">Log</h3>
      <Select
        size="sm"
        variant="plain"
        class="min-w-0 flex-[0_1_10rem] text-sm"
        aria-label="Source"
        value={logSource}
        options={['', ...logSources]}
        formatLabel={(source) => source || 'All sources'}
        onChange={(source) => (logSource = source)}
      />
      <Select
        size="sm"
        variant="plain"
        class="flex-[0_0_7.5rem] text-sm"
        aria-label="Lowest level"
        value={Prefs.logLevel.get()}
        options={[10, 20, 30, 40] as const}
        formatLabel={(level) => (level === 40 ? 'Errors' : `${LOG_LEVELS[level]} and up`)}
        onChange={Prefs.logLevel.set}
      />
      <TextBox
        class="ml-1 h-ui-xs min-w-24 flex-[0_1_13rem] text-sm"
        live
        placeholder="Search"
        aria-label="Search the log"
        value={logSearch}
        onChange={(text) => (logSearch = text)}
      />
      <span class="flex-1"></span>
      <Button
        variant="quiet"
        size="icon-sm"
        aria-pressed={wrap}
        title="Wrap long lines"
        aria-label="Wrap long lines"
        onclick={() => Prefs.logWrap.set(!wrap)}><WrapText class="size-4" /></Button
      >
    </div>
    <!-- Reversed so the newest line stays in view. -->
    <ol class="flex min-h-0 flex-1 flex-col-reverse overflow-y-auto py-2 font-mono text-sm">
      {#each shownLog.toReversed() as line (line.seq)}
        <li
          class={cn('grid grid-cols-[5rem_minmax(0,1fr)_auto] gap-x-3 px-inset hover:bg-tint', wrap && 'items-start')}
        >
          <time class="text-fg-faint" datetime={line.emitted_at}>{logTime(line.emitted_at)}</time>
          <span
            class={cn(wrap ? 'wrap-break-word whitespace-pre-wrap' : 'truncate', logLineColor(line.level))}
            title={wrap ? undefined : line.message}>{line.message}</span
          >
          <span class="max-w-48 truncate text-fg-faint">{line.logger}</span>
          {#if line.exception}
            <details class="col-span-2 col-start-2 pb-1">
              <summary class={cn('cursor-pointer', logLineColor(line.level))}
                >{line.exception.kind}: {line.exception.message}</summary
              >
              <pre class="overflow-x-auto text-fg-muted">{line.exception.traceback}</pre>
            </details>
          {/if}
        </li>
      {:else}
        <li class="px-inset font-sans text-fg-muted">{station.log.length ? 'No lines match' : 'No log lines'}</li>
      {/each}
    </ol>
  </section>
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
