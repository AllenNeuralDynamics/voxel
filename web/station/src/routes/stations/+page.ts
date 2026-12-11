import { redirect } from '@sveltejs/kit';

import type { PageLoad } from './$types';

// The root page opens the server's station, or lists them when there are more.
export const load: PageLoad = () => redirect(307, '/');
