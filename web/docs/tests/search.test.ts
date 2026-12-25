import assert from 'node:assert/strict';
import { test } from 'node:test';

import { search, type SearchPage } from '../src/lib/search.ts';
import { prepareMarkdown, renderMarkdown } from '../vite/markdown.ts';

function index(route: string, source: string, api = false) {
  const sections: SearchPage['sections'] = [];
  const { title } = renderMarkdown(source, (link) => link, { api, highlight: false, sections });
  return { route, title, sections };
}

const codes = index(
  '/reference/problem-codes',
  `# Problem codes

## File codes

| Code | Meaning |
| --- | --- |
| \`rig.wiring.pin_shared\` | A pin is on more than one wire. |
| \`rig.wiring.device_missing\` | A component is missing. |

## Validation codes

- \`validation.string_too_long\`
`
);

test('specific codes outrank mentions and each code has its own destination', () => {
  const pages = [index('/guide', '# Guide\n\nFix rig.wiring.pin_shared here.'), codes];
  const matches = search(pages, '  RIG.WIRING  ');
  assert.deepEqual(
    matches.slice(0, 2).map((hit) => hit.href),
    ['/reference/problem-codes#rig.wiring.pin_shared', '/reference/problem-codes#rig.wiring.device_missing']
  );
  assert.equal(matches[2]?.route, '/guide');
  assert.equal(matches[0]?.detail, 'A pin is on more than one wire.');
  assert.deepEqual(matches[0]?.context, ['Problem codes', 'File codes']);
  assert.equal(search(pages, 'one wire')[0]?.href, matches[0]?.href);
  assert.equal(
    search(pages, 'validation.string_too_long')[0]?.href,
    '/reference/problem-codes#validation.string_too_long'
  );
});

test('titles and existing section links still win and terms cannot span unrelated rows', () => {
  const guide = index('/guide', '# Guide\n\n| Reference | Source |\n| --- | --- |\n| Problem codes | Enums |');
  assert.equal(search([guide, codes], 'problem codes')[0]?.href, codes.route);
  assert.equal(search([codes], 'validation codes')[0]?.href, codes.route + '#validation-codes');
  assert.deepEqual(search([codes], 'component wire'), []);
  assert.deepEqual(search([codes], '   '), []);
});

test('generated commands, configuration paths and qualified API members retain their context', () => {
  const cli = index('/cli', '# CLI\n\n## `vxl setup`\n\n* `--no-input`: Ask nothing.\n\n* `--help`: Show help.');
  const config = index('/config', '# voxel.yaml\n\n### `machine.store`\n\nLocal image folder.');
  const api = index('/api', '# vxlib.Problems\n\n## `raise_if_any`\n\nRaise every error.', true);
  const pages = [index('/setup', '# Setup\n\n`vxl setup`: Set up this computer.'), api, config, cli];
  assert.equal(search(pages, 'vxl setup')[0]?.href, '/cli#vxl-setup');
  assert.equal(search(pages, 'vxl setup --no-input')[0]?.title, '--no-input');
  assert.equal(search(pages, 'machine.store')[0]?.href, '/config#machinestore');
  assert.equal(search(pages, 'Problems.raise_if_any')[0]?.href, '/api#raise_if_any');
  assert.equal(search(pages, 'raise every error')[0]?.title, 'raise_if_any');
});

test('the highlighted page has the exact targets used by search, including nested and repeated blocks', async () => {
  await prepareMarkdown();
  const source = `# Guide

## Setup

<details>
<summary>More commands</summary>

A **sample** paragraph.

- Parent
  - Nested example

| Name | Meaning |
| --- | --- |
| \`rig.wiring.pin_shared\` | A pin is on more than one wire. |

</details>

\`\`\`bash
vxl setup --station
\`\`\`

## Setup

A **sample** paragraph.
`;
  const page = index('/guide', source);
  const { html } = renderMarkdown(source, (link) => link, { api: false, highlight: true });
  const ids = [...html.matchAll(/ id="([^"]+)"/g)].map((match) => match[1]);
  assert.equal(new Set(ids).size, ids.length);
  for (const query of [
    'more commands',
    'sample paragraph',
    'nested example',
    'rig.wiring.pin_shared',
    'vxl setup --station',
    'setup'
  ]) {
    const hits = search([page], query);
    assert.equal(hits.length, ['sample paragraph', 'setup'].includes(query) ? 2 : 1, query);
    for (const hit of hits) assert.ok(ids.includes(hit.href.split('#')[1]), hit.href);
  }
});
