import written from 'virtual:docs-pages';

import type { Pathname } from '$app/types';
import { PrefGroup } from '@voxel/kit/pref';

import {
  mainSidebar,
  KIT_GUIDE,
  PACKAGE_SECTIONS,
  type ApiAddress,
  type SidebarPageGroup,
  type SidebarPage,
  type SidebarSection,
  type SidebarView
} from './sidebar';

/** A page as a row or link shows it. */
export interface DocsPage {
  label: string;
  route: Pathname;
}

/** Where a page sits in the sidebar, and the pages before and after it in its view. */
export interface DocsPlace {
  page: DocsPage;
  view: SidebarView;
  section?: SidebarSection;
  previous?: DocsPage;
  next?: DocsPage;
}

/** A folder of the address tree: its label, and the pages and folders right inside it. */
export interface DocsFolder {
  label: string;
  entries: readonly DocsPage[];
}

/** The written pages whose file says `state: draft`. Every site has them; the Drafts setting decides whether the
 * sidebar and search show them. A link to one always opens it. */
export const DRAFTS: ReadonlySet<string> = new Set(
  Object.entries(written).flatMap(([route, page]) => (page.draft ? [route] : []))
);

/** The sidebar and the address tree, with the drafts in `ALL` and without them in `PUBLISHED`. `current` follows the
 * Drafts setting, a browser preference that is on by default in `vp dev` and off in a built site. */
export class DocsNav {
  static readonly DRAFTS_SHOWN = new PrefGroup('docs').pref<boolean>('drafts-shown', import.meta.env.DEV);
  static readonly ALL = new DocsNav(true);
  static readonly PUBLISHED = new DocsNav(false);

  static get current(): DocsNav {
    return DocsNav.DRAFTS_SHOWN.get() ? DocsNav.ALL : DocsNav.PUBLISHED;
  }

  /** Each listed page by its address. */
  readonly places: ReadonlyMap<string, DocsPlace>;
  readonly sidebar: SidebarView;
  /** The package overview linked from each reference or guide sidebar. */
  readonly overviews = new Map<SidebarView, DocsPage>();
  /** Each folder by its address. Its label is the title of its `index.md`, or else the label of a sidebar heading
   * whose pages all sit in it, or else its name. */
  readonly folders: ReadonlyMap<string, DocsFolder>;
  readonly #titles: ReadonlyMap<string, string>;

  private constructor(drafts: boolean) {
    this.#titles = new Map(
      Object.entries(written).flatMap(([route, page]) => (drafts || !page.draft ? [[route, page.title]] : []))
    );
    const warn = (problem: string): void => {
      if (import.meta.env.DEV && drafts) console.warn(`docs sidebar: ${problem}`);
    };
    const places = new Map<string, DocsPlace>();
    /** Each heading, with the addresses of the pages under it. */
    const headed: [string, string[]][] = [];
    const walk = (view: SidebarView): void => {
      const order: DocsPlace[] = [];
      const add = (item: SidebarPage, section?: SidebarSection): void => {
        if (typeof item !== 'string' && item.shortcut) return;
        const page = this.page(item);
        if (!page) return;
        if (places.has(page.route)) return warn(`${page.route} is listed more than once`);
        const place = { page, view, section };
        places.set(page.route, place);
        order.push(place);
      };
      for (const item of view.items) {
        if (typeof item === 'string' || 'route' in item) {
          add(item);
          continue;
        }
        const pages = item.items.flatMap((entry) =>
          typeof entry !== 'string' && 'pages' in entry ? entry.pages : [entry]
        );
        headed.push([item.label, pages.map((page) => (typeof page === 'string' ? page : page.route))]);
        for (const page of pages) add(page, item);
      }
      order.forEach((place, index) => {
        place.previous = order[index - 1]?.page;
        place.next = order[index + 1]?.page;
      });
    };
    const kit = this.page('/packages/voxel-kit');
    const guideStart = this.start(KIT_GUIDE);
    this.sidebar = mainSidebar(
      this.#titles,
      guideStart && {
        route: guideStart.route,
        label: 'Component guide',
        shortcut: true
      }
    );
    walk(this.sidebar);
    this.places = places;
    if (kit && guideStart) {
      walk(KIT_GUIDE);
      this.overviews.set(KIT_GUIDE, { ...kit, label: `${kit.label} overview` });
    }

