/** Svelte contexts of the station window. Each getter throws if no ancestor provided it. */
import { createContext } from 'svelte';

import type { SpimSession } from '$lib/core/spim.svelte';
import { Station } from '$lib/core/station.svelte';
import { ChannelPrefs } from '$lib/features/live-view/channel-prefs.svelte';
import { Colormaps } from '$lib/features/live-view/colormaps.svelte';
import { LiveView } from '$lib/features/live-view/live-view.svelte';
import { ShownProfile } from '$lib/features/profiles/shown-profile.svelte';
import { RunFolders } from '$lib/features/run/run-folders.svelte';
import { Marks } from '$lib/features/stage/marks.svelte';
import { OutlineFocus } from '$lib/features/stage/outline-focus.svelte';
import { AppBar, type AppBarContent } from '$lib/shell/app-bar.svelte';
import { InstrumentSelection } from '$lib/shell/selection.svelte';
import { FailureList } from '$lib/ui/failures.svelte';

const [getVoxelStation, setVoxelStation] = createContext<Station>();
const [getInstrumentSelection, setInstrumentSelection] = createContext<InstrumentSelection>();
const [getAppBar, setAppBar] = createContext<AppBar>();
const [getChannelPrefs, setChannelPrefs] = createContext<ChannelPrefs>();
const [getColormaps, setColormaps] = createContext<Colormaps>();
const [getMarks, setMarks] = createContext<Marks>();
const [getShownProfile, setShownProfile] = createContext<ShownProfile>();
const [getLiveView, setLiveView] = createContext<LiveView>();
const [getFailures, setFailures] = createContext<FailureList>();
const [getOutlineFocus, setOutlineFocus] = createContext<OutlineFocus>();
const [getRunFolders, setRunFolders] = createContext<RunFolders>();

export {
  getChannelPrefs,
  getColormaps,
  getFailures,
  getInstrumentSelection,
  getLiveView,
  getMarks,
  getOutlineFocus,
  getRunFolders,
  getShownProfile,
  getVoxelStation
};

/** The caller starts the station with `initialize()`. */
export function provideStationContext(): Station {
  return setVoxelStation(new Station());
}

export function provideInstrumentSelection(
  station: Station,
  params: () => { stationId: string; instrument?: string }
): InstrumentSelection {
  return setInstrumentSelection(new InstrumentSelection(station, params));
}

export function provideFailures(station: Station): FailureList {
  return setFailures(new FailureList(station));
}

export function provideMarks(): Marks {
  return setMarks(new Marks());
}

/** The caller disposes it when its page goes. */
export function provideRunFolders(session: () => SpimSession | undefined): RunFolders {
  return setRunFolders(new RunFolders(session));
}

export function provideOutlineFocus(): OutlineFocus {
  return setOutlineFocus(new OutlineFocus());
}

export function provideColormaps(): Colormaps {
  return setColormaps(new Colormaps());
}

export function provideChannelPrefs(station: Station, colormaps: Colormaps): ChannelPrefs {
  return setChannelPrefs(new ChannelPrefs(station, colormaps));
}

/** The caller disposes it when its page goes. */
export function provideLiveView(station: Station, stationId: string, prefs: ChannelPrefs): LiveView {
  return setLiveView(new LiveView(station, stationId, prefs));
}

export function provideShownProfile(station: Station): ShownProfile {
  return setShownProfile(new ShownProfile(station));
}

export function provideAppBar(): AppBar {
  return setAppBar(new AppBar());
}

/** Sets the app bar while the page is shown. `content` is reactive. */
export function useAppBar(content: () => AppBarContent): void {
  const bar = getAppBar();
  // The next page may set its content before this one unmounts, so clear only our own.
  $effect(() => {
    const mine = content();
    bar.content = mine;
    return () => {
      if (bar.content === mine) bar.content = { crumbs: [] };
    };
  });
}
