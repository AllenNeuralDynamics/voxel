// Dates, times and durations, as the station shows them.

export const date = (at: Date): string =>
  at.toLocaleDateString([], { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' });
export const time = (at: Date): string => at.toLocaleTimeString([], { hour12: false });
export const shortTime = (at: Date): string =>
  at.toLocaleTimeString([], { hour12: false, hour: '2-digit', minute: '2-digit' });
export const moment = (iso: string | null): string => (iso ? `${date(new Date(iso))}, ${time(new Date(iso))}` : '–');
export const took = (from: string | null, to: string | null): string => {
  if (!from || !to) return '–';
  const seconds = Math.round((Date.parse(to) - Date.parse(from)) / 1000);
  return seconds < 90
    ? `${seconds} s`
    : seconds < 5400
      ? `${Math.round(seconds / 60)} min`
      : `${(seconds / 3600).toFixed(1)} h`;
};
