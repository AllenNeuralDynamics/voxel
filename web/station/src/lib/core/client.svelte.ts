import { SvelteSet } from 'svelte/reactivity';

import type { Issue } from '@voxel/kit/failures';

import { feedCloseCause, feedSocketUrl } from './feed-socket';
import { Operator } from './operator.svelte';
import { Topics } from './topics.svelte';

/**
 * `station-offline`: the server answers but the station does not. `cap-reached`: the server has as many windows as it
 * takes. Every failure state keeps retrying.
 */
export type ConnectionState =
  | 'idle'
  | 'connecting'
  | 'connected'
  | 'reconnecting'
  | 'station-offline'
  | 'cap-reached'
  | 'server-down';
export type Unsub = () => void;
export type HttpMethod = 'GET' | 'POST' | 'PATCH' | 'DELETE';

/** 1 feed message: changed topics with their new values; `null` removes a topic. The state feed sends
 * `FeedMessage<unknown>` as JSON; the frames feed sends its own as VXFP packets (see `LivePacket`). */
export interface FeedMessage<T> {
  cursor: { stream_id: string; seq: number };
  sent_at_unix_us: number;
  /** Every topic is present; the reader starts over from this message. */
  full: boolean;
  topics: Record<string, T | null>;
}

/** `status` is 0 when the station did not answer. */
export interface RequestRecord {
  method: HttpMethod;
  path: string;
  body: unknown;
  sentAt: number;
  ms: number;
  status: number;
  error: string | null;
}

export interface ClientOptions {
  initialReconnectDelayMs?: number;
  maxReconnectDelayMs?: number;
}

const REQUESTS_KEPT = 200;

const DEFAULT_OPTIONS: Required<ClientOptions> = {
  initialReconnectDelayMs: 500,
  maxReconnectDelayMs: 5000
};

/**
 * The answer to a request that failed (RFC 9457). `errors` holds its issues, each with its code; `detail` is their
 * messages joined, for a person who reads the answer itself. The status says the kind of failure: 404 not found, 409
 * busy or not ready, 412 stale, 422 rejected, 500 a program error, 502 station offline, 503 records unreadable.
 */
export interface ProblemDetails {
  type: string;
  title: string;
  status: number;
  detail: string;
  instance: string;
  errors: Issue[];
}

/**
 * A non-2xx response, or no answer (`status` 0). `problem` is the answer's problem details, null without an answer or
 * for a body that is not one.
 */
export class ApiError extends Error {
  constructor(
    readonly status: number,
    readonly problem: ProblemDetails | null,
    message: string,
    readonly method: HttpMethod,
    readonly path: string
  ) {
    super(message);
    this.name = 'ApiError';
  }
}

/**
 * The problem details in a failed answer's body, or null for a body that is not one. The server leaves out an issue's
 * `detail` when it has none, so each issue gets `null` there.
 */
function parseProblem(body: unknown): ProblemDetails | null {
  const problem = body as ProblemDetails | null;
  if (typeof problem?.title !== 'string' || typeof problem.status !== 'number' || !Array.isArray(problem.errors)) {
    return null;
  }
  return { ...problem, errors: problem.errors.map((issue) => ({ ...issue, detail: issue.detail ?? null })) };
}

export class Client {
  state = $state<ConnectionState>('idle');
  reconnectAttempts = $state(0);
  isConnected = $derived(this.state === 'connected');
  /** A full message after a reconnect replaces all values. */
  readonly topics = new Topics();
  requests = $state.raw<RequestRecord[]>([]);

  #socket: WebSocket | null = null;
  #stationId = '';
  #openHandlers = new SvelteSet<() => void>();
  #successHandlers = new SvelteSet<(method: HttpMethod, path: string) => void>();
  #shouldReconnect = false;
  #initialReconnectDelay: number;
  #reconnectDelay: number;
  #reconnectTimer: number | null = null;
  #maxReconnectDelay: number;

  constructor(options: ClientOptions = {}) {
    const resolved = { ...DEFAULT_OPTIONS, ...options };
    this.#initialReconnectDelay = resolved.initialReconnectDelayMs;
    this.#reconnectDelay = resolved.initialReconnectDelayMs;
    this.#maxReconnectDelay = resolved.maxReconnectDelayMs;
  }

