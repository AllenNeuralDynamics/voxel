<script lang="ts">
  import type { Attachment } from 'svelte/attachments';

  import { goto } from '$app/navigation';
  import { page } from '$app/state';
  import { getInstrumentSelection, getVoxelStation } from '$lib/context.svelte';
  import { AreaCamera, Laser } from '$lib/core/device.svelte';
  import {
    type Correction,
    type Edge,
    type EdgeName,
    type RenderedTimeline,
    type Signal,
    type Timeline,
    Trace,
    type TuningField
  } from '$lib/core/signals';
  import { SpimSession } from '$lib/core/spim.svelte';
  import type { AnalogWire as AnalogWireConfig, TuningKnob } from '$lib/core/types';
  import { Quantity } from '$lib/core/utils/quantity';
  import type { Wire } from '$lib/core/wires';
  import ProfileBar from '$lib/features/profiles/ProfileBar.svelte';
  import { Prefs } from '$lib/ui/prefs';
  import {
    Button,
    ContextMenu,
    Dialog,
    Field,
    IssueMessage,
    NumberBox,
    RadioBar,
    Section,
    Select,
    TextBox,
    Tooltip
  } from '@voxel/kit';
  import { wavelengthToColor } from '@voxel/kit/colors';
  import type { Issue } from '@voxel/kit/failures';
  import { displayName } from '@voxel/kit/format';
  import { Star, X } from '@voxel/kit/icons';
  import { AutoSplit } from '@voxel/kit/pane';

  const uid = $props.id();
  const station = getVoxelStation();
  const selection = getInstrumentSelection();
  const instrument = $derived(selection.instrument);
  const session = $derived(selection.session);
  const profileId = $derived(page.params.profileId ?? '');
  const profile = $derived(instrument?.state.profile(profileId));
  const timelines = $derived(profile?.timelines ?? {});
  const generators = $derived(Object.keys(timelines));
  const running = $derived(station.sessionOf(SpimSession)?.acquisition !== undefined);
  // Only the active profile is edited here: its edits load the hardware, so the live image shows them.
  const editable = $derived(!!session && session.activeProfile === profileId && !running);

  const WINDOWED = new Set(['on', 'pulse', 'staircase', 'points', 'wave']);
  const DIGITAL_KINDS = ['none', 'on', 'off'] as const;
  const ANALOG_KINDS = ['none', 'constant', 'pulse', 'staircase', 'points', 'wave', 'follow'] as const;
  type Kind = (typeof DIGITAL_KINDS)[number] | (typeof ANALOG_KINDS)[number];
  const TUNABLE = new Set<string>([
    'start',
    'end',
    'delay',
    'phase',
    'cycles',
    'split',
    'scale',
    'value',
    'idle',
    'active',
    'first',
    'last',
    'center',
    'amplitude',
    'offset'
  ]);

  const seconds = (text: string | undefined): number => (text ? (Quantity.parse(text)?.in('s') ?? 0) : 0);
  const hertz = (text: string | undefined): number => (text ? (Quantity.parse(text)?.in('Hz') ?? 0) : 0);
  const numberIn = (text: string | undefined, unit: string): number | null => {
    const quantity = text ? Quantity.parse(text) : undefined;
    return quantity ? (quantity.in(unit) ?? quantity.number) : null;
  };
  const restate = (old: string | undefined, number: number, unit: string): string =>
    (old ? Quantity.parse(old) : undefined)?.restate(number, unit) ?? `${Quantity.tidy(number)} ${unit}`;
  const short = (value: number): string => String(Number(value.toPrecision(4)));

  // --- What the backend rendered, by generator, for the profile shown: the whole cycle in BASE_POINTS groups, and the
  // part in view at about 2 groups a pixel once the base is too coarse for the zoom ---

  const BASE_POINTS = 4096;
  const DETAIL_DELAY_MS = 150;
  let rendered = $state<{ profile: string; by: Record<string, RenderedTimeline> }>({ profile: '', by: {} });
  const renders = $derived(rendered.profile === profileId ? rendered.by : {});
  let detailed = $state<{ profile: string; by: Record<string, RenderedTimeline[]> }>({ profile: '', by: {} });
  const details = $derived(detailed.profile === profileId ? detailed.by : {});
  $effect(() => {
    const [id, shown, open] = [profileId, timelines, session];
    if (!open) return;
    let stale = false;
    for (const generator of Object.keys(shown)) {
      void open
        .renderTimeline(generator, id, { points: BASE_POINTS })
        .then((result) => {
          if (stale) return;
          const by = rendered.profile === id ? rendered.by : {};
          rendered = { profile: id, by: { ...by, [generator]: result } };
        })
        .catch(() => undefined);
    }
    return () => (stale = true);
  });
  $effect(() => {
    const [id, open, view, pixels] = [profileId, session, shown, columns];
    const asked = Object.entries(timelines).flatMap(([generator, timeline]) =>
      detailParts(timeline, view, pixels).map((part) => ({ generator, part }))
    );
    if (!open || asked.length === 0) {
      detailed = { profile: id, by: {} };
      return;
    }
    let stale = false;
    const timer = setTimeout(() => {
      void Promise.all(
        asked.map(({ generator, part }) =>
          open.renderTimeline(generator, id, part).then((result) => ({ generator, result }))
        )
      )
        .then((found) => {
          if (stale) return;
          const by: Record<string, RenderedTimeline[]> = {};
          for (const { generator, result } of found) (by[generator] ??= []).push(result);
          detailed = { profile: id, by };
        })
        .catch(() => undefined);
    }, DETAIL_DELAY_MS);
    return () => {
      stale = true;
      clearTimeout(timer);
    };
  });

  /** The parts of 1 cycle in view, when the base is coarser than 1 group a pixel: 1 part, or 2 across a cycle start. */
  function detailParts(
    timeline: Timeline,
    view: { a: number; b: number },
    pixels: number
  ): { span: [number, number]; points: number }[] {
    const [rate, duration] = [hertz(timeline.sample_rate), seconds(timeline.duration)];
    const samples = Math.round(rate * duration);
    const shownSamples = (view.b - view.a) * rate;
    if (!rate || !duration || Math.ceil(samples / BASE_POINTS) <= shownSamples / pixels) return [];
    const [first, last] = [Math.floor(view.a / duration), Math.floor(view.b / duration)];
    const [a, b] = [view.a - first * duration, view.b - last * duration];
    const spans: [number, number][] =
      first === last
        ? [[a, b]]
        : [
            [a, duration],
            [0, b]
          ];
    return spans.map(([low, high]) => ({
      span: [low, high],
      points: Math.max(1, Math.ceil((2 * pixels * (high - low)) / (view.b - view.a)))
    }));
  }

  // --- Picking: `<generator>` or `<generator>.<wire>` ---

  const wiresOf = (generator: string): Wire[] => instrument?.wires.from(generator) ?? [];
  const keyOf = (generator: string, wire?: string): string => (wire ? `${generator}.${wire}` : generator);
  const picked = $derived.by(() => {
    const saved = Prefs.timingPicks.get()[instrument?.name ?? ''];
    for (const generator of generators) {
      if (saved === generator) return { generator, wire: null };
      const wire = wiresOf(generator).find((one) => saved === keyOf(generator, one.name));
      if (wire) return { generator, wire };
    }
    const first = generators[0];
    const wire = first ? wiresOf(first)[0] : undefined;
    return first ? { generator: first, wire: wire ?? null } : null;
  });
  function pick(generator: string, wire?: string): void {
    if (instrument) Prefs.timingPicks.set({ ...Prefs.timingPicks.get(), [instrument.name]: keyOf(generator, wire) });
  }

  // A link from elsewhere names a wire as `?wire=<generator>.<wire>`: pick it, then drop it from the address.
  $effect(() => {
    const asked = page.url.searchParams.get('wire');
    if (!asked || !instrument) return;
    const [generator, wire] = [asked.slice(0, asked.indexOf('.')), asked.slice(asked.indexOf('.') + 1)];
    if (!generators.includes(generator)) return;
    pick(generator, wiresOf(generator).some((one) => one.name === wire) ? wire : undefined);
    const url = new URL(page.url);
    url.searchParams.delete('wire');
    void goto(url, { replaceState: true, keepFocus: true, noScroll: true });
  });

  // --- Time: each generator repeats its own cycle; the plot spans the longest cycle times the repeats ---

  const repeats = $derived(Prefs.timingRepeats.get());
  const longest = $derived(Math.max(0, ...generators.map((generator) => seconds(timelines[generator]?.duration))));
  const span = $derived(longest * repeats);
  let zoom = $state<{ a: number; b: number } | null>(null);
  const shown = $derived.by(() => {
    if (!zoom || span <= 0) return { a: 0, b: Math.max(span, 1e-6) };
    const width = Math.min(zoom.b - zoom.a, span);
    const a = Math.min(Math.max(0, zoom.a), span - width);
    return { a, b: a + width };
  });
  let width = $state(0);
  // The time scale starts and ends this far in from the edges, so a grip at either end is not cut off.
  const INSET = 6;
  const inner = $derived(Math.max(1, width - 2 * INSET));
  const xOf = (t: number): number => INSET + ((t - shown.a) / (shown.b - shown.a)) * inner;
  const tOf = (x: number): number => shown.a + ((x - INSET) / inner) * (shown.b - shown.a);
  // Traces are drawn in columns and stretched to the plot, so a new width redraws them only past a power of 2.
  const columns = $derived(2 ** Math.ceil(Math.log2(Math.max(256, inner))));

  const ticks = $derived.by(() => {
    const ms = (shown.b - shown.a) * 1e3;
    const steps = [0.01, 0.02, 0.05, 0.1, 0.2, 0.5, 1, 2, 5, 10, 20, 50, 100, 200, 500, 1000];
    const step = steps.find((one) => (one / ms) * inner >= 80) ?? 1000;
    const first = Math.ceil((shown.a * 1e3) / step);
    const found: number[] = [];
    for (let at = first; at * step <= shown.b * 1e3 + 1e-9; at++) found.push(Quantity.tidy(at * step));
    return found;
  });

  // --- Lanes ---

  interface Lane {
    generator: string;
    wire: Wire;
    signal: Signal | undefined;
    digital: boolean;
    unit: string;
    trace: Trace | null;
    sharp: Trace | null;
    low: number;
    high: number;
    limits: [number, number] | null;
    color: string;
    problems: Issue[];
  }

  const units = $derived(Prefs.timingUnits.get());

  /** A laser's wavelength color; a quiet color for lenses, galvos and cameras; else the muted text color. */
  function colorOf(wire: Wire): string {
    for (const port of wire.to) {
      const device = session?.device(port.device);
      if (device instanceof Laser) return wavelengthToColor(device.wavelength);
      if (device instanceof AreaCamera) return 'var(--color-series-1)';
      const kind = instrument?.config?.parts[port.device]?.kind;
      if (kind === 'tunable_lens') return 'var(--color-series-3)';
      if (kind === 'galvo') return 'var(--color-series-4)';
    }
    return 'var(--color-fg-muted)';
  }
  const yIn = (lane: Lane, value: number, box: number): number =>
    3 + (1 - (value - lane.low) / (lane.high - lane.low)) * (box - 6);
  const lanesOf = (generator: string): Lane[] => {
    const timeline = timelines[generator];
    const render = renders[generator];
    return wiresOf(generator).map((wire) => {
      const signal = timeline.signals[wire.name];
      const samples = render?.wires[wire.name];
      const extra = (details[generator] ?? []).map((one) => one.wires[wire.name]).filter((one) => one !== undefined);
      const cycle = Math.round(hertz(timeline.sample_rate) * seconds(timeline.duration));
      const traceOf = (part: 'ideal' | 'smooth' | 'volts'): Trace | null =>
        samples ? new Trace([samples[part], ...extra.map((one) => one[part])], cycle) : null;
      const digital = wire.config.kind === 'digital';
      const follow = signal?.kind === 'follow';
      const inVolts = units === 'volts' || follow;
      const trace = traceOf(inVolts ? 'volts' : 'smooth');
      const unit = digital ? (units === 'volts' ? 'V' : '') : inVolts ? 'V' : (wire.config as AnalogWireConfig).unit;
      const limit = digital ? undefined : (wire.config as AnalogWireConfig).limits[unit];
      const limits =
        limit && Prefs.timingLimits.get() ? ([Math.min(...limit), Math.max(...limit)] as [number, number]) : null;
      let [low, high] = trace?.range ?? [0, 1];
      if (digital && units === 'wire') [low, high] = [0, 1];
      if (high - low < 1e-9) [low, high] = [low - (Math.abs(low) * 0.1 || 0.5), high + (Math.abs(high) * 0.1 || 0.5)];
      // The limits span the lane, with a margin past each one that shows hatched.
      if (limits) {
        const margin = (limits[1] - limits[0]) * 0.12;
        [low, high] = [Math.min(low, limits[0] - margin), Math.max(high, limits[1] + margin)];
      }
      return {
        generator,
        wire,
        signal,
        digital,
        unit,
        trace,
        sharp: Prefs.timingSharp.get() && !inVolts ? traceOf('ideal') : null,
        low,
        high,
        limits,
        color: colorOf(wire),
        problems: (render?.problems ?? []).filter((one) => one.loc[0] === 'signals' && one.loc[1] === wire.name)
      };
    });
  };
  const groups = $derived(generators.map((generator) => ({ generator, lanes: lanesOf(generator) })));
  // The fields that have a row in the inspector; a problem with any other field shows as a line above the rows.
  const ROWS = new Set([...TUNABLE, 'steps', 'source']);
  const wireProblems = (generator: string, wire: string): Issue[] =>
    (renders[generator]?.problems ?? []).filter((one) => one.loc[0] === 'signals' && one.loc[1] === wire);
  const fieldProblem = (generator: string, wire: string, field: string): Issue | null =>
    wireProblems(generator, wire).find((one) => one.loc[2] === field) ?? null;
  const timelineProblems = (generator: string): Issue[] =>
    (renders[generator]?.problems ?? []).filter((one) => one.loc[0] !== 'signals');

  // Lane heights fill the pane: a digital lane takes 1 unit, an analog lane 2, and a unit is at least 1.8rem.
  const HEAD = 24;
  const AXIS = 24;
  let height = $state(0);
  const unitCount = $derived(
    groups.reduce((sum, group) => sum + group.lanes.reduce((n, lane) => n + (lane.digital ? 1 : 2), 0), 0)
  );
  const unitPx = $derived(Math.max(29, Math.floor((height - AXIS - groups.length * HEAD) / Math.max(1, unitCount))));
  const overflows = $derived(AXIS + groups.length * HEAD + unitCount * unitPx > height + 1);

  /** The line of 1 lane in its box, in columns: held steps, or each column's lowest and highest value when zoomed out. */
  function tracePath(lane: Lane, trace: Trace, box: number): { d: string; from: number; to: number } {
    const rate = hertz(timelines[lane.generator]?.sample_rate);
    if (!rate) return { d: '', from: 0, to: 0 };
    const dt = 1 / rate;
    const xOf = (t: number): number => ((t - shown.a) / (shown.b - shown.a)) * columns;
    const tOf = (x: number): number => shown.a + (x / columns) * (shown.b - shown.a);
    const yOf = (value: number): number => yIn(lane, value, box);
    const k0 = Math.floor(Math.max(0, shown.a) / dt);
    const k1 = Math.ceil(Math.min(shown.b, span) / dt);
    const parts: string[] = [];
    const move = (): string => (parts.length ? 'L' : 'M');
    if ((shown.b - shown.a) / dt / columns <= 2) {
      for (let k = k0; k < k1; k++) {
        const range = trace.between(k, k + 1);
        if (!range) continue;
        const [x0, x1] = [xOf(k * dt).toFixed(1), xOf((k + 1) * dt).toFixed(1)];
        parts.push(`${move()}${x0},${yOf(range[1]).toFixed(1)}L${x1},${yOf(range[1]).toFixed(1)}`);
        if (range[0] !== range[1]) parts.push(`L${x1},${yOf(range[0]).toFixed(1)}`);
      }
    } else {
      const last = Math.ceil(xOf(k1 * dt));
      for (let x = Math.floor(xOf(k0 * dt)); x < last; x++) {
        const from = Math.max(k0, Math.floor(tOf(x) / dt));
        const to = Math.min(k1, Math.max(from + 1, Math.floor(tOf(x + 1) / dt)));
        const range = trace.between(from, to);
        if (range) parts.push(`${move()}${x},${yOf(range[1]).toFixed(1)}L${x},${yOf(range[0]).toFixed(1)}`);
      }
    }
    return { d: parts.join(''), from: xOf(k0 * dt), to: xOf(k1 * dt) };
  }

  /** Each sample's middle in view, once they are at least 4 px apart and were sent 1 by 1. */
  function dotsOf(lane: Lane, box: number): { x: number; y: number }[] {
    const rate = hertz(timelines[lane.generator]?.sample_rate);
    if (!lane.trace || !rate || (1 / rate / (shown.b - shown.a)) * inner < 4) return [];
    const dt = 1 / rate;
    const found: { x: number; y: number }[] = [];
    for (let k = Math.floor(shown.a / dt); k * dt <= Math.min(shown.b, span); k++) {
      const value = lane.trace.sample(k);
      if (value !== null) found.push({ x: xOf((k + 0.5) * dt), y: yIn(lane, value, box) });
    }
    return found;
  }

  function cycleStarts(generator: string): number[] {
    const duration = seconds(timelines[generator]?.duration);
    const found: number[] = [];
    for (let at = duration; duration > 0 && at < span - 1e-12; at += duration) found.push(at);
    return found;
  }

  // --- Pointer: hover, zoom, pan, pick, grips ---

  let hover = $state<number | null>(null);
  let traces: HTMLElement | null = $state(null);
  const pointerT = (event: { clientX: number }): number | null => {
    const box = traces?.getBoundingClientRect();
    if (!box || event.clientX < box.left || event.clientX > box.left + width) return null;
    return Math.min(shown.b, Math.max(shown.a, tOf(event.clientX - box.left)));
  };

  /** The sample at `t`, or the lowest and highest of its group while the samples arrive in groups. */
  function sampleAt(lane: Lane, t: number): [number, number] | null {
    const rate = hertz(timelines[lane.generator]?.sample_rate);
    if (!lane.trace || !rate) return null;
    const k = Math.floor(t * rate);
    return lane.trace.between(k, k + 1);
  }

  function valueAt(lane: Lane, t: number): string {
    const range = sampleAt(lane, t);
    if (range === null) return '';
    if (lane.digital && units === 'wire') {
      return range[0] >= 0.5 ? 'On' : range[1] < 0.5 ? 'Off' : 'On and off';
    }
    const [low, high] = range.map(short);
    return low === high ? `${low} ${lane.unit}` : `${low} – ${high} ${lane.unit}`;
  }

  const wheel: Attachment<HTMLElement> = (node) => {
    const onwheel = (event: WheelEvent): void => {
      if (!(event.ctrlKey || event.metaKey || !overflows) || span <= 0) return;
      const t = pointerT(event);
      if (t === null) return;
      event.preventDefault();
      const factor = Math.exp(event.deltaY * 0.002);
      const next = Math.min(span, Math.max(5e-5, (shown.b - shown.a) * factor));
      const a = t - ((t - shown.a) / (shown.b - shown.a)) * next;
      zoom = next >= span ? null : { a, b: a + next };
    };
    node.addEventListener('wheel', onwheel, { passive: false });
    return () => node.removeEventListener('wheel', onwheel);
  };

  // A press on a lane picks it on release; a drag pans while zoomed in.
  let press = $state<{ x: number; from: { a: number; b: number }; moved: boolean; pick: () => void } | null>(null);
  function startPress(event: PointerEvent, onPick: () => void): void {
    if (event.button !== 0) return;
    press = { x: event.clientX, from: shown, moved: false, pick: onPick };
  }

  interface Drag {
    generator: string;
    wire: string | null;
    edge: EdgeName | null;
    x: number;
    base: number;
    delta: number;
  }
  let drag = $state<Drag | null>(null);
  const dragging = (generator: string, wire: string | null, edge: EdgeName | null): boolean =>
    drag !== null && drag.generator === generator && drag.wire === wire && drag.edge === edge;
  const dragDelta = (generator: string, wire: string | null, edge: EdgeName | null): number =>
    dragging(generator, wire, edge) ? drag!.delta : 0;

  function startDrag(event: PointerEvent, generator: string, wire: string | null, edge: EdgeName | null): void {
    if (event.button !== 0 || !editable) return;
    event.stopPropagation();
    (event.currentTarget as Element).setPointerCapture(event.pointerId);
    drag = { generator, wire, edge, x: event.clientX, base: 0, delta: 0 };
  }

  function onpointermove(event: PointerEvent): void {
    if (drag) {
      const dt = 1 / Math.max(1, hertz(timelines[drag.generator]?.sample_rate));
      const raw = ((event.clientX - drag.x) / inner) * (shown.b - shown.a);
      let delta = Math.round(raw / dt) * dt;
      if (drag.edge === null) delta = Math.max(delta, dt - seconds(timelines[drag.generator].duration));
      drag = { ...drag, delta };
      return;
    }
    hover = pointerT(event);
    if (!press) return;
    if (Math.abs(event.clientX - press.x) > 3) press = { ...press, moved: true };
    if (press.moved && zoom) {
      const shift = ((event.clientX - press.x) / inner) * (press.from.b - press.from.a);
      zoom = { a: press.from.a - shift, b: press.from.b - shift };
    }
  }

  function onpointerup(): void {
    if (drag) {
      const done = drag;
      drag = null;
      if (done.delta !== 0) void finishDrag(done);
      return;
    }
    if (press && !press.moved) press.pick();
    press = null;
  }

  async function finishDrag(done: Drag): Promise<void> {
    const timeline = timelines[done.generator];
    if (done.edge === null) {
      const next = (seconds(timeline.duration) + done.delta) * 1e3;
      await setTimeline(done.generator, { ...timeline, duration: restate(timeline.duration, next, 'ms') });
      return;
    }
    const signal = done.wire ? timeline.signals[done.wire] : undefined;
    if (!signal || !('start' in signal)) return;
    const edge = signal[done.edge];
    const offset = (seconds(edge.offset) + done.delta) * 1e3;
    await setSignal(done.generator, done.wire!, {
      ...signal,
      [done.edge]: { ...edge, offset: restate(edge.offset, offset, 'ms') }
    });
  }

  // --- Edits ---

  async function setTimeline(generator: string, timeline: Timeline): Promise<void> {
    await session?.setGeneratorTimeline(generator, timeline);
  }

  async function setSignal(generator: string, wire: string, signal: Signal | null): Promise<void> {
    const timeline = timelines[generator];
    const signals = { ...timeline.signals };
    if (signal) signals[wire] = signal;
    else delete signals[wire];
    await setTimeline(generator, { ...timeline, signals });
  }

  const START: Edge = { timeline: 'start', offset: '0 ms' };
  const END: Edge = { timeline: 'end', offset: '0 ms' };

  /** A new signal of `kind`, with the window and correction of the old one. */
  function signalOf(kind: Kind, wire: Wire, generator: string, old: Signal | undefined): Signal | null {
    const start = old && 'start' in old ? old.start : START;
    const end = old && 'end' in old ? old.end : END;
    const correction = old && 'correction' in old ? old.correction : null;
    const config = wire.config as AnalogWireConfig;
    const park = config.park ?? `0 ${config.unit}`;
    switch (kind) {
      case 'none':
        return null;
      case 'on':
        return { kind, start, end };
      case 'off':
        return { kind };
      case 'constant':
        return { kind, value: park, correction };
      case 'pulse':
        return { kind, start, end, idle: park, active: park, correction };
      case 'staircase':
        return { kind, start, end, first: park, last: park, steps: 2, correction };
      case 'points':
        return {
          kind,
          start,
          end,
          points: [
            ['0 %', park],
            ['100 %', park]
          ],
          correction
        };
      case 'wave':
        return {
          kind,
          start,
          end,
          shape: 'triangle',
          center: park,
          amplitude: `0 ${config.unit}`,
          cycles: 1,
          phase: '0 deg',
          split: 0.5,
          correction
        };
      case 'follow': {
        const source = wiresOf(generator).find(
          (one) => one.name !== wire.name && one.config.kind === 'analog' && timelines[generator].signals[one.name]
        );
        return { kind, source: source?.name ?? '', scale: 1, offset: '0 V', delay: '0 ms' };
      }
    }
  }

  /** The edges an edge can count from: the timeline's, and those of the other signals that have a window. */
  function anchorsOf(generator: string, wire: string): string[] {
    const others = Object.entries(timelines[generator].signals)
      .filter(([name, signal]) => name !== wire && (WINDOWED.has(signal.kind) || signal.kind === 'follow'))
      .flatMap(([name]) => [`${name}:start`, `${name}:end`]);
    return ['timeline:start', 'timeline:end', ...others];
  }
  const anchorOf = (edge: Edge): string =>
    'timeline' in edge ? `timeline:${edge.timeline}` : `${edge.signal}:${edge.edge}`;
  const anchorLabel = (anchor: string): string => {
    const [name, side] = anchor.split(':');
    return name === 'timeline' ? `Timeline ${side}` : `${name} ${side}`;
  };
  function withAnchor(edge: Edge, anchor: string): Edge {
    const [name, side] = anchor.split(':') as [string, EdgeName];
    return name === 'timeline'
      ? { timeline: side, offset: edge.offset }
      : { signal: name, edge: side, offset: edge.offset };
  }

  // --- Knobs ---

  const knobs = $derived(profile?.tuning_knobs ?? []);
  const knobIndex = (generator: string, wire: string, field: string): number =>
    knobs.findIndex((knob) => knob.generator === generator && knob.wire === wire && knob.field === field);
  let knobEdit = $state<{ generator: string; wire: string; field: TuningField; index: number; label: string } | null>(
    null
  );
  function openKnob(generator: string, wire: string, field: TuningField): void {
    const index = knobIndex(generator, wire, field);
    knobEdit = { generator, wire, field, index, label: index >= 0 ? knobs[index].label : '' };
  }
  async function saveKnobs(next: TuningKnob[]): Promise<void> {
    knobEdit = null;
    await session?.updateProfile(profileId, { tuning_knobs: next });
  }
  async function saveKnob(): Promise<void> {
    if (!knobEdit || !knobEdit.label.trim()) return;
    const { generator, wire, field, index, label } = knobEdit;
    const knob = { label: label.trim(), generator, wire, field };
    await saveKnobs(index >= 0 ? knobs.map((one, at) => (at === index ? knob : one)) : [...knobs, knob]);
  }
