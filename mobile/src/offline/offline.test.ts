/**
 * Saving with no signal, and getting it to the ERP afterwards.
 *
 * The behaviours worth pinning are the ones that lose or duplicate a round if
 * they go wrong: order, dependency, retry timing, and who an entry belongs to.
 */
jest.mock("react-native", () => ({ Platform: { OS: "web" } }));

jest.mock("@react-native-async-storage/async-storage", () => ({
  __esModule: true,
  default: {
    getItem: jest.fn(async () => null),
    setItem: jest.fn(async () => undefined),
    removeItem: jest.fn(async () => undefined),
  },
}));

jest.mock("@/api/client", () => ({
  http: { post: jest.fn(), patch: jest.fn(), put: jest.fn(), delete: jest.fn() },
}));

jest.mock("./files", () => ({
  persistForOffline: jest.fn(async (field: string, uri: string) => ({
    field, uri: `kept://${uri.split("/").pop()}`, name: "shot.jpg", type: "image/jpeg",
  })),
  discardOfflineFile: jest.fn(async () => undefined),
}));

import { onlineManager } from "@tanstack/react-query";

import { http } from "@/api/client";
import { clearHeld } from "@/api/singleFlight";
import { resetDatabase } from "./db";
import { runSync, retryEntry, resolveConflict, discardEntry, humanError } from "./engine";
import { nextOfflineNumber } from "./identity";
import { listEntries, pruneSynced, sendableEntries, setQueueUser, summarise } from "./queue";
import { saveOffline } from "./save";
import { isWarned, WARNING_PREFIX } from "./types";

const post = http.post as jest.Mock;

/** An error shaped the way ApiError is: a status, or none when nothing came back. */
const failure = (status?: number, extra: Record<string, unknown> = {}) =>
  Object.assign(new Error("failed"), { status, ...extra });

// Each call is a different entry: saving the same thing twice in a row is one
// entry (see api/singleFlight.ts), and these tests are about several.
let entryNo = 0;
const save = (over: Partial<Parameters<typeof saveOffline>[0]> = {}) =>
  saveOffline({
    type: "mortality", label: "Mortality", method: "POST",
    path: "/broiler/daily-entries/", body: { fields: { mortality: 3, entry: (entryNo += 1) } }, ...over,
  });

beforeEach(async () => {
  clearHeld();
  jest.clearAllMocks();
  await resetDatabase();
  onlineManager.setOnline(true);
  setQueueUser("7");
  post.mockResolvedValue({ data: { data: { id: 42 } } });
});

