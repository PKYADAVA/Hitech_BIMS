import { MyAttendance } from "@/api/myAttendance";

/**
 * Seconds worked today, or null when the server sent no exact times. Counted
 * on the server's clock: a phone set wrong must not change the figure.
 */
export function workedSeconds(data: MyAttendance, fetchedAt: number, now: number): number | null {
  const { check_in_at: start, check_out_at: end, worked_seconds: worked } = data.today;
  if (!start || !data.now) return null;
  const since = Math.max(0, now - fetchedAt);
  // Only the server knows about breaks, so its total comes first.
  if (worked !== undefined) return worked + (end ? 0 : Math.floor(since / 1000));
  const until = end ? Date.parse(end) : Date.parse(data.now) + since;
  return Math.max(0, Math.floor((until - Date.parse(start)) / 1000));
}

export function formatDuration(seconds: number): string {
  const two = (value: number) => String(value).padStart(2, "0");
  return `${two(Math.floor(seconds / 3600))}h ${two(Math.floor(seconds / 60) % 60)}m ${two(seconds % 60)}s`;
}
