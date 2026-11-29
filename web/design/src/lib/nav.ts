/** The pages, in named groups. Each part has 1 home page. Lab holds open design questions, and a group with no pages
 * does not show. */
export const OVERVIEW = '/';

export const GROUPS = [
  {
    label: 'Foundations',
    pages: [
      { label: 'Color', route: OVERVIEW },
      { label: 'Type', route: '/type' },
      { label: 'Surfaces', route: '/surfaces' },
      { label: 'Icons', route: '/icons' },
      { label: 'Data', route: '/data' }
    ]
  },
  {
    label: 'Controls',
    pages: [
      { label: 'Buttons', route: '/buttons' },
      { label: 'Text', route: '/text' },
      { label: 'Numbers', route: '/numbers' },
      { label: 'Choices', route: '/choices' },
      { label: 'All controls', route: '/controls' },
      { label: 'Forms', route: '/forms' }
    ]
  },
  {
    label: 'Feedback',
    pages: [
      { label: 'Status', route: '/status' },
      { label: 'Overlays', route: '/overlays' }
    ]
  },
  {
    label: 'Layout',
    pages: [
      { label: 'Sections', route: '/sections' },
      { label: 'Lists', route: '/lists' },
      { label: 'Patterns', route: '/patterns' },
      { label: 'Panes', route: '/panes' }
    ]
  },
  { label: 'Lab', pages: [] }
] as const;

export type DocsPage = (typeof GROUPS)[number]['pages'][number];

export const PAGES: readonly DocsPage[] = GROUPS.flatMap<DocsPage>((group) => group.pages);