describe("saving", () => {
  it("sends straight out when there is a signal", async () => {
    const result = await save();
    expect(result).toEqual({ queued: false, data: { id: 42 } });
    expect(await listEntries()).toHaveLength(0);
  });

  it("files a double tap once, online or off", async () => {
    // The button greys out only after it is redrawn; a second tap in between
    // used to be a second entry under a second key.
    const entry = { type: "stock_transfer", label: "Stock Transfer", method: "POST" as const,
      path: "/inventory/stock-transfers/save", body: { fields: { rows: [{ qty: 5 }] } } };
    await Promise.all([saveOffline(entry), saveOffline(entry)]);
    expect(post).toHaveBeenCalledTimes(1);

    onlineManager.setOnline(false);
    const again = { ...entry, body: { fields: { rows: [{ qty: 6 }] } } };
    await Promise.all([saveOffline(again), saveOffline(again)]);
    expect(await listEntries()).toHaveLength(1);
  });

  it("keeps it when there is none", async () => {
    onlineManager.setOnline(false);
    const result = await save();
    expect(result.queued).toBe(true);
    expect(post).not.toHaveBeenCalled();
    expect(await listEntries()).toHaveLength(1);
  });

  it("keeps it when the signal dies mid-request", async () => {
    // The phone still believed it was online; the request is what found out.
    post.mockRejectedValueOnce(failure());
    expect((await save()).queued).toBe(true);
  });

  it("throws a rejected payload rather than filing it for later", async () => {
    // The user is still looking at the form. Filing an invalid entry would tell
    // them it worked and surface the failure hours afterwards, out of context.
    post.mockRejectedValueOnce(failure(400));
    await expect(save()).rejects.toBeTruthy();
    expect(await listEntries()).toHaveLength(0);
  });

  it("records when it was filled, not when it is sent", async () => {
    // A round walked at 09:12 and synced at 11:47 is two different facts, and
    // only one of them is about where somebody was.
    onlineManager.setOnline(false);
    await save();
    const [entry] = await listEntries();
    expect(entry.device_created_at).toBeTruthy();
    expect(entry.last_sync_at).toBeNull();
  });

  it("gives every entry a number a person can quote", async () => {
    onlineManager.setOnline(false);
    await save();
    await save();
    const numbers = (await listEntries()).map((e) => e.offline_no);
    expect(numbers[0]).toMatch(/^OFF-\d{8}-\d{6}$/);
    expect(new Set(numbers).size).toBe(2);
  });

  it("keeps the offline number counting across a restart", async () => {
    // Handing out 000001 again after a crash would defeat the point of having
    // a number a supervisor can read out.
    const first = await nextOfflineNumber();
    const second = await nextOfflineNumber();
    expect(Number(second.slice(-6))).toBe(Number(first.slice(-6)) + 1);
  });

  it("copies a photo somewhere the camera cache cannot reclaim", async () => {
    onlineManager.setOnline(false);
    await save({ body: { fields: {}, files: [{ field: "image", uri: "file:///cache/a.jpg" }] } });
    const [entry] = await listEntries();
    expect(entry.files[0].uri).toBe("kept://a.jpg");
  });
});

describe("order", () => {
  it("sends the entries that move stock before the ones that do not", async () => {
    onlineManager.setOnline(false);
    await save({ type: "note", label: "Note" });
    await save({ type: "mortality", label: "Mortality" });
    const order = (await sendableEntries()).map((e) => e.transaction_type);
    expect(order).toEqual(["mortality", "note"]);
  });

  it("holds a child back until its parent has landed", async () => {
    // The server would reject a child pointing at an id that does not exist,
    // and that rejection reads as a bad payload rather than bad sequencing.
    onlineManager.setOnline(false);
    const parent = await save({ type: "chicks_placement", label: "Chicks Placement" });
    if (!parent.queued) throw new Error("expected it to queue");
    await save({ type: "note", label: "Note", dependsOn: parent.localId });
    const sendable = await sendableEntries();
    expect(sendable.map((e) => e.transaction_type)).toEqual(["chicks_placement"]);
  });
});

