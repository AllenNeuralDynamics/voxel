import { onMount } from 'svelte';
import { SvelteMap } from 'svelte/reactivity';

import { gizmoStyles, type GizmoStyle } from '../../controls/gizmo/geometry';
import { getViewer } from '../context';
import type { Settings } from '../state.svelte';

export const backgrounds = ['default', 'theme', 'black'] as const;
type BackgroundChoice = (typeof backgrounds)[number];
export type Background = Exclude<BackgroundChoice, 'default'>;

type Feature = 'scale' | 'labels' | 'coordinates' | 'gizmo' | 'group';

const speed = (v: unknown) => typeof v === 'number' && v >= 0.2 && v <= 3;

/** Only the user's choices survive a remount. Features and layout belong to this viewer instance. */
export class Display {
  readonly #settings;

  constructor(scope: Settings, gridVisible: boolean) {
    this.#settings = {
      background: scope.pref<BackgroundChoice>('background', 'default', (v) =>
        backgrounds.some((choice) => choice === v)
      ),
      grid: scope.pref('grid', gridVisible),
      scale: scope.pref('scale', true),
      gizmo: scope.pref<GizmoStyle>('gizmo', 'cube', (v) => gizmoStyles.some((style) => style === v)),
      labels: scope.pref('labels', true),
      coordinates: scope.pref('coordinates', true),
      zoomSpeed: scope.pref('zoomSpeed', 1, speed),
      orbitSpeed: scope.pref('orbitSpeed', 1, speed)
    };
  }

  get background() {
    return this.#settings.background.get();
  }
  set background(value: BackgroundChoice) {
    this.#settings.background.set(value);
  }
  get grid() {
    return this.#settings.grid.get();
  }
  set grid(value: boolean) {
    this.#settings.grid.set(value);
  }
  get scale() {
    return this.#settings.scale.get();
  }
  set scale(value: boolean) {
    this.#settings.scale.set(value);
  }
  get gizmo() {
    return this.#settings.gizmo.get();
  }
  set gizmo(value: GizmoStyle) {
    this.#settings.gizmo.set(value);
  }
  get labels() {
    return this.#settings.labels.get();
  }
  set labels(value: boolean) {
    this.#settings.labels.set(value);
  }
  get coordinates() {
    return this.#settings.coordinates.get();
  }
  set coordinates(value: boolean) {
    this.#settings.coordinates.set(value);
  }
  get zoomSpeed() {
    return this.#settings.zoomSpeed.get();
  }
  set zoomSpeed(value: number) {
    this.#settings.zoomSpeed.set(value);
  }
  get orbitSpeed() {
    return this.#settings.orbitSpeed.get();
  }
  set orbitSpeed(value: number) {
    this.#settings.orbitSpeed.set(value);
  }
}

/** Focus, shortcuts and layout measurements belong to the mounted controls. */
export class ControlState {
  // Panels coordinate within a viewer even when their triggers live in separate controls.
  readonly shortcuts = new SvelteMap<string, { label: string; toggle(): void }>();
  openPanel = $state<string>();
  readonly mounted = new SvelteMap<Feature, number>();

  // Sample the margins when fitting, never refit just because a control mounted.
  padding(showScale: boolean) {
    if (this.mounted.has('group')) return { x: 20, y: 64 };
    const scale = this.mounted.has('scale') && showScale;
    return { x: 16, y: scale ? 56 : 16 };
  }
}

export function useFeature(feature: Feature) {
  const viewer = getViewer();
  onMount(() => {
    const { mounted } = viewer.controls;
    mounted.set(feature, (mounted.get(feature) ?? 0) + 1);
    return () => {
      const remaining = (mounted.get(feature) ?? 1) - 1;
      if (remaining) mounted.set(feature, remaining);
      else mounted.delete(feature);
    };
  });
  return viewer;
}

export function moveFocus(event: KeyboardEvent, group: HTMLElement, horizontal = false) {
  if (event.defaultPrevented || !(event.target instanceof HTMLButtonElement)) return;
  const items = [...group.querySelectorAll<HTMLButtonElement>('button:enabled')].filter(
    (item) => item.getClientRects().length && (!horizontal || !item.closest('[data-scene-panel]'))
  );
  const index = items.indexOf(event.target);
  if (index < 0) return;
  if (event.key === (horizontal ? 'ArrowRight' : 'ArrowDown')) items[(index + 1) % items.length].focus();
  else if (event.key === (horizontal ? 'ArrowLeft' : 'ArrowUp')) items.at(index - 1)?.focus();
  else if (event.key === 'Home') items[0].focus();
  else if (event.key === 'End') items.at(-1)?.focus();
  else return;
  event.preventDefault();
  event.stopPropagation();
}
