import { notFound } from '$lib/core/stations';

import type { LayoutLoad } from './$types';

// An instrument that the station does not have gets the error page. A station that does not answer is left to the
// page, which shows it as offline.
export const load: LayoutLoad = async ({ params, fetch }) => {
  let names: string[];
  try {
    const answer = await fetch(`/api/stations/${params.stationId}/instruments`);
    if (!answer.ok) return;
    names = Object.keys((await answer.json()) as Record<string, unknown>).sort();
  } catch {
    return;
  }
  if (!names.includes(params.instrument)) {
    notFound(
      'instrument',
      names.map((name) => ({ label: name, href: `/stations/${params.stationId}/instruments/${name}` }))
    );
  }
};
