import { error } from '@sveltejs/kit';

import { DocsNav } from '$lib/nav';

import type { PageLoad } from './$types';

interface MarkdownPage {
  title: string;
  html: string;
  headings: { depth: number; id: string; text: string }[];
}

/** Each file of the repository's `docs/`, then of this app's `.generated/`, by its folder, made into its title and
 * HTML at build time; see `vite.config.ts`. A built site's drafts are `null`. */
const ROOTS = [
  {
    root: '../../../../../docs/',
    files: import.meta.glob<MarkdownPage | null>('../../../../../docs/**/*.md', { import: 'default' })
  },
  {
    root: '../../../.generated/',
    files: import.meta.glob<MarkdownPage | null>('../../../.generated/**/*.md', { import: 'default' })
  }
];

/** A page of `docs/` or `.generated/`. A folder always has a page: its `index.md` if there is one, then the list of
 * its pages. */
export const load: PageLoad = async ({ params }) => {
  const path = params.path.replace(/\/$/, '');
  const route = `/${path}`;
  const folder = DocsNav.current.folders.get(route);
  const file = ROOTS.map(
    ({ root, files }) => files[`${root}${path}.md`] ?? files[`${root}${path ? `${path}/` : ''}index.md`]
  ).find(Boolean);
  const written = await file?.();
  if (written) return written;
  if (folder) return { title: folder.label, html: '', headings: [] };
  error(404, `No page at ${route}`);
};
