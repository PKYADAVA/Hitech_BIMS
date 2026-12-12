import AsyncStorage from "@react-native-async-storage/async-storage";

import { useNewMenuStore } from "./newMenuStore";

const kept = new Map<string, string>();

beforeEach(() => {
  kept.clear();
  jest.spyOn(AsyncStorage, "getItem").mockImplementation(async (k) => kept.get(k) ?? null);
  jest.spyOn(AsyncStorage, "setItem").mockImplementation(async (k, v) => { kept.set(k, v); });
  useNewMenuStore.setState({ user: null, picks: {} });
});

it("keeps each person's buttons apart, and brings them back", async () => {
  const store = () => useNewMenuStore.getState();
  await store().load("1");
  store().choose("home", ["a"]);
  await store().load("2");
  expect(store().picks).toEqual({});
  await store().load("1");
  expect(store().picks).toEqual({ home: ["a"] });
  store().choose("home");
  expect(JSON.parse(kept.get("new_menu:1")!)).toEqual({});
});
