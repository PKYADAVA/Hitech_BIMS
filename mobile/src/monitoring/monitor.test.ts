import { createMonitor, MonitorEvent } from "./monitor";

function make(over: Partial<Parameters<typeof createMonitor>[0]> = {}) {
  let t = 1_700_000_000_000;
  const sent: MonitorEvent[][] = [];
  const monitor = createMonitor({
    send: async (batch) => { sent.push(batch); },
    context: () => ({ app_version: "0.3.4" }),
    now: () => t,
    ...over,
  });
  return { monitor, sent, advance: (ms: number) => { t += ms; } };
}

describe("record and flush", () => {
  it("sends what was recorded, then holds nothing", async () => {
    const { monitor, sent } = make();
    monitor.record("js_error", "boom");
    await monitor.flush();
    expect(sent).toHaveLength(1);
    expect(sent[0][0]).toMatchObject({ type: "js_error", message: "boom", count: 1 });
    expect(monitor.snapshot()).toHaveLength(0);
  });

  it("does nothing when there is nothing to send", async () => {
    const { monitor, sent } = make();
    await monitor.flush();
    expect(sent).toHaveLength(0);
  });

  it("passes the context with the batch", async () => {
    const seen: unknown[] = [];
    const { monitor } = make({ send: async (_b, ctx) => { seen.push(ctx); } });
    monitor.record("startup", "ok");
    await monitor.flush();
    expect(seen[0]).toEqual({ app_version: "0.3.4" });
  });

  it("does not send while it should not (signed out or offline)", async () => {
    const { monitor, sent } = make({ canSend: () => false });
    monitor.record("api_error", "x");
    await monitor.flush();
    expect(sent).toHaveLength(0);
    expect(monitor.snapshot()).toHaveLength(1);
  });

  it("keeps everything when the send fails, and tries again later", async () => {
    let fail = true;
    const sent: MonitorEvent[][] = [];
    const { monitor } = make({
      send: async (b) => { if (fail) throw new Error("offline"); sent.push(b); },
    });
    monitor.record("api_error", "x");
    await monitor.flush();
    expect(monitor.snapshot()).toHaveLength(1);
    fail = false;
    await monitor.flush();
    expect(sent).toHaveLength(1);
    expect(monitor.snapshot()).toHaveLength(0);
  });

  it("keeps events recorded while a send was in flight", async () => {
    let release: () => void = () => {};
    const { monitor } = make({ send: () => new Promise<void>((r) => { release = r; }) });
    monitor.record("api_error", "first");
    const inFlight = monitor.flush();
    monitor.record("api_error", "second");
    release();
    await inFlight;
    expect(monitor.snapshot().map((e) => e.message)).toEqual(["second"]);
  });

  it("never runs two sends at once", async () => {
    let calls = 0;
    let release: () => void = () => {};
    const { monitor } = make({ send: () => { calls++; return new Promise<void>((r) => { release = r; }); } });
    monitor.record("api_error", "x");
    const a = monitor.flush();
    const b = monitor.flush();
    release();
    await Promise.all([a, b]);
    expect(calls).toBe(1);
  });

  it("sends at most one batch worth per request", async () => {
    const { monitor, sent } = make({ batchSize: 2, maxPerHour: 100, dedupeMs: 0 });
    for (let i = 0; i < 5; i++) monitor.record("api_error", `e${i}`);
    await monitor.flush();
    expect(sent[0]).toHaveLength(2);
    expect(monitor.snapshot()).toHaveLength(3);
  });
});

describe("privacy", () => {
  it("scrubs the message and the detail when recorded, not when sent", () => {
    const { monitor } = make();
    monitor.record("api_error", "failed for 9876543210",
      { password: "hunter2", status: 500, headers: { Authorization: "Bearer abcdefgh1234" } });
    const [e] = monitor.snapshot();
    expect(e.message).not.toContain("9876543210");
    expect(e.detail).toEqual({ password: "[redacted]", status: 500, headers: { Authorization: "[redacted]" } });
    expect(JSON.stringify(monitor.snapshot())).not.toContain("hunter2");
  });
});

describe("volume control", () => {
  it("merges identical events inside the window and counts them", () => {
    const { monitor, advance } = make();
    monitor.record("api_error", "timeout");
    advance(1000);
    monitor.record("api_error", "timeout");
    monitor.record("api_error", "timeout");
    expect(monitor.snapshot()).toHaveLength(1);
    expect(monitor.snapshot()[0].count).toBe(3);
  });

  it("records the same fault again once the window has passed", () => {
    const { monitor, advance } = make({ dedupeMs: 60_000 });
    monitor.record("api_error", "timeout");
    advance(61_000);
    monitor.record("api_error", "timeout");
    expect(monitor.snapshot()).toHaveLength(2);
  });

  it("does not merge different types or messages", () => {
    const { monitor } = make();
    monitor.record("api_error", "a");
    monitor.record("js_error", "a");
    monitor.record("api_error", "b");
    expect(monitor.snapshot()).toHaveLength(3);
  });

  it("stops recording past the hourly cap, and counts what it dropped", () => {
    const { monitor } = make({ maxPerHour: 3, dedupeMs: 0 });
    for (let i = 0; i < 10; i++) monitor.record("api_error", `e${i}`);
    expect(monitor.snapshot()).toHaveLength(3);
    expect(monitor.dropped()).toBe(7);
  });

  it("starts a new hour with a fresh allowance", () => {
    const { monitor, advance } = make({ maxPerHour: 1, dedupeMs: 0 });
    monitor.record("api_error", "a");
    monitor.record("api_error", "b");
    advance(3_600_001);
    monitor.record("api_error", "c");
    expect(monitor.snapshot().map((e) => e.message)).toEqual(["a", "c"]);
  });

  it("holds at most maxBuffer events, dropping the oldest", () => {
    const { monitor } = make({ maxBuffer: 3, maxPerHour: 100, dedupeMs: 0 });
    for (let i = 0; i < 6; i++) monitor.record("api_error", `e${i}`);
    expect(monitor.snapshot().map((e) => e.message)).toEqual(["e3", "e4", "e5"]);
  });
});

describe("surviving a crash", () => {
  it("restores saved events ahead of new ones", () => {
    const first = make();
    first.monitor.record("js_error", "fatal");
    const saved = first.monitor.snapshot();

    const second = make();
    second.monitor.record("startup", "ok");
    second.monitor.restore(saved);
    expect(second.monitor.snapshot().map((e) => e.message)).toEqual(["fatal", "ok"]);
  });

  it("ignores a corrupt save instead of failing", () => {
    const { monitor } = make();
    expect(() => monitor.restore("garbage" as unknown as MonitorEvent[])).not.toThrow();
    expect(() => monitor.restore([null, 3, { nope: 1 }] as unknown as MonitorEvent[])).not.toThrow();
    expect(monitor.snapshot()).toHaveLength(0);
  });
});

describe("never throws", () => {
  it("survives a context function that throws", async () => {
    const { monitor } = make({ context: () => { throw new Error("no context"); } });
    monitor.record("api_error", "x");
    await expect(monitor.flush()).resolves.toBeUndefined();
  });

  it("survives odd input", () => {
    const { monitor } = make();
    expect(() => monitor.record("js_error", undefined as unknown as string)).not.toThrow();
    expect(() => monitor.record("js_error", { a: 1 } as unknown as string)).not.toThrow();
  });
});
