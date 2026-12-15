/**
 * Log out is refused while a shift is open: it would stop the route recording and
 * leave the day without a punch out. A session the server rejects still ends.
 */
import { useQuery } from "@tanstack/react-query";
import { useRef } from "react";

import { fetchMyAttendance, MyAttendance } from "@/api/myAttendance";
import { RESOURCE_TABS } from "@/api/permissions";
import { useAuthStore } from "@/store/authStore";
import { usePermissionsStore } from "@/store/permissionsStore";
import { confirm, notify } from "@/ui/confirm";

import { usePendingPunch } from "./pendingPunch";
import { isPunchedIn } from "./tripGate";

/** How long log out waits for the server before going by what the phone last heard. */
const WAIT_MS = 4000;

/** The pop-up for logging out while still punched in. */
export async function askToPunchOut(openAttendance: () => void): Promise<void> {
  const go = await confirm({
    title: "Punch Out first",
    message: "You are still punched in. Punch Out before logging out.",
    confirmLabel: "Open My Attendance",
  });
  if (go) openAttendance();
}

/** The server's answer if it comes quickly, else the saved one. */
export async function stillPunchedIn(saved: MyAttendance | undefined): Promise<boolean> {
  let timer: ReturnType<typeof setTimeout> | undefined;
  const late = new Promise<undefined>((resolve) => {
    timer = setTimeout(() => resolve(undefined), WAIT_MS);
  });
  const fresh = await Promise.race([fetchMyAttendance().catch(() => undefined), late]);
  clearTimeout(timer);
  return isPunchedIn(fresh ?? saved, new Date());
}

/**
 * Returns a check to run before logging out: true means stop, the pop-up has
 * been shown. Someone who cannot punch out is never held back.
 */
export function useLogoutGate(openAttendance: () => void): () => Promise<boolean> {
  const linked = useAuthStore((s) => !!s.user?.employee);
  const canTab = usePermissionsStore((s) => s.canTab);
  const applies = linked && canTab(RESOURCE_TABS["hr-my-attendance"]);
  const { data } = useQuery({ queryKey: ["my-attendance"], queryFn: fetchMyAttendance, enabled: applies });
  const checking = useRef(false);
  const user = useAuthStore((s) => String(s.user?.id ?? ""));
  return async () => {
    // A saved Punch Out would be stranded: it can only be sent by this login.
    if (usePendingPunch.getState().pending?.user === user) {
      await notify("Punch Out not sent yet",
        "Connect to the internet and let your punch out be sent before logging out.");
      return true;
    }
    if (!applies) return false;
    if (checking.current) return true; // a second tap while the first is being answered
    checking.current = true;
    try {
      if (!(await stillPunchedIn(data))) return false;
      await askToPunchOut(openAttendance);
      return true;
    } finally {
      checking.current = false;
    }
  };
}
