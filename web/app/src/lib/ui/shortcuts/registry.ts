/**
 * Every shortcut of the station app, in 1 place. The handlers and the tooltips read from it, so 2 shortcuts cannot
 * take the same keys. It is plain TypeScript, so tests can run it.
 */
import type { Hotkey } from '@tanstack/svelte-hotkeys';

/** Only edit shortcuts repeat while the keys are held. */
export type ShortcutKind = 'edit' | 'view' | 'start' | 'stop';

export type Platform = 'mac' | 'windows' | 'linux';

export interface Shortcut {
  keys: Hotkey;
  label: string;
  kind: ShortcutKind;
  /** The platforms that it works on. All when it is not set. */
  platforms?: readonly Platform[];
}

export const SHORTCUTS = {
  undo: { keys: 'Mod+Z', label: 'Undo', kind: 'edit' },
  redo: { keys: 'Mod+Shift+Z', label: 'Redo', kind: 'edit' },
  redoWithY: { keys: 'Control+Y', label: 'Redo', kind: 'edit', platforms: ['windows', 'linux'] },
  stageBar: { keys: 'Shift+S', label: 'Stage bar', kind: 'view' },
  diagnostics: { keys: 'Shift+D', label: 'Diagnostics', kind: 'view' },
  searchList: { keys: '/', label: 'Search list', kind: 'view' },
  filterList: { keys: 'F', label: 'Filter list', kind: 'view' },
  backToList: { keys: 'Escape', label: 'Return to list', kind: 'view' },
  startLive: { keys: 'Mod+Enter', label: 'Start preview', kind: 'start' },
  stop: { keys: 'Mod+.', label: 'Stop', kind: 'stop' }
} as const satisfies Record<string, Shortcut>;

export type ShortcutId = keyof typeof SHORTCUTS;

/** The pairs of shortcuts that take the same keys on a platform, such as "undo and redo on mac". */
export function conflicts(shortcuts: Readonly<Record<string, Shortcut>>): string[] {
  const modifiers = ['Control', 'Alt', 'Shift', 'Meta'];
  // `Mod` becomes the key of the platform, the modifiers go in 1 order, and the key goes in upper case.
  const keysOn = (shortcut: Shortcut, platform: Platform): string | undefined => {
    if (shortcut.platforms && !shortcut.platforms.includes(platform)) return undefined;
    const parts = shortcut.keys
      .split('+')
      .map((part) => (part === 'Mod' ? (platform === 'mac' ? 'Meta' : 'Control') : part));
    const keys = parts.filter((part) => !modifiers.includes(part)).map((part) => part.toUpperCase());
    return [...modifiers.filter((modifier) => parts.includes(modifier)), ...keys].join('+');
  };
  const entries = Object.entries(shortcuts);
  const found: string[] = [];
  entries.forEach(([firstId, first], index) => {
    for (const [secondId, second] of entries.slice(index + 1)) {
      const platform = (['mac', 'windows', 'linux'] as const).find((platform) => {
        const keys = keysOn(first, platform);
        return keys !== undefined && keys === keysOn(second, platform);
      });
      if (platform) found.push(`${firstId} and ${secondId} on ${platform}`);
    }
  });
  return found;
}
