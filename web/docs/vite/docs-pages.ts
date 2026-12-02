import { spawnSync } from 'node:child_process';
import { existsSync, readdirSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname, join, posix, relative } from 'node:path';
import { fileURLToPath } from 'node:url';

import { normalizePath } from 'vite';
import type { Plugin } from 'vite-plus';

import apiPackages from '../api.json';
import { href, prepareMarkdown, renderMarkdown, searchText, type Heading } from './markdown';

/** A written page as search knows it. */
interface SearchEntry {
  route: string;
  title: string;
  headings: Heading[];
  text: string;
  draft: boolean;
}

const CONTENT = normalizePath(fileURLToPath(new URL('../../../docs', import.meta.url))) + '/';
const GENERATED = normalizePath(fileURLToPath(new URL('../.generated', import.meta.url))) + '/';
const ROOTS = [CONTENT, GENERATED];
const REPOSITORY = fileURLToPath(new URL('../../..', import.meta.url));
const SEARCH = 'virtual:docs-search';
const PAGES = 'virtual:docs-pages';
const LOADERS = 'virtual:docs-loaders';
const VIRTUAL = [SEARCH, PAGES, LOADERS];
/** Addresses for the handwritten sidebar. The API sidebar discovers descendants from the generated pages. */
const ADDRESSES = fileURLToPath(new URL('../src/lib/addresses.d.ts', import.meta.url));

const DRAFT_MARK = '---\nstate: draft\n---\n';

function generate(target: 'cli' | 'config' | 'codes' | 'api', packages: Iterable<string> = []) {
  // The CLI, configuration and problem code references import the installed app. Griffe reads package source.
  const env = target === 'api' ? ['--isolated', '--only-group', 'docs'] : ['--quiet'];
  if (target === 'config' || target === 'codes') env.push('--package', 'vxl-instruments');
  return spawnSync('uv', ['run', '--frozen', ...env, 'scripts/generate_docs.py', target, ...packages], {
    cwd: REPOSITORY,
    encoding: 'utf8'
  });
}

