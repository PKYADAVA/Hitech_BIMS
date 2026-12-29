import { suggestionParams } from "./farmRoute";

describe("suggestionParams", () => {
  it("asks for the caller's own round when no supervisor is chosen", () => {
    expect(suggestionParams()).toEqual({});
    expect(suggestionParams(null)).toEqual({});
  });

  it("names the supervisor when the office is looking at one", () => {
    expect(suggestionParams(7)).toEqual({ supervisor: 7 });
  });
});
