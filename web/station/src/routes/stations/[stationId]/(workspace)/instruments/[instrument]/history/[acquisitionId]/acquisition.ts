import { createContext } from 'svelte';

import type { AcquisitionRecord, ImageLocation, VisitRecord } from '$lib/core/records';

/** The acquisition the History page shows. Its layout sets it, and each tab reads it. */
export const [getShownAcquisition, setShownAcquisition] = createContext<{ readonly record: AcquisitionRecord }>();
