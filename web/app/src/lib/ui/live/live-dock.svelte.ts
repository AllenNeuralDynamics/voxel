import { page } from '$app/state';
import { ChildWindow, LIVE_WINDOW, ParentWindow, STATION_WINDOW } from '$lib/ui/shell/windows.svelte';

/** Props for an `<a>` to a page of the open instrument in the workspace, at `path` inside it, such as `devices/laser`. */
export type PageLink = (path: string) => { href: string; onclick?: (event: MouseEvent) => void };

const CHANNEL = 'voxel-live';

/** Undocked exactly while a Live window is open; closing that window docks it. */
export class LiveDock {
  readonly #child: ChildWindow;

  constructor(stationId: () => string) {
    this.#child = new ChildWindow({
      name: LIVE_WINDOW,
      parent: STATION_WINDOW,
      channel: CHANNEL,
      url: () => `/stations/${stationId()}/live`,
      address: () => page.url.pathname
    });
  }

  static workspace(): ParentWindow {
    return new ParentWindow({ name: LIVE_WINDOW, parent: STATION_WINDOW, channel: CHANNEL });
  }

  get docked(): boolean {
    return !this.#child.isOpen;
  }

  undock(): void {
    this.#child.show();
  }

  dock(): void {
    this.#child.close();
  }

  show(): void {
    if (!this.docked) this.#child.show();
  }

  dispose(): void {
    this.#child.dispose();
  }
}
