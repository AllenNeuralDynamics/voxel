/**
 * The windows of this app in 1 browser: the hub tab, the station tab and the station's Live window. Each has a fixed
 * name, and a click shows any of them at a page with `showWindow`: it opens the window, or brings it forward without a
 * reload.
 *
 * Browsers let a window find another by name only in its family: the windows that it opened, or that opened it. So a
 * window that someone opened by hand, with a typed address or a bookmark, starts a family of its own.
 *
 * A Live window and its station tab also stay linked over a `BroadcastChannel`: the station tab knows when its Live
 * window is open, and the Live window follows the station that the tab shows.
 */
import { goto } from '$app/navigation';

export const HUB_WINDOW = 'voxel-hub';
export const STATION_WINDOW = 'voxel-station';
export const LIVE_WINDOW = 'voxel-live';

declare global {
  interface Window {
    /** See `exposeGoto`. */
    voxelGoto?: (path: string) => Promise<void>;
  }
}

/** Lets the other windows of this family move this one with `showWindow`. The root layout calls it. */
export function exposeGoto(): void {
  window.voxelGoto = (path) => goto(path);
}

/**
 * Shows `path` in this app's window `name`. With no such window in this family, it opens one at `path`. An open one
 * comes forward, and moves to `path` unless it shows `path` or a page below it. Call it in a click: browsers let only a
 * click open a window or bring one forward.
 */
export function showWindow(name: string, path: string, features?: string): void {
  const found = window.open('', name, features);
  if (!found) return;
  const at = found.location.pathname;
  if (found.location.href === 'about:blank') found.location.href = path;
  else if (at !== path && !at.startsWith(path.endsWith('/') ? path : `${path}/`)) void found.voxelGoto?.(path);
  found.focus();
}

/** Props for an `<a>` that does `showWindow`. A click with a modifier key keeps its usual meaning, such as a new tab. */
export function windowLink(name: string, path: string): { href: string; onclick: (event: MouseEvent) => void } {
  return {
    href: path,
    onclick: (event) => {
      if (event.button !== 0 || event.metaKey || event.ctrlKey || event.shiftKey || event.altKey) return;
      event.preventDefault();
      showWindow(name, path);
    }
  };
}

type Message =
  | { type: 'here' }
  | { type: 'gone' }
  | { type: 'close' }
  /** From the parent: the page it shows, and the page that its child must show. */
  | { type: 'address'; path: string; child: string };

/** A child that says `gone` and not `here` again within this time has closed; a reload sends both. */
const GONE_AFTER_MS = 500;

export class ChildWindow {
  readonly #name: string;
  readonly #url: () => string;
  readonly #channel: BroadcastChannel;
  #isOpen = $state(false);
  #goneTimer: ReturnType<typeof setTimeout> | undefined;

  /** The child shows `url`. `address` is the page that this window shows. */
  constructor(options: { name: string; parent: string; channel: string; url: () => string; address: () => string }) {
    this.#name = options.name;
    this.#url = options.url;
    window.name = options.parent;
    this.#channel = new BroadcastChannel(options.channel);
    this.#channel.onmessage = (event: MessageEvent<Message>) => this.#receive(event.data);
    // A child answers the first one with `here`.
    $effect(() => {
      this.#post({ type: 'address', path: options.address(), child: options.url() });
    });
  }

  get isOpen(): boolean {
    return this.#isOpen;
  }

  /** Opens the child, or brings it forward. */
  show(): void {
    showWindow(this.#name, this.#url(), 'popup');
  }

  close(): void {
    this.#post({ type: 'close' });
  }

  dispose(): void {
    clearTimeout(this.#goneTimer);
    this.#channel.close();
  }

  #receive(message: Message): void {
    switch (message.type) {
      case 'here':
        clearTimeout(this.#goneTimer);
        this.#isOpen = true;
        break;
      case 'gone':
        clearTimeout(this.#goneTimer);
        this.#goneTimer = setTimeout(() => (this.#isOpen = false), GONE_AFTER_MS);
        break;
    }
  }

  #post(message: Message): void {
    this.#channel.postMessage(message);
  }
}

export class ParentWindow {
  readonly #parent: string;
  readonly #channel: BroadcastChannel;
  #path = $state<string | null>(null);

  constructor(options: { name: string; parent: string; channel: string }) {
    this.#parent = options.parent;
    window.name = options.name;
    this.#channel = new BroadcastChannel(options.channel);
    this.#channel.onmessage = (event: MessageEvent<Message>) => this.#receive(event.data);
    addEventListener('pagehide', this.#leave);
    this.#post({ type: 'here' });
  }

  /** False for a typed or bookmarked address. */
  get connected(): boolean {
    return window.opener !== null;
  }

  /** Props for an `<a>` that brings the parent forward, at `path` when given. */
  link(path?: string): { href: string; onclick: (event: MouseEvent) => void } {
    return windowLink(this.#parent, path ?? this.#path ?? '/');
  }

  dispose(): void {
    removeEventListener('pagehide', this.#leave);
    this.#leave();
    this.#channel.close();
  }

  #receive(message: Message): void {
    switch (message.type) {
      case 'address':
        // Answered every time, so a reloaded parent learns this child is open.
        this.#path = message.path;
        this.#post({ type: 'here' });
        // Only its own parent moves it: the channel also reaches the windows that someone opened by hand.
        if (window.opener?.location.pathname === message.path && location.pathname !== message.child) {
          void goto(message.child);
        }
        break;
      case 'close':
        window.close();
        break;
    }
  }

  readonly #leave = (): void => this.#post({ type: 'gone' });

  #post(message: Message): void {
    this.#channel.postMessage(message);
  }
}
