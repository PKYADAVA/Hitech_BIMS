import { selfieMode, takeSelfie, useSelfieStore } from "./selfie";

it.each([
  [{ selfie_mode: "off" as const, selfie_required: false }, "off"],
  [{ selfie_mode: "optional" as const, selfie_required: false }, "optional"],
  [{ selfie_mode: "mandatory" as const, selfie_required: true }, "mandatory"],
  // An older server.
  [{ selfie_required: true }, "mandatory"],
  [{ selfie_required: false }, "optional"],
])("reads %j as %s", (rule, mode) => expect(selfieMode(rule)).toBe(mode));

it("answers the caller and closes the camera", async () => {
  const taken = takeSelfie({ required: false });
  useSelfieStore.getState().request!.resolve({ kind: "none" });
  await expect(taken).resolves.toEqual({ kind: "none" });
  expect(useSelfieStore.getState().request).toBeNull();
});

it("gives up an earlier request when a new one is made", async () => {
  const first = takeSelfie({ required: false });
  const second = takeSelfie({ required: true });
  await expect(first).resolves.toEqual({ kind: "back" });
  expect(useSelfieStore.getState().request?.required).toBe(true);
  useSelfieStore.getState().request!.resolve({ kind: "back" });
  await second;
});
