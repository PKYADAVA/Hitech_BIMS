import { requireOptionalNativeModule } from "expo";
import React, { useEffect, useRef } from "react";

import { SelfieRequest, useSelfieStore } from "@/attendance/selfie";
import { capturePhoto } from "@/capture";

/**
 * The selfie taken at a punch. On the app's own screen, so that it can carry a
 * Cancel button: the phone's camera app offers no way to say "no photo". An
 * older install has no camera of its own, and an over-the-air update reaches it
 * too, so there the phone's camera app is opened instead.
 */
const OWN_CAMERA = !!requireOptionalNativeModule("ExpoCamera");

export function SelfieCamera() {
  const request = useSelfieStore((s) => s.request);
  if (!request) return null;
  if (!OWN_CAMERA) return <PhoneCamera request={request} />;
  const { Camera }: typeof import("./SelfieCameraView") = require("./SelfieCameraView");
  return <Camera request={request} />;
}

function PhoneCamera({ request }: { request: SelfieRequest }) {
  const opened = useRef<SelfieRequest | null>(null);
  useEffect(() => {
    if (opened.current === request) return;
    opened.current = request;
    capturePhoto({ front: true })
      .then((image) => request.resolve(image ? { kind: "photo", image } : { kind: "none" }))
      // Refused or unavailable: the punch says a selfie is needed, where it is.
      .catch(() => request.resolve({ kind: "none" }));
  }, [request]);
  return null;
}
