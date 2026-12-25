import { untrack } from 'svelte';
import { SvelteMap } from 'svelte/reactivity';

import { page } from '$app/state';
import type { Instrument } from '$lib/models/instrument/instrument.svelte';
import type { Station } from '$lib/models/station.svelte';

interface Places {
  run?: string;
  devices?: string | null;
  config?: string;
}

/** One Station window. Only the rail and instrument switcher resume a section. */
export class StationNavigation {
  readonly #places = new SvelteMap<string, Places>();
  readonly #profiles = new SvelteMap<string, string>();
  readonly #station: Station;

  constructor(station: Station) {
    this.#station = station;
    // Profiles, Timing and Light follow the active profile until the operator inspects another.
    $effect(() => {
      const session = station.session;
      const active = session?.activeProfile;
      if (!session || !active) return;
      const name = session.instrument.name;
      if (untrack(() => this.#profiles.get(name)) === active) this.#profiles.delete(name);
    });
  }

  remember(name: string, place: string) {
    const last = this.#places.get(name);
    switch (place) {
      case 'run':
        this.#places.set(name, { ...last, run: page.params.taskId });
        break;
      case 'devices':
        // null is an explicit visit to the list. On first entry prefer the first device.
        this.#places.set(name, { ...last, devices: page.params.deviceId ?? null });
        break;
      case 'config':
        this.#places.set(name, { ...last, config: page.route.id?.split('/config/')[1] });
        break;
    }
  }

  #active(name: string) {
    const session = this.#station.session;
    return session?.instrument.name === name ? session.activeProfile : undefined;
  }

  showProfile(name: string, id: string) {
    if (id === untrack(() => this.#active(name))) this.#profiles.delete(name);
    else this.#profiles.set(name, id);
  }

  profile(name: string, instrument?: Instrument | null) {
    const id = this.#profiles.get(name) ?? this.#active(name);
    if (!instrument) return id;
    const ids = instrument.state.profileIds;
    if (id && ids.includes(id)) return id;
    const active = this.#active(name);
    return active && ids.includes(active) ? active : ids[0];
  }

  destination(name: string, place: string, instrument?: Instrument | null) {
    const last = this.#places.get(name);
    let id: string | null | undefined;
    switch (place) {
      case 'run':
        id = last?.run;
        if (id && instrument && !instrument.state.get('plan')?.some((task) => task.id === id)) return place;
        break;
      case 'devices':
        id = last?.devices;
        if (instrument && id === undefined) id = Object.keys(instrument.deviceConfigs)[0];
        if (id && instrument && !instrument.deviceConfigs[id] && !instrument.config?.parts[id]) return place;
        break;
      case 'config':
        id = last?.config;
        break;
      case 'profiles':
      case 'timing':
      case 'light':
        id = this.profile(name, instrument);
        break;
    }
    return id ? place + '/' + encodeURIComponent(id) : place;
  }
}
