import { spawnSync } from 'node:child_process';
import { existsSync, readdirSync, readFileSync, writeFileSync } from 'node:fs';
import { createRequire } from 'node:module';
import { dirname, join, posix } from 'node:path';
import { fileURLToPath } from 'node:url';

import { sveltekit } from '@sveltejs/kit/vite';
import tailwindcss from '@tailwindcss/vite';
import { Marked, Renderer, type Token, type Tokens } from 'marked';
import { type BundledLanguage, createHighlighter, type Highlighter, type ThemeRegistrationRaw } from 'shiki';
import { defineConfig, type Plugin } from 'vite-plus';

import { kitIcons } from '@voxel/kit/vite';

/** `exports` in the kit's package.json blocks deep imports by name, but a relative path skips it. */
const VIA_KIT = { regex: '^(\\.\\./)+kit(/|$)', message: 'Import the kit through @voxel/kit.' };

/** A heading of a written page, for its outline. */
interface Heading {
  depth: number;
  id: string;
  text: string;
}

/** A written page as search knows it. */
interface SearchEntry {
  route: string;
  title: string;
  headings: Heading[];
  text: string;
  draft: boolean;
}

/**
 * Turns each Markdown file under the repository's `docs/`, and under `.generated/` here, into its title, HTML and
 * headings at build time, so no Markdown or highlighting library ships to the browser. `.generated/` holds the pages
 * that scripts write from the code, such as the CLI reference; git ignores it. The page of `concepts/acquisitions.md` is `/concepts/acquisitions`, and of
 * `concepts/index.md` is `/concepts`. A link to another `.md` file becomes a link to its page, each heading gets an id
 * as on GitHub, and code blocks are highlighted with CSS classes that `layout.css` colors.
 */
