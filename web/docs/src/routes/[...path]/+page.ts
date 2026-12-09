import { error } from '@sveltejs/kit';
import loaders from 'virtual:docs-loaders';

import { DocsNav } from '$lib/nav';

import type { PageLoad } from './$types';

export const load: PageLoad = async ({ params }) => {
  const path = params.path.replace(/\/$/, '');
  const route = `/${path}`;
  const folder = DocsNav.current.folders.get(route);
  const written = await loaders[route]?.();
  if (written) return written;
  if (folder) return { title: folder.label, html: '', headings: [] };
  error(404, `No page at ${route}`);
};
