import { createContext } from 'svelte';
import { on } from 'svelte/events';

import { page } from '$app/state';
import { previewSource, SpimPlan, type PlanLayout, type Region } from '$lib/models/instrument/plan';
import { SpimInstrument, SpimSession } from '$lib/models/instrument/spim.svelte';
import { useInstrumentSelection } from '$lib/ui/shell/selection.svelte';

import { PlanPreview } from './preview';

/** The task page and scene share hover, keyboard focus and explicit requests to reveal volumes. */
class Focus {
  task = $state<string>();
  volume = $state<string>();
  // Different profiles can share the footprint under the pointer.
  coincident = $state.raw<readonly number[]>([]);
  reveal = $state.raw<{ task: string; visits: readonly number[] }>();

  hovered = $state<number | null>(null);
  picked = $state<number | null>(null);
  panToPoint?: (index: number) => boolean;

  showPoint(index: number) {
    // An already selected point may have gone off screen since the last click.
    const moved = this.panToPoint?.(index);
    this.picked = this.picked === index && !moved ? null : index;
  }

  taskLink(id: string) {
    return (link: HTMLElement) => {
      const show = () => {
        this.task = id;
      };
      const clear = () => {
        if (this.task === id) this.task = undefined;
      };
      const off = [
        on(link, 'pointerenter', show),
        on(link, 'pointerleave', clear),
        on(link, 'focusin', (event) => {
          if (event.target instanceof HTMLElement && event.target.matches(':focus-visible')) show();
        }),
        on(link, 'focusout', clear)
      ];
      return () => {
        for (const remove of off) remove();
        clear();
      };
    };
  }
}

// The layout outlives both the task list and the individual task pages.
export class PlanPage {
  readonly #selection = useInstrumentSelection();
  readonly #name = $derived(page.params.instrument ?? '');
  readonly href = $derived(this.#selection.href(this.#name, 'run'));
  readonly taskId = $derived(page.params.taskId);

  // Closed instruments can still show their saved tasks. Only a live session can edit them.
  readonly instrument = $derived(
    this.#selection.instrument instanceof SpimInstrument ? this.#selection.instrument : undefined
  );
  readonly session = $derived(this.#selection.session instanceof SpimSession ? this.#selection.session : undefined);
  readonly isOpen = $derived(!!this.#selection.session);
  readonly scanAxis = $derived(this.instrument?.config?.scan.axis ?? 'z');
  readonly tasks = $derived(this.instrument?.state.get('plan') ?? []);
  readonly taskIndex = $derived(this.tasks.findIndex((task) => task.id === this.taskId));
  readonly task = $derived(this.taskIndex < 0 ? undefined : this.tasks[this.taskIndex]);
  readonly focus = new Focus();

  // Handles and form fields track the pointer immediately. Both editors share a single planner query queue.
  draft = $state.raw<{ task: string; region: Region }>();
  #layout = $state.raw<PlanLayout>();
  readonly #preview = $derived(this.session && this.#layout ? previewSource(this.session, this.#layout) : undefined);
  readonly previewing = $derived(!!this.#preview);

  // Keep camera presets and visit identities stable while layers draw the latest planner result.
  readonly published = $derived(this.session?.plan);
  readonly effective = $derived(
    this.published && this.#preview ? new SpimPlan(this.published.scan, this.tasks, this.#preview) : this.published
  );

  readonly readOnly = $derived(!this.session || this.session.acquisition !== undefined);
  readonly editor = $derived.by(() => {
    const session = this.session;
    if (!session || this.readOnly) return;
    const preview = new PlanPreview(session.previewPlan.bind(session), (layout) => (this.#layout = layout));
    return { session, preview };
  });
  readonly holdEdit = () => this.editor?.session.edits.hold() ?? (() => {});

  constructor() {
    $effect.pre(() => {
      // Point indices are local to one task.
      void this.#name;
      void this.taskId;
      this.focus.task = undefined;
      this.focus.hovered = null;
      this.focus.picked = null;
      this.focus.reveal = undefined;
      this.draft = undefined;
    });
    $effect.pre(() => {
      // Visit indices are local to one published plan.
      void this.published;
      this.focus.volume = undefined;
      this.focus.coincident = [];
      this.focus.reveal = undefined;
    });
    $effect.pre(() => {
      const editor = this.editor;
      void this.taskId;
      void this.published;
      void this.session?.instrument.state.get('positions');
      return () => editor?.preview.clear();
    });
  }

  taskHref(id: string) {
    return this.href + '/' + encodeURIComponent(id);
  }

  resultFor(taskId: string) {
    return (this.#preview ?? this.session)?.planned(taskId);
  }

  alertsFor(index: number) {
    const order = { fatal: 0, error: 1, warning: 2 };
    return (this.session?.alertsUnder(['plan', index]) ?? []).toSorted((a, b) => order[a.level] - order[b.level]);
  }
}

export const [usePlan, providePlan] = createContext<PlanPage>();
