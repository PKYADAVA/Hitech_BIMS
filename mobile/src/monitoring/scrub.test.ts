import { REDACTED, isSensitiveKey, scrub, scrubString, scrubUrl } from "./scrub";

const JWT =
  "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJ1c2VyX2lkIjoxfQ.SflKxwRJSMeKKF2QT4fwpMeJf36POk6yJV_adQssw5c";

describe("scrubString", () => {
  it("removes a JWT wherever it appears", () => {
    const out = scrubString(`failed with ${JWT} in the header`);
    expect(out).not.toContain("eyJ");
    expect(out).toContain(REDACTED);
  });

  it("removes a bearer header printed into a message", () => {
    const out = scrubString("Authorization: Bearer abcdef1234567890xyz");
    expect(out).not.toContain("abcdef1234567890xyz");
  });

  it("removes email addresses", () => {
    expect(scrubString("sent to farmer@example.com ok")).not.toContain("farmer@example.com");
  });

  it("removes long digit runs such as phone and account numbers", () => {
    const out = scrubString("mobile 9876543210 account 123456789012");
    expect(out).not.toMatch(/\d{10}/);
  });

  it("keeps short numbers, which are statuses and counts", () => {
    expect(scrubString("HTTP 500 after 3 tries, 1200 ms")).toBe("HTTP 500 after 3 tries, 1200 ms");
  });

  it("clips very long text", () => {
    expect(scrubString("x".repeat(5000)).length).toBeLessThan(600);
  });
});

describe("scrubUrl", () => {
  it("drops the query string and fragment, keeps the path", () => {
    expect(scrubUrl("https://h.in/api/v1/broiler/farms?search=ravi&token=abc#top"))
      .toBe("https://h.in/api/v1/broiler/farms");
  });

  it("still scrubs what is left", () => {
    expect(scrubUrl("/api/v1/user/9876543210/profile")).toBe(`/api/v1/user/${REDACTED}/profile`);
  });
});

describe("scrub", () => {
  it("redacts sensitive keys, whatever their value", () => {
    const out = scrub({
      password: "hunter2", new_password: "x", accessToken: "t", refresh: "r",
      Authorization: "Bearer zzz", "X-Api-Key": "k", otp: "123456", pin: "1234",
    }) as Record<string, unknown>;
    for (const v of Object.values(out)) expect(v).toBe(REDACTED);
  });

  it("redacts money and identity fields", () => {
    const out = scrub({
      amount: 5000, total_amount: 1, balance: 2, salary: 3, bank_account: "x",
      ifsc: "x", gstin: "x", mobile: "9876543210", email: "a@b.co",
    }) as Record<string, unknown>;
    for (const v of Object.values(out)) expect(v).toBe(REDACTED);
  });

  it("keeps the diagnostic fields an error report is for", () => {
    const input = { status: 500, path: "/api/v1/x", method: "POST", duration_ms: 1200,
      code: "network_error", screen: "DailyEntry", attempts: 3 };
    expect(scrub(input)).toEqual(input);
  });

  it("scrubs string values inside non-sensitive keys", () => {
    const out = scrub({ note: `bad token ${JWT}` }) as { note: string };
    expect(out.note).not.toContain("eyJ");
  });

  it("goes into nested objects and arrays", () => {
    const out = scrub({ request: { headers: { Authorization: "Bearer abcdefgh1234" }, tries: [{ password: "p" }] } }) as any;
    expect(out.request.headers.Authorization).toBe(REDACTED);
    expect(out.request.tries[0].password).toBe(REDACTED);
  });

  it("survives a circular object, as an Axios error has", () => {
    const a: Record<string, unknown> = { name: "a" };
    a.self = a;
    expect(() => scrub(a)).not.toThrow();
    expect((scrub(a) as any).self).toBe("[circular]");
  });

  it("is bounded in depth, width and list length", () => {
    let deep: any = { v: 1 };
    for (let i = 0; i < 20; i++) deep = { n: deep };
    expect(JSON.stringify(scrub(deep))).toContain("[truncated]");

    const wide: Record<string, number> = {};
    for (let i = 0; i < 200; i++) wide[`k${i}`] = i;
    expect(Object.keys(scrub(wide) as object).length).toBeLessThanOrEqual(30);

    expect((scrub(Array.from({ length: 500 }, (_, i) => i)) as number[]).length).toBeLessThanOrEqual(20);
  });

  it("drops functions and symbols, and hides bigints", () => {
    const out = scrub({ f: () => 1, s: Symbol("x"), b: BigInt(5) }) as Record<string, unknown>;
    expect(out.f).toBeUndefined();
    expect(out.s).toBeUndefined();
    expect(out.b).toBe(REDACTED);
  });

  it("passes null, numbers and booleans through", () => {
    expect(scrub(null)).toBeNull();
    expect(scrub(7)).toBe(7);
    expect(scrub(false)).toBe(false);
  });

  it("never lets a token survive anywhere in a serialised result", () => {
    const err = {
      message: `Request failed: Bearer abcdefgh1234567`,
      config: { headers: { Authorization: `Bearer ${JWT}` }, data: '{"password":"hunter2"}', url: "/auth/login" },
      response: { status: 401, data: { access: JWT, refresh: JWT } },
    };
    const json = JSON.stringify(scrub(err));
    expect(json).not.toContain("eyJ");
    expect(json).not.toContain("abcdefgh1234567");
  });
});

describe("isSensitiveKey", () => {
  it("is case-insensitive and substring based", () => {
    expect(isSensitiveKey("PASSWORD")).toBe(true);
    expect(isSensitiveKey("myAccessToken")).toBe(true);
    expect(isSensitiveKey("status")).toBe(false);
  });

  it("keeps the device figures the startup event reports", () => {
    // A real device showed disk_total_mb and total_memory_mb come back
    // "[redacted]": both contain "total", which is on the money list.
    for (const key of ["duration_ms", "disk_free_mb", "disk_size_mb", "memory_mb"]) {
      expect(isSensitiveKey(key)).toBe(false);
    }
  });
});
