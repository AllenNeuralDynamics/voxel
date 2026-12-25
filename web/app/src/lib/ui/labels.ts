/** Append a short ID only where several records share a name. */
export function distinctLabels(entries: Iterable<readonly [string, string]>) {
  const names = new Map(entries);
  const seen = new Set<string>();
  const duplicates = new Set<string>();
  for (const label of names.values()) {
    if (seen.has(label)) duplicates.add(label);
    seen.add(label);
  }
  for (const [id, label] of names) if (duplicates.has(label)) names.set(id, label + ' (' + id.slice(0, 8) + ')');
  return names;
}

export function summarizeLabels(options: ReadonlyMap<string, string>, chosen: string[], short: boolean) {
  const labels = chosen.map((id) => options.get(id) ?? id);
  return short && labels.length > 1 ? labels[0] + ' +' + (labels.length - 1) : labels.join(', ');
}
