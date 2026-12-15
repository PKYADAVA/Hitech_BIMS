/**
 * The selfie on a punch: what the company asks for, and the request to the
 * camera screen (components/SelfieCamera) for one.
 */
import { create } from "zustand";

import type { CapturedImage } from "@/capture";

/** off: none is taken. optional: Cancel punches without it. mandatory: no punch without it. */
export type SelfieMode = "off" | "optional" | "mandatory";

/** A server from before the three-way setting says only whether it is required. */
export function selfieMode(rule: { selfie_mode?: SelfieMode; selfie_required: boolean }): SelfieMode {
  return rule.selfie_mode ?? (rule.selfie_required ? "mandatory" : "optional");
}

export type SelfieResult =
  | { kind: "photo"; image: CapturedImage }
  /** Cancel on the camera. */
  | { kind: "none" }
  /** The phone's Back: the punch itself is given up. */
  | { kind: "back" };

export interface SelfieRequest {
  required: boolean;
  resolve: (result: SelfieResult) => void;
}

export const useSelfieStore = create<{ request: SelfieRequest | null }>(() => ({ request: null }));

export function takeSelfie(options: { required: boolean }): Promise<SelfieResult> {
  useSelfieStore.getState().request?.resolve({ kind: "back" });
  return new Promise((done) => {
    const request: SelfieRequest = {
      required: options.required,
      resolve: (result) => {
        if (useSelfieStore.getState().request === request) useSelfieStore.setState({ request: null });
        done(result);
      },
    };
    useSelfieStore.setState({ request });
  });
}
