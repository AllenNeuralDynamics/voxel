import type { PrefGroup } from '@voxel/kit/pref';

import { gizmoStyles, type GizmoStyle } from '../../controls/gizmo/geometry';
import { isLayout, type Layout as OverlayLayout } from '../../overlay';
import type { Columns, Layout } from '../source';

export const columnOptions = ['auto', 1, 2, 3, 4] as const;
export const paletteModes = ['compact', 'standard'] as const;
type PaletteMode = (typeof paletteModes)[number];
export const styleLabel = (style: string) => style.charAt(0).toUpperCase() + style.slice(1);

/** Without a preference group each viewer has independent, in-memory controls. */
function setting<T>(group: PrefGroup | undefined, name: string, initial: T, check?: (value: unknown) => boolean) {
  if (group) return group.pref(name, initial, check);
  let value = $state.raw(initial);
  return {
    get: () => value,
    set: (next: T) => {
      value = next;
    }
  };
}

/** Shared by the toolbar, context menu and every panel in one viewer. */
export class Display {
  readonly layout;
  readonly columns;
  readonly gizmo;
  readonly placements;
  navigator = $state(true);
  readonly palette;
  scale = $state(true);
  coordinates = $state(true);

  constructor(group: PrefGroup | undefined, key: string, initial: { layout?: Layout; columns?: Columns }) {
    function pref<T>(name: string, value: T, check: (v: unknown) => boolean) {
      return setting(group, key + '/' + name, value, check);
    }
    this.layout = pref<Layout>(
      'channels',
      initial.layout ?? 'overlay',
      (value) => value === 'overlay' || value === 'split'
    );
    this.columns = pref<Columns>('columns', initial.columns ?? 'auto', (value) =>
      columnOptions.some((n) => n === value)
    );
    this.palette = pref<PaletteMode>('palette', 'standard', (value) => paletteModes.some((mode) => mode === value));
    this.gizmo = pref<GizmoStyle>('gizmo', 'cube', (value) => gizmoStyles.some((style) => style === value));
    this.placements = {
      overlay: pref<OverlayLayout>('overlay', {}, isLayout),
      split: pref<OverlayLayout>('split', {}, isLayout)
    };
  }
}
