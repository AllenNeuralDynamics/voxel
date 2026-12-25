import { createContext } from 'svelte';

import type { Hub } from '$lib/models/hub.svelte';
import type { Station } from '$lib/models/station.svelte';

import type { Directory } from './list-navigation.svelte';

export const [useHub, provideHub] = createContext<Hub>();
export interface HubLayout {
  directory?: Directory;
}
export const [useHubLayout, provideHubLayout] = createContext<HubLayout>();
export const [useStation, provideStation] = createContext<Station>();
// The run card and Live actions can both request a stop in this station window.
export const [useStopConfirmation, provideStopConfirmation] = createContext<{ acquisitionId: string | null }>();
