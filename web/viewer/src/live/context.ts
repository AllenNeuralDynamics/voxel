import { createContext, onMount } from 'svelte';
import type { SvelteMap } from 'svelte/reactivity';

import type { PlanePoint, XYZ } from '../geometry/plane';
import type { Image } from './images';
import type { Plane, Viewport } from './plane.svelte';
import type { Draw, Renderer } from './renderer';

export interface ViewerContext {
  readonly plane: Plane;
  readonly width: number;
  readonly height: number;
  readonly panels: ReadonlySet<PanelContext>;
  readonly active: PanelContext | undefined;
  readonly hovered: PanelContext | undefined;
}
export interface PanelContext {
  readonly images: readonly Image[];
  readonly width: number;
  readonly height: number;
  readonly viewport: Viewport;
  readonly cursor: PlanePoint | null;
  readonly position: XYZ | null;
  readonly magnification: number | undefined;
  focus(): void;
}

type Control = 'gizmo' | 'navigator' | 'palette' | 'coordinates' | 'scale';
export interface InspectionPanel extends PanelContext {
  readonly draws: readonly Draw[];
  readonly canZoomIn: boolean;
  zoomIn(at: PlanePoint): void;
  zoomBy(factor: number): void;
  activate(): void;
}

export const [getViewer, provideViewer] = createContext<{
  readonly plane: Plane;
  readonly width: number;
  readonly height: number;
  readonly panels: Set<InspectionPanel>;
  active: InspectionPanel | undefined;
  readonly hovered: InspectionPanel | undefined;
  readonly renderer: Renderer | undefined;
  readonly mounted: SvelteMap<Control, number>;
}>();
export function useViewer(): ViewerContext {
  return getViewer();
}

/** Only offer settings for controls present in this composition. */
export function useControl(control: Control) {
  const viewer = getViewer();
  onMount(() => {
    const { mounted } = viewer;
    mounted.set(control, (mounted.get(control) ?? 0) + 1);
    return () => {
      const remaining = (mounted.get(control) ?? 1) - 1;
      if (remaining) mounted.set(control, remaining);
      else mounted.delete(control);
    };
  });
  return viewer;
}

export const [getPanel, providePanel] = createContext<InspectionPanel>();

export function usePanel(): PanelContext {
  return getPanel();
}
