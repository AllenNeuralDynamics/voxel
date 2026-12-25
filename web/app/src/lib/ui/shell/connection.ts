import type { Feed } from '$lib/api/feed/feed.svelte';
import type { LiveWorkerEvent } from '$lib/api/feed/frames';

const LIMIT = 'Connection limit reached';
const LIMIT_HINT = 'Use a window that is already open.';

export function streamError(error: Extract<LiveWorkerEvent, { type: 'error' | 'cap-reached' }> | undefined) {
  return error?.type === 'cap-reached' ? LIMIT + '. ' + LIMIT_HINT : error?.message;
}

/** The tab title, rail and status bar all describe the same feed. */
export interface ConnectionView {
  tone: 'ok' | 'retry' | 'off';
  words: string;
  why: string | null;
  prefix: string;
}

export function describeConnection(feed: Feed, of: 'station' | 'hub'): ConnectionView {
  const effect = of === 'station' ? 'Station controls are limited until it reconnects.' : 'Data may be out of date.';
  const down = (words: string, why = effect): ConnectionView => ({
    tone: 'off',
    words,
    why,
    prefix: 'No connection – '
  });
  switch (feed.state) {
    case 'idle':
    case 'connecting':
      return { tone: 'ok', words: `Connecting to the ${of}…`, why: null, prefix: '' };
    case 'connected':
      return { tone: 'ok', words: `Connected to the ${of}`, why: null, prefix: '' };
    case 'reconnecting':
      return { tone: 'retry', words: 'Reconnecting…', why: effect, prefix: 'Reconnecting – ' };
    case 'offline':
      return down(of === 'station' ? 'Station disconnected' : 'Hub disconnected');
    case 'server-down':
      return down('Server unavailable');
    case 'cap-reached':
      return down(LIMIT, LIMIT_HINT);
  }
}
