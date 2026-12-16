import { useEffect } from "react";
import { AppState } from "react-native";

import { punchGateOn } from "@/domain/punchGate";
import { useAuthStore } from "@/store/authStore";

import { useAttendance, useOnline } from "./useAttendance";

/** True while this person must punch in before the app opens. */
export function usePunchGate(signedIn: boolean): boolean {
  const linked = useAuthStore((s) => !!s.user?.employee);
  const applies = signedIn && linked;
  const { query, data } = useAttendance(applies);
  const online = useOnline();
  const { refetch } = query;

  // An app left open overnight comes back to a new day.
  useEffect(() => {
    if (!applies) return undefined;
    const watch = AppState.addEventListener("change", (state) => {
      if (state === "active") refetch();
    });
    return () => watch.remove();
  }, [applies, refetch]);

  return applies && punchGateOn(data, online);
}
