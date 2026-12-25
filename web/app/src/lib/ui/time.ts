// Dates, times and durations, as the station shows them.

export const date = (at: Date): string =>
  at.toLocaleDateString([], { weekday: 'short', day: 'numeric', month: 'short', year: 'numeric' });
export const time = (at: Date): string => at.toLocaleTimeString([], { hour12: false });
export const shortTime = (at: Date): string =>
  at.toLocaleTimeString([], { hour12: false, hour: '2-digit', minute: '2-digit' });
export const moment = (iso: string | null): string => (iso ? `${date(new Date(iso))}, ${time(new Date(iso))}` : '–');
/** A time, as short as its day allows: "06:10", "Yesterday 16:20", "Tomorrow 08:00" or "Dec 15, 08:30". */
export const when = (iso: string): string => {
  const at = new Date(iso);
  const days = Math.round((new Date().setHours(0, 0, 0, 0) - new Date(iso).setHours(0, 0, 0, 0)) / 86_400_000);
  const day = days === 0 ? '' : days === 1 ? 'Yesterday ' : days === -1 ? 'Tomorrow ' : null;
  return day === null
    ? `${at.toLocaleDateString([], { month: 'short', day: 'numeric' })}, ${shortTime(at)}`
    : `${day}${shortTime(at)}`;
};
/** The time from `from` to `to`, such as "40 s", "17 min", "5 h 20 min" or "3 d 4 h". */
export const took = (from: string | null, to: string | null): string => {
  if (!from || !to) return '–';
  const seconds = Math.round((Date.parse(to) - Date.parse(from)) / 1000);
  if (seconds < 60) return `${seconds} s`;
  const minutes = Math.round(seconds / 60);
  const [hours, rest] = [Math.floor(minutes / 60), minutes % 60];
  if (hours >= 24) return hours % 24 === 0 ? `${hours / 24} d` : `${Math.floor(hours / 24)} d ${hours % 24} h`;
  return hours === 0 ? `${minutes} min` : rest === 0 ? `${hours} h` : `${hours} h ${rest} min`;
};
