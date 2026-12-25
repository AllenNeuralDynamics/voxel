import { redirect } from '@sveltejs/kit';

import type { PageLoad } from './$types';

// The Hub home page lists the stations.
export const load: PageLoad = () => redirect(307, '/');
