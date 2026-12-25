import { redirect } from '@sveltejs/kit';

import { Prefs } from '$lib/ui/prefs';

import type { PageLoad } from './$types';
import { samplePlaceHref, SAMPLES } from './navigation';

// Resolve a bare visit before the directory can select its first result.
export const load: PageLoad = ({ url }) => {
  if (url.search) return;
  const saved = samplePlaceHref(Prefs.hubPlaces.get()[SAMPLES.preferenceKey]);
  if (saved.startsWith(SAMPLES.base + '/')) redirect(307, saved);
};