describe("syncing", () => {
  const queueTwo = async () => {
    onlineManager.setOnline(false);
    await save({ type: "mortality", label: "Mortality" });
    await save({ type: "daily_weight", label: "Daily Weight" });
    onlineManager.setOnline(true);
  };

  it("sends what was waiting and marks it synced", async () => {
    await queueTwo();
    const outcome = await runSync();
    expect(outcome.sent).toBe(2);
    expect((await listEntries()).every((e) => e.sync_status === "synced")).toBe(true);
  });

  it("keeps the entry's own key on every attempt", async () => {
    // The same key each time is what stops a request that landed but lost its
    // answer being performed twice.
    onlineManager.setOnline(false);
    const queued = await save();
    onlineManager.setOnline(true);
    await runSync();
    if (!queued.queued) throw new Error("expected it to queue");
    const [entryCall] = post.mock.calls.filter((c) => c[0] !== "/sync/heartbeat");
    expect(entryCall[2].headers["Idempotency-Key"]).toBe(queued.localId);
  });

  it("tells the ERP when the entry was actually filled", async () => {
    onlineManager.setOnline(false);
    await save();
    onlineManager.setOnline(true);
    await runSync();
    const [entryCall] = post.mock.calls.filter((c) => c[0] !== "/sync/heartbeat");
    expect(entryCall[2].headers["X-Offline-Created-At"]).toBeTruthy();
  });

  it("stops at a dead link instead of running the whole queue into it", async () => {
    await queueTwo();
    post.mockRejectedValue(failure());
    const outcome = await runSync();
    expect(outcome.sent).toBe(0);
    // The run also posts a heartbeat; counting every call would make this
    // pass or fail on unrelated traffic.
    expect(post.mock.calls.filter((c) => c[0] !== "/sync/heartbeat")).toHaveLength(1);
  });

  it("waits before trying a failed entry again", async () => {
    // A handset retrying every second on a dead connection flattens its own
    // battery, and a hundred of them flatten the server.
    await queueTwo();
    post.mockRejectedValue(failure());
    await runSync();

    // Only the entry that was actually tried carries a wait. The run stopped
    // before reaching the second, and penalising an entry nobody attempted
    // would delay it for no reason.
    const [tried] = await listEntries();
    expect(tried.next_attempt_at).toBeTruthy();

    const now = (await sendableEntries()).map((e) => e.local_id);
    expect(now).not.toContain(tried.local_id);
    const later = (await sendableEntries(new Date(Date.now() + 3_600_000)))
      .map((e) => e.local_id);
    expect(later).toContain(tried.local_id);
  });

  it("steps over a refused entry and keeps it", async () => {
    // One bad payload must not hold up a whole round, and a refused entry the
    // user never hears about is a lost record.
    await queueTwo();
    post.mockRejectedValueOnce(failure(400));
    const outcome = await runSync();
    expect(outcome).toMatchObject({ sent: 1, failed: 1 });
    const failed = (await listEntries()).filter((e) => e.sync_status === "failed");
    expect(failed).toHaveLength(1);
  });

  it("puts the parent's real id into the entry that followed it", async () => {
    onlineManager.setOnline(false);
    const parent = await save({ type: "chicks_placement", label: "Chicks Placement",
                                producesId: true });
    if (!parent.queued) throw new Error("expected it to queue");
    await save({ type: "note", label: "Note", dependsOn: parent.localId,
                 body: { fields: { entry: parent.ref } } });
    onlineManager.setOnline(true);
    await runSync();
    const entryCalls = post.mock.calls.filter((c) => c[0] !== "/sync/heartbeat");
    expect(entryCalls[1][1]).toEqual({ entry: "42" });
  });

  it("does not overwrite the ERP when the two disagree", async () => {
    // A supervisor's ten birds and the office's seven are both somebody's
    // count of the same shed. Picking one without asking loses a real number.
    await queueTwo();
    post.mockRejectedValueOnce(failure(409, {
      code: "sync_conflict",
      conflict: { message: "Already recorded", fields: [] },
    }));
    const outcome = await runSync();
    expect(outcome.conflicts).toBe(1);
    const conflicted = (await listEntries()).filter((e) => e.sync_status === "conflict");
    expect(conflicted).toHaveLength(1);
  });

  it("tells the ERP what this phone is still holding", async () => {
    // The queue is on the handset, so the administrator's monitor has nothing
    // to show unless the device says.
    await queueTwo();
    await runSync();
    const [beat] = post.mock.calls.filter((c) => c[0] === "/sync/heartbeat");
    expect(beat[1]).toMatchObject({ pending: 0, failed: 0, synced: 2 });
    expect(beat[1].device_id).toBeTruthy();
  });

  it("leaves another user's round alone", async () => {
    onlineManager.setOnline(false);
    await save();
    setQueueUser("9");
    onlineManager.setOnline(true);
    expect((await runSync()).sent).toBe(0);
    expect((await summarise(true, false)).pending).toBe(0);

    setQueueUser("7");
    expect((await summarise(true, false)).pending).toBe(1);
  });
});

