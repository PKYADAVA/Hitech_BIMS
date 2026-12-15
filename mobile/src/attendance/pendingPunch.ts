/**
 * A Punch Out made without signal: kept on the phone with the time it was made,
 * and sent when the server can be reached. Punching in is never kept.
 */
import AsyncStorage from "@react-native-async-storage/async-storage";
import * as FileSystem from "expo-file-system/legacy";
import { create } from "zustand";

import { MyAttendance, punch } from "@/api/myAttendance";
import { queryClient } from "@/query/queryClient";
import { notify } from "@/ui/confirm";

const KEY = "bims.punch.pending";

export interface PendingPunch {
  user: string;
  /** When Punch Out was tapped, on the phone's clock. */
  occurred_at: string;
  latitude: string;
  longitude: string;
  attendance_type: string;
  remarks: string;
  photo?: string;
}

export const usePendingPunch = create<{ pending: PendingPunch | null }>(() => ({ pending: null }));

async function read(): Promise<PendingPunch | null> {
  try {
    return JSON.parse((await AsyncStorage.getItem(KEY)) ?? "null");
  } catch {
    return null;
  }
}

async function forget(saved: PendingPunch): Promise<void> {
  await AsyncStorage.removeItem(KEY);
  usePendingPunch.setState({ pending: null });
  if (saved.photo) await FileSystem.deleteAsync(saved.photo, { idempotent: true }).catch(() => {});
}

export async function savePunchOut(saved: PendingPunch): Promise<void> {
  let { photo } = saved;
  // The camera leaves it in the cache, which Android empties when it likes.
  if (photo && FileSystem.documentDirectory) {
    const kept = `${FileSystem.documentDirectory}punch-out-selfie.jpg`;
    await FileSystem.copyAsync({ from: photo, to: kept });
    photo = kept;
  }
  const stored = { ...saved, photo };
  await AsyncStorage.setItem(KEY, JSON.stringify(stored));
  usePendingPunch.setState({ pending: stored });
}

let sending: Promise<boolean> | null = null;

/** Sends ``user``'s saved Punch Out. True while one is still waiting. */
export function sendPendingPunch(user: string): Promise<boolean> {
  if (sending) return sending;
  sending = (async () => {
    const saved = await read();
    usePendingPunch.setState({ pending: saved });
    if (!saved || saved.user !== user) return false;
    const { user: _owner, ...fields } = saved;
    const at = new Date(saved.occurred_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" });
    try {
      await punch("check_out", fields);
      await forget(saved);
      void notify("Punch Out sent", `Your punch out from ${at} is now recorded.`);
    } catch (e) {
      const { status, code, message } = e as { status?: number; code?: string; message?: string };
      // Only our own server's refusal is final; anything else is tried again.
      if ((status !== 400 && status !== 403) || code === "network_error") return true;
      await forget(saved);
      void notify("Punch Out not accepted", `Your punch out from ${at} was refused: ${message} Contact HR.`);
    }
    await queryClient.invalidateQueries({ queryKey: ["my-attendance"] });
    return false;
  })().finally(() => {
    sending = null;
  });
  return sending;
}

/** The day as the person left it: punched out, though the server has not heard. */
export function withPendingPunch(
  data: MyAttendance | undefined, pending: PendingPunch | null, user: string,
): MyAttendance | undefined {
  if (!data || !pending || pending.user !== user || !data.can_check_out) return data;
  const { today } = data;
  const since = data.now ? Math.floor((Date.parse(pending.occurred_at) - Date.parse(data.now)) / 1000) : 0;
  return {
    ...data,
    can_check_in: false,
    can_check_out: false,
    today: {
      ...today,
      check_out: new Date(pending.occurred_at).toLocaleTimeString([], { hour: "2-digit", minute: "2-digit" }),
      check_out_at: pending.occurred_at,
      worked_seconds: today.worked_seconds === undefined ? undefined : today.worked_seconds + Math.max(0, since),
    },
  };
}
