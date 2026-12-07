/**
 * Removing what must never leave the phone, before an error report is sent.
 *
 * A crash report is written at the worst moment, by code that has no idea what
 * is sitting in the object it was handed: a failed request carries the bearer
 * token in its headers and the password in its body; a failed save carries the
 * amounts. Reports go to the ERP's own server, but they are still stored, shown
 * to administrators and kept, so the rule is that secrets and financial figures
 * are removed *here*, on the device, and the server then trusts none of it.
 *
 * Pure functions, no I/O, so the rules can be tested exhaustively.
 */

export const REDACTED = "[redacted]";

/**
 * Field names whose values are never sent, whatever they hold. Matched as a
 * case-insensitive substring of the key, so `new_password`, `accessToken` and
 * `X-Api-Key` are all caught without being listed one by one.
 */
const SENSITIVE_KEY = new RegExp(
  [
    "pass", "pwd", "token", "secret", "authorization", "cookie", "session",
    "otp", "pin", "credential", "api[-_]?key", "refresh", "jwt", "bearer",
    // Money and identity: an error report has no business carrying these.
    "amount", "balance", "salary", "wage", "payable", "receivable", "price",
    "rate", "total", "credit", "debit", "bank", "account", "ifsc", "upi",
    "gstin", "pan", "aadhaar", "aadhar", "mobile", "phone", "email",
  ].join("|"),
  "i"
);

/** A JSON web token: three base64url segments, the first starting "eyJ". */
const JWT = /\beyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]*/g;
/** "Bearer abc..." as it appears in a header printed into a message. */
const BEARER = /\bBearer\s+[A-Za-z0-9._~+/=-]{8,}/gi;
/** An email address. */
const EMAIL = /[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}/g;
/** Ten or more digits in a row (phone, account, Aadhaar-length numbers). */
const LONG_DIGITS = /\b\d{10,}\b/g;

const MAX_STRING = 500;
const MAX_DEPTH = 4;
const MAX_KEYS = 30;
const MAX_ITEMS = 20;

/** Strip secrets and personal data out of one string. */
export function scrubString(text: string): string {
  return clip(
    text
      .replace(JWT, REDACTED)
      .replace(BEARER, `Bearer ${REDACTED}`)
      .replace(EMAIL, REDACTED)
      .replace(LONG_DIGITS, REDACTED)
  );
}

/**
 * A URL with its query string and fragment removed.
 *
 * Query strings carry search terms, ids and, on a bad day, tokens; the path is
 * what says which screen failed. Returns the input scrubbed if it is not a URL.
 */
export function scrubUrl(url: string): string {
  const cut = url.split("#")[0].split("?")[0];
  return scrubString(cut);
}

function clip(text: string): string {
  return text.length > MAX_STRING ? text.slice(0, MAX_STRING) + "…" : text;
}

/**
 * A copy of any value with every sensitive field replaced and every string
 * scrubbed. Bounded in depth, width and length, and safe on cycles, so a large
 * or self-referencing object (an Axios error holds its own request) cannot make
 * the reporter itself the thing that crashes.
 */
export function scrub(value: unknown, depth = 0, seen: WeakSet<object> = new WeakSet()): unknown {
  if (value == null) return value;
  if (typeof value === "string") return scrubString(value);
  if (typeof value === "number" || typeof value === "boolean") return value;
  if (typeof value === "function" || typeof value === "symbol") return undefined;
  if (typeof value === "bigint") return REDACTED;
  if (value instanceof Date) return value.toISOString();
  if (typeof value !== "object") return undefined;

  if (seen.has(value as object)) return "[circular]";
  if (depth >= MAX_DEPTH) return "[truncated]";
  seen.add(value as object);

  if (Array.isArray(value)) {
    return value.slice(0, MAX_ITEMS).map((v) => scrub(v, depth + 1, seen));
  }

  const out: Record<string, unknown> = {};
  let count = 0;
  for (const key of Object.keys(value as Record<string, unknown>)) {
    if (count++ >= MAX_KEYS) break;
    out[key] = SENSITIVE_KEY.test(key)
      ? REDACTED
      : scrub((value as Record<string, unknown>)[key], depth + 1, seen);
  }
  return out;
}

/** True when a key name would be redacted. Exposed so tests can pin the list. */
export function isSensitiveKey(key: string): boolean {
  return SENSITIVE_KEY.test(key);
}
