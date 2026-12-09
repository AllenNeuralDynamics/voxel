import type { StorageSpec } from '$lib/core/spim.svelte';
import { layoutPrefs } from '@voxel/kit/pane';
import { PrefGroup } from '@voxel/kit/pref';
import { appearancePrefs } from '@voxel/kit/style';

export type SpatialUnit = 'mm' | 'um';

/** Per-browser preferences. The kit owns the appearance and layout groups. `deletes` marks a group with no defaults. */
export class Prefs {
  static readonly general = new PrefGroup('general');
  static readonly viewColors = new PrefGroup('view-colors');
  static readonly colormaps = new PrefGroup('colormaps');
  static readonly myColormaps = new PrefGroup('my-colormaps');
  static readonly channelDisplay = new PrefGroup('channel-display');
  static readonly picks = new PrefGroup('picks');
  static readonly stageView = new PrefGroup('stage-view');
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
    { group: Prefs.picks, label: 'Picked wires, nodes, devices, timing lanes, destinations and run names' },
    { group: Prefs.stageView, label: 'Stage view' },
    { group: Prefs.liveView, label: 'Live view' },
    { group: Prefs.timingView, label: 'Timing view' },
    { group: Prefs.diagnostics, label: 'Diagnostics' },
    { group: Prefs.myColormaps, label: 'Delete my colormaps and groups', deletes: true }
  ];

  /** The log's lowest level shown, as a Python logging level, and whether long lines wrap. */
  static readonly logLevel = Prefs.diagnostics.pref<10 | 20 | 30 | 40>('log-level', 20);
  static readonly logWrap = Prefs.diagnostics.pref<boolean>('log-wrap', false);

  static readonly SPATIAL_UNITS: SpatialUnit[] = ['mm', 'um'];

  static readonly spatialUnit = Prefs.general.pref<SpatialUnit>('distance', 'mm');

  /** The name a run records as its operator. */
  static readonly operator = Prefs.general.pref<string>('operator', '');

  /** The item last picked on a page, by instrument. */
  static readonly wirePicks = Prefs.picks.pref<Record<string, string>>('wires', {});
  static readonly lightPicks = Prefs.picks.pref<Record<string, string>>('light', {});
  static readonly devicePicks = Prefs.picks.pref<Record<string, string>>('devices', {});
  static readonly timingPicks = Prefs.picks.pref<Record<string, string>>('timing', {});
  /** A destination picked on the run card and not yet started, by instrument. A started run clears it. */
  static readonly destinationDrafts = Prefs.picks.pref<Record<string, StorageSpec>>('destinations', {});
  /** A run name typed on the run card and not yet started, by instrument. A started run clears it. */
  static readonly nameDrafts = Prefs.picks.pref<Record<string, string>>('run-names', {});

  /** What the stage view shows: its Layers and Tile colors picks. */
  static readonly stageTasks = Prefs.stageView.pref<boolean>('tasks', true);
  static readonly stageLastRun = Prefs.stageView.pref<boolean>('last-run', false);
  static readonly stagePaths = Prefs.stageView.pref<'off' | 'within' | 'all'>('paths', 'all');
  static readonly stageZones = Prefs.stageView.pref<'off' | 'lines' | 'areas'>('zones', 'lines');
  static readonly tileColors = Prefs.stageView.pref<'auto' | 'status' | 'zones'>('tile-colors', 'auto');

  /** How the live view lays out its panels: a plane's channels overlaid or side by side, and the columns. */
  static readonly liveChannels = Prefs.liveView.pref<'overlay' | 'split'>('channels', 'overlay');
  static readonly liveColumns = Prefs.liveView.pref<'auto' | 1 | 2 | 3 | 4>('columns', 'auto');
  static readonly liveAxes = Prefs.liveView.pref<boolean>('axes', true);
  /** The time span of the Stream pane's arrival lanes, in ms. */
  static readonly streamSpan = Prefs.liveView.pref<10_000 | 30_000 | 60_000>('stream-span', 10_000);

  /** What the timing plot shows: the cycles drawn, the sharp shape, sample dots, limit lines, and the unit. */
  static readonly timingRepeats = Prefs.timingView.pref<1 | 2 | 3 | 4>('repeats', 2);
  static readonly timingSharp = Prefs.timingView.pref<boolean>('sharp', false);
  static readonly timingSamples = Prefs.timingView.pref<boolean>('samples', false);
  static readonly timingLimits = Prefs.timingView.pref<boolean>('limits', true);
  static readonly timingUnits = Prefs.timingView.pref<'wire' | 'volts'>('units', 'wire');

  static spatialUnitLabel(unit: SpatialUnit): string {
    return unit === 'um' ? 'µm' : unit;
  }
}