</script>

<ProfileBar place="timing" label="Timing" />

{#snippet star(generator: string, wire: string, field: string)}
  {#if TUNABLE.has(field)}
    {@const on = knobIndex(generator, wire, field) >= 0}
    <Tooltip.Root delayDuration={300}>
      <Tooltip.Trigger
        class="ml-auto grid size-4 shrink-0 place-items-center rounded-xs text-fg-faint enabled:hover:text-fg disabled:opacity-50"
        aria-label={on ? 'Edit the knob' : 'Add to the Live panel'}
        disabled={!editable}
        onclick={() => openKnob(generator, wire, field as TuningField)}
      >
        <Star class={['size-3', on && 'text-fg [&_path]:fill-current']} aria-hidden="true" />
      </Tooltip.Trigger>
      <Tooltip.Content side="top">{on ? 'Edit the knob' : 'Add to the Live panel'}</Tooltip.Content>
    </Tooltip.Root>
  {/if}
{/snippet}

<!-- A grip as the live view's levels plot draws one: a thin line, and a marker that points at it, filled for an
end and the duration. A grip that is not `shown` appears under the pointer. -->
{#snippet grip(
  x: number,
  height: number,
  filled: boolean,
  shown: boolean,
  active: boolean,
  label: string,
  value: number,
  onpointerdown: (event: PointerEvent) => void
)}
  {@const tone = active ? 'stroke-fg' : 'stroke-fg-muted group-hover:stroke-fg'}
  <g class={['group', !shown && !active && 'opacity-0 hover:opacity-100']}>
    <line x1={x} x2={x} y1="0" y2={height} class={tone} />
    <path
      transform="translate({x - 3} 0) scale(0.75)"
      d="M4 9.4 7.4 6.4V.6H.6V6.4Z"
      stroke-width="2"
      stroke-linejoin="round"
      class={filled ? (active ? 'fill-fg' : 'fill-fg-muted group-hover:fill-fg') : ['fill-none', tone]}
    />
    <rect
      x={x - 5}
      y="0"
      width="10"
      {height}
      fill="transparent"
      class="cursor-ew-resize outline-none"
      role="slider"
      tabindex="-1"
      aria-label={label}
      aria-valuenow={value}
      {onpointerdown}
    />
  </g>
{/snippet}

{#snippet trace(lane: Lane, box: number)}
  {@const on = picked?.generator === lane.generator && picked.wire?.name === lane.wire.name}
  {#each cycleStarts(lane.generator) as at (at)}
    <line x1={xOf(at)} x2={xOf(at)} y1="0" y2={box} class="stroke-line-faint" />
  {/each}
  {#if lane.limits}
    <rect x="0" y="0" width="100%" height={Math.max(0, yIn(lane, lane.limits[1], box))} fill="url(#{uid}-hatch)" />
    {@const below = yIn(lane, lane.limits[0], box)}
    <rect x="0" y={below} width="100%" height={Math.max(0, box - below)} fill="url(#{uid}-hatch)" />
  {/if}
  {#if !lane.digital && lane.low < 0 && lane.high > 0}
    <line x1="0" x2="100%" y1={yIn(lane, 0, box)} y2={yIn(lane, 0, box)} class="stroke-line-faint" />
  {/if}
  <svg x={INSET} width={inner} height={box} viewBox="0 0 {columns} {box}" preserveAspectRatio="none" overflow="visible">
    {#if lane.sharp}
      <path
        d={tracePath(lane, lane.sharp, box).d}
        fill="none"
        stroke={lane.color}
        stroke-opacity="0.5"
        stroke-dasharray="3 2"
        vector-effect="non-scaling-stroke"
      />
    {/if}
    {#if lane.trace}
      {@const line = tracePath(lane, lane.trace, box)}
      {#if lane.digital}
        {@const base = yIn(lane, lane.low, box)}
        <path d="{line.d}L{line.to},{base}L{line.from},{base}Z" fill={lane.color} fill-opacity="0.14" />
      {/if}
      <path
        d={line.d}
        fill="none"
        stroke={lane.color}
        stroke-width={on ? 1.5 : 1.15}
        stroke-linejoin="round"
        vector-effect="non-scaling-stroke"
      />
    {/if}
  </svg>
  {#if lane.trace && Prefs.timingSamples.get()}
    {#each dotsOf(lane, box) as dot, index (index)}
      <circle cx={dot.x} cy={dot.y} r="1.5" fill={lane.color} />
    {/each}
  {/if}
  {#if on && editable && lane.signal && WINDOWED.has(lane.signal.kind)}
    {@const window = renders[lane.generator]?.windows[lane.wire.name]}
    {#if window}
      <!-- Only the first cycle: in the repeats, an end and the next start can share a place. -->
      {#each [['start', window[0]], ['end', window[1]]] as [edge, at] (edge)}
        {@const x = xOf(Number(at) + dragDelta(lane.generator, lane.wire.name, edge as EdgeName))}
        {#if x >= -5 && x <= width + 5}
          {@render grip(
            x,
            box,
            edge === 'end',
            true,
            dragging(lane.generator, lane.wire.name, edge as EdgeName),
            `${lane.wire.name} ${edge}`,
            Number(at) * 1e3,
            (event) => startDrag(event, lane.generator, lane.wire.name, edge as EdgeName)
          )}
        {/if}
      {/each}
    {/if}
  {/if}
  {#if hover !== null}
    {@const range = sampleAt(lane, hover)}
    {@const value = range ? (range[0] + range[1]) / 2 : null}
    <line x1={xOf(hover)} x2={xOf(hover)} y1="0" y2={box} class="pointer-events-none stroke-line-selected" />
    {#if value !== null}
      <circle
        cx={xOf(hover)}
        cy={yIn(lane, value, box)}
        r="2.5"
        fill={lane.color}
        class="pointer-events-none stroke-pane"
        stroke-width="1.5"
      />
    {/if}
  {/if}
{/snippet}

<AutoSplit
  persist="timing"
  panes={{
    view: { horizontal: { min: 32 }, vertical: { min: 10 } },
    inspector: { horizontal: { min: 26, default: 30, max: 34 }, vertical: { min: 8, default: 16 } }
  }}
>
  {#snippet view()}
    {#if profile && generators.length === 0}
      <div class="grid h-full place-items-center text-sm text-fg-muted">No timeline</div>
    {:else}
      <ContextMenu.Root>
        <ContextMenu.Trigger>
          {#snippet child({ props })}
            <div
              {...props}
              class="relative h-full min-h-0 min-w-0 overflow-x-hidden overflow-y-auto select-none"
              aria-label="Timing plot"
              role="figure"
              bind:clientHeight={height}
              {@attach wheel}
              {onpointermove}
              {onpointerup}
              onpointerleave={() => (hover = null)}
              ondblclick={() => (zoom = null)}
            >
              <svg class="absolute size-0" aria-hidden="true">
                <pattern
                  id="{uid}-hatch"
                  width="5"
                  height="5"
                  patternUnits="userSpaceOnUse"
                  patternTransform="rotate(45)"
                >
                  <line x1="0" x2="0" y1="0" y2="5" class="stroke-line-muted" stroke-width="1" />
                </pattern>
              </svg>
              <div class="grid grid-cols-[10.5rem_minmax(0,1fr)_5.5rem] text-sm">
                <!-- The time axis, in ms. -->
                <div class="sticky top-0 z-10 col-span-full grid grid-cols-subgrid bg-pane" style:height="{AXIS}px">
                  <span class="self-center px-3 text-fg-muted">ms</span>
                  <div class="relative min-w-0" bind:clientWidth={width} bind:this={traces}>
                    {#each ticks as tick (tick)}
                      <span
                        class="absolute top-1/2 -translate-x-1/2 -translate-y-1/2 font-mono text-xs text-fg-muted"
                        style:left="{xOf(tick / 1e3)}px">{tick}</span
                      >
                    {/each}
                    {#if hover !== null}
                      <span
                        class="absolute top-1/2 -translate-x-1/2 -translate-y-1/2 rounded-xs bg-line-selected px-1 font-mono text-xs text-on-accent"
                        style:left="{xOf(hover)}px">{short(hover * 1e3)}</span
                      >
                    {/if}
                  </div>
                  <span></span>
                </div>
                {#each groups as group (group.generator)}
                  {@const problems = timelineProblems(group.generator)}
                  {@const on = picked?.generator === group.generator && picked.wire === null}
                  {@const duration = seconds(timelines[group.generator].duration)}
                  <div
                    class={[
                      'relative col-span-full grid grid-cols-subgrid border-t border-line-faint',
                      on && 'bg-tint'
                    ]}
                    style:height="{HEAD}px"
                  >
                    <button
                      type="button"
                      class={['truncate px-3 text-left font-medium', problems.length > 0 && 'text-danger-fg']}
                      aria-pressed={on}
                      onclick={() => pick(group.generator)}>{group.generator}</button
                    >
                    <svg
                      class="min-w-0 overflow-hidden"
                      width="100%"
                      height={HEAD}
                      role="presentation"
                      onpointerdown={(event) => startPress(event, () => pick(group.generator))}
                    >
                      {#if editable}
                        {@const x = xOf(duration + dragDelta(group.generator, null, null))}
                        {@render grip(
                          x,
                          HEAD,
                          true,
                          on,
                          dragging(group.generator, null, null),
                          `${group.generator} duration`,
                          duration * 1e3,
                          (event) => startDrag(event, group.generator, null, null)
                        )}
                      {/if}
                      {#if hover !== null}
                        <line
                          x1={xOf(hover)}
                          x2={xOf(hover)}
                          y1="0"
                          y2={HEAD}
                          class="pointer-events-none stroke-line-selected"
                        />
                      {/if}
                    </svg>
                    <span></span>
                  </div>
                  {#each group.lanes as lane (lane.wire.name)}
                    {@const box = (lane.digital ? 1 : 2) * unitPx}
                    {@const laneOn = picked?.generator === group.generator && picked.wire?.name === lane.wire.name}
                    <div
                      class={[
                        'relative col-span-full grid grid-cols-subgrid border-t border-line-faint/60',
                        laneOn && 'bg-tint'
                      ]}
                      style:height="{box}px"
                    >
                      <button
                        type="button"
                        class={[
                          'truncate px-3 text-left',
                          lane.problems.length > 0 ? 'text-danger-fg' : lane.signal ? 'text-fg' : 'text-fg-faint'
                        ]}
                        aria-pressed={laneOn}
                        onclick={() => pick(group.generator, lane.wire.name)}>{lane.wire.name}</button
                      >
                      <svg
                        class="min-w-0 overflow-hidden"
                        width="100%"
                        height={box}
                        role="presentation"
                        onpointerdown={(event) => startPress(event, () => pick(group.generator, lane.wire.name))}
                      >
                        {@render trace(lane, box)}
                      </svg>
                      <span class="self-center truncate pr-3 text-right font-mono text-xs text-fg-muted">
                        {#if hover !== null}{valueAt(lane, hover)}{/if}
                      </span>
                    </div>
                  {/each}
                {/each}
              </div>
            </div>
          {/snippet}
        </ContextMenu.Trigger>
        <ContextMenu.Content class="min-w-48">
          <ContextMenu.Group>
            <ContextMenu.GroupHeading class="text-fg-muted">Repeats</ContextMenu.GroupHeading>
            <ContextMenu.RadioGroup
              value={String(repeats)}
              onValueChange={(value) => Prefs.timingRepeats.set(Number(value) as 1 | 2 | 3 | 4)}
            >
              {#each ['1', '2', '3', '4'] as choice (choice)}
                <ContextMenu.RadioItem value={choice} closeOnSelect={false}>{choice}</ContextMenu.RadioItem>
              {/each}
            </ContextMenu.RadioGroup>
          </ContextMenu.Group>
          <ContextMenu.Separator />
          <ContextMenu.CheckboxItem
            checked={Prefs.timingSharp.get()}
            closeOnSelect={false}
            onCheckedChange={(on) => Prefs.timingSharp.set(on)}>Sharp shape</ContextMenu.CheckboxItem
          >
          <ContextMenu.CheckboxItem
            checked={Prefs.timingSamples.get()}
            closeOnSelect={false}
            onCheckedChange={(on) => Prefs.timingSamples.set(on)}>Samples</ContextMenu.CheckboxItem
          >
          <ContextMenu.CheckboxItem
            checked={Prefs.timingLimits.get()}
            closeOnSelect={false}
            onCheckedChange={(on) => Prefs.timingLimits.set(on)}>Limits</ContextMenu.CheckboxItem
          >
          <ContextMenu.Separator />
          <ContextMenu.Group>
            <ContextMenu.GroupHeading class="text-fg-muted">Units</ContextMenu.GroupHeading>
            <ContextMenu.RadioGroup
              value={units}
              onValueChange={(value) => Prefs.timingUnits.set(value as 'wire' | 'volts')}
            >
              <ContextMenu.RadioItem value="wire" closeOnSelect={false}>Wire's unit</ContextMenu.RadioItem>
              <ContextMenu.RadioItem value="volts" closeOnSelect={false}>Volts</ContextMenu.RadioItem>
            </ContextMenu.RadioGroup>
          </ContextMenu.Group>
        </ContextMenu.Content>
      </ContextMenu.Root>
    {/if}
  {/snippet}
  {#snippet inspector()}
    <div class="page-body h-full pb-3">
      {#if picked && timelines[picked.generator]}
        {@const generator = picked.generator}
        {@const timeline = timelines[generator]}
        {#if picked.wire === null}
          {@render generatorPanel(generator, timeline)}
        {:else}
          {@render wirePanel(generator, timeline, picked.wire)}
        {/if}
      {/if}
    </div>
  {/snippet}
</AutoSplit>

{#snippet problemLines(problems: Issue[])}
  {#each problems as problem (problem.code + problem.loc.join('.'))}
    <IssueMessage
      issue={problem}
      class={problem.level === 'warning' ? 'text-sm text-warning-fg' : 'text-sm text-danger-fg'}
    />
  {/each}
{/snippet}

{#snippet generatorPanel(generator: string, timeline: Timeline)}
  {@const rate = hertz(timeline.sample_rate)}
  {@const duration = seconds(timeline.duration)}
  <Section>
    {#snippet heading()}
      <a
        class="hover:underline"
        href={selection.href(instrument?.name ?? '', `devices/${encodeURIComponent(generator)}`)}>{generator}</a
      >
    {/snippet}
    {#snippet trailing()}<span class="text-sm text-fg-muted">Signal generator</span>{/snippet}
    <div class="flex flex-col gap-3">
      {@render problemLines(timelineProblems(generator))}
      <Field.Rows>
        <Field.Row label="Sample rate">
          <NumberBox
            aria-label="Sample rate"
            value={rate / 1e3}
            min={0}
            suffix="kHz"
            disabled={!editable}
            onChange={(value) =>
              setTimeline(generator, { ...timeline, sample_rate: restate(timeline.sample_rate, value, 'kHz') })}
          />
        </Field.Row>
        <Field.Row label="Duration">
          <NumberBox
            aria-label="Duration"
            value={Quantity.tidy(duration * 1e3)}
            min={0}
            suffix="ms"
            disabled={!editable}
            onChange={(value) =>
              setTimeline(generator, { ...timeline, duration: restate(timeline.duration, value, 'ms') })}
          />
        </Field.Row>
        <Field.Row label="Samples">
          <span class="flex min-h-ui-sm items-center">{Math.round(duration * rate)}</span>
        </Field.Row>
      </Field.Rows>
      <div class="frame-tinted">
        <table class="table-lined table-fixed">
          <thead><tr><th>Wire</th><th>Signal</th></tr></thead>
          <tbody>
            {#each wiresOf(generator) as wire (wire.name)}
              {@const signal = timeline.signals[wire.name]}
              <tr>
                <td>
                  <button type="button" class="hover:underline" onclick={() => pick(generator, wire.name)}
                    >{wire.name}</button
                  >
                </td>
                <td class={signal ? '' : 'text-fg-faint'}>{signal ? displayName(signal.kind) : '–'}</td>
              </tr>
            {/each}
          </tbody>
        </table>
      </div>
    </div>
  </Section>
{/snippet}

{#snippet levelRow(generator: string, wire: Wire, signal: Signal, field: string, label: string, unit: string)}
  {@const text = (signal as unknown as Record<string, string>)[field]}
  <Field.Row {label} problem={fieldProblem(generator, wire.name, field)}>
    {#snippet trailing()}{@render star(generator, wire.name, field)}{/snippet}
    <NumberBox
      aria-label={label}
      value={numberIn(text, unit)}
      suffix={unit}
      disabled={!editable}
      onChange={(value) =>
        setSignal(generator, wire.name, { ...signal, [field]: restate(text, value, unit) } as Signal)}
    />
  </Field.Row>
{/snippet}

{#snippet plainRow(
  generator: string,
  wire: Wire,
  signal: Signal,
  field: string,
  label: string,
  limits: { min?: number; max?: number; step?: number }
)}
  <Field.Row {label} problem={fieldProblem(generator, wire.name, field)}>
    {#snippet trailing()}{@render star(generator, wire.name, field)}{/snippet}
    <NumberBox
      aria-label={label}
      value={(signal as unknown as Record<string, number>)[field]}
      {...limits}
      disabled={!editable}
      onChange={(value) => setSignal(generator, wire.name, { ...signal, [field]: value } as Signal)}
    />
  </Field.Row>
{/snippet}

{#snippet edgeRow(generator: string, wire: Wire, signal: Signal & { start: Edge; end: Edge }, side: EdgeName)}
  {@const edge = signal[side]}
  <Field.Row label={side === 'start' ? 'Start' : 'End'} problem={fieldProblem(generator, wire.name, side)}>
    {#snippet trailing()}{@render star(generator, wire.name, side)}{/snippet}
    <Select
      aria-label="{side === 'start' ? 'Start' : 'End'} counts from"
      value={anchorOf(edge)}
      options={anchorsOf(generator, wire.name)}
      formatLabel={anchorLabel}
      disabled={!editable}
      onChange={(anchor) => setSignal(generator, wire.name, { ...signal, [side]: withAnchor(edge, anchor) })}
    />
    <NumberBox
      aria-label="{side === 'start' ? 'Start' : 'End'} offset"
      value={numberIn(edge.offset, 'ms')}
      suffix="ms"
      disabled={!editable}
      onChange={(value) =>
        setSignal(generator, wire.name, { ...signal, [side]: { ...edge, offset: restate(edge.offset, value, 'ms') } })}
    />
  </Field.Row>
{/snippet}

{#snippet wirePanel(generator: string, timeline: Timeline, wire: Wire)}
  {@const signal = timeline.signals[wire.name]}
  {@const digital = wire.config.kind === 'digital'}
  {@const unit = digital ? '' : (wire.config as AnalogWireConfig).unit}
  {@const problems = wireProblems(generator, wire.name).filter((one) => !ROWS.has(String(one.loc[2])))}
  {@const window = renders[generator]?.windows[wire.name]}
  <Section>
    {#snippet heading()}
      <a
        class="hover:underline"
        href={selection.href(instrument?.name ?? '', `wires?wire=${encodeURIComponent(`${generator}.${wire.name}`)}`)}
        >{wire.name}</a
      >
    {/snippet}
    {#snippet trailing()}<span class="text-sm text-fg-muted">{digital ? 'Digital wire' : 'Analog wire'}</span>{/snippet}
    <div class="flex flex-col gap-3">
      {@render problemLines(problems)}
      <Field.Rows>
        <Field.Row label="Kind">
          {#if digital}
            <RadioBar
              aria-label="Kind"
              options={DIGITAL_KINDS}
              display={displayName}
              value={signal?.kind ?? 'none'}
              disabled={!editable}
              onChange={(kind) => setSignal(generator, wire.name, signalOf(kind, wire, generator, signal))}
            />
          {:else}
            <Select
              aria-label="Kind"
              value={signal?.kind ?? 'none'}
              options={ANALOG_KINDS}
              formatLabel={displayName}
              disabled={!editable}
              onChange={(kind) => setSignal(generator, wire.name, signalOf(kind, wire, generator, signal))}
            />
          {/if}
        </Field.Row>
        {#if signal && 'start' in signal}
          {@render edgeRow(generator, wire, signal, 'start')}
          {@render edgeRow(generator, wire, signal, 'end')}
        {/if}
        {#if window}
          <Field.Row label="Window">
            <span class="flex min-h-ui-sm items-center">{short(window[0] * 1e3)} to {short(window[1] * 1e3)} ms</span>
          </Field.Row>
        {/if}
        {#if signal?.kind === 'constant'}
          {@render levelRow(generator, wire, signal, 'value', 'Value', unit)}
        {:else if signal?.kind === 'pulse'}
          {@render levelRow(generator, wire, signal, 'idle', 'Idle', unit)}
          {@render levelRow(generator, wire, signal, 'active', 'Active', unit)}
        {:else if signal?.kind === 'staircase'}
          {@render levelRow(generator, wire, signal, 'first', 'First', unit)}
          {@render levelRow(generator, wire, signal, 'last', 'Last', unit)}
          {@render plainRow(generator, wire, signal, 'steps', 'Steps', { min: 2, step: 1 })}
        {:else if signal?.kind === 'wave'}
          <Field.Row label="Shape">
            <RadioBar
              aria-label="Shape"
              options={['triangle', 'sine', 'square'] as const}
              display={displayName}
              value={signal.shape}
              disabled={!editable}
              onChange={(shape) => setSignal(generator, wire.name, { ...signal, shape })}
            />
          </Field.Row>
          {@render levelRow(generator, wire, signal, 'center', 'Center', unit)}
          {@render levelRow(generator, wire, signal, 'amplitude', 'Amplitude', unit)}
          {@render plainRow(generator, wire, signal, 'cycles', 'Cycles', { min: 0 })}
          {@render levelRow(generator, wire, signal, 'phase', 'Phase', 'deg')}
          {@render plainRow(generator, wire, signal, 'split', 'Split', { min: 0, max: 1 })}
        {:else if signal?.kind === 'follow'}
          <Field.Row label="Source" problem={fieldProblem(generator, wire.name, 'source')}>
            <Select
              aria-label="Source"
              value={signal.source}
              options={wiresOf(generator)
                .filter((one) => one.name !== wire.name && one.config.kind === 'analog')
                .map((one) => one.name)}
              disabled={!editable}
              onChange={(source) => setSignal(generator, wire.name, { ...signal, source })}
            />
          </Field.Row>
          {@render plainRow(generator, wire, signal, 'scale', 'Scale', {})}
          {@render levelRow(generator, wire, signal, 'offset', 'Offset', 'V')}
          {@render levelRow(generator, wire, signal, 'delay', 'Delay', 'ms')}
        {/if}
      </Field.Rows>
      {#if signal?.kind === 'points'}
        {@render pointsBlock(generator, wire, signal, unit)}
      {/if}
      {#if signal && 'correction' in signal}
        {@render correctionBlock(generator, wire, signal, unit)}
      {/if}
    </div>
  </Section>
{/snippet}

{#snippet pointsBlock(generator: string, wire: Wire, signal: Extract<Signal, { kind: 'points' }>, unit: string)}
  {@const points = signal.points}
  {@const save = (next: [string, string][]) => setSignal(generator, wire.name, { ...signal, points: next })}
  <Section heading="Points" variant="plain">
    <div class="frame-tinted">
      <table class="table-lined table-fixed [&_td:last-child]:w-8">
        <thead><tr><th>Time</th><th>Value</th><th><span class="sr-only">Remove</span></th></tr></thead>
        <tbody>
          {#each points as [time, value], index (index)}
            {@const end = index === 0 || index === points.length - 1}
            <tr>
              <td>
                <NumberBox
                  aria-label="Time of point {index + 1}"
                  value={numberIn(time, '%')}
                  min={0}
                  max={100}
                  suffix="%"
                  disabled={!editable || end}
                  onChange={(next) => save(points.map((point, at) => (at === index ? [`${next} %`, point[1]] : point)))}
                />
              </td>
              <td>
                <NumberBox
                  aria-label="Value of point {index + 1}"
                  value={numberIn(value, unit)}
                  suffix={unit}
                  disabled={!editable}
                  onChange={(next) =>
                    save(points.map((point, at) => (at === index ? [point[0], restate(point[1], next, unit)] : point)))}
                />
              </td>
              <td>
                {#if !end}
                  <Button
                    variant="quiet"
                    size="icon-sm"
                    class="text-fg-muted hover:text-danger-fg"
                    aria-label="Remove the point"
                    title="Remove the point"
                    disabled={!editable}
                    onclick={() => save(points.filter((_, at) => at !== index))}
                  >
                    <X class="size-3.5" aria-hidden="true" />
                  </Button>
                {/if}
              </td>
            </tr>
          {/each}
        </tbody>
      </table>
    </div>
    <Button
      variant="dashed"
      class="self-start"
      disabled={!editable}
      onclick={() => {
        // A new point splits the widest gap, on the line between its ends.
        const times = points.map(([time]) => numberIn(time, '%') ?? 0);
        let at = 0;
        for (let index = 1; index < times.length - 1; index++)
          if (times[index + 1] - times[index] > times[at + 1] - times[at]) at = index;
        const [left, right] = [numberIn(points[at][1], unit) ?? 0, numberIn(points[at + 1][1], unit) ?? 0];
        const point: [string, string] = [
          `${Quantity.tidy((times[at] + times[at + 1]) / 2)} %`,
          restate(points[at][1], (left + right) / 2, unit)
        ];
        save([...points.slice(0, at + 1), point, ...points.slice(at + 1)]);
      }}>Add point</Button
    >
  </Section>
{/snippet}

{#snippet correctionBlock(
  generator: string,
  wire: Wire,
  signal: Signal & { correction: Correction | null },
  unit: string
)}
  {@const save = (correction: Correction | null) =>
    setSignal(generator, wire.name, { ...signal, correction } as Signal)}
  {@const limit = (wire.config as AnalogWireConfig).limits[unit] ?? [0, 1]}
  <Section heading="Correction" variant="plain">
    {#if signal.correction}
      {@const rows = signal.correction.rows}
      <div class="frame-tinted">
        <table class="table-lined table-fixed [&_td:last-child]:w-8">
          <thead><tr><th>Wanted</th><th>Sent</th><th><span class="sr-only">Remove</span></th></tr></thead>
          <tbody>
            {#each rows as row, index (index)}
              <tr>
                {#each [0, 1] as column (column)}
                  <td>
                    <NumberBox
                      aria-label="{column === 0 ? 'Wanted' : 'Sent'} in row {index + 1}"
                      value={numberIn(row[column], unit)}
                      suffix={unit}
                      disabled={!editable}
                      onChange={(next) =>
                        save({
                          rows: rows.map((one, at) =>
                            at === index
                              ? column === 0
                                ? [restate(one[0], next, unit), one[1]]
                                : [one[0], restate(one[1], next, unit)]
                              : one
                          )
                        })}
                    />
                  </td>
                {/each}
                <td>
                  <Button
                    variant="quiet"
                    size="icon-sm"
                    class="text-fg-muted hover:text-danger-fg"
                    aria-label="Remove the row"
                    title="Remove the row"
                    disabled={!editable || rows.length <= 2}
                    onclick={() => save({ rows: rows.filter((_, at) => at !== index) })}
                  >
                    <X class="size-3.5" aria-hidden="true" />
                  </Button>
                </td>
              </tr>
            {/each}
          </tbody>
        </table>
      </div>
      <div class="flex gap-2">
        <Button
          variant="dashed"
          disabled={!editable}
          onclick={() => {
            const last = rows[rows.length - 1];
            const step = Math.abs(limit[1] - limit[0]) / 10 || 1;
            save({
              rows: [
                ...rows,
                [
                  restate(last[0], (numberIn(last[0], unit) ?? 0) + step, unit),
                  restate(last[1], (numberIn(last[1], unit) ?? 0) + step, unit)
                ]
              ]
            });
          }}>Add row</Button
        >
        <Button variant="quiet" disabled={!editable} onclick={() => save(null)}>Remove correction</Button>
      </div>
    {:else}
      <Button
        variant="dashed"
        class="self-start"
        disabled={!editable}
        onclick={() => {
          const [low, high] = [Math.min(...limit), Math.max(...limit)];
          save({
            rows: [
              [`${low} ${unit}`, `${low} ${unit}`],
              [`${high} ${unit}`, `${high} ${unit}`]
            ]
          });
        }}>Add correction</Button
      >
    {/if}
  </Section>
{/snippet}

<Dialog.Root bind:open={() => knobEdit !== null, (open) => !open && (knobEdit = null)}>
  <Dialog.Content size="sm" showCloseButton={false}>
    {#if knobEdit}
      {@const editing = knobEdit.index >= 0}
      <form
        class="contents"
        onsubmit={(event) => {
          event.preventDefault();
          void saveKnob();
        }}
      >
        <Dialog.Header>
          <Dialog.Title>{editing ? 'Edit knob' : 'Add knob'}</Dialog.Title>
        </Dialog.Header>
        <Field.Rows>
          <Field.Row label="Name">
            <TextBox
              aria-label="Name"
              live
              value={knobEdit.label}
              onChange={(label) => knobEdit && (knobEdit.label = label)}
            />
          </Field.Row>
        </Field.Rows>
        <Dialog.Footer>
          {#if editing}
            <Button
              type="button"
              variant="quiet"
              class="mr-auto"
              onclick={() => knobEdit && saveKnobs(knobs.filter((_, at) => at !== knobEdit?.index))}>Remove knob</Button
            >
          {/if}
          <Button type="button" variant="secondary" onclick={() => (knobEdit = null)}>Cancel</Button>
          <Button type="submit" disabled={!knobEdit.label.trim()}>{editing ? 'Save' : 'Add knob'}</Button>
        </Dialog.Footer>
      </form>
    {/if}
  </Dialog.Content>
</Dialog.Root>
