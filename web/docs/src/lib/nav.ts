import written from 'virtual:docs-pages';

import type { Pathname } from '$app/types';
import { PrefGroup } from '@voxel/kit/pref';

import { SIDEBAR, type SidebarGroup, type SidebarPage, type SidebarSection, type SidebarView } from './sidebar';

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
  group?: SidebarGroup;
  previous?: DocsPage;
  next?: DocsPage;
}

/** A folder of the address tree: its label, and the pages and folders right inside it. */
export interface DocsFolder {
  label: string;
  entries: readonly DocsPage[];
}

/** The written pages whose file says `state: draft`. A built site leaves them out; `vp dev` shows them unless the
 * Drafts setting hides them. */
export const DRAFTS: ReadonlySet<string> = new Set(
  Object.entries(written).flatMap(([route, page]) => (page.draft ? [route] : []))
);

/** The sidebar and the address tree, with the drafts in `ALL` and without them in `PUBLISHED`. `current` follows the
 * Drafts setting, which only `vp dev` offers. */
export class DocsNav {
  static readonly DRAFTS_SHOWN = new PrefGroup('docs').pref<boolean>('drafts-shown', true);
  static readonly ALL = new DocsNav(true);
  static readonly PUBLISHED = new DocsNav(false);

  static get current(): DocsNav {
    return import.meta.env.DEV && DocsNav.DRAFTS_SHOWN.get() ? DocsNav.ALL : DocsNav.PUBLISHED;
  }

  /** Each listed page by its address. */
  readonly places: ReadonlyMap<string, DocsPlace>;
  /** The view that opens each inner view. */
  readonly parents: ReadonlyMap<SidebarView, SidebarView>;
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
    const parents = new Map<SidebarView, SidebarView>();
    /** Each heading, with the addresses of the pages under it. */
    const headed: [string, string[]][] = [];
    const walk = (view: SidebarView): void => {
      const order: DocsPlace[] = [];
      const add = (item: SidebarPage, section?: SidebarSection, group?: SidebarGroup): void => {
        const page = this.page(item);
        if (!page) return;
        if (places.has(page.route)) return warn(`${page.route} is listed more than once`);
        const place = { page, view, section, group };
        places.set(page.route, place);
        order.push(place);
      };
      for (const item of view.items) {
        if (typeof item === 'string' || 'route' in item) {
          add(item);
          continue;
        }
        headed.push([item.label, DocsNav.#routes(item)]);
        for (const inner of item.items) {
          if (typeof inner === 'string' || 'route' in inner) add(inner, item);
          else if ('pages' in inner) {
            headed.push([inner.label, DocsNav.#routes(inner)]);
            for (const page of inner.pages) add(page, item, inner);
          } else {
            headed.push([inner.label, DocsNav.#routes(inner)]);
            parents.set(inner, view);
            walk(inner);
          }
        }
      }
      order.forEach((place, index) => {
        place.previous = order[index - 1]?.page;
        place.next = order[index + 1]?.page;
      });
    };
    walk(SIDEBAR);
    this.places = places;
    this.parents = parents;

    const routes = [...new Set([...places.keys(), ...this.#titles.keys()])];
    const headings = new Map<string, string>();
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
  page(item: SidebarPage): DocsPage | undefined {
    const route = typeof item === 'string' ? item : item.route;
    const title = this.#titles.get(route);
    if (route in written && title === undefined) return undefined;
    return { label: typeof item === 'string' ? (title ?? route) : item.label, route: route as Pathname };
  }

  /** The first page of a view, section, or group that shows, which a row for it opens. */
  start(item: SidebarView | SidebarSection | SidebarGroup): DocsPage | undefined {
    for (const inner of 'pages' in item ? item.pages : item.items) {
      const page = typeof inner === 'string' || 'route' in inner ? this.page(inner) : this.start(inner);
      if (page) return page;
    }
    return undefined;
  }

  /** The addresses of every page under a heading, inner views included. */
  static #routes(item: SidebarView | SidebarSection | SidebarGroup): string[] {
    return ('pages' in item ? item.pages : item.items).flatMap((inner) =>
      typeof inner === 'string' ? [inner] : 'route' in inner ? [inner.route] : DocsNav.#routes(inner)
    );
  }
}
