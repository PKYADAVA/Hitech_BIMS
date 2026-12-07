/**
 * Tamper-evidence for a photo that travels with a transaction.
 *
 * A supervisor's photo is audit evidence: it says a thing was seen, where and
 * when. If the file is later swapped or re-saved, a checksum taken the moment
 * it was captured is what shows it. So each queued photo carries a SHA-256, its
 * size and when it was captured, and those travel to the ERP on a header beside
 * the transaction's own UUID, to be stored with it.
 *
 * Kept free of the file system and the network so it can be tested without a
 * phone. The reading and hashing of the file lives in files.ts.
 *
 * Everything here is best effort and additive: a photo whose checksum could not
 * be taken is still sent, just without one. Evidence must never be the reason a
 * transaction fails to save.
 */

/** What is known about one photo. All optional: an older queued entry has none. */
export interface FileEvidence {
  field: string;
  name?: string;
  /** Lower-case hex SHA-256 of the file's bytes. */
  sha256?: string;
  size?: number;
  /** ISO time the photo was captured on the device. */
  captured_at?: string;
}

/** The header the ERP reads. Kept short: proxies reject long header lines. */
export const EVIDENCE_HEADER = "X-Evidence";

/** More photos than this on one transaction are not described (they still send). */
export const MAX_EVIDENCE_FILES = 12;

/** A proxy's header buffer is commonly 8 KB; stay well under it. */
const MAX_HEADER_CHARS = 3500;

const HEX64 = /^[0-9a-f]{64}$/;

/** Bytes as lower-case hex. */
export function toHex(bytes: ArrayBuffer | Uint8Array): string {
  const view = bytes instanceof Uint8Array ? bytes : new Uint8Array(bytes);
  let out = "";
  for (let i = 0; i < view.length; i++) out += view[i].toString(16).padStart(2, "0");
  return out;
}

/** True when a string looks like a SHA-256 in hex. */
export function isSha256(value: unknown): value is string {
  return typeof value === "string" && HEX64.test(value);
}

/**
 * The header value for a transaction's photos, or null when there is nothing
 * worth sending.
 *
 * Only photos that actually have a checksum are described; a list of names with
 * no hashes would add bytes and no evidence. If the result would be too long
 * for a header, file names are dropped first (the field name and hash identify
 * the photo), and failing that the list is cut short.
 */
export function buildEvidenceHeader(files: FileEvidence[]): string | null {
  const described = files
    .filter((f) => isSha256(f.sha256))
    .slice(0, MAX_EVIDENCE_FILES)
    .map((f) => ({
      f: f.field,
      n: f.name,
      h: f.sha256,
      s: f.size,
      t: f.captured_at,
    }));
  if (!described.length) return null;

  let text = JSON.stringify(described);
  if (text.length > MAX_HEADER_CHARS) {
    text = JSON.stringify(described.map(({ n: _name, ...rest }) => rest));
  }
  while (text.length > MAX_HEADER_CHARS && described.length > 1) {
    described.pop();
    text = JSON.stringify(described.map(({ n: _name, ...rest }) => rest));
  }
  // A header value may not carry control characters or non-ASCII text.
  return asciiOnly(text);
}

/** JSON with every non-ASCII character escaped, safe as an HTTP header value. */
function asciiOnly(json: string): string {
  return json.replace(/[\u007f-￿]/g, (c) =>
    "\\u" + c.charCodeAt(0).toString(16).padStart(4, "0"));
}