  /** Reads the state feed of station `stationId`. */
  connect(stationId: string): void {
    this.#stationId = stationId;
    this.#shouldReconnect = true;
    if (this.state === 'idle') this.state = 'connecting';
    this.#cleanupSocket();
    const socket = new WebSocket(feedSocketUrl(stationId, 'state'));
    this.#socket = socket;
    socket.onopen = () => {
      this.state = 'connected';
      this.reconnectAttempts = 0;
      this.#reconnectDelay = this.#initialReconnectDelay;
      for (const callback of this.#openHandlers) callback();
    };
    socket.onmessage = (event) => {
      this.topics.apply(JSON.parse(event.data as string) as FeedMessage<unknown>);
    };
    socket.onclose = (event) => {
      if (this.#socket === socket) this.#socket = null;
      if (this.#shouldReconnect) void this.#scheduleReconnect(event);
      else this.state = 'idle';
    };
  }

  disconnect(): void {
    this.#shouldReconnect = false;
    this.#clearReconnectTimer();
    this.#cleanupSocket();
    this.state = 'idle';
  }

  /** Retries at once and resets the backoff. */
  retry(): void {
    this.reconnectAttempts = 0;
    this.#reconnectDelay = this.#initialReconnectDelay;
    this.#clearReconnectTimer();
    this.connect(this.#stationId);
  }

  onOpen(callback: () => void): Unsub {
    this.#openHandlers.add(callback);
    return () => this.#openHandlers.delete(callback);
  }

  /** Called after each request that the station answered without an error. */
  onSuccess(callback: (method: HttpMethod, path: string) => void): Unsub {
    this.#successHandlers.add(callback);
    return () => this.#successHandlers.delete(callback);
  }

  get<T>(path: string): Promise<T> {
    return this.#fetch<T>('GET', path);
  }

  post<T = void>(path: string, body?: unknown): Promise<T> {
    return this.#fetch<T>('POST', path, body);
  }

  patch<T = void>(path: string, body?: unknown): Promise<T> {
    return this.#fetch<T>('PATCH', path, body);
  }

  del<T = void>(path: string): Promise<T> {
    return this.#fetch<T>('DELETE', path);
  }

  async #fetch<T>(method: HttpMethod, path: string, body?: unknown): Promise<T> {
    const sentAt = Date.now();
    const started = performance.now();
    const record = (status: number, error: string | null) => {
      const entry = { method, path, body, sentAt, ms: performance.now() - started, status, error };
      this.requests = [...this.requests.slice(1 - REQUESTS_KEPT), entry];
    };
    try {
      const { status, value } = await this.#send<T>(method, path, body);
      record(status, null);
      for (const callback of this.#successHandlers) callback(method, path);
      return value;
    } catch (error) {
      if (error instanceof ApiError) record(error.status, error.message);
      else record(0, String(error));
      throw error;
    }
  }

  async #send<T>(method: HttpMethod, path: string, body?: unknown): Promise<{ status: number; value: T }> {
    // The person who uses the station; without them, the station records its computer's user. The name lets a
    // station that does not know the person yet add them, percent-encoded as headers need.
    const headers: Record<string, string> = Operator.id
      ? { 'Vxl-Operator': Operator.id, 'Vxl-Operator-Name': encodeURIComponent(Operator.name) }
      : {};
    const init: RequestInit = { method, headers };
    if (body !== undefined) {
      headers['Content-Type'] = method === 'PATCH' ? 'application/merge-patch+json' : 'application/json';
      init.body = JSON.stringify(body);
    }
    let response: Response;
    try {
      response = await fetch(`/api${path}`, init);
    } catch {
      throw new ApiError(0, null, 'The station did not answer.', method, path);
    }
    if (!response.ok) throw await this.#toError(response, method, path);
    const text = response.status === 204 ? '' : await response.text();
    return { status: response.status, value: (text ? JSON.parse(text) : undefined) as T };
  }

  /** Failures arrive as problem details (RFC 9457). An answer that is not one keeps the status line as its message. */
  async #toError(response: Response, method: HttpMethod, path: string): Promise<ApiError> {
    let problem: ProblemDetails | null = null;
    try {
      problem = parseProblem(await response.json());
    } catch {
      // An answer that is not JSON has no problem details.
    }
    const message = problem?.detail || problem?.title || `HTTP ${response.status}`;
    return new ApiError(response.status, problem, message, method, path);
  }

  /**
   * The server names its own closes (cap reached, station offline). For any other close, `GET /api` tells the server
   * apart from the station: it answers while only the station is down. The first retry comes soon and shows as
   * reconnecting; later ones back off.
   */
  async #scheduleReconnect(event: CloseEvent): Promise<void> {
    const cause = feedCloseCause(event);
    if (cause) this.state = cause;
    else if (this.reconnectAttempts === 0) this.state = 'reconnecting';
    else this.state = (await this.#serverAnswers()) ? 'station-offline' : 'server-down';
    this.reconnectAttempts++;
    const delay = Math.min(this.#reconnectDelay, this.#maxReconnectDelay);
    this.#reconnectDelay = Math.min(this.#reconnectDelay * 2, this.#maxReconnectDelay);
    this.#clearReconnectTimer();
    this.#reconnectTimer = window.setTimeout(() => this.connect(this.#stationId), delay);
  }

  async #serverAnswers(): Promise<boolean> {
    try {
      return (await fetch('/api')).ok;
    } catch {
      return false;
    }
  }

  #clearReconnectTimer(): void {
    if (this.#reconnectTimer !== null) {
      clearTimeout(this.#reconnectTimer);
      this.#reconnectTimer = null;
    }
  }

  #cleanupSocket(): void {
    const socket = this.#socket;
    if (!socket) return;
    socket.onopen = null;
    socket.onmessage = null;
    socket.onclose = null;
    if (socket.readyState === WebSocket.OPEN || socket.readyState === WebSocket.CONNECTING) socket.close();
    this.#socket = null;
  }
}