describe("an answer that did not come from the server", () => {
  // A Wi-Fi sign-in page answers 200 with HTML. It is not "saved": the entry and
  // its photos must stay on the phone and be sent again.
  const signInPage = { status: 200, headers: { "content-type": "text/html" }, data: "<html>Sign in to Wi-Fi</html>" };

  it("keeps a waiting entry and its photos, and sends it again later", async () => {
    onlineManager.setOnline(false);
    await save();
    onlineManager.setOnline(true);
    const { discardOfflineFile } = jest.requireMock("./files");
    post.mockResolvedValueOnce(signInPage);
    const first = await runSync();
    expect(first.sent).toBe(0);
    expect((await listEntries())[0].sync_status).not.toBe("synced");
    expect(discardOfflineFile).not.toHaveBeenCalled();
    post.mockResolvedValue({ data: { data: { id: 42 } } });
    const entry = (await listEntries())[0];
    await retryEntry(entry.local_id);
    expect((await runSync()).sent).toBe(1);
    expect((await listEntries())[0].sync_status).toBe("synced");
  });

  it("is not taken as saved when a signal is thought to be there: it is filed to send later", async () => {
    post.mockResolvedValueOnce(signInPage);
    const result = await save();
    expect(result.queued).toBe(true);
    expect(await listEntries()).toHaveLength(1);
  });

  it("still accepts the server's own answers, including an empty one for a delete", async () => {
    post.mockResolvedValueOnce({ status: 200, headers: { "content-type": "application/json" }, data: { data: { id: 7 } } });
    expect(await save()).toEqual({ queued: false, data: { id: 7 } });
    const remove = http.delete as jest.Mock;
    remove.mockResolvedValueOnce({ status: 204, headers: {}, data: "" });
    const result = await save({ method: "DELETE", path: "/broiler/daily-entries/9/" });
    expect(result).toEqual({ queued: false, data: undefined });
  });
});

describe("an entry the ERP took with a warning", () => {
  const queueAndSend = async (warnings?: string[]) => {
    onlineManager.setOnline(false);
    const queued = await save();
    if (!queued.queued) throw new Error("expected it to queue");
    onlineManager.setOnline(true);
    post.mockResolvedValue({ data: { data: { id: 42, warnings } } });
    await runSync();
    return queued;
  };

  it("keeps the warning in front of the person who filed it", async () => {
    await queueAndSend(["Shed A holds only 3 birds."]);
    const [entry] = await listEntries();
    expect(entry.sync_status).toBe("synced");
    expect(entry.sync_error).toBe(`${WARNING_PREFIX}Shed A holds only 3 birds.`);
    expect(isWarned(entry)).toBe(true);
    expect((await summarise(true, false)).warned).toBe(1);
  });

  it("is not tidied away with the ordinary sent entries", async () => {
    await queueAndSend(["Not posted."]);
    expect(await pruneSynced(-1)).toBe(0);
    expect(await listEntries()).toHaveLength(1);
  });

  it("goes when it is dismissed", async () => {
    const queued = await queueAndSend(["Not posted."]);
    await discardEntry(queued.localId);
    expect((await summarise(true, false)).warned).toBe(0);
  });

  it("is left to be tidied when there is nothing to say", async () => {
    await queueAndSend([]);
    const [entry] = await listEntries();
    expect(entry.sync_error).toBeNull();
    expect((await summarise(true, false)).warned).toBe(0);
    expect(await pruneSynced(-1)).toBe(1);
  });

  it("is not confused with a conflict settled in the ERP's favour", async () => {
    onlineManager.setOnline(false);
    const queued = await save();
    if (!queued.queued) throw new Error("expected it to queue");
    await resolveConflict(queued.localId, "server");
    expect((await summarise(true, false)).warned).toBe(0);
  });
});

