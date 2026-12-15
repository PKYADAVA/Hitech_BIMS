import { MyAttendance } from "@/api/myAttendance";
import { RESOURCE_TABS } from "@/api/permissions";
import { useAuthStore } from "@/store/authStore";
import { usePermissionsStore } from "@/store/permissionsStore";
import { confirm } from "@/ui/confirm";

import { useAttendance } from "./useAttendance";

export const PUNCH_IN_FIRST = "Punch In first to start a trip.";

/** The pop-up for a trip started before punching in. */
export async function askToPunchIn(openAttendance: () => void): Promise<void> {
  const go = await confirm({
    title: "Punch In first",
    message: "You need to punch in before starting a trip.",
    confirmLabel: "Open My Attendance",
  });
  if (go) openAttendance();
}

/** The server takes a Punch Out for this long, so a night shift ends the next day. */
const MAX_SHIFT_MS = 16 * 60 * 60 * 1000;

/**
 * Is a shift open now? A saved answer from an earlier day counts only while
 * that shift could still be running.
 */
export function isPunchedIn(data: MyAttendance | undefined, now: Date): boolean {
  if (!data || data.no_employee || !data.can_check_out) return false;
  const two = (value: number) => String(value).padStart(2, "0");
  const date = `${now.getFullYear()}-${two(now.getMonth() + 1)}-${two(now.getDate())}`;
  if (data.date === date) return true;
  const started = Date.parse(data.today?.check_in_at ?? "");
  return now.getTime() - started < MAX_SHIFT_MS; // false when the time is unknown
}

/** Is there no shift open? */
export function needsPunchIn(data: MyAttendance | undefined, today: Date): boolean {
  // Nothing known yet: let the server, which holds the rule, decide.
  if (!data || data.no_employee) return false;
  return !isPunchedIn(data, today);
}

/**
 * Whether the signed-in driver must punch in before starting a trip. Someone
 * with no employee record, or without My Attendance, is never asked to.
 */
export function useNeedsPunchIn(): boolean {
  const linked = useAuthStore((s) => !!s.user?.employee);
  const canTab = usePermissionsStore((s) => s.canTab);
  const applies = linked && canTab(RESOURCE_TABS["hr-my-attendance"]);
  const { data } = useAttendance(applies);
  return applies && needsPunchIn(data, new Date());
}
