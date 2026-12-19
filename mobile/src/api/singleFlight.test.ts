import { InternalAxiosRequestConfig } from "axios";

import { clearHeld, shareOnce, singleFlight, writeKey } from "./singleFlight";

const config = (over: Partial<InternalAxiosRequestConfig> = {}) =>
  ({ method: "post", baseURL: "https://x/api/v1", url: "/inventory/stock-transfers/save",
     data: '{"fields":{"a":1}}', headers: { get: () => undefined }, ...over }) as unknown as InternalAxiosRequestConfig;

const response = (n: number) => ({ data: { n }, status: 201, config: config() }) as never;

beforeEach(() => { clearHeld(); jest.useFakeTimers(); });
afterEach(() => { jest.useRealTimers(); });

describe("writeKey", () => {
  it("compares writes, never reads", () => {
    expect(writeKey(config())).not.toBeNull();
    expect(writeKey(config({ method: "get" }))).toBeNull();
  });
  it("leaves uploads, sign-in and queued replays alone", () => {
    expect(writeKey(config({ data: new FormData() as never }))).toBeNull();
    expect(writeKey(config({ url: "/auth/login" }))).toBeNull();
    expect(writeKey(config({ headers: { get: () => "offline-queue" } as never }))).toBeNull();
  });
  it("tells different bodies and addresses apart", () => {
    expect(writeKey(config())).not.toBe(writeKey(config({ data: '{"fields":{"a":2}}' })));
    expect(writeKey(config())).not.toBe(writeKey(config({ url: "/other" })));
  });
});

describe("singleFlight", () => {
  it("sends two taps at once as one request", async () => {
    let calls = 0;
    const adapter = singleFlight(async () => { calls += 1; return response(calls); });
    const [a, b] = await Promise.all([adapter(config()), adapter(config())]);
    expect(calls).toBe(1);
    expect(a).toBe(b);
  });

  it("answers a late tap just after success, then sends again once the window has passed", async () => {
    let calls = 0;
    const adapter = singleFlight(async () => { calls += 1; return response(calls); });
    await adapter(config());
    await adapter(config());
    expect(calls).toBe(1);
    jest.advanceTimersByTime(3100);
    await adapter(config());
    expect(calls).toBe(2);
  });

  it("forgets a failed write at once so a corrected form can save", async () => {
    let calls = 0;
    const adapter = singleFlight(async () => {
      calls += 1;
      if (calls === 1) throw new Error("400");
      return response(calls);
    });
    await expect(adapter(config())).rejects.toThrow("400");
    await adapter(config());
    expect(calls).toBe(2);
  });

  it("does not mix up different entries", async () => {
    let calls = 0;
    const adapter = singleFlight(async () => { calls += 1; return response(calls); });
    await Promise.all([adapter(config()), adapter(config({ data: '{"fields":{"a":2}}' }))]);
    expect(calls).toBe(2);
  });
});

describe("shareOnce", () => {
  it("runs the work once for one key", async () => {
    let runs = 0;
    const work = async () => { runs += 1; return runs; };
    const [a, b] = await Promise.all([shareOnce("k", work), shareOnce("k", work)]);
    expect([a, b, runs]).toEqual([1, 1, 1]);
  });
});
