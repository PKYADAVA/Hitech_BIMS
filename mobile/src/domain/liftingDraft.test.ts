import { CHECKLIST } from "./lifting";
import {
  addWeighment, canConfirm, deleteWeighment, draftTotals, editWeighment, hasPendingWork, isLocked,
  newDraft, patchDraft, unsyncedRows,
} from "./liftingDraft";

const T0 = "2026-12-20T05:00:00.000Z";
const T1 = "2026-12-20T05:01:00.000Z";
const fresh = () => newDraft("d1", "2026-12-20", T0);
const add = (d: ReturnType<typeof fresh>, uuid: string, birds: number, weight: string, at = T1) =>
  addWeighment(d, { uuid, birds, weight, source: "manual" }, at);

describe("a lifting on the phone", () => {
  it("starts as a draft with nothing in it", () => {
    const d = fresh();
    expect(d.status).toBe("draft");
    expect(d.weighments).toEqual([]);
    expect(canConfirm(d)).toBe(false);
  });

  it("the first accepted weighment starts the lifting clock and the lifting", () => {
    const d = add(fresh(), "a", 15, "34.250");
    expect(d.status).toBe("in_progress");
    expect(d.liftStart).toBe(T1);
    expect(add(d, "b", 15, "30.000", "2026-12-20T05:09:00.000Z").liftStart).toBe(T1);   // never moved
  });

  it("numbers rows as they come and keeps each one's own time", () => {
    let d = add(fresh(), "a", 15, "34.250", T0);
    d = add(d, "b", 15, "30.000", T1);
    expect(d.weighments.map((r) => [r.serial, r.capturedAt])).toEqual([[1, T0], [2, T1]]);
    expect(draftTotals(d)).toMatchObject({ birds: 30, weight: "64.250", average: "2.142" });
  });

  it("deleting a row closes the gap and the next serial carries on from it", () => {
    let d = add(add(add(fresh(), "a", 1, "1"), "b", 1, "2"), "c", 1, "3");
    d = deleteWeighment(d, "b", T1);
    expect(d.weighments.map((r) => [r.uuid, r.serial])).toEqual([["a", 1], ["c", 2]]);
    expect(add(d, "d", 1, "4").weighments[2].serial).toBe(3);
  });

  it("an edit changes the figures and keeps the row's identity and time", () => {
    let d = add(fresh(), "a", 15, "34.250", T0);
    d = editWeighment(d, "a", { birds: 14, weight: "33.000" }, T1);
    expect(d.weighments[0]).toMatchObject({ uuid: "a", birds: 14, weight: "33.000", capturedAt: T0 });
  });

  it("any change to the weighments un-ticks the confirmation", () => {
    let d = add(fresh(), "a", 15, "34.250");
    const ticked = Object.fromEntries(CHECKLIST.map((c) => [c.key, true]));
    d = patchDraft(d, { checklist: ticked }, T1);
    expect(Object.values(d.checklist).every(Boolean)).toBe(true);
    for (const next of [
      add(d, "b", 1, "2"),
      editWeighment(d, "a", { birds: 1, weight: "1.000" }, T1),
      deleteWeighment(d, "a", T1),
    ]) {
      expect(Object.values(next.checklist).some(Boolean)).toBe(false);
    }
  });

  it("knows which rows the server has not been given", () => {
    let d = add(add(fresh(), "a", 1, "1"), "b", 1, "2");
    expect(unsyncedRows(d).map((r) => r.uuid)).toEqual(["a", "b"]);
    d = patchDraft(d, { serverId: 9, syncedUuids: ["a", "b"] }, T1);
    expect(unsyncedRows(d)).toEqual([]);
    expect(hasPendingWork(d)).toBe(false);
    d = deleteWeighment(d, "a", T1);                    // gone here, still there
    expect(hasPendingWork(d)).toBe(true);
  });

  it("a draft with no server copy always has work to do", () => {
    expect(hasPendingWork(fresh())).toBe(true);
  });

  it("locks once queued or posted", () => {
    expect(isLocked(fresh())).toBe(false);
    expect(isLocked(patchDraft(fresh(), { queued: true }, T1))).toBe(true);
    expect(isLocked(patchDraft(fresh(), { status: "posted" }, T1))).toBe(true);
  });
});
