import type { MetadataType, Procedure } from '$lib/api/generated';

export function manualProcedures(types: MetadataType[]) {
  return types.filter(({ id }) => id !== 'voxel-imaging');
}

interface HistoryEntry {
  id: string;
  procedures: Procedure[];
}

/**
 * The Hub sends procedures in ascending start order. Group tasks at the start of
 * the sample's first task in each run. Reverse only the cards, never the tasks.
 */
export function historyEntries(history: Procedure[]): HistoryEntry[] {
  const entries = new Map<string, HistoryEntry>();
  for (const procedure of history) {
    const id = procedure.acquisition ? 'run/' + procedure.acquisition.acquisition_id : 'procedure/' + procedure.id;
    const entry = entries.get(id);
    if (entry) entry.procedures.push(procedure);
    else entries.set(id, { id, procedures: [procedure] });
  }
  return [...entries.values()].reverse();
}

/** Keep repeated ID parameters short enough for a GET request. */
export function batches(ids: string[]) {
  const groups: string[][] = [];
  const unique = [...new Set(ids)];
  for (let i = 0; i < unique.length; i += 80) groups.push(unique.slice(i, i + 80));
  return groups;
}
