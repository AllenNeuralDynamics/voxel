import type { AreaImaging } from '$lib/models/instrument/area-camera.svelte';
import { Laser } from '$lib/models/instrument/device';
import { Prefs } from '$lib/ui/prefs';
import { emissionToPreviewColor } from '@voxel/kit/colors';
import type { Live } from '@voxel/viewer';

/** Per-channel display choices for the open instrument, saved in this browser. */
export class ChannelPrefs {
  readonly #picks = Prefs.channelDisplay.pref<Record<string, Live.Settings>>('picks', {});

  constructor(
    readonly imaging: AreaImaging,
    readonly colormaps: Live.Colormaps
  ) {}

  /** Center of the band reaching the camera; with no filter, the laser color; else white. */
  autoColor(camera: string): string {
    const { session, channels } = this.imaging;
    const profile = session.activeProfile;
    const band = profile ? session.instrument.passBand(profile, camera) : undefined;
    const light = channels.get(camera)?.light;
    const laser = light === undefined ? undefined : session.device(light, Laser);
    return emissionToPreviewColor(band ? ChannelPrefs.#middle(band) : laser?.wavelength) ?? '#ffffff';
  }

  /** A binding belongs to the exact profile/channel that opened it. */
  for(camera: string) {
    const key = this.#key(camera);
    return {
      key,
      get: () => this.#picks.get()[key] ?? {},
      set: (settings: Live.Settings) => {
        if (!this.imaging.session.activeProfile || key !== this.#key(camera)) return;
        const picks = { ...this.#picks.get() };
        if (Object.values(settings).some((value) => value !== undefined)) picks[key] = settings;
        else delete picks[key];
        this.#picks.set(picks);
      }
    };
  }

  /** Band center, or 20 nm inside the closed end when the other end is open. */
  static #middle([low, high]: [number | null, number | null]): number | undefined {
    if (low !== null && high !== null) return (low + high) / 2;
    if (low !== null) return low + 20;
    return high === null ? undefined : high - 20;
  }

  #key(camera: string): string {
    const { instrument, activeProfile } = this.imaging.session;
    return JSON.stringify([instrument.name, activeProfile, this.imaging.channel(camera), camera]);
  }
}
