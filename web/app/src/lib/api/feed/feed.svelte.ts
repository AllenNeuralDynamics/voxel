import type { Api, Unsub } from '$lib/api/client';

import { feedCloseCause } from './socket';
import { Topics } from './topics.svelte';

/** Offline means the feed is unavailable but the server answers. Every failure state keeps retrying. */
export type ConnectionState =
  | 'idle'
  | 'connecting'
  | 'connected'
  | 'reconnecting'
  | 'offline'
  | 'cap-reached'
  | 'server-down';

/** 1 feed message: changed topics with their new values; `null` removes a topic. The state feed sends
 * `FeedMessage<unknown>` as JSON; the frames feed sends its own as VXFP packets (see `LivePacket`). */
export interface FeedMessage<T> {
  cursor: { stream_id: string; seq: number };
  sent_at_unix_us: number;
  /** Every topic is present; the reader starts over from this message. */
  full: boolean;
  topics: Record<string, T | null>;
}

const FIRST_DELAY_MS = 500;
const LONGEST_DELAY_MS = 5000;

/**
 * 1 state feed, of a station or of the hub: its socket at `url`, which comes back after each drop, and the topics that
 * it sends. Closed, it holds no topics, so nothing old shows as live.
 */
export class Feed {
  state = $state<ConnectionState>('idle');
  /** When the feed last connected or dropped, in milliseconds since 1970. */
  since = $state(Date.now());
  reconnectAttempts = $state(0);
  /** A station's names start with `stations.<id>.`. A full message, as after a reconnect, replaces all values. */
  readonly topics = new Topics();

  readonly #api: Api;
  readonly #url: string;
  readonly #openHandlers = new Set<() => void>();
  #socket: WebSocket | null = null;
  #wanted = false;
  #delay = FIRST_DELAY_MS;
  #timer: number | null = null;

  constructor(api: Api, url: string) {
    this.#api = api;
    this.#url = url;
  }

  /** Read the feed, and keep reading it after each drop until `close`. It reads no state, so an effect can call it. */
  open(): void {
    this.#wanted = true;
    this.state = 'connecting';
    this.#connect();
  }

  /** Stop reading, and forget every topic. */
  close(): void {
    this.#wanted = false;
    this.#clearTimer();
    this.#dropSocket();
    this.topics.clear();
    this.state = 'idle';
    this.reconnectAttempts = 0;
    this.#delay = FIRST_DELAY_MS;
  }

  /** Retries at once and resets the backoff. */
  retry(): void {
    if (!this.#wanted) return;
    this.reconnectAttempts = 0;
    this.#delay = FIRST_DELAY_MS;
    this.#clearTimer();
    this.#connect();
  }

  /** Called each time the socket opens, the first time and after each drop. */
  onOpen(callback: () => void): Unsub {
    this.#openHandlers.add(callback);
    return () => this.#openHandlers.delete(callback);
  }

  #connect(): void {
    this.#dropSocket();
    const socket = new WebSocket(this.#url);
    this.#socket = socket;
    socket.onopen = () => {
      this.state = 'connected';
      this.since = Date.now();
      this.reconnectAttempts = 0;
      this.#delay = FIRST_DELAY_MS;
      for (const callback of this.#openHandlers) callback();
    };
    socket.onmessage = (event) => this.topics.apply(JSON.parse(event.data as string) as FeedMessage<unknown>);
    socket.onclose = (event) => {
      if (this.#socket === socket) this.#socket = null;
      if (this.#wanted) void this.#reconnectLater(event);
    };
  }

  /** After the first retry, probe the server if the socket close didn't explain the failure. */
  async #reconnectLater(event: CloseEvent): Promise<void> {
    const cause = feedCloseCause(event);
    if (cause) this.state = cause;
    else if (this.reconnectAttempts === 0) this.state = 'reconnecting';
    else {
      const answers = await this.#api.answers();
      // A manual retry can open a new socket while the probe is pending.
      if (!this.#wanted || this.#socket) return;
      this.state = answers ? 'offline' : 'server-down';
    }
    if (this.reconnectAttempts === 0) this.since = Date.now();
    this.reconnectAttempts++;
    const delay = this.#delay;
    this.#delay = Math.min(this.#delay * 2, LONGEST_DELAY_MS);
    this.#clearTimer();
    this.#timer = window.setTimeout(() => this.#connect(), delay);
  }

  #clearTimer(): void {
    if (this.#timer !== null) clearTimeout(this.#timer);
    this.#timer = null;
  }

  #dropSocket(): void {
    const socket = this.#socket;
    if (!socket) return;
    socket.onopen = socket.onmessage = socket.onclose = null;
    if (socket.readyState === WebSocket.OPEN || socket.readyState === WebSocket.CONNECTING) socket.close();
    this.#socket = null;
  }
}
