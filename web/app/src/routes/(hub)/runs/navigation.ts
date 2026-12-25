export const RUNS = { base: '/runs', label: 'Runs', preferenceKey: 'runs' } as const;

const paths = {
  data: '',
  details: '/details',
  history: '/history',
  snapshot: '/snapshot',
  configuration: '/snapshot/configuration',
  state: '/snapshot/state'
} as const;
const profilePath = paths.snapshot + '/profiles/';
export type RunDestination = keyof typeof paths | { profile: string };

export function runDestination(route: string | null, profile?: string): RunDestination {
  if (profile && route?.endsWith(profilePath + '[profileId]')) return { profile };
  if (route?.endsWith(paths.configuration)) return 'configuration';
  if (route?.endsWith(paths.state)) return 'state';
  if (route?.endsWith(paths.snapshot)) return 'snapshot';
  if (route?.endsWith(paths.history)) return 'history';
  return route?.endsWith(paths.details) ? 'details' : 'data';
}

export function runSection(destination: RunDestination) {
  return typeof destination === 'object' || destination === 'state' || destination === 'configuration'
    ? 'snapshot'
    : destination;
}

export function runPath(id: string, query: string, destination: RunDestination = 'data') {
  const path =
    typeof destination === 'object' ? profilePath + encodeURIComponent(destination.profile) : paths[destination];
  return RUNS.base + '/' + id + path + query;
}

export function runPlaceHref(saved?: string) {
  if (!saved) return RUNS.base;
  const [path] = saved.split(/[?#]/);
  if (path === RUNS.base) return saved;
  const [, base, run, ...suffix] = path.split('/');
  if (!path.startsWith('/') || '/' + base !== RUNS.base || !run || path.split('/').some((s) => s === '.' || s === '..'))
    return RUNS.base;
  const part = suffix.length ? '/' + suffix.join('/') : '';
  return Object.values(paths).some((p) => p === part) ||
    (part.startsWith(profilePath) && suffix.length === 3 && !!suffix[2])
    ? saved
    : RUNS.base;
}

export function volumeIndex(hash: string, length: number) {
  const match = /^#volume-(\d+)$/.exec(hash);
  if (match && Number(match[1]) < length) return Number(match[1]);
}

// The left pane can show a compact list before the full table fits.
export const listMin = 28.5;
export const tableMin = 44;
export const detailMin = 43;

export function detailWidth(room: number) {
  // Prefer a table when it fits. Let the right pane grow again on wide screens.
  return Math.max(detailMin, Math.min(room - tableMin, room * 0.44, Math.max(44, room - 101.5)));
}
