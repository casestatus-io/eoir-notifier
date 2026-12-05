export const DASH = "—";

const numberFormat = new Intl.NumberFormat("en-US");

export function formatCount(n: number | null | undefined): string {
  return n == null ? DASH : numberFormat.format(n);
}

/** Format a duration coarsely, for run lists: "45s", "41m", "2h 05m". */
export function formatDuration(seconds: number | null | undefined): string {
  if (seconds == null) return DASH;
  const s = Math.round(seconds);
  if (s < 60) return `${s}s`;
  const minutes = Math.floor(s / 60);
  if (minutes < 60) return `${minutes}m`;
  return `${Math.floor(minutes / 60)}h ${pad(minutes % 60)}m`;
}

/** Format a duration with seconds under an hour, for sheet timings: "3s", "7m 06s", "1h 02m". */
export function formatDurationPrecise(seconds: number | null | undefined): string {
  if (seconds == null) return DASH;
  const s = Math.round(seconds);
  if (s < 60) return `${s}s`;
  if (s < 3600) return `${Math.floor(s / 60)}m ${pad(s % 60)}s`;
  return formatDuration(s);
}

/** Format an elapsed time as a clock: "01:17:06". */
export function formatClock(seconds: number): string {
  const s = Math.max(0, Math.floor(seconds));
  return [Math.floor(s / 3600), Math.floor((s % 3600) / 60), s % 60].map(pad).join(":");
}

/** Format a rough time remaining: "~2h left", "~1h 30m left", "~4m left". */
export function formatLeft(seconds: number | null | undefined): string | null {
  if (seconds == null) return null;
  if (seconds < 60) return "<1m left";
  const minutes = Math.round(seconds / 60);
  if (minutes < 60) return `~${minutes}m left`;
  // rough: hours to the nearest 10 minutes
  const rounded = Math.round(minutes / 10) * 10;
  const h = Math.floor(rounded / 60);
  const m = rounded % 60;
  return m ? `~${h}h ${m}m left` : `~${h}h left`;
}

export type Tone = "normal" | "warn" | "over";

/** Return how close usage is to a limit: amber from 80%, red at the limit. */
export function usageTone(used: number, limit: number | null | undefined): Tone {
  if (!limit) return "normal";
  const ratio = used / limit;
  if (ratio >= 1) return "over";
  if (ratio >= 0.8) return "warn";
  return "normal";
}

export function usagePercent(used: number, limit: number): number {
  return Math.min(100, Math.round((used / limit) * 100));
}

const dateTime = new Intl.DateTimeFormat("en-US", {
  weekday: "short",
  month: "short",
  day: "numeric",
  hour: "2-digit",
  minute: "2-digit",
  hourCycle: "h23",
});
const timeOnly = new Intl.DateTimeFormat("en-US", { hour: "2-digit", minute: "2-digit", hourCycle: "h23" });
const dayKey = new Intl.DateTimeFormat("en-CA");

/** Format a timestamp in the browser's timezone: "Sat Dec 5, 05:08". */
export function formatDateTime(value: string | Date | null | undefined): string {
  if (value == null) return DASH;
  const parts = Object.fromEntries(dateTime.formatToParts(new Date(value)).map((p) => [p.type, p.value]));
  return `${parts.weekday} ${parts.month} ${parts.day}, ${parts.hour}:${parts.minute}`;
}

/** Like formatDateTime, but "today, 15:00" for a time later today. */
export function formatUpcoming(value: string | Date | null | undefined, now = new Date()): string {
  if (value == null) return DASH;
  const date = new Date(value);
  if (dayKey.format(date) === dayKey.format(now)) return `today, ${timeOnly.format(date)}`;
  return formatDateTime(date);
}

/** Return the browser timezone's short name, such as "EST". */
export function timezoneName(date = new Date()): string {
  const part = new Intl.DateTimeFormat("en-US", { timeZoneName: "short" })
    .formatToParts(date)
    .find((p) => p.type === "timeZoneName");
  return part?.value ?? "local";
}

export function secondsSince(value: string | null | undefined, now: number): number | null {
  return value == null ? null : (now - new Date(value).getTime()) / 1000;
}

export function plural(n: number, one: string, many = `${one}s`): string {
  return `${formatCount(n)} ${n === 1 ? one : many}`;
}

function pad(n: number): string {
  return String(n).padStart(2, "0");
}