/** Maps generated API files into their package and directory indexes to their parent route. */
function pageRoute(path: string): string {
  const file = normalizePath(path).slice(root(path)?.length ?? 0);
  const address = root(path) === GENERATED ? file.replace(/^api\/([^/]+)\//, 'packages/$1/api/') : file;
  return `/${address.replace(/\.md$/, '').replace(/(^|\/)index$/, '')}`;
}

/** The folder of pages that holds `path`: `docs/` or `.generated/`. */
function root(path: string): string | undefined {
  return ROOTS.find((root) => normalizePath(path).startsWith(root));
}

/** The path of every Markdown file in `docs/`, then in `.generated/`. */
function markdownFiles(): string[] {
  return ROOTS.flatMap((root) =>
    existsSync(root)
      ? readdirSync(root, { recursive: true, encoding: 'utf8' })
          .filter((file) => {
            if (!file.endsWith('.md')) return false;
            const [kind, slug] = normalizePath(file).split('/');
            return root !== GENERATED || kind !== 'api' || (slug !== undefined && Object.hasOwn(apiPackages, slug));
          })
          .sort()
          .map((file) => normalizePath(join(root, file)))
      : []
  );
}

/** Writes the type of every page address, when the pages differ from the file's. */
function writeAddresses(): void {
  const routes = [...new Set(markdownFiles().map(pageRoute))]
    .filter((route) => !/^\/packages\/[^/]+\/api\//.test(route))
    .sort();
  const lines = routes.map((route) => `  | '${route}'`);
  const text = `/** Sidebar page addresses, written by the docs pages plugin. */\nexport type DocsAddress =\n${lines.join('\n')};\n`;
  const path = ADDRESSES;
  if (!existsSync(path) || readFileSync(path, 'utf8') !== text) writeFileSync(path, text);
}

/** Publishes Markdown pages, route metadata, and the search index as Vite modules. */
export function docsPages(): Plugin {
  const included = new Set<string>();

  function pageBody(source: string, id: string): string {
    const body = source.replace(/^---\n[\s\S]*?\n---\n/, '');
    if (!id.startsWith(CONTENT)) return body;
    // Includes are relative to the handwritten page. Watch their targets even outside the content roots.
    return body.replace(/^\{\{#include (.+?)\}\}$/gm, (_, path: string) => {
      const file = join(dirname(id), path.trim());
      included.add(file);
      return readFileSync(file, 'utf8').replace(/<!--[\s\S]*?-->\n*/g, '');
    });
  }

  /** What search knows of an API page besides its title and headings: the first sentence of its summary, which is
   * the docstring's first paragraph. Signatures and the rest of the text stay out, so the index stays small. */
  function apiSummary(html: string): string {
    const paragraph = [...html.matchAll(/<p>([\s\S]*?)<\/p>/g)]
      .map((match) => searchText(match[1] ?? ''))
      .find((text) => text && !text.startsWith('Bases:'));
    return paragraph?.split(/(?<=[.!?])\s/)[0] ?? '';
  }

  /** Each link to a `.md` file whose page does not exist in `docs/` or `.generated/`, and each link whose `#` part
   * names no heading of its page, the page it is on included. A link inside code is not a link. */
  function brokenLinks(): string[] {
    const files = markdownFiles();
    const paths = new Map(files.map((path) => [pageRoute(path), path]));
    const anchors = new Map<string, Set<string>>();
    const headingIds = (route: string, path: string): Set<string> => {
      let ids = anchors.get(route);
      if (!ids) {
        const { html } = page(readFileSync(path, 'utf8'), path, false);
        ids = new Set([...html.matchAll(/<h[1-6] id="([^"]+)"/g)].map((match) => match[1] ?? ''));
        anchors.set(route, ids);
      }
      return ids;
    };
    const found: string[] = [];
    for (const path of files) {
      const here = pageRoute(path);
      const folder = path.endsWith('/index.md') ? here.slice(1) : posix.dirname(here.slice(1));
      const text = pageBody(readFileSync(path, 'utf8'), path)
        .replace(/```[\s\S]*?```/g, '')
        .replace(/`[^`\n]*`/g, '');
      for (const [, target = ''] of text.matchAll(/\]\((#[^)\s]+|[^)\s#]+\.md(?:#[^)\s]*)?)\)/g)) {
        if (/^[a-z]+:/i.test(target)) continue;
        const [route = '', anchor] = target.startsWith('#') ? [here, target.slice(1)] : href(target, folder).split('#');
        const file = paths.get(route);
        const source = relative(REPOSITORY, path);
        if (!file) found.push(`docs: ${source} links to ${target}, which has no page`);
        else if (anchor && !headingIds(route, file).has(anchor)) {
          found.push(`docs: ${source} links to ${target}, but ${route} has no heading #${anchor}`);
        }
      }
    }
    return found;
  }

  function page(source: string, id: string, highlight = true) {
    const address = pageRoute(id).slice(1);
    const folder = id.endsWith('/index.md') ? address : posix.dirname(address);
    return renderMarkdown(pageBody(source, id), folder, { api: id.startsWith(GENERATED + 'api/'), highlight });
  }

  return {
    name: 'voxel-markdown-pages',
    async buildStart() {
      await prepareMarkdown();
      const cli = generate('cli');
      if (cli.status !== 0) this.warn(`docs: CLI reference: ${cli.error?.message ?? cli.stderr.trim()}`);
      const config = generate('config');
      if (config.status !== 0) this.error(`docs: config files: ${config.error?.message ?? config.stderr.trim()}`);
      const codes = generate('codes');
      if (codes.status !== 0) this.error(`docs: problem codes: ${codes.error?.message ?? codes.stderr.trim()}`);
      const api = generate('api');
      if (api.status !== 0) this.error(`docs: package APIs: ${api.error?.message ?? api.stderr.trim()}`);
      writeAddresses();
      // A broken link fails a build; `dev` warns, so a page can be fixed while it runs.
      const broken = brokenLinks();
      if (broken.length && !this.meta.watchMode) this.error(broken.join('\n'));
      for (const problem of broken) this.warn(problem);
    },
    resolveId(id) {
      return VIRTUAL.includes(id) ? `\0${id}` : null;
    },
    /** A page added, removed or edited rebuilds the virtual modules, and reloads. */
    configureServer(server) {
      const roots = Object.entries(apiPackages).map(([slug, pkg]) => ({
        slug,
        dir: normalizePath(join(REPOSITORY, pkg.source)) + '/'
      }));
      const exportsFile = normalizePath(join(REPOSITORY, 'web/kit/package.json'));
      server.watcher.add([...ROOTS, ...roots.map((root) => root.dir), exportsFile]);
      const pending = new Set<string>();
      let regenerate: ReturnType<typeof setTimeout>;
      let reload: ReturnType<typeof setTimeout>;
      const reloadPages = (): void => {
        clearTimeout(reload);
        reload = setTimeout(() => {
          writeAddresses();
          for (const problem of brokenLinks()) server.config.logger.warn(problem);
          server.moduleGraph.invalidateAll();
          server.ws.send({ type: 'full-reload' });
        }, 100);
      };
      const refresh = (changed: string): void => {
        const file = normalizePath(changed);
        if (
          file === CONTENT + 'reference/config-files/station.yaml' ||
          file === normalizePath(join(REPOSITORY, 'instruments/src/vxl_instruments/spim/templates/z-step.yaml'))
        ) {
          const config = generate('config');
          if (config.status !== 0) server.config.logger.error(config.error?.message ?? config.stderr);
          else reloadPages();
          return;
        }
        const source = roots.find((root) => file.startsWith(root.dir) && /\.(py|ts|svelte)$/.test(file));
        const slug = file === exportsFile ? 'voxel-kit' : source?.slug;
        if (slug) {
          pending.add(slug);
          clearTimeout(regenerate);
          regenerate = setTimeout(() => {
            if (['vxl', 'vxlib', 'rigup', 'vxl-instruments'].some((pkg) => pending.has(pkg))) {
              for (const target of ['config', 'codes'] as const) {
                const run = generate(target);
                if (run.status !== 0) server.config.logger.error(run.error?.message ?? run.stderr);
              }
            }
            const run = generate('api', pending);
            pending.clear();
            if (run.status !== 0) server.config.logger.error(run.error?.message ?? run.stderr);
            else {
              server.config.logger.info(run.stdout.trim());
              reloadPages();
            }
          }, 150);
          return;
        }
        if (!(root(file) && file.endsWith('.md')) && !included.has(file)) return;
        reloadPages();
      };
      for (const event of ['add', 'unlink', 'change'] as const) server.watcher.on(event, refresh);
      server.httpServer?.once('close', () => {
        clearTimeout(reload);
        clearTimeout(regenerate);
      });
    },
    /** The search index (each page's route, title, headings, plain text and whether it is a draft), and each page's
     * title and whether it is a draft (its front matter says `state: draft`). Drafts are built like any page; the
     * Drafts setting decides whether the sidebar and search show them. */
    load(id) {
      const name = VIRTUAL.find((virtual) => id === `\0${virtual}`);
      if (!name) return null;
      const files = markdownFiles();
      for (const path of files) this.addWatchFile(path);
      const pages: Record<string, { title: string; draft: boolean }> = {};
      const loaders: string[] = [];
      const search: SearchEntry[] = [];
      const seen = new Set<string>();
      for (const path of files) {
        const route = pageRoute(path);
        if (seen.has(route)) {
          if (name === PAGES) this.warn(`docs: ignoring duplicate page at ${path} for ${route}`);
          continue;
        }
        seen.add(route);
        const source = readFileSync(path, 'utf8');
        const draft = source.startsWith(DRAFT_MARK);
        if (name === LOADERS) {
          loaders.push(`${JSON.stringify(route)}: () => import(${JSON.stringify(path)}).then(m => m.default)`);
        } else if (name === PAGES) {
          const front = /^---\n([\s\S]*?)\n---\n/.exec(source)?.[1];
          if (front !== undefined && front.trim() !== 'state: draft')
            this.warn(`docs: unexpected front matter in ${path}`);
          const title = /^# (.+)$/m.exec(pageBody(source, path))?.[1] ?? '';
          pages[route] = { title, draft };
        } else {
          const rendered = page(source, path, false);
          const { title, html, headings } = rendered;
          const text = path.startsWith(GENERATED + 'api/') ? apiSummary(html) : searchText(html);
          search.push({ route, title, headings, text, draft });
        }
      }
      if (name === LOADERS) return `export default {${loaders.join(',\n')}};`;
      return `export default ${JSON.stringify(name === PAGES ? pages : search)};`;
    },
    transform(source, id) {
      if (!id.endsWith('.md') || root(id) === undefined) return null;
      const rendered = page(source, id);
      for (const file of included) this.addWatchFile(file);
      return { code: `export default ${JSON.stringify(rendered)};`, map: null };
    }
  };
}
