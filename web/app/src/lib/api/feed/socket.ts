/**
 * The feed sockets: the 2 of each station and the hub's 1, and what a feed's close means. The state client and the
 * frame worker share it, so a window reads every feed the same way on any server.
 */

export type FeedSocket = 'state' | 'frames';

/** Close code of a reader over the server's cap (1013, "Try Again Later"). */
export const CAP_REACHED = 1013;
/** The server cannot supply the requested feed (1012). */
export const FEED_CLOSED = 1012;

/** Why a feed socket closed, when the server said: `null` for any other close, such as a lost network. */
export type FeedCloseCause = 'cap-reached' | 'offline';

/** The WebSocket address of a station's feed, on the server that served this page. */
export function feedSocketUrl(stationId: string, feed: FeedSocket): string {
  return socketUrl(`/api/stations/${stationId}/feed/${feed}`);
}

/** The WebSocket address of the hub's feed, on the server that served this page. It has only state. */
export function hubFeedUrl(): string {
  return socketUrl('/api/feed/state');
}

function socketUrl(path: string): string {
  return new URL(path, location.origin).toString().replace(/^http/, 'ws');
}

export function feedCloseCause(event: CloseEvent): FeedCloseCause | null {
  if (event.code === CAP_REACHED) return 'cap-reached';
  if (event.code === FEED_CLOSED) return 'offline';
  return null;
}
