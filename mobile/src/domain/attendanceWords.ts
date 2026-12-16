/**
 * The person's own day in plain words. The website says the same
 * (hr/templatetags/custom_filters.py: attendance_words); HR's reports keep theirs.
 */
export function attendanceWords(status: string, late = false): string {
  if (!status || status === "Not Checked In") return "Attendance not marked";
  if (status === "On Duty") return late ? "Marked late" : "Attendance marked";
  if (status === "Present") return "Attendance marked";
  if (status === "Late In") return "Marked late";
  if (status === "Half Day") return "Half day";
  return status;
}

/** The colour a badge of these words carries. */
export function attendanceTone(words: string): "success" | "warning" | "danger" | "neutral" {
  if (/absent/i.test(words)) return "danger";
  if (/not marked|late|half/i.test(words)) return "warning";
  return /marked|present/i.test(words) ? "success" : "neutral";
}
