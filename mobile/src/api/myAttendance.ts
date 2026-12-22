import { appendImage } from "@/capture";
import { Platform } from "react-native";
import { http } from "./client";
import { Envelope } from "./types";

export interface MyAttendance {
  no_employee: boolean;
  /** BIMS stays closed until Punch In. Missing from an older server. */
  punch_required?: boolean;
  name: string;
  branch: string;
  designation: string;
  shift: string;
  date: string;
  /** The server's clock when it answered. A server before this sends no exact times. */
  now?: string | null;
  today: {
    check_in: string;
    check_out: string;
    check_in_at?: string | null;
    check_out_at?: string | null;
    /** The punch in still running, and the time punched in as of `now`, breaks left out. */
    since?: string;
    worked_seconds?: number;
    status: string;
    /** Missing from an older server. */
    late?: boolean;
    pending: boolean;
    pending_reason: string;
    hours: string;
    remarks: string;
    /** Chosen at Punch In; absent from an older server. */
    attendance_type?: string;
    photos: { label: string; url: string }[];
  };
  can_check_in: boolean;
  can_check_out: boolean;
  /** Set when the day is about to be closed by itself; absent from an older server. */
  auto_punch_out?: { closes_at?: string; closes_display?: string };
  /** Why checking in is refused: a day never checked out. */
  blocked: string;
  month: {
    rate: number;
    present: number;
    late: number;
    half_day: number;
    absent: number;
    working_days: number;
  };
  week: {
    date_display: string;
    check_in_display: string;
    check_out_display: string;
    hours_display: string;
    status: string;
    late?: boolean;
  }[];
  types: { value: string; label: string }[];
  selfie_required: boolean;
  /** Missing from a server older than the three-way setting. */
  selfie_mode?: "off" | "optional" | "mandatory";
}

export type PunchEvent = "check_in" | "check_out";

export interface Punch {
  latitude: string;
  longitude: string;
  attendance_type: string;
  remarks: string;
  /** The selfie's file, when one was taken. */
  photo?: string;
  /** Only for a Punch Out saved without signal: when it was made. */
  occurred_at?: string;
}

export async function fetchMyAttendance() {
  const resp = await http.get<Envelope<MyAttendance>>("/hr/my-attendance");
  return resp.data.data;
}

/**
 * The server stamps the time it receives a punch. Only a Punch Out made without
 * signal is held on the phone, and it says when it was made
 * (attendance/pendingPunch.ts).
 */
export async function punch(event: PunchEvent, fields: Punch) {
  return (await postPunch(event, fields)).data.data;
}

/** The whole answer, for a caller that has to check it (attendance/pendingPunch.ts). */
export async function postPunch(event: PunchEvent, { photo, ...fields }: Punch, ref?: string) {
  const form = new FormData();
  Object.entries(fields).forEach(([name, value]) => form.append(name, value));
  if (photo) await appendImage(form, "photo", photo);
  return http.post<Envelope<{ message: string; time: string; date: string }>>(
    `/hr/my-attendance/${event}`, form,
    {
      headers: {
        "Content-Type": Platform.OS === "web" ? undefined : "multipart/form-data",
        // The server performs a request of one name once (api/middleware.py).
        ...(ref ? { "Idempotency-Key": ref } : {}),
      },
    });
}

/** "I am still working": the automatic Punch Out starts counting again. */
export async function confirmStillWorking() {
  const resp = await http.post<Envelope<{ message: string; next_check: string }>>(
    "/hr/my-attendance/still-working");
  return resp.data.data;
}
