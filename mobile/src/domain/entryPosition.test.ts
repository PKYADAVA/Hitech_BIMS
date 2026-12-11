import { positionFields, rowTransactionId, splitNotice } from "./entryPosition";

describe("positionFields", () => {
  it("carries the whole reading", () => {
    expect(
      positionFields({
        latitude: "12.5", longitude: "77.1", accuracy: "8.2",
        takenAt: "2026-12-11T06:00:00.000Z", mocked: false,
      })
    ).toEqual({
      entry_latitude: "12.5",
      entry_longitude: "77.1",
      entry_accuracy_m: "8.2",
      entry_position_at: "2026-12-11T06:00:00.000Z",
      entry_mocked: "",
    });
  });

  it("flags a mock location", () => {
    expect(positionFields({ latitude: "1", longitude: "2", mocked: true }).entry_mocked).toBe("true");
  });

  it("sends nothing when there was no reading, leaving the server to decide", () => {
    expect(positionFields(null)).toEqual({});
    expect(positionFields(undefined)).toEqual({});
  });
});

describe("rowTransactionId", () => {
  it("numbers each row of one save and repeats on a retry", () => {
    expect(rowTransactionId("abc", 1)).toBe("abc-1");
    expect(rowTransactionId("abc", 2)).toBe("abc-2");
    expect(rowTransactionId("abc", 1)).toBe(rowTransactionId("abc", 1));
  });
});

describe("splitNotice", () => {
  const full =
    "Test Farm DE has no position on file, so its Daily Entry cannot be saved. " +
    "Someone at the farm must record it first: Farm Geo Positioning & Photos > Add.";

  it("puts the problem first and the steps after", () => {
    const { headline, steps } = splitNotice(full);
    expect(headline).toBe("Test Farm DE has no position on file, so its Daily Entry cannot be saved.");
    expect(steps).toBe("Someone at the farm must record it first: Farm Geo Positioning & Photos > Add.");
  });

  it("leaves a one-sentence notice whole", () => {
    expect(splitNotice("Nothing more to say.")).toEqual({ headline: "Nothing more to say.", steps: "" });
  });
});
