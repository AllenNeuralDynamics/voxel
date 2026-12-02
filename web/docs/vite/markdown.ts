import { createRequire } from 'node:module';
import { posix } from 'node:path';

import { Marked, Renderer, type Token, type Tokens } from 'marked';
import { type BundledLanguage, createHighlighter, type Highlighter, type ThemeRegistrationRaw } from 'shiki';

/** A heading of a page. `outline` is a shorter text for the page outline: the last key of a heading that is a
 * dotted path in code, such as `remotes.<name>.connection.endpoint`. */
export interface Heading {
  depth: number;
  id: string;
  text: string;
  outline?: string;
}

const LANGUAGES: BundledLanguage[] = ['shellscript', 'json', 'python', 'typescript', 'yaml'];
/** Code colors from the kit's own colors, so code follows the light and dark themes. Shell arguments stay plain;
 * a command, its options and quoted text are colored. */
const THEME: ThemeRegistrationRaw = {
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
const ITALIC = 1;
/** The highlighter, made when `dev` and `build` start. */
let shiki: Highlighter | undefined;
/** The copy and check icons from the kit's Lucide set, as SVG, for the copy button of each code block. */
const ICONS: Record<'copy' | 'check', string> = (() => {
  const lucide = createRequire(new URL('../../kit/package.json', import.meta.url))(
    '@iconify-json/lucide/icons.json'
  ) as {
    icons: Record<string, { body: string }>;
  };
  const svg = (name: string, className: string): string =>
    `<svg class="${className}" viewBox="0 0 24 24" width="1em" height="1em" aria-hidden="true">${lucide.icons[name]?.body ?? ''}</svg>`;
  return { copy: svg('copy', 'code-copy-icon'), check: svg('check', 'code-check-icon') };
})();

export async function prepareMarkdown(): Promise<void> {
  shiki ??= await createHighlighter({ themes: [THEME], langs: LANGUAGES });
}

export function renderMarkdown(body: string, folder: string, options: { api: boolean; highlight: boolean }) {
  const { api, highlight } = options;
  const title = /^# (.+)$/m.exec(body)?.[1]?.trim() ?? '';
  const headings: Heading[] = [];
  const ids = new Set<string>();
  const marked = new Marked({
    walkTokens: (token: Token) => {
      if (token.type === 'link') token.href = href(token.href, folder);
    },
    renderer: {
      ...(api
        ? {
            html({ text }: Tokens.HTML | Tokens.Tag): string {
              return text.replaceAll('&', '&amp;').replaceAll('<', '&lt;');
            }
          }
        : {}),
      heading({ tokens, depth, text }: Tokens.Heading): string {
        const slug = headingSlug(text, api);
        let id = slug;
        for (let suffix = 1; ids.has(id); suffix++) id = `${slug}-${suffix}`;
        ids.add(id);
        const path = /^`([\w<>-]+(?:\.[\w<>-]+)+)`$/.exec(text.trim())?.[1];
        if (depth <= 3) headings.push({ depth, id, text: text.replaceAll('`', ''), outline: path?.split('.').at(-1) });
        return `<h${depth} id="${id}">${this.parser.parseInline(tokens)}</h${depth}>\n`;
      },
      code({ text, lang }: Tokens.Code): string {
        const language = highlight ? codeLanguage(lang) : undefined;
        const name = language ? (lang ?? '') : '';
        const prompt = language === 'shellscript' ? prompts(text) : '';
        const { copy, check } = ICONS;
        const bar =
          `<div class="code-bar"><span class="code-lang">${name}</span>` +
          `<button type="button" class="code-copy" aria-label="Copy code">${copy}${check}` +
          `<span class="code-copied">Copied</span></button></div>`;
        return `<div class="code-block">${bar}<pre>${prompt}<code>${highlightCode(text, language)}</code></pre></div>\n`;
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
function codeLanguage(lang: string | undefined): BundledLanguage | undefined {
  if (!lang || !shiki?.getLoadedLanguages().includes(lang)) return undefined;
  const name = shiki.getLanguage(lang).name;
  return LANGUAGES.find((language) => language === name);
}

/** `text` as HTML, each token in its theme color; plain text when there is no language. */
function highlightCode(text: string, language: BundledLanguage | undefined): string {
  const escape = (part: string): string => part.replace(/[&<>"]/g, (c) => `&#${c.charCodeAt(0)};`);
  if (!language || !shiki) return escape(text);
  const { tokens } = shiki.codeToTokens(text, { lang: language, theme: 'voxel-kit' });
  return tokens
    .map((line) =>
      line
        .map(({ content, color, fontStyle }) => {
          const styles = [
            color && color !== 'var(--fg)' ? `color:${color}` : '',
            fontStyle && fontStyle & ITALIC ? 'font-style:italic' : ''
          ].filter(Boolean);
          return styles.length ? `<span style="${styles.join(';')}">${escape(content)}</span>` : escape(content);
        })
        .join('')
    )
    .join('\n');
}

/** A shell prompt for each command line of a shell block, beside the code and outside it, so copying the code
 * leaves the prompts out. A blank line, a comment and the line after a trailing `\` get none. */
function prompts(text: string): string {
  const lines = text.split('\n');
  const marks = lines.map((line, index) =>
    !line.trim() || line.trimStart().startsWith('#') || lines[index - 1]?.trimEnd().endsWith('\\') ? '' : '$'
  );
  return `<code class="code-prompt" aria-hidden="true">${marks.join('\n')}</code>`;
}

/** The page address of a link to a `.md` file, relative to `folder`; any other link as it is. */
export function href(href: string, folder: string): string {
  const [path = '', hash] = href.split('#');
  if (!path.endsWith('.md') || /^[a-z]+:/i.test(path)) return href;
  const page = posix
    .normalize(posix.join(folder, path))
    .replace(/\.md$/, '')
    .replace(/(^|\/)index$/, '');
  return `/${page}${hash ? `#${hash}` : ''}`;
}

/** The words of a page's HTML, without tags. */
export function searchText(html: string): string {
  const entities: Record<string, string> = { amp: '&', lt: '<', gt: '>', quot: '"', '#39': "'" };
  return html
    .replace(/<div class="code-bar">[\s\S]*?<\/div>/g, ' ')
    .replace(/<[^>]+>/g, ' ')
    .replace(/&(amp|lt|gt|quot|#39);/g, (_, name: string) => entities[name] ?? '')
    .replace(/\s+/g, ' ')
    .trim();
}

/** GitHub's heading ids: lower case, no punctuation, a hyphen for each space. */
function headingSlug(text: string, api: boolean): string {
  return text
    .toLowerCase()
    .replace(api ? /[^\p{L}\p{N}\s_-]/gu : /[^\p{L}\p{N}\s-]/gu, '')
    .trim()
    .replace(/\s/g, '-');
}
