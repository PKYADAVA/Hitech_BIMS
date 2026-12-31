import { Alert } from "react-native";

import { proceed } from "./confirm";

it("shows one button, no Cancel, and cannot be dismissed", async () => {
  const alert = jest.spyOn(Alert, "alert").mockImplementation((_t, _m, buttons) => { buttons?.[0].onPress?.(); });
  await proceed({ title: "T", message: "M", label: "Turn on" });
  const [, , buttons, options] = alert.mock.calls[0];
  expect(buttons).toHaveLength(1);
  expect(buttons![0].text).toBe("Turn on");
  expect(buttons![0].style).toBeUndefined(); // not a cancel button
  expect(options).toEqual({ cancelable: false });
});
