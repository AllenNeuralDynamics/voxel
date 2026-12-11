import { error } from '@sveltejs/kit';

/** A station as `GET /api/stations` lists it: every server answers the same form. */
export interface ListedStation {
  id: string;
  name: string;
  online: boolean;
}

/** The stations of the server that served this page. Throws when the server does not answer. */
export async function listStations(fetcher: typeof fetch = fetch): Promise<ListedStation[]> {
  const answer = await fetcher('/api/stations');
  if (!answer.ok) throw new Error(`HTTP ${answer.status}`);
  return ((await answer.json()) as { items: ListedStation[] }).items;
}

/** Stop with a 404 for a name in the address that does not exist, offering each name that does. */
export function notFound(kind: 'station' | 'instrument', found: { label: string; href: string }[]): never {
  error(404, {
    message: `${kind === 'station' ? 'Station' : 'Instrument'} not found`,
    links: found
  });
}
