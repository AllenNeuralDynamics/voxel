import { error } from '@sveltejs/kit';

import { ApiError, queryClient } from '$lib/api/client';
import { queries } from '$lib/api/queries';

import type { LayoutLoad } from './$types';

// Only an unknown station is a route error. The workspace handles lost connections.
export const load: LayoutLoad = async ({ params, fetch }) => {
  try {
    await queryClient.query(queries.station(params.stationId, fetch));
  } catch (cause) {
    if (cause instanceof ApiError && cause.status === 404) {
      error(404, {
        heading: 'Station not found',
        message: `This Hub has no station with the ID “${params.stationId}”.`
      });
    }
  }
};
