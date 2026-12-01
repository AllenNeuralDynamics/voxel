import {
  createHotkey,
  type CreateHotkeyOptions,
  detectPlatform,
  formatForDisplay,
  type HotkeyCallback
} from '@tanstack/svelte-hotkeys';

import { type Shortcut, type ShortcutId, SHORTCUTS } from './registry';

/**
 * Registers a shortcut from the registry while the component lives. An edit or start shortcut never fires while you
 * type; a stop shortcut always fires. A start or stop shortcut fires 1 time while its keys are held. `options`
 * changes these defaults.
 */
export function useShortcut(id: ShortcutId, run: HotkeyCallback, options: CreateHotkeyOptions = {}): void {
  const shortcut: Shortcut = SHORTCUTS[id];
  if (shortcut.platforms && !shortcut.platforms.includes(detectPlatform())) return;
  createHotkey(shortcut.keys, run, {
    ignoreInputs: shortcut.kind !== 'stop',
    requireReset: shortcut.kind !== 'edit',
    meta: { name: shortcut.label },
    ...options
  });
}

/** The keys of a shortcut as people see them, such as "⌘ Z" on a Mac and "Ctrl+Z" on Windows. */
export function shortcutText(id: ShortcutId): string {
  return formatForDisplay(SHORTCUTS[id].keys);
}
