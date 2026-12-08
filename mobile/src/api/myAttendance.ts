import { appendImage } from "@/capture";
import { Platform } from "react-native";
import { http } from "./client";
import { Envelope } from "./types";

export interface MyAttendance {
  no_employee: boolean;
  name: string;
  branch: string;
  designation: string;
  shift: string;
  date: string;
  today: {
    check_in: string;
    check_out: string;
    status: string;
    pending: boolean;
    pending_reason: string;
    hours: string;
    remarks: string;
    photos: { label: string; url: string }[];
  };
  can_check_in: boolean;
  can_check_out: boolean;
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
  }[];
  types: { value: string; label: string }[];
  selfie_required: boolean;
}

export type PunchEvent = "check_in" | "check_out";

export interface Punch {
  latitude: string;
  longitude: string;
  attendance_type: string;
  remarks: string;
  /** The selfie's file, when one was taken. */
  photo?: string;
}

export async function fetchMyAttendance() {
  const resp = await http.get<Envelope<MyAttendance>>("/hr/my-attendance");
  return resp.data.data;
}

/**
 * Sent straight to the server, never queued: the server stamps the time it
 * receives the punch, so one held on the phone would record the wrong hour.
 */
export async function punch(event: PunchEvent, { photo, ...fields }: Punch) {
  const form = new FormData();
  Object.entries(fields).forEach(([name, value]) => form.append(name, value));
  if (photo) await appendImage(form, "photo", photo);
  const resp = await http.post<Envelope<{ message: string; time: string; date: string }>>(
    `/hr/my-attendance/${event}`, form,
    { headers: { "Content-Type": Platform.OS === "web" ? undefined : "multipart/form-data" } });
  return resp.data.data;
}
