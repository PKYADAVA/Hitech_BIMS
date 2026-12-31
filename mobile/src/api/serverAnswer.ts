/**
 * What a write came back with, if it came from our server.
 *
 * A Wi-Fi sign-in page, a proxy's notice or any other page can answer with a
 * success status. Taken as "saved", it would delete a waiting entry and its
 * photos from the phone without the server ever having seen them. Our API only
 * ever answers a write with JSON, so a web page or other text is not its answer.
 *
 * It throws a failure with no status, which is how "nothing came back" is
 * recognised everywhere: the entry stays and is sent again.
 */
export function answerData(resp: { data?: unknown; headers?: unknown }): unknown {
  const body = resp.data;
  const headers = resp.headers as Record<string, unknown> | undefined;
  const type = String(headers?.["content-type"] ?? "").toLowerCase();
  if ((typeof body === "string" && body.trim() !== "") || type.includes("text/html")) {
    throw Object.assign(new Error("The server did not answer."), { code: "not_acknowledged" });
  }
  return (body as { data?: unknown } | undefined)?.data;
}
