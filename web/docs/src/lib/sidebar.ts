import type { RouteId } from '$app/types';

import type { DocsAddress } from './addresses';

export type ApiAddress = `/packages/${string}/api` | `/packages/${string}/api/${string}`;

/** A row that opens a page: a Markdown page of `docs/` by its address, titled by its first heading, or any page with
 * its label. A page of this app always gives its label. */
export type SidebarPage =
  | DocsAddress
  | {
      route: DocsAddress | ApiAddress | Exclude<RouteId, '/[...path]'>;
      label: string;
      accessibleLabel?: string;
      shortcut?: boolean;
    };

/** Adjacent links at the same indentation. Whitespace separates groups. */
export interface SidebarPageGroup {
  pages: readonly SidebarPage[];
  /** The first page introduces the remaining links in the group. */
  overviewFirst?: boolean;
}

export type SidebarItem = SidebarPage | SidebarPageGroup;

export interface SidebarSection {
  label: string;
  items: readonly SidebarItem[];
}

/** The pages and sections shown together in one sidebar. */
export interface SidebarView {
  label: string;
  items: readonly (SidebarPage | SidebarSection)[];
}

export const PACKAGE_SECTIONS = [
  {
    label: 'Python packages',
    pages: [
      '/packages/vxl',
      '/packages/vxl-core',
      '/packages/vxl-spim',
      '/packages/vxl-drivers',
      '/packages/rigup',
      '/packages/ome-zarr-writer',
      '/packages/vxlib'
    ]
  },
  { label: 'Web packages', pages: ['/packages/voxel-kit'] }
] as const;

export const KIT_GUIDE: SidebarView = {
  label: 'UI kit',
  items: [
    {
      label: 'Foundations',
      items: [
        { route: '/packages/voxel-kit/color', label: 'Color' },
        { route: '/packages/voxel-kit/type', label: 'Type' },
        { route: '/packages/voxel-kit/surfaces', label: 'Surfaces' },
        { route: '/packages/voxel-kit/icons', label: 'Icons' },
        { route: '/packages/voxel-kit/data', label: 'Data' }
      ]
    },
    {
      label: 'Controls',
      items: [
        { route: '/packages/voxel-kit/buttons', label: 'Buttons' },
        { route: '/packages/voxel-kit/text', label: 'Text' },
        { route: '/packages/voxel-kit/numbers', label: 'Numbers' },
        { route: '/packages/voxel-kit/choices', label: 'Choices' },
        { route: '/packages/voxel-kit/controls', label: 'All controls' },
        { route: '/packages/voxel-kit/forms', label: 'Forms' }
      ]
    },
    {
      label: 'Feedback',
      items: [
        { route: '/packages/voxel-kit/status', label: 'Status' },
        { route: '/packages/voxel-kit/overlays', label: 'Overlays' }
      ]
    },
    {
      label: 'Layout',
      items: [
        { route: '/packages/voxel-kit/sections', label: 'Sections' },
        { route: '/packages/voxel-kit/lists', label: 'Lists' },
        { route: '/packages/voxel-kit/patterns', label: 'Patterns' },
        { route: '/packages/voxel-kit/panes', label: 'Panes' }
      ]
    }
  ]
};

/** The docs sidebar. */
export function mainSidebar(titles: ReadonlyMap<string, string>, guideStart?: SidebarPage): SidebarView {
  const packageSections = PACKAGE_SECTIONS.map(({ label, pages }) => ({
    label,
    items: pages
      .filter((route) => titles.has(route))
      .map((route): SidebarPageGroup => {
        const prefix = `${route}/`;
        const api = `${route}/api` as const;
        const chapters = [...titles.keys()]
          .filter((path) => path.startsWith(prefix) && path !== api && !path.startsWith(`${api}/`))
          .sort() as DocsAddress[];
        const rows: SidebarPage[] = [route, ...chapters];
        if (route === '/packages/voxel-kit' && guideStart) rows.push(guideStart);
        if (titles.has(api))
          rows.push({
            route: api,
            label: 'API',
            accessibleLabel: `${titles.get(route)} API reference`,
            shortcut: true
          });
        return { pages: rows, overviewFirst: true };
      })
  }));
  return {
    label: 'Docs',
    items: [
      {
        label: 'Overview',
        items: [{ route: '/', label: 'Why Voxel' }, '/overview/first-run', '/overview/concepts']
      },
      { label: 'Usage', items: ['/usage/run-history-and-data'] },
      {
        label: 'Configuration',
        items: [
          '/configuration/install-a-station',
          '/configuration/create-an-instrument',
          '/configuration/instrument-files',
          '/configuration/devices-and-nodes'
        ]
      },
      {
        label: 'Development',
        items: [
          '/development/architecture',
          '/development/instrument',
          '/development/design-notes',
          '/development/write-a-driver',
          '/development/contributing'
        ]
      },
      ...packageSections,
      {
        label: 'Reference',
        items: [
          '/reference/cli',
          {
            pages: [
              '/reference/config-files',
              '/reference/config-files/voxel',
              '/reference/config-files/rig',
              '/reference/config-files/state'
            ],
            overviewFirst: true
          },
          '/reference/problem-codes',
          '/reference/changelog'
        ]
      }
    ]
  };
}