    const routes = [...new Set([...places.keys(), ...this.#titles.keys()])];
    const headings = new Map<string, string>([['/packages', 'Packages']]);
    for (const [heading, pages] of headed) {
      const parts = pages.map((route) => route.split('/').filter(Boolean));
      const common = parts[0]?.filter((part, index) => parts.every((other) => other[index] === part)) ?? [];
      const route = `/${common.join('/')}`;
      const isFolder = routes.some((other) => other.startsWith(`${route}/`));
      if (common.length && isFolder && !headings.has(route)) headings.set(route, heading);
    }

    const folders = new Map<string, { label: string; entries: DocsPage[] }>();
    const folderLabel = (route: string): string => {
      const name = route.split('/').at(-1)?.replaceAll('-', ' ') ?? '';
      return this.#titles.get(route) ?? headings.get(route) ?? name.charAt(0).toUpperCase() + name.slice(1);
    };
    for (const route of routes) {
      const parts = route.split('/').filter(Boolean);
      for (let depth = 1; depth < parts.length; depth++) {
        const folder = `/${parts.slice(0, depth).join('/')}`;
        const inside = `/${parts.slice(0, depth + 1).join('/')}`;
        const found =
          folders.get(folder) ?? folders.set(folder, { label: folderLabel(folder), entries: [] }).get(folder)!;
        if (found.entries.some((entry) => entry.route === inside)) continue;
        const page = this.#titles.get(inside) ?? places.get(inside)?.page.label;
        found.entries.push({ label: page ?? folderLabel(inside), route: inside as Pathname });
      }
    }
    this.folders = folders;

    // Each API directory is a sidebar view. A leaf opens with its siblings visible.
    const addFolder = (route: ApiAddress, overview: DocsPage, root: boolean): void => {
      const folder = folders.get(route);
      const index = { route, label: root ? 'API index' : 'Overview' };
      const entries = (folder?.entries ?? [])
        .map(({ route: child }) => ({
          route: child as ApiAddress,
          label: child.slice(route.length + 1)
        }))
        .sort((a, b) => Number(folders.has(b.route)) - Number(folders.has(a.route)) || a.label.localeCompare(b.label));
      const view: SidebarView = { label: folder?.label ?? this.#titles.get(route)!, items: [index, ...entries] };
      this.overviews.set(view, overview);
      places.set(route, { page: index, view });
      for (const page of entries) {
        if (folders.has(page.route)) addFolder(page.route, overview, false);
        else places.set(page.route, { page, view });
      }
    };
    for (const group of PACKAGE_SECTIONS) {
      for (const route of group.pages) {
        const overview = places.get(route)?.page;
        const api = `${route}/api` as const;
        if (!overview || !this.#titles.has(api)) continue;
        addFolder(api, { ...overview, label: `${overview.label} overview` }, true);
      }
    }

    if (import.meta.env.DEV && drafts) {
      const app = Object.keys(import.meta.glob('/src/routes/**/+page.svelte'))
        .map((file) => file.replace(/^\/src\/routes/, '').replace(/\/\+page\.svelte$/, '') || '/')
        .filter((route) => !route.includes('['));
      for (const route of [...this.#titles.keys(), ...app]) {
        if (!places.has(route) && !folders.has(route)) warn(`${route} is in no sidebar view`);
      }
    }
  }

  /** A row of the sidebar as a page, or nothing when it is a written page that is a hidden draft. */
  page(item: SidebarPage): Exclude<SidebarPage, string> | undefined {
    const route = typeof item === 'string' ? item : item.route;
    const title = this.#titles.get(route);
    if (route in written && title === undefined) return undefined;
    return typeof item === 'string' ? { route: item, label: title ?? item } : item;
  }

  /** The first page of a view, section, or group that shows, which a row for it opens. */
  start(item: SidebarView | SidebarSection | SidebarPageGroup): Exclude<SidebarPage, string> | undefined {
    for (const inner of 'pages' in item ? item.pages : item.items) {
      const page = typeof inner === 'string' || 'route' in inner ? this.page(inner) : this.start(inner);
      if (page) return page;
    }
    return undefined;
  }
}
