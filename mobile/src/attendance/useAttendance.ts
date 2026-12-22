/**
 * My Attendance as the app should show it: the server's answer, with a Punch Out
 * still waiting on this phone already applied.
 */
import { onlineManager, useQuery } from "@tanstack/react-query";
import { useEffect, useState } from "react";

import { fetchMyAttendance } from "@/api/myAttendance";
import { useAuthStore } from "@/store/authStore";

import { usePendingPunch, withPendingPunch } from "./pendingPunch";

export function useAttendance(enabled = true) {
  const query = useQuery({ queryKey: ["my-attendance"], queryFn: fetchMyAttendance, enabled });
  const user = useAuthStore((s) => String(s.user?.id ?? ""));
  const pending = usePendingPunch((s) => s.pending);
  const data = withPendingPunch(query.data, pending, user);
  return { query, data, waiting: data !== query.data };
}

/** Is the phone on the network? */
export function useOnline(): boolean {
  const [online, setOnline] = useState(onlineManager.isOnline());
  useEffect(() => {
    setOnline(onlineManager.isOnline());
    return onlineManager.subscribe(setOnline);
  }, []);
  return online;
}

/** What the Home card says while a Punch Out is saved on the phone and the server has not confirmed it. */
export function waitingLine(online: boolean): string {
  return online
    ? "Waiting for the server to confirm. Open My Attendance and pull down to try again."
    : "Waiting to send: connect to the internet";
}

/** What to say about being offline during a shift; empty when there is nothing to say. */
export function offlineLine(online: boolean, onShift: boolean, recording: boolean): string {
  if (online || !onShift) return "";
  return recording ? "Offline — will sync when you are online"
    : "Offline — Punch Out will be saved on this phone";
}
