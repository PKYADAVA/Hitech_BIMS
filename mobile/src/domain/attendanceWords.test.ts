import { attendanceTone, attendanceWords } from "./attendanceWords";

describe("attendanceWords", () => {
  it("says the day plainly", () => {
    expect(attendanceWords("Not Checked In")).toBe("Attendance not marked");
    expect(attendanceWords("On Duty")).toBe("Attendance marked");
    expect(attendanceWords("On Duty", true)).toBe("Marked late");
    expect(attendanceWords("Present")).toBe("Attendance marked");
    expect(attendanceWords("Late In")).toBe("Marked late");
    expect(attendanceWords("Half Day")).toBe("Half day");
    expect(attendanceWords("Absent")).toBe("Absent");
  });

  it("colours what needs a look", () => {
    expect(attendanceTone("Attendance not marked")).toBe("warning");
    expect(attendanceTone("Marked late")).toBe("warning");
    expect(attendanceTone("Half day")).toBe("warning");
    expect(attendanceTone("Attendance marked")).toBe("success");
    expect(attendanceTone("Absent")).toBe("danger");
  });
});
