import { startParams, suggestionParams } from "./farmRoute";

describe("suggestionParams", () => {
  it("asks for the caller's own round when no supervisor is chosen", () => {
    expect(suggestionParams()).toEqual({});
    expect(suggestionParams(null)).toEqual({});
  });

  it("names the supervisor when the office is looking at one", () => {
    expect(suggestionParams(7)).toEqual({ supervisor: 7 });
  });
});

describe("the start that was asked for", () => {
  it("sends nothing for the default start", () => {
    expect(startParams()).toEqual({});
    expect(startParams(null)).toEqual({});
  });

  it("names the middle of the farms or the branch without a position", () => {
    expect(startParams({ key: "centre" })).toEqual({ start: "centre" });
    expect(startParams({ key: "branch" })).toEqual({ start: "branch" });
  });

  it("sends the phone's position, rounded, for where I am now", () => {
    expect(startParams({ key: "here", latitude: 26.912345, longitude: 80.956789 })).toEqual({
      start: "here", lat: 26.9123, lng: 80.9568,
    });
  });

  it("does not send a position that was never taken", () => {
    expect(startParams({ key: "here" })).toEqual({ start: "here" });
  });

  it("joins the supervisor and the start", () => {
    expect(suggestionParams(7, { key: "centre" })).toEqual({ supervisor: 7, start: "centre" });
  });
});
