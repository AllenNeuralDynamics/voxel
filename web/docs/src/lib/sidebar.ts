import type { RouteId } from '$app/types';

import type { DocsAddress } from './docs-addresses';

/** A row that opens a page: a Markdown page of `docs/` by its address, titled by its first heading, or any page with
 * its label. A page of this app always gives its label. */
export type SidebarPage = DocsAddress | { route: DocsAddress | Exclude<RouteId, '/[...path]'>; label: string };

/** A small heading over some pages of a section. It only labels them: their addresses stay where their files are. */
export interface SidebarGroup {
  label: string;
  pages: readonly SidebarPage[];
}

/** A heading of a view, over its pages, groups, and rows that open an inner view. */
export interface SidebarSection {
  label: string;
  items: readonly (SidebarPage | SidebarGroup | SidebarView)[];
}

/** One whole sidebar. An inner view replaces the sidebar of the view that opens it, with a button back. */
export interface SidebarView {
  label: string;
  items: readonly (SidebarPage | SidebarSection)[];
}

const PACKAGES: readonly SidebarView[] = (
  ['vxl', 'vxl-instruments', 'vxl-drivers', 'rigup', 'ome-zarr-writer', 'vxlib'] as const
).map((name) => ({
  label: name,
  items: [
    { route: `/packages/${name}` as const, label: 'Overview' },
    { route: `/packages/${name}/api` as const, label: 'API' }
  ]
}));

const KIT: SidebarView = {
  label: '@voxel/kit',
  items: [
    { route: '/packages/voxel-kit', label: 'Overview' },
    { route: '/packages/voxel-kit/api', label: 'API' },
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
export const SIDEBAR: SidebarView = {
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
        '/development/design-notes',
        '/development/write-a-driver',
        '/development/contributing'
      ]
    },
    { label: 'Packages', items: [...PACKAGES, KIT] },
    {
      label: 'Reference',
      items: ['/reference/cli', '/reference/configuration-fields', '/reference/problem-codes', '/reference/changelog']
    }
  ]
};
