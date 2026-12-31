import { useState } from "react";

import { MyAttendance, punch, PunchEvent } from "@/api/myAttendance";
import { PunchedOut, punchOutNow } from "@/attendance/pendingPunch";
import { selfieMode, takeSelfie } from "@/attendance/selfie";
import { CapturedImage, LocationUnavailableError, requireLocation } from "@/capture";
import { queryClient } from "@/query/queryClient";
import { useAuthStore } from "@/store/authStore";
import {
  allowRouteRecording, offerAlwaysAllow, offerBatteryUnrestricted, refreshRouteRecording, stopRouteRecording,
  useRouteStore,
} from "@/tracking/routeRecording";
import { confirm, notify } from "@/ui/confirm";

export const PUNCH_NAMES: Record<PunchEvent, string> = { check_in: "Punch In", check_out: "Punch Out" };

/** The Punch In button, on Home and on My Attendance alike. */
export const PUNCH_IN_COLOUR = "#1abc9c"; // teal green

/** The server and the website say "check in"; the app says "punch in". */
export function punchWords(text: string): string {
  return text.replace(/\b(check)(ed|ing)?([ -]?)(in|out)\b/gi, (_all, check, ending, gap, way) => {
    const punch = check[0] === "C" ? "Punch" : "punch";
    return `${punch}${ending ?? ""}${gap}${way}`;
  });
}

/**
 * One check-in or check-out, the same from Home and from My Attendance:
 * location, selfie, a confirmation, then route recording follows.
 */
export function usePunch(data: MyAttendance | undefined, reload: () => Promise<unknown>) {
  /** What is happening now; empty when idle. */
  const [busy, setBusy] = useState("");
  const userId = useAuthStore((s) => String(s.user?.id ?? ""));

  const record = async (
    event: PunchEvent,
    fields: { attendance_type: string; remarks: string },
    onSent?: () => void,
  ) => {
    if (!data || busy) return;
    try {
      setBusy("Finding your location…");
      const point = await requireLocation({ high: true });
      const mode = selfieMode(data);
      let shot: CapturedImage | null = null;
      if (mode !== "off") {
        setBusy("Taking your selfie…");
        const taken = await takeSelfie({ required: mode === "mandatory" });
        if (taken.kind === "back") return;
        if (taken.kind === "photo") shot = taken.image;
        else if (mode === "mandatory") {
          notify("Selfie needed", `A selfie is required to ${PUNCH_NAMES[event].toLowerCase()}.`);
          return;
        }
      }
      if (!(await confirm({
        title: `${PUNCH_NAMES[event]}?`,
        message: `Are you sure you want to ${PUNCH_NAMES[event].toLowerCase()}?`,
        confirmLabel: PUNCH_NAMES[event],
      }))) return;
      setBusy("Sending…");
      const sending = {
        ...fields, latitude: point.latitude, longitude: point.longitude, photo: shot?.uri,
      };
      let done: PunchedOut;
      if (event === "check_out") {
        // Kept on the phone before it is sent: only a confirmed reply lets it go.
        const result = await punchOutNow({ ...sending, user: userId, occurred_at: new Date().toISOString() });
        if (result.state === "refused") throw result.error;
        if (result.state === "kept") {
          await stopRouteRecording().catch(() => {});
          onSent?.();
          notify("Punch Out saved", result.noSignal
            ? "No internet. It is kept on this phone and will be sent when you are back online."
            : "The server has not confirmed it. It is kept on this phone and will be sent again.");
          return;
        }
        done = result.done;
      } else {
        done = await punch(event, sending);
      }
      // At once, not after asking the server: the signal may drop right here.
      if (event === "check_out") await stopRouteRecording().catch(() => {});
      onSent?.();
      notify(punchWords(done.message), `${done.date} ${done.time}`);
      queryClient.invalidateQueries({ queryKey: ["resource"] });
      await reload();
      // Starts recording after a check-in; after a check-out, sends what is left.
      await refreshRouteRecording(userId);
      if (useRouteStore.getState().state === "needs_permission") await allowRouteRecording(userId);
      else await offerAlwaysAllow();
      // Asked of everyone, once, after a Punch In: it says nothing about why.
      if (event === "check_in") await offerBatteryUnrestricted();
    } catch (e) {
      if (e instanceof LocationUnavailableError) {
        notify("Location needed", "Turn on location and allow this app to use it, then try again.");
      } else {
        notify("Not recorded", punchWords((e as Error).message));
      }
    } finally {
      setBusy("");
    }
  };

  return { busy, record };
}
