import { AttendanceRow, edit, markAll, savePayload, withChanges } from "./markAttendance";

const row = (id: number, extra: Partial<AttendanceRow> = {}): AttendanceRow => ({
  employee_id: id,
  name: `Employee ${id}`,
  code: `HTF${id}`,
  designation: "",
  shift_id: 3,
  status: "",
  check_in: "",
  check_out: "",
  remarks: "",
  ...extra,
});

describe("mark attendance", () => {
  it("sends only the rows that were changed", () => {
    const rows = [row(1), row(2, { status: "Present", check_in: "09:00" })];
    const changes = edit({}, rows[0], { status: "Present" });
    expect(savePayload(rows, changes)).toEqual([
      { employee_id: 1, shift_id: 3, status: "Present", check_in: "", check_out: "", remarks: "" },
    ]);
  });

  it("forgets a change that is put back", () => {
    const rows = [row(1, { status: "Present" })];
    const once = edit({}, rows[0], { status: "Half Day" });
    expect(edit(once, rows[0], { status: "Present" })).toEqual({});
  });

  it("drops the times of somebody marked away", () => {
    const rows = [row(1, { status: "Present", check_in: "09:00", check_out: "17:00" })];
    const changes = edit({}, rows[0], { status: "Absent" });
    expect(withChanges(rows[0], changes)).toMatchObject({ status: "Absent", check_in: "", check_out: "" });
  });

  it("marks everybody without counting those already so marked", () => {
    const rows = [row(1), row(2, { status: "Present" })];
    expect(Object.keys(markAll({}, rows, "Present"))).toEqual(["1"]);
  });

  it("leaves out a row with no status", () => {
    const rows = [row(1)];
    expect(savePayload(rows, edit({}, rows[0], { remarks: "late" }))).toEqual([]);
  });
});
