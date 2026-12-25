import { page } from '$app/state';
import { useShortcut } from '$lib/ui/shortcuts';
import { layoutPrefs } from '@voxel/kit/pane';

import { useStation } from './context';

/** Pane sizes in rem. The window scrolls sideways when narrower than both `min` widths. */
export const LAYOUT = {
  page: { min: 36, startMax: 80 },
  live: { min: 40 },
  dock: { min: 12, start: 17 }
} as const;

/** One per window. Docked Live uses the Station window's controls. */
export function useStageBar(pane: 'station' | 'live') {
  const station = useStation();
  const visible = layoutPrefs.pref(`stage-bar:${pane}`, true);
  const ranges = layoutPrefs.pref(`stage-ranges:${pane}`, pane === 'station');

  // Browsing a closed instrument must never expose move controls for a different one.
  function available() {
    const session = station.session;
    return !!session && (!page.params.instrument || page.params.instrument === session.instrument.name);
  }

  function toggle() {
    if (available()) visible.set(!visible.get());
  }

  useShortcut('stageBar', toggle);
  return {
    pane,
    ranges,
    toggle,
    get available() {
      return available();
    },
    get shown() {
      return available() && visible.get();
    }
  };
}

export type StageBarSettings = ReturnType<typeof useStageBar>;
