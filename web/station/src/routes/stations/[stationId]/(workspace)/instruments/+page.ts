import { redirect } from '@sveltejs/kit';

import type { PageLoad } from './$types';

// The station page opens the instrument in use, or the first one.
export const load: PageLoad = ({ params }) => redirect(307, `/stations/${params.stationId}`);