class MarkdownPages {
  static readonly #CONTENT = fileURLToPath(new URL('../../docs/', import.meta.url));
  static readonly #GENERATED = fileURLToPath(new URL('./.generated/', import.meta.url));
  static readonly #ROOTS = [MarkdownPages.#CONTENT, MarkdownPages.#GENERATED];
  static readonly #REPOSITORY = fileURLToPath(new URL('../..', import.meta.url));
  /** The script that writes the generated pages, run from the repository root when `dev` and `build` start. */
  static readonly #GENERATOR = 'scripts/generate_docs.py';
  static readonly #LANGUAGES: BundledLanguage[] = ['shellscript', 'json', 'python', 'typescript', 'yaml'];
  /** Code colors from the kit's own colors, so code follows the light and dark themes. Shell arguments stay plain;
   * a command, its options and quoted text are colored. */
  static readonly #THEME: ThemeRegistrationRaw = {
    name: 'voxel-kit',
    settings: [
      { settings: { foreground: 'var(--fg)' } },
      { scope: ['comment'], settings: { foreground: 'var(--fg-muted)', fontStyle: 'italic' } },
      { scope: ['punctuation', 'meta.brace'], settings: { foreground: 'var(--fg-muted)' } },
      { scope: ['keyword', 'storage'], settings: { foreground: 'var(--danger-fg)' } },
      {
        scope: [
          'entity.name.function',
          'entity.name.command',
          'support.function',
          'entity.name.type',
          'entity.name.class',
          'entity.name.tag',
          'support.type.property-name'
        ],
        settings: { foreground: 'var(--accent-fg)' }
      },
      { scope: ['string', 'markup.inline.raw'], settings: { foreground: 'var(--success-fg)' } },
      { scope: ['string.unquoted.argument'], settings: { foreground: 'var(--fg)' } },
      {
        scope: ['constant', 'variable.other.normal', 'variable.language'],
        settings: { foreground: 'var(--warning-fg)' }
      }
    ]
  };
  /** Shiki's bit for italic in a token's font style. */
  static readonly #ITALIC = 1;
  /** The highlighter, made when `dev` and `build` start. */
  static #shiki: Highlighter | undefined;
  /** The copy and check icons from the kit's Lucide set, as SVG, for the copy button of each code block. */
  static readonly #ICONS: Record<'copy' | 'check', string> = (() => {
    const lucide = createRequire(new URL('../kit/package.json', import.meta.url))(
      '@iconify-json/lucide/icons.json'
    ) as {
      icons: Record<string, { body: string }>;
    };
    const svg = (name: string, className: string): string =>
      `<svg class="${className}" viewBox="0 0 24 24" width="1em" height="1em" aria-hidden="true">${lucide.icons[name]?.body ?? ''}</svg>`;
    return { copy: svg('copy', 'code-copy-icon'), check: svg('check', 'code-check-icon') };
  })();

  static readonly #SEARCH = 'virtual:docs-search';
  static readonly #PAGES = 'virtual:docs-pages';
  static readonly #VIRTUAL = [MarkdownPages.#SEARCH, MarkdownPages.#PAGES];
  /** Every page address as a type, so a wrong address in the sidebar is a type error. */
  static readonly #ADDRESSES = fileURLToPath(new URL('./src/lib/docs-addresses.d.ts', import.meta.url));
  static readonly #DRAFT_MARK = '---\nstate: draft\n---\n';
  /** Whether this is `vp build`, which leaves the drafts out: their pages are empty, and search does not know them. */
  static #building = false;
  /** The files that pages include, which live outside `docs/`, so the dev server watches them too. */
  static readonly #included = new Set<string>();

  static readonly plugin: Plugin = {
    name: 'voxel-markdown-pages',
    configResolved(config) {
      MarkdownPages.#building = config.command === 'build';
    },
    async buildStart() {
      MarkdownPages.#shiki ??= await createHighlighter({
        themes: [MarkdownPages.#THEME],
        langs: MarkdownPages.#LANGUAGES
      });
      const script = MarkdownPages.#GENERATOR;
      const run = spawnSync('uv', ['run', '--quiet', script], { cwd: MarkdownPages.#REPOSITORY, encoding: 'utf8' });
      if (run.status !== 0) this.warn(`docs: ${script} failed: ${run.error?.message ?? run.stderr.trim()}`);
      MarkdownPages.#writeAddresses();
    },
    resolveId(id) {
      return MarkdownPages.#VIRTUAL.includes(id) ? `\0${id}` : null;
    },
    /** A page added, removed or edited rebuilds the virtual modules, and reloads. */
    configureServer(server) {
      server.watcher.add(MarkdownPages.#ROOTS);
      const refresh = (file: string): void => {
        const page = MarkdownPages.#root(file) !== undefined && file.endsWith('.md');
        if (!page && !MarkdownPages.#included.has(file)) return;
        if (page) MarkdownPages.#writeAddresses();
        for (const id of MarkdownPages.#VIRTUAL) {
          const module = server.moduleGraph.getModuleById(`\0${id}`);
          if (module) server.moduleGraph.invalidateModule(module);
        }
        server.ws.send({ type: 'full-reload' });
      };
      for (const event of ['add', 'unlink', 'change'] as const) server.watcher.on(event, refresh);
    },
    /** The search index (each page's route, title, headings, plain text and whether it is a draft), and each page's
     * title and whether it is a draft (its front matter says `state: draft`). A built site leaves the drafts out of
     * search, and keeps only their routes in the pages, so a row for one stays hidden. */
    load(id) {
      const name = MarkdownPages.#VIRTUAL.find((virtual) => id === `\0${virtual}`);
      if (!name) return null;
      const files = MarkdownPages.#files();
      for (const path of files) this.addWatchFile(path);
      const routes = files.map((path) => MarkdownPages.#route(path));
      for (const [index, route] of routes.entries()) {
        if (name === MarkdownPages.#PAGES && routes.indexOf(route) !== index) {
          this.warn(`docs: ${route} has a page in docs/ and in web/docs/.generated/; the one in docs/ is shown`);
        }
      }
      const entries = files.flatMap((path): SearchEntry[] => {
        const source = readFileSync(path, 'utf8');
        const draft = source.startsWith(MarkdownPages.#DRAFT_MARK);
        const route = MarkdownPages.#route(path);
        if (draft && MarkdownPages.#building) {
          return name === MarkdownPages.#PAGES ? [{ route, title: '', headings: [], text: '', draft }] : [];
        }
        const front = /^---\n([\s\S]*?)\n---\n/.exec(source)?.[1];
        if (name === MarkdownPages.#PAGES && front !== undefined && front.trim() !== 'state: draft') {
          this.warn(`docs: ${path} has front matter other than "state: draft"`);
        }
        const { title, html, headings } = MarkdownPages.#page(source, path);
        return [{ route, title, headings, text: MarkdownPages.#text(html), draft }];
      });
      const exported =
        name === MarkdownPages.#PAGES
          ? Object.fromEntries(entries.toReversed().map(({ route, title, draft }) => [route, { title, draft }]))
          : entries;
      return `export default ${JSON.stringify(exported)};`;
    },
    transform(source, id) {
      if (!id.endsWith('.md') || MarkdownPages.#root(id) === undefined) return null;
      if (MarkdownPages.#building && source.startsWith(MarkdownPages.#DRAFT_MARK)) {
        return { code: 'export default null;', map: null };
      }
      const page = MarkdownPages.#page(source, id);
      for (const file of MarkdownPages.#included) this.addWatchFile(file);
      return { code: `export default ${JSON.stringify(page)};`, map: null };
    }
  };

  /** The page of a file, from its path inside its folder: `usage/devices.md` is `/usage/devices`, and
   * `usage/spim/index.md` is `/usage/spim`. */
  static #route(path: string): string {
    const file = path.slice(MarkdownPages.#root(path)?.length ?? 0);
    return `/${file.replace(/\.md$/, '').replace(/(^|\/)index$/, '')}`;
  }

  /** The folder of pages that holds `path`: `docs/` or `.generated/`. */
  static #root(path: string): string | undefined {
    return MarkdownPages.#ROOTS.find((root) => path.startsWith(root));
  }

  /** The path of every Markdown file in `docs/`, then in `.generated/`. */
  static #files(): string[] {
    return MarkdownPages.#ROOTS.flatMap((root) =>
      existsSync(root)
        ? readdirSync(root, { recursive: true, encoding: 'utf8' })
            .filter((file) => file.endsWith('.md'))
            .sort()
            .map((file) => join(root, file))
        : []
    );
  }

  /** Writes the type of every page address, when the pages differ from the file's. */
  static #writeAddresses(): void {
    const routes = [...new Set(MarkdownPages.#files().map((path) => MarkdownPages.#route(path)))].sort();
    const lines = routes.map((route) => `  | '${route}'`);
    const text = `/** Every page address, written by \`vite.config.ts\`. */\nexport type DocsAddress =\n${lines.join('\n')};\n`;
    const path = MarkdownPages.#ADDRESSES;
    if (!existsSync(path) || readFileSync(path, 'utf8') !== text) writeFileSync(path, text);
  }

  /** `source` with each `{{#include path}}` line replaced by the text of that file, as in mdBook, without its HTML
   * comments. The path is relative to the page, so `{{#include ../../CHANGELOG.md}}` shows the repository's
   * changelog. */
  static #withIncludes(source: string, id: string): string {
    return source.replace(/^\{\{#include (.+?)\}\}$/gm, (_, path: string) => {
      const file = join(dirname(id), path.trim());
      MarkdownPages.#included.add(file);
      return readFileSync(file, 'utf8').replace(/<!--[\s\S]*?-->\n*/g, '');
    });
  }

  static #page(source: string, id: string): { title: string; html: string; headings: Heading[] } {
    const folder = posix.dirname(posix.relative(MarkdownPages.#root(id) ?? MarkdownPages.#CONTENT, id));
    const body = MarkdownPages.#withIncludes(source.replace(/^---\n[\s\S]*?\n---\n/, ''), id);
    const title = /^# (.+)$/m.exec(body)?.[1]?.trim() ?? '';
    const headings: Heading[] = [];
    const marked = new Marked({
      walkTokens: (token: Token) => {
        if (token.type === 'link') token.href = MarkdownPages.#href(token.href, folder);
      },
      renderer: {
        heading({ tokens, depth, text }: Tokens.Heading): string {
          const id = MarkdownPages.#slug(text);
          if (depth <= 3) headings.push({ depth, id, text: text.replaceAll('`', '') });
          return `<h${depth} id="${id}">${this.parser.parseInline(tokens)}</h${depth}>\n`;
        },
        code({ text, lang }: Tokens.Code): string {
          const language = MarkdownPages.#language(lang);
          const name = language ? (lang ?? '') : '';
          const prompt = language === 'shellscript' ? MarkdownPages.#prompts(text) : '';
          const { copy, check } = MarkdownPages.#ICONS;
          const bar =
            `<div class="code-bar"><span class="code-lang">${name}</span>` +
            `<button type="button" class="code-copy" aria-label="Copy code">${copy}${check}` +
            `<span class="code-copied">Copied</span></button></div>`;
          return `<div class="code-block">${bar}<pre>${prompt}<code>${MarkdownPages.#highlight(text, language)}</code></pre></div>\n`;
        },
        table(token: Tokens.Table): string {
          return `<div class="table-block">${Renderer.prototype.table.call(this, token)}</div>\n`;
        }
      }
    });
    return { title, html: marked.parse(body.replace(/^# .+\n/m, ''), { async: false }), headings };
  }

  /** The language that the highlighter knows by `lang` or one of its other names, such as `bash` for
   * `shellscript`; nothing for plain text or a language it does not know. */
  static #language(lang: string | undefined): BundledLanguage | undefined {
    if (!lang || !MarkdownPages.#shiki?.getLoadedLanguages().includes(lang)) return undefined;
    const name = MarkdownPages.#shiki.getLanguage(lang).name;
    return MarkdownPages.#LANGUAGES.find((language) => language === name);
  }

  /** `text` as HTML, each token in its theme color; plain text when there is no language. */
  static #highlight(text: string, language: BundledLanguage | undefined): string {
    const escape = (part: string): string => part.replace(/[&<>"]/g, (c) => `&#${c.charCodeAt(0)};`);
    if (!language || !MarkdownPages.#shiki) return escape(text);
    const { tokens } = MarkdownPages.#shiki.codeToTokens(text, { lang: language, theme: 'voxel-kit' });
    return tokens
      .map((line) =>
        line
          .map(({ content, color, fontStyle }) => {
            const styles = [
              color && color !== 'var(--fg)' ? `color:${color}` : '',
              fontStyle && fontStyle & MarkdownPages.#ITALIC ? 'font-style:italic' : ''
            ].filter(Boolean);
            return styles.length ? `<span style="${styles.join(';')}">${escape(content)}</span>` : escape(content);
          })
          .join('')
      )
      .join('\n');
  }

  /** A shell prompt for each command line of a shell block, beside the code and outside it, so copying the code
   * leaves the prompts out. A blank line, a comment and the line after a trailing `\` get none. */
  static #prompts(text: string): string {
    const lines = text.split('\n');
    const marks = lines.map((line, index) =>
      !line.trim() || line.trimStart().startsWith('#') || lines[index - 1]?.trimEnd().endsWith('\\') ? '' : '$'
    );
    return `<code class="code-prompt" aria-hidden="true">${marks.join('\n')}</code>`;
  }

  static #href(href: string, folder: string): string {
    const [path = '', hash] = href.split('#');
    if (!path.endsWith('.md') || /^[a-z]+:/i.test(path)) return href;
    const page = posix
      .normalize(posix.join(folder, path))
      .replace(/\.md$/, '')
      .replace(/(^|\/)index$/, '');
    return `/${page}${hash ? `#${hash}` : ''}`;
  }

  /** The words of a page's HTML, without tags. */
  static #text(html: string): string {
    const entities: Record<string, string> = { amp: '&', lt: '<', gt: '>', quot: '"', '#39': "'" };
    return html
      .replace(/<div class="code-bar">[\s\S]*?<\/div>/g, ' ')
      .replace(/<[^>]+>/g, ' ')
      .replace(/&(amp|lt|gt|quot|#39);/g, (_, name: string) => entities[name] ?? '')
      .replace(/\s+/g, ' ')
      .trim();
  }

  /** GitHub's heading ids: lower case, no punctuation, a hyphen for each space. */
  static #slug(text: string): string {
    return text
      .toLowerCase()
      .replace(/[^\p{L}\p{N}\s-]/gu, '')
      .trim()
      .replace(/\s/g, '-');
  }
}

export default defineConfig({
  plugins: [MarkdownPages.plugin, tailwindcss(), kitIcons(), sveltekit()],
  // Its own ports, so it runs next to the station app (5273).
  // The written docs live in the repository's `docs/`, outside this app.
  server: { port: 4539, fs: { allow: [fileURLToPath(new URL('../..', import.meta.url))] } },
  preview: { port: 3428 },
  lint: {
    ignorePatterns: ['static/**'],
    rules: {
      'no-restricted-imports': ['error', { patterns: [VIA_KIT] }]
    }
  }
});
