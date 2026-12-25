import type { SpatialUnitId } from '$lib/ui/spatial/units';
import { layoutPrefs } from '@voxel/kit/pane';
import { PrefGroup } from '@voxel/kit/pref';
import { appearancePrefs } from '@voxel/kit/style';
import { Scene } from '@voxel/viewer';

/** Per-browser preferences. The kit owns the appearance and layout groups. `deletes` marks a group with no defaults. */
export class Prefs {
  static readonly general = new PrefGroup('general');
  static readonly viewColors = new PrefGroup('view-colors');
  static readonly colormaps = new PrefGroup('colormaps');
  static readonly myColormaps = new PrefGroup('my-colormaps');
  static readonly channelDisplay = new PrefGroup('channel-display');
  static readonly picks = new PrefGroup('picks');
  static readonly liveView = new PrefGroup('live-view');
  static readonly timingView = new PrefGroup('timing-view');
  static readonly diagnostics = new PrefGroup('diagnostics');

  static readonly GROUPS: readonly { group: PrefGroup; label: string; deletes?: boolean }[] = [
    { group: appearancePrefs, label: 'Appearance' },
    { group: Prefs.general, label: 'General' },
    { group: Prefs.viewColors, label: 'View colors' },
    { group: Prefs.colormaps, label: 'Default colormaps and groups' },
    { group: Prefs.channelDisplay, label: 'Channel display' },
    { group: layoutPrefs, label: 'Layout' },
    { group: Prefs.picks, label: 'Picked wires, light path nodes, timing lanes, run names and station pages' },
    { group: Scene.preferences, label: 'Scene viewer' },
    { group: Prefs.liveView, label: 'Live view' },
    { group: Prefs.timingView, label: 'Timing view' },
    { group: Prefs.diagnostics, label: 'Diagnostics' },
    { group: Prefs.myColormaps, label: 'Delete my colormaps and groups', deletes: true }
  ];

  /** The log's lowest level shown, as a Python logging level, and whether long lines wrap. */
  static readonly logLevel = Prefs.diagnostics.pref<10 | 20 | 30 | 40>('log-level', 20);
  static readonly logWrap = Prefs.diagnostics.pref<boolean>('log-wrap', false);

  static readonly spatialUnit = Prefs.general.pref<SpatialUnitId>('distance', 'mm');

  /** The item last picked on a page, by instrument. */
  static readonly wirePicks = Prefs.picks.pref<Record<string, string>>('wires', {});
  static readonly lightPicks = Prefs.picks.pref<Record<string, string>>('light', {});
  static readonly timingPicks = Prefs.picks.pref<Record<string, string>>('timing', {});
  /** A run name typed on the run card and not yet started, by instrument. A started run clears it. */
  static readonly nameDrafts = Prefs.picks.pref<Record<string, string>>('run-names', {});
  /** The instrument page last shown at each station, by station ID, as its path below the station. */
  static readonly stationPlaces = Prefs.picks.pref<Record<string, string>>('station-places', {});
  /** The last address for each Hub page, including the selected record and filters. */
  static readonly hubPlaces = Prefs.picks.pref<Record<string, string>>('hub-places', {});

  static readonly pageSizes = [100, 200, 500, 1000];
  static pageSize(directory: string) {
    return layoutPrefs.pref(directory + '-page-size', Prefs.pageSizes[0], (value) =>
      Prefs.pageSizes.some((size) => size === value)
    );
  }

  /** The time span of the Stream pane's arrival lanes, in ms. */
  static readonly streamSpan = Prefs.liveView.pref<10_000 | 30_000 | 60_000>('stream-span', 10_000);

  /** What the timing plot shows: the cycles drawn, the sharp shape, sample dots, limit lines, and the unit. */
  static readonly timingRepeats = Prefs.timingView.pref<1 | 2 | 3 | 4>('repeats', 2);
  static readonly timingSharp = Prefs.timingView.pref<boolean>('sharp', false);
  static readonly timingSamples = Prefs.timingView.pref<boolean>('samples', false);
  static readonly timingLimits = Prefs.timingView.pref<boolean>('limits', true);
  static readonly timingUnits = Prefs.timingView.pref<'wire' | 'volts'>('units', 'wire');
}
