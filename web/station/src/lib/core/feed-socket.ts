/**
 * The 2 feed sockets of 1 station, and what a feed's close means. The state client and the frame worker share it, so
 * a window reads both feeds the same way on any server.
 */

export type Feed = 'state' | 'frames';

/** Close code of a reader over the server's cap (1013, "Try Again Later"). */
export const CAP_REACHED = 1013;
/** Close code when the station does not answer (1012): the server has no feed to give. */
export const FEED_CLOSED = 1012;

export const CAP_REACHED_MESSAGE = 'Cap reached. Use a window that is already open.';

/** Why a feed socket closed, when the server said: `null` for any other close, such as a lost network. */
export type FeedCloseCause = 'cap-reached' | 'station-offline';

/** The WebSocket address of a station's feed, on the server that served this page. */
export function feedSocketUrl(stationId: string, feed: Feed): string {
  return new URL(`/api/stations/${stationId}/feed/${feed}`, location.origin).toString().replace(/^http/, 'ws');
}

export function feedCloseCause(event: CloseEvent): FeedCloseCause | null {
  if (event.code === CAP_REACHED) return 'cap-reached';
  if (event.code === FEED_CLOSED) return 'station-offline';
  return null;
}
