import { Laser } from '$lib/core/device.svelte';
import { Prefs } from '$lib/core/prefs';
import type { Station } from '$lib/core/station.svelte';
import { emissionToPreviewColor } from '@voxel/kit/colors';

import { Colormaps } from './colormaps.svelte';

/** In counts. */
export type Span = [low: number, high: number];

/**
 * Where auto levels fall: black at the `black` percentile of the histogram but not under `floor`, white at the `white`
 * percentile but not over `ceiling`. The percentiles are in %, the limits in counts.
 */
export interface AutoLevels {
  black: number;
  white: number;
  floor: number;
  ceiling: number;
}

/** What is saved for 1 channel on 1 camera. A field left out takes its automatic value. */
interface Pick {
  colormap?: string;
  /** The black and white levels. */
  levels?: Span;
  /** The part of the intensity scale the histogram spans. */
  window?: Span;
  autoLevels?: AutoLevels;
}

/** Per-channel display choices for the open instrument, saved in this browser. */
export class ChannelPrefs {
  readonly #station: Station;
  readonly #colormaps: Colormaps;
  readonly #picks = Prefs.channelDisplay.pref<Record<string, Pick>>('picks', {});

  constructor(station: Station, colormaps: Colormaps) {
    this.#station = station;
    this.#colormaps = colormaps;
  }

  colormap(profileId: string, channel: string, camera: string): string {
    const choice = this.#pick(profileId, channel, camera).colormap;
    return choice !== undefined && this.#colormaps.has(choice) ? choice : Colormaps.AUTO;
  }

  /** `Colormaps.AUTO` drops the choice. */
  setColormap(profileId: string, channel: string, camera: string, choice: string): void {
    this.#set(profileId, channel, camera, { colormap: choice === Colormaps.AUTO ? undefined : choice });
  }

  /** Brightest color of the chosen colormap, else the channel's own color; theme-independent. */
  color(profileId: string, channel: string, camera: string): string {
    const choice = this.colormap(profileId, channel, camera);
    return choice === Colormaps.AUTO ? this.autoColor(profileId, channel, camera) : this.#colormaps.color(choice);
  }

  /** The colormap's colors, darkest first. */
  stops(profileId: string, channel: string, camera: string): string[] {
    const choice = this.colormap(profileId, channel, camera);
    return this.#colormaps.stops(choice === Colormaps.AUTO ? this.autoColor(profileId, channel, camera) : choice);
  }

  /** Center of the band reaching the camera; with no filter, the laser color; else white. */
  autoColor(profileId: string, channel: string, camera: string): string {
    const session = this.#station.session;
    const instrument = session?.instrument;
    const band = instrument?.passBand(profileId, camera);
    const light = instrument?.state.profile(profileId)?.channels[channel]?.[camera];
    const laser = light === undefined ? undefined : session?.device(light, Laser);
    return emissionToPreviewColor(band ? ChannelPrefs.#middle(band) : laser?.wavelength) ?? '#ffffff';
  }

  /** Undefined while the levels follow the image. */
  levels(profileId: string, channel: string, camera: string): Span | undefined {
    return this.#pick(profileId, channel, camera).levels;
  }

  /** `undefined` lets the levels follow the image again. */
  setLevels(profileId: string, channel: string, camera: string, levels: Span | undefined): void {
    this.#set(profileId, channel, camera, { levels });
  }

  /** Undefined while the histogram spans the data. */
  window(profileId: string, channel: string, camera: string): Span | undefined {
    return this.#pick(profileId, channel, camera).window;
  }

  setWindow(profileId: string, channel: string, camera: string, window: Span | undefined): void {
    this.#set(profileId, channel, camera, { window });
  }

  /** Undefined while auto levels use the defaults. */
  autoLevels(profileId: string, channel: string, camera: string): AutoLevels | undefined {
    return this.#pick(profileId, channel, camera).autoLevels;
  }

  setAutoLevels(profileId: string, channel: string, camera: string, autoLevels: AutoLevels | undefined): void {
    this.#set(profileId, channel, camera, { autoLevels });
  }

  #pick(profileId: string, channel: string, camera: string): Pick {
    return this.#picks.get()[this.#key(profileId, channel, camera)] ?? {};
  }

  #set(profileId: string, channel: string, camera: string, fields: Pick): void {
    const key = this.#key(profileId, channel, camera);
    const picks = { ...this.#picks.get() };
    const next: Pick = { ...picks[key], ...fields };
    for (const field of Object.keys(next) as (keyof Pick)[]) if (next[field] === undefined) delete next[field];
    if (Object.keys(next).length === 0) delete picks[key];
    else picks[key] = next;
    this.#picks.set(picks);
  }

  /** Band center, or 20 nm inside the closed end when the other end is open. */
  static #middle([low, high]: [number | null, number | null]): number | undefined {
    if (low !== null && high !== null) return (low + high) / 2;
    if (low !== null) return low + 20;
    return high === null ? undefined : high - 20;
  }

  #key(profileId: string, channel: string, camera: string): string {
    return JSON.stringify([this.#station.session?.instrument.name ?? '', profileId, channel, camera]);
  }
}
