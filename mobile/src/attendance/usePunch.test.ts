import { punchWords } from "./usePunch";

jest.mock("@/capture", () => ({}));
jest.mock("@/attendance/selfie", () => ({}));
jest.mock("@/api/myAttendance", () => ({}));
jest.mock("@/query/queryClient", () => ({ queryClient: {} }));
jest.mock("@/store/authStore", () => ({ useAuthStore: () => "" }));
jest.mock("@/tracking/routeRecording", () => ({}));
jest.mock("@/ui/confirm", () => ({}));

it.each([
  ["Checked in.", "Punched in."],
  ["Checked out.", "Punched out."],
  ["Check In", "Punch In"],
  ["Check in first.", "Punch in first."],
  ["A selfie is required to check in/out.", "A selfie is required to punch in/out."],
  ["You never checked out on Dec 12. Contact HR to fix that day before checking in again.",
   "You never punched out on Dec 12. Contact HR to fix that day before punching in again."],
  ["Check the location.", "Check the location."],
])("says %s the app's way", (from, to) => expect(punchWords(from)).toBe(to));
