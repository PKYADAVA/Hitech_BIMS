/**
 * Whether the app shows only Punch In. The server says who has to; without
 * signal there is no punching in, so the app is not held shut then.
 */
export function punchGateOn(data: { punch_required?: boolean } | undefined, online: boolean): boolean {
  return online && !!data?.punch_required;
}
