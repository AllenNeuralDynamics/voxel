import assert from 'node:assert/strict';
import { test } from 'node:test';

import { conflicts, type Shortcut, SHORTCUTS } from './registry.ts';

test('no 2 shortcuts take the same keys', () => {
  assert.deepEqual(conflicts(SHORTCUTS), []);
});

test('Mod is ⌘ on a Mac and Ctrl elsewhere, so a clash can be on 1 platform only', () => {
  const shortcuts: Record<string, Shortcut> = {
    save: { keys: 'Mod+S', label: 'Save', kind: 'edit' },
    windowsSave: { keys: 'Control+S', label: 'Save', kind: 'edit' },
    macSave: { keys: 'Meta+S', label: 'Save', kind: 'edit', platforms: ['mac'] }
  };
  assert.deepEqual(conflicts(shortcuts), ['save and windowsSave on windows', 'save and macSave on mac']);
});
