/** The card for a Punch Out the server would not take. */
import { createElement } from "react";

import { confirm, notify } from "@/ui/confirm";

import { RefusedPunches } from "./RefusedPunches";
import { loadRefused, removeRefused, retryRefused, useRefusedPunches } from "./pendingPunch";

jest.mock("./pendingPunch", () => ({
  loadRefused: jest.fn(async () => {}), removeRefused: jest.fn(async () => {}), retryRefused: jest.fn(),
  useRefusedPunches: require("zustand").create(() => ({ refused: [] })),
}));
jest.mock("./usePunch", () => ({ punchWords: (text: string) => text }));
jest.mock("@/ui/confirm", () => ({ confirm: jest.fn(), notify: jest.fn() }));
jest.mock("@/tracking/routeRecording", () => ({ refreshRouteRecording: jest.fn() }));
jest.mock("@/store/authStore", () => ({
  useAuthStore: (pick: (s: object) => unknown) => pick({ user: { id: 5 } }),
}));

const { act, create } = require("react-test-renderer") as {
  act: (work: () => unknown) => Promise<void>;
  create: (element: unknown) => {
    toJSON: () => unknown;
    unmount: () => void;
    root: { findAll: (match: (node: { props: Record<string, unknown> }) => boolean) => { props: { onPress: () => void } }[] };
  };
};

const entry = {
  user: "5", occurred_at: "2026-12-14T11:30:00.000Z", latitude: "26.4", longitude: "82.5",
  attendance_type: "regular", remarks: "", reason: "No shift was running.",
};
const done = jest.fn();
let card: ReturnType<typeof create>;
const show = async () => {
  await act(() => { card = create(createElement(RefusedPunches, { onDone: done })); });
  return card;
};
/** The buttons in the order drawn: Try again, Remove. */
const press = async (which: number) => {
  const buttons = card.root.findAll((node) => node.props.accessibilityRole === "button" && !!node.props.onPress);
  await act(async () => { buttons[which].props.onPress(); });
};

afterEach(() => act(() => card.unmount()));

beforeEach(() => {
  jest.clearAllMocks();
  useRefusedPunches.setState({ refused: [entry] });
});

it("draws nothing when there are none", async () => {
  useRefusedPunches.setState({ refused: [] });
  expect((await show()).toJSON()).toBeNull();
  expect(loadRefused).toHaveBeenCalledWith("5");
});

it("says why it was refused", async () => {
  expect(JSON.stringify((await show()).toJSON())).toContain("No shift was running.");
});

it("offers no second try for one refused for its place", async () => {
  useRefusedPunches.setState({ refused: [{ ...entry, final: true }] });
  await show();
  expect(JSON.stringify(card.toJSON())).not.toContain("Try again");
  expect(JSON.stringify(card.toJSON())).toContain("Remove");
});

it("tries again, and says when it is recorded", async () => {
  (retryRefused as jest.Mock).mockResolvedValue({
    state: "confirmed", done: { message: "Checked out.", date: "14 Dec 2026", time: "05:00 PM" },
  });
  await show();
  await press(0);
  expect(retryRefused).toHaveBeenCalledWith(entry);
  expect(notify).toHaveBeenCalledWith("Checked out.", "14 Dec 2026 05:00 PM");
  expect(done).toHaveBeenCalled();
});

it.each([
  [false, 0],
  [true, 1],
])("removes only when the person confirms (%s)", async (sure, times) => {
  (confirm as jest.Mock).mockResolvedValue(sure);
  await show();
  await press(1);
  expect(removeRefused).toHaveBeenCalledTimes(times);
});