describe("what the user can do about it", () => {
  it("puts a given-up entry back in the queue", async () => {
    onlineManager.setOnline(false);
    const queued = await save();
    if (!queued.queued) throw new Error("expected it to queue");
    onlineManager.setOnline(true);
    post.mockRejectedValueOnce(failure(400));
    await runSync();
    await retryEntry(queued.localId);
    const [entry] = await listEntries();
    expect(entry.sync_status).toBe("pending");
    expect(entry.sync_attempts).toBe(0);
  });

  it("keeps the record when the ERP's version is chosen", async () => {
    // The decision is auditable; the row does not simply vanish.
    onlineManager.setOnline(false);
    const queued = await save();
    if (!queued.queued) throw new Error("expected it to queue");
    await resolveConflict(queued.localId, "server");
    const [entry] = await listEntries();
    expect(entry.sync_status).toBe("synced");
    expect(entry.sync_error).toMatch(/ERP/);
  });

  it("only ever destroys an entry when asked to", async () => {
    onlineManager.setOnline(false);
    const queued = await save();
    if (!queued.queued) throw new Error("expected it to queue");
    await discardEntry(queued.localId);
    expect(await listEntries()).toHaveLength(0);
  });
});

describe("what the user is told", () => {
  it("never quotes the transport at them", () => {
    // "Socket exception" describes the plumbing to someone who only wants to
    // know whether their round is safe.
    for (const status of [undefined, 500, 503, 401, 403]) {
      const message = humanError({ status });
      expect(message).not.toMatch(/socket|HTTP|\d{3}|exception/i);
      expect(message.length).toBeGreaterThan(10);
    }
  });
});


describe("a Layer entry made with no signal", () => {
  it("keeps its files under the names the picker gave them", async () => {
    const { persistForOffline } = jest.requireMock("./files");
    onlineManager.setOnline(false);
    await save({
      path: "/layer/docs/daily_record/",
      body: { fields: { mortality: "3" }, files: [{ field: "files", uri: "content://x/123", name: "vet.pdf", type: "application/pdf" }] },
    });
    expect(persistForOffline).toHaveBeenCalledWith("files", "content://x/123", "vet.pdf", "application/pdf");
    expect((await listEntries())[0].files).toHaveLength(1);
  });

  it("sends several rows as one entry, once, with the rows intact", async () => {
    onlineManager.setOnline(false);
    const rows = [{ shed: "1", mortality: "3" }, { shed: "2", mortality: "4" }];
    await save({ path: "/layer/docs/daily_record/batch", body: { fields: { rows, then: "post" } } });
    onlineManager.setOnline(true);
    post.mockResolvedValue({ data: { data: { saved: [], count: 2, posted: false, warnings: ["Row 2: too many."] } } });
    await runSync();
    await runSync();
    expect(post.mock.calls.filter((c) => c[0] === "/layer/docs/daily_record/batch")).toHaveLength(1);
    expect(post.mock.calls[0][1]).toEqual({ rows, then: "post" });
    const [entry] = await listEntries();
    expect(isWarned(entry)).toBe(true);
    expect(entry.sync_error).toContain("Row 2: too many.");
  });

  it("says why the ERP refused, not only that it did", () => {
    expect(humanError({ status: 400, message: "Validation failed.", fields: { non_field_errors: ["Nothing was saved. Row 2: Shed: required."] } }))
      .toBe("Nothing was saved. Row 2: Shed: required.");
    expect(humanError({ status: 400, message: "Validation failed.", fields: {} })).toBe("Validation failed.");
  });
});

describe("a chain that builds its path from the placeholder", () => {
  it("puts the real id into the path of the child", async () => {
    onlineManager.setOnline(false);
    const parent = await save({ type: "lifting_challan", label: "Challan", path: "/broiler/lifting-challans/", producesId: true });
    if (!parent.queued) throw new Error("expected it to queue");
    await save({ type: "lifting_weighments", label: "Weighments", path: `/broiler/lifting-challans/${parent.ref}/sync-weighments/`, dependsOn: parent.localId });
    onlineManager.setOnline(true);
    await runSync();
    const paths = post.mock.calls.map((c) => c[0]);
    expect(paths).toContain("/broiler/lifting-challans/42/sync-weighments/");
  });
});
