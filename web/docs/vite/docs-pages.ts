import { spawnSync } from 'node:child_process';
import { existsSync, readdirSync, readFileSync, statSync, writeFileSync } from 'node:fs';
import { dirname, isAbsolute, join, posix, relative, resolve } from 'node:path';
import { fileURLToPath } from 'node:url';

import { normalizePath } from 'vite';
import type { Plugin } from 'vite-plus';

import apiPackages from '../api.json';
import { prepareMarkdown, renderMarkdown, searchText, type Heading } from './markdown';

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
const REPOSITORY_PAGES = new Map([
  [normalizePath(join(REPOSITORY, 'CONTRIBUTING.md')), { route: '/development/contributing', draft: true }],
  [normalizePath(join(REPOSITORY, 'CHANGELOG.md')), { route: '/reference/changelog', draft: true }],
  [normalizePath(join(REPOSITORY, 'web/kit/README.md')), { route: '/packages/voxel-kit', draft: true }]
]);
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
  if (target === 'config' || target === 'codes') env.push('--package', 'vxl-spim');
  return spawnSync('uv', ['run', '--frozen', ...env, 'scripts/generate_docs.py', target, ...packages], {
    cwd: REPOSITORY,
    encoding: 'utf8'
  });
}

/** Maps generated API files into their package and directory indexes to their parent route. */
function pageRoute(path: string): string {
  const mapped = REPOSITORY_PAGES.get(normalizePath(path));
  if (mapped) return mapped.route;
  const file = normalizePath(path).slice(root(path)?.length ?? 0);
  const address = root(path) === GENERATED ? file.replace(/^api\/([^/]+)\//, 'packages/$1/api/') : file;
  return `/${address.replace(/\.md$/, '').replace(/(^|\/)index$/, '')}`;
}

/** The folder of pages that holds `path`: `docs/` or `.generated/`. */
function root(path: string): string | undefined {
  return ROOTS.find((root) => normalizePath(path).startsWith(root));
}

/** Index each route once for the renderer, navigation, search, and link checks. */
function pageSources(): Map<string, string> {
  const files = [...REPOSITORY_PAGES.keys()];
  for (const root of ROOTS) {
    if (!existsSync(root)) continue;
    for (const file of readdirSync(root, { recursive: true, encoding: 'utf8' }).sort()) {
      if (!file.endsWith('.md')) continue;
      const [kind, slug] = normalizePath(file).split('/');
      if (root === GENERATED && kind === 'api' && !(slug && Object.hasOwn(apiPackages, slug))) continue;
      files.push(normalizePath(join(root, file)));
    }
  }

  const sources = new Map<string, string>();
  for (const file of files) {
    const route = pageRoute(file);
    const previous = sources.get(route);
    if (previous) {
      throw new Error(
        `docs: route ${route} has two sources: ${relative(REPOSITORY, previous)} and ${relative(REPOSITORY, file)}`
      );
    }
    sources.set(route, file);
  }
  return sources;
}

/** Writes the type of every page address, when the pages differ from the file's. */
function writeAddresses(pages: Map<string, string>): void {
  const routes = [...pages.keys()].filter((route) => !/^\/packages\/[^/]+\/api\//.test(route)).sort();
  const lines = routes.map((route) => `  | '${route}'`);
  const text = `/** Sidebar page addresses, written by the docs pages plugin. */\nexport type DocsAddress =\n${lines.join('\n')};\n`;
  const path = ADDRESSES;
  if (!existsSync(path) || readFileSync(path, 'utf8') !== text) writeFileSync(path, text);
}

/** The repository and revision that readers should see when a link leaves the docs site. */
function repositorySourceBase(): string {
  const override = process.env.VOXEL_DOCS_SOURCE_BASE;
  if (override) return override.replace(/\/+$/, '');

  const git = (...args: string[]) => spawnSync('git', args, { cwd: REPOSITORY, encoding: 'utf8' }).stdout?.trim();
  const origin = git('remote', 'get-url', 'origin');
  const project = /(?:^|[@/])github\.com[:/]([\w.-]+\/[\w.-]+?)(?:\.git)?\/?$/i.exec(origin ?? '')?.[1];
  const commit = git('rev-parse', '--verify', 'HEAD');
  if (!project || !commit) {
    throw new Error('docs: set VOXEL_DOCS_SOURCE_BASE to the repository file URL for this revision');
  }
  return `https://github.com/${project}/blob/${commit}`;
}

interface ResolvedLink {
  href: string;
  route?: string;
  problem?: string;
}

/** Publishes Markdown pages, route metadata, and the search index as Vite modules. */
export function docsPages(): Plugin {
  function pageBody(source: string, id: string): string {
    const body = source.replace(/^---\n[\s\S]*?\n---\n/, '');
    return REPOSITORY_PAGES.has(id) ? body.replace(/<!--[\s\S]*?-->\n*/g, '') : body;
  }

  let sourceBase: string | undefined;

  function pageLink(source: string, target: string): ResolvedLink {
    const path = target.split(/[?#]/, 1)[0] ?? '';
    if (!path) return { href: target, route: pageRoute(source) };
    if (/^(?:[a-z][\w+.-]*:|\/\/)/i.test(path)) return { href: target };

    const suffix = target.slice(path.length);
    const absolute = path.startsWith('/');
    if (absolute && !path.endsWith('.md')) return { href: target };
    let decoded: string;
    try {
      decoded = decodeURIComponent(path);
    } catch {
      return { href: target, problem: 'invalid URL encoding' };
    }
    const file = normalizePath(resolve(dirname(source), decoded));
    if (!absolute && (REPOSITORY_PAGES.has(file) || (root(file) === CONTENT && file.endsWith('.md')))) {
      const route = pageRoute(file);
      return { href: route + suffix, route };
    }
    if (absolute || (root(source) === GENERATED && root(file) === GENERATED && file.endsWith('.md'))) {
      // Generated references use the site's directory structure for links between pages.
      const from = pageRoute(source);
      const folder = source.endsWith('/index.md') ? from : posix.dirname(from);
      const route =
        posix
          .resolve(folder, decoded)
          .replace(/\.md$/, '')
          .replace(/\/index$/, '') || '/';
      return { href: route + suffix, route };
    }

    const name = normalizePath(relative(REPOSITORY, file));
    if (name === '..' || name.startsWith('../') || isAbsolute(name)) {
      return { href: target, problem: 'path leaves the repository' };
    }
    if (!statSync(file, { throwIfNoEntry: false })?.isFile()) {
      return { href: target, problem: 'repository file does not exist' };
    }
    sourceBase ??= repositorySourceBase();
    return { href: `${sourceBase}/${name.split('/').map(encodeURIComponent).join('/')}${suffix}` };
  }

  /** What search knows of an API page besides its title and headings: the first sentence of its summary, which is
   * the docstring's first paragraph. Signatures and the rest of the text stay out, so the index stays small. */
  function apiSummary(html: string): string {
    const paragraph = [...html.matchAll(/<p>([\s\S]*?)<\/p>/g)]
      .map((match) => searchText(match[1] ?? ''))
      .find((text) => text && !text.startsWith('Bases:'));
    return paragraph?.split(/(?<=[.!?])\s/)[0] ?? '';
  }

  /** Check the same links Marked renders, including references in tables. */
  function brokenLinks(paths: Map<string, string>): string[] {
    const found: string[] = [];
    const headings = new Map<string, Set<string>>();
    const anchors: { source: string; target: string; route: string; anchor: string }[] = [];
    for (const [here, path] of paths) {
      const source = relative(REPOSITORY, path);
      const { html } = page(readFileSync(path, 'utf8'), path, false, (target) => {
        const { href, route, problem } = pageLink(path, target);
        if (problem) found.push(`docs: ${source} links to ${target}: ${problem}`);
        if (route) {
          const anchor = target.split('#')[1];
          if (!paths.has(route)) found.push(`docs: ${source} links to ${target}, which has no page`);
          else if (anchor) anchors.push({ source, target, route, anchor });
        }
        return href;
      });
      headings.set(here, new Set([...html.matchAll(/<h[1-6] id="([^"]+)"/g)].map((match) => match[1]!)));
    }
    for (const { source, target, route, anchor } of anchors) {
      if (!headings.get(route)?.has(anchor)) {
        found.push(`docs: ${source} links to ${target}, but ${route} has no heading #${anchor}`);
      }
    }
    return found;
  }

  function page(source: string, id: string, highlight = true, link = (target: string) => pageLink(id, target).href) {
    return renderMarkdown(pageBody(source, id), link, { api: id.startsWith(GENERATED + 'api/'), highlight });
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
      const sources = pageSources();
      writeAddresses(sources);
      // A broken link fails a build; `dev` warns, so a page can be fixed while it runs.
      const broken = brokenLinks(sources);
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
      server.watcher.add([...ROOTS, ...REPOSITORY_PAGES.keys(), ...roots.map((root) => root.dir), exportsFile]);
      const pending = new Set<string>();
      let regenerate: ReturnType<typeof setTimeout>;
      let reload: ReturnType<typeof setTimeout>;
      const reloadPages = (): void => {
        clearTimeout(reload);
        reload = setTimeout(() => {
          try {
            const sources = pageSources();
            writeAddresses(sources);
            for (const problem of brokenLinks(sources)) server.config.logger.warn(problem);
          } catch (error) {
            server.config.logger.error(error instanceof Error ? error.message : String(error));
            return;
          }
          server.moduleGraph.invalidateAll();
          server.ws.send({ type: 'full-reload' });
        }, 100);
      };
      const refresh = (changed: string): void => {
        const file = normalizePath(changed);
        if (
          file === CONTENT + 'reference/config-files/station.yaml' ||
          file === normalizePath(join(REPOSITORY, 'instruments/spim/src/vxl_spim/templates/z-step.yaml'))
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
            if (['vxl', 'vxlib', 'rigup', 'vxl-spim'].some((pkg) => pending.has(pkg))) {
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
        if (!(root(file) && file.endsWith('.md')) && !REPOSITORY_PAGES.has(file)) return;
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
      const sources = pageSources();
      for (const file of sources.values()) this.addWatchFile(file);
      const pages: Record<string, { title: string; draft: boolean }> = {};
      const loaders: string[] = [];
      const search: SearchEntry[] = [];
      for (const [route, path] of sources) {
        const source = readFileSync(path, 'utf8');
        const draft = REPOSITORY_PAGES.get(path)?.draft ?? source.startsWith(DRAFT_MARK);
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
      if (!id.endsWith('.md') || (!root(id) && !REPOSITORY_PAGES.has(id))) return null;
      const rendered = page(source, id);
      return { code: `export default ${JSON.stringify(rendered)};`, map: null };
    }
  };
}
