import { knownBlocks, pickedDate, routeFor, toneFor } from "./blocks";
import { coordinate, pointFields, pointText, soon } from "./place";

describe("server-drawn Layer pages", () => {
  it("keeps today as no date, so the page follows the calendar", () => {
    expect(pickedDate("2026-11-27", "2026-11-27")).toBe("");
    expect(pickedDate("2026-11-25", "2026-11-27")).toBe("2026-11-25");
  });

  it("draws the block kinds it knows and leaves out any it does not", () => {
    const blocks = [{ type: "figures" }, { type: "hologram" }, { type: "list" }, { type: "actions" }];
    expect(knownBlocks(blocks).map((b) => b.type)).toEqual(["figures", "list", "actions"]);
    expect(knownBlocks(undefined)).toEqual([]);
  });

  it("turns a tap into a screen", () => {
    expect(routeFor({ screen: "page", path: "layer/pages/flock/4", title: "F-1" }))
      .toEqual(["Page", { path: "layer/pages/flock/4", title: "F-1" }]);
    expect(routeFor({ screen: "form", kind: "doc", key: "daily_record", initial: { flock: 4 } }))
      .toEqual(["Form", { key: "daily_record", kind: "doc", id: undefined, initial: { flock: 4 } }]);
    expect(routeFor({ screen: "detail", key: "placement", id: 9 })).toEqual(["Detail", { key: "placement", id: 9 }]);
    expect(routeFor({ screen: "report", tab: "layer_feed_report" }))
      .toEqual(["Report", { tab: "layer_feed_report", title: "Report" }]);
  });

  it("offers no tap for a place it does not have, or one missing what it needs", () => {
    expect(routeFor(undefined)).toBeNull();
    expect(routeFor({ screen: "map" as never })).toBeNull();
    expect(routeFor({ screen: "page" })).toBeNull();
    expect(routeFor({ screen: "detail", key: "placement" })).toBeNull();
  });

  it("colours a badge by what the server says of it", () => {
    expect([toneFor("good"), toneFor("warn"), toneFor("bad"), toneFor(""), toneFor("odd")])
      .toEqual(["success", "warning", "danger", "neutral", "neutral"]);
  });
});

describe("where a Layer entry was made", () => {
  const point = { latitude: 26.4512345, longitude: 82.5301, accuracy: 12.345, at: "2026-03-12T04:05:06.000Z" };

  it("sends the position with the time it was read", () => {
    expect(pointFields(point)).toEqual({
      entry_latitude: "26.4512345", entry_longitude: "82.5301", entry_accuracy: "12.3",
      entry_located_at: "2026-03-12T04:05:06.000Z",
    });
  });

  it("sends nothing without a position, and no accuracy it does not have", () => {
    expect(pointFields(null)).toEqual({});
    expect(pointFields({ ...point, accuracy: null })).not.toHaveProperty("entry_accuracy");
  });

  it("says it in words, and gives a farm six decimals", () => {
    expect(pointText(point)).toBe("26.45123, 82.53010 (within 12 m)");
    expect(coordinate(26.4512345678)).toBe("26.451235");
  });

  it("never lets a slow or failed reading hold up a save", async () => {
    await expect(soon(null, 50)).resolves.toBeNull();
    await expect(soon(new Promise(() => undefined), 20)).resolves.toBeNull();
    await expect(soon(Promise.reject(new Error("no fix")), 50)).resolves.toBeNull();
    await expect(soon(Promise.resolve(point), 50)).resolves.toEqual(point);
  });
});
