import { listStations, notFound } from '$lib/core/stations';

import type { LayoutLoad } from './$types';

// A station that this server does not have gets the error page. A server that does not answer is left to the page,
// which shows it and keeps trying.
export const load: LayoutLoad = async ({ params, fetch }) => {
  let stations;
  try {
    stations = await listStations(fetch);
  } catch {
    return;
  }
  if (!stations.some((station) => station.id === params.stationId)) {
    notFound(
      'station',
      stations.map((station) => ({ label: station.name, href: `/stations/${station.id}` }))
    );
  }
};
