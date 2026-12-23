/**
 * Phone-test fixes for the Farm Distance Finder and the Route Planner (Phase 6 findings
 * D1-D3 and the small ones): what a lookup request carries, what a failed lookup or a
 * lost connection says, which positions the map frames, which farm may be called
 * "nearest", and what the planner says its figures are.
 *
 * Every rule lives in static/broiler/farm_geo.js, which touches no page. The pages
 * themselves are exercised in a real browser by broiler/test_farm_finder_browser.py.
 */
const FarmGeo = require("../../broiler/farm_geo.js");

// The Uttar Pradesh box the routing settings ship with: south, west, north, east.
const UP_BOX = [6.0, 68.0, 38.0, 98.0];

describe("D1: a lookup says it reports its own errors", () => {
  it("sends the header main.js looks for, with the CSRF token and JSON body", () => {
    const init = FarmGeo.postInit("tok123", { latitude: 26.4, longitude: 82.5 });
    expect(FarmGeo.OWN_ERRORS).toBe("X-Bims-Own-Errors");
    expect(init.method).toBe("POST");
    expect(init.headers["X-Bims-Own-Errors"]).toBe("1");
    expect(init.headers["X-CSRFToken"]).toBe("tok123");
    expect(init.headers["Content-Type"]).toBe("application/json");
    expect(JSON.parse(init.body)).toEqual({ latitude: 26.4, longitude: 82.5 });
    expect(init.credentials).toBe("same-origin");
  });

  it("copes with a missing token rather than sending the word undefined", () => {
    expect(FarmGeo.postInit(undefined, {}).headers["X-CSRFToken"]).toBe("");
  });
});

describe("D1: an address lookup that is down is 'unavailable', not 'not found' or a failed save", () => {
  const switchedOff = Object.assign(new Error("Address search is switched off. Pick the point on the map."), { status: 503 });

  it("says the lookup is unavailable, keeps the server's reason, and keeps the point", () => {
    const said = FarmGeo.addressFailure(switchedOff);
    expect(said).toMatch(/^Address lookup is unavailable/);
    expect(said).toMatch(/switched off/);
    expect(said).toMatch(/pickup point is still set/i);
    expect(said).not.toMatch(/not found/i);
    expect(said).not.toMatch(/save/i);
    expect(said).not.toMatch(/press save/i);
  });

  it("treats a provider timeout (502/504) and a rate limit (429) the same way", () => {
    for (const status of [500, 502, 503, 504, 429]) {
      const said = FarmGeo.addressFailure(Object.assign(new Error("The address service did not answer."), { status }));
      expect(said).toMatch(/^Address lookup is unavailable/);
    }
  });

  it("speaks without a reason when the server gave none", () => {
    expect(FarmGeo.addressFailure(Object.assign(new Error(""), { status: 503 })))
      .toMatch(/^Address lookup is unavailable\. The pickup point/);
  });

  it("passes a refused request (4xx) through in the server's own words", () => {
    const refused = Object.assign(new Error("That is not a usable position."), { status: 400 });
    expect(FarmGeo.addressFailure(refused)).toBe("That is not a usable position.");
  });

  it("names a lost connection as a lost connection", () => {
    const lost = Object.assign(new Error("Could not reach the server. Check your connection and try again."), { connection: true });
    expect(FarmGeo.addressFailure(lost)).toMatch(/Could not reach the server/);
    expect(FarmGeo.addressFailure(new TypeError("Failed to fetch"))).toMatch(/Could not reach the server/);
  });
});

describe("a failed connection reads as a sentence", () => {
  it.each([
    ["Failed to fetch"], ["failed to fetch"], ["Load failed"],
    ["NetworkError when attempting to fetch resource."], ["Network request failed"],
  ])("replaces the browser's '%s'", (text) => {
    const message = FarmGeo.connectionMessage(new TypeError(text));
    expect(message).toBe("Could not reach the server. Check your connection and try again.");
    expect(message).not.toMatch(/failed to fetch/i);
  });

  it("recognises a connection error by its type even when the text is something new", () => {
    expect(FarmGeo.isConnectionError(new TypeError("something the browser invented"))).toBe(true);
  });

  it("leaves a server answer alone, even a bad one", () => {
    const answer = Object.assign(new Error("The server returned an unexpected response (502)."), { status: 502 });
    expect(FarmGeo.isConnectionError(answer)).toBe(false);
    expect(FarmGeo.connectionMessage(answer)).toBe("The server returned an unexpected response (502).");
  });

  it("falls back to the same sentence when there is no error at all", () => {
    expect(FarmGeo.connectionMessage(null)).toMatch(/Could not reach the server/);
  });
});

describe("GPS permission denied is not the same as Location switched off", () => {
  const denied = { code: 1 };

  it("denied: Android Chrome says this for a refused site AND for Location off, so both are named", () => {
    const said = FarmGeo.gpsFailure(denied, true, "denied");
    expect(said).toMatch(/blocked/i);
    expect(said).toMatch(/switched off on this device/i);
    expect(said).toMatch(/device settings/i);
    expect(said).toMatch(/site settings/i);
  });

  it("site allowed but still refused: the device's Location is off", () => {
    const said = FarmGeo.gpsFailure(denied, true, "granted");
    expect(said).toMatch(/Location is switched off on this device/i);
    expect(said).toMatch(/device settings/i);
    expect(said).not.toMatch(/blocked/i);
  });

  it("cannot tell: names both causes instead of blaming the user's permission alone", () => {
    for (const state of [undefined, "", "prompt"]) {
      const said = FarmGeo.gpsFailure(denied, true, state);
      expect(said).toMatch(/permission was denied/i);
      expect(said).toMatch(/switched off/i);
    }
  });

  it("every denial still offers another way to choose a place", () => {
    for (const state of ["denied", "granted", "prompt", undefined]) {
      expect(FarmGeo.gpsFailure(denied, true, state)).toMatch(/another way/i);
    }
  });

  it("does not let a permission state change the other failures", () => {
    expect(FarmGeo.gpsFailure({ code: 3 }, true, "granted")).toMatch(/took too long/i);
    expect(FarmGeo.gpsFailure({ code: 2 }, true, "denied")).toMatch(/could not get a location/i);
    expect(FarmGeo.gpsFailure(null, false, "granted")).toMatch(/secure \(https\)/i);
  });
});

describe("D2: the map frames only positions the router would accept", () => {
  const AKBARPUR = [26.4305, 82.5360];
  const FARM_1 = [26.4590, 82.5810];
  const FARM_2 = [26.3620, 82.6100];
  const SWAPPED = [82.9, 26.6];          // latitude and longitude the wrong way round
  const DELHI = [28.6139, 77.2090];       // a real place, inside the box

  it("a plausible position is range-valid and inside the covered area", () => {
    expect(FarmGeo.plausible(26.4, 82.5, UP_BOX)).toBe(true);
    expect(FarmGeo.plausible(26.4, 82.5, null)).toBe(true);        // no box: range only
  });

  it.each([
    ["swapped pair", 82.9, 26.6],
    ["latitude out of range", 95, 82.5],
    ["longitude out of range", 26.4, 190],
    ["zero, zero (no fix)", 0, 0],
    ["Atlantic Ocean", 26.4, -40],
    ["not numbers", "north", "east"],
    ["blank", "", ""],
    ["null", null, null],
  ])("refuses a %s", (_name, lat, lng) => {
    expect(FarmGeo.plausible(lat, lng, UP_BOX)).toBe(false);
  });

  it("still range-checks when no covered area is known", () => {
    expect(FarmGeo.plausible(95, 82.5, null)).toBe(false);
    expect(FarmGeo.plausible(82.9, 26.6, null)).toBe(true);        // only the box can call this swapped
  });

  it("ignores a box that is not four numbers", () => {
    expect(FarmGeo.plausible(82.9, 26.6, [1, 2])).toBe(true);
  });

  describe("the Arctic regression", () => {
    it("leaves a swapped pin out, so the view stays over Uttar Pradesh", () => {
      const view = FarmGeo.mapView([AKBARPUR, FARM_1, FARM_2, SWAPPED], UP_BOX);
      expect(view.mode).toBe("bounds");
      expect(view.skipped).toBe(1);
      expect(view.points).toHaveLength(3);
      const lats = view.points.map((p) => p[0]);
      expect(Math.max(...lats)).toBeLessThan(30);                  // nowhere near 82.9
      expect(Math.min(...lats)).toBeGreaterThan(26);
    });

    it("without the fix the same pins would span the Arctic (the bug this pins)", () => {
      const lats = [AKBARPUR, FARM_1, FARM_2, SWAPPED].map((p) => p[0]);
      expect(Math.max(...lats) - Math.min(...lats)).toBeGreaterThan(50);
    });

    it("keeps every valid farm marker position in the framed set", () => {
      const view = FarmGeo.mapView([AKBARPUR, FARM_1, FARM_2, DELHI, SWAPPED], UP_BOX);
      expect(view.points).toEqual(expect.arrayContaining([AKBARPUR, FARM_1, FARM_2, DELHI]));
      expect(view.points).not.toContainEqual(SWAPPED);
    });

    it("does not edit or reorder what it was given (saved coordinates are never changed)", () => {
      const farms = [[...AKBARPUR], [...SWAPPED]];
      const before = JSON.stringify(farms);
      FarmGeo.mapView(farms, UP_BOX);
      expect(JSON.stringify(farms)).toBe(before);
    });
  });

  describe("empty and single-location cases", () => {
    it("no points: keep the current view", () => {
      expect(FarmGeo.mapView([], UP_BOX)).toEqual({ points: [], skipped: 0, mode: "none" });
      expect(FarmGeo.mapView(undefined, UP_BOX).mode).toBe("none");
    });

    it("only bad points: keep the current view, and say how many were left out", () => {
      const view = FarmGeo.mapView([SWAPPED, [95, 10], [0, 0]], UP_BOX);
      expect(view.mode).toBe("none");
      expect(view.skipped).toBe(3);
    });

    it("one good point among bad ones: centre on it", () => {
      const view = FarmGeo.mapView([SWAPPED, AKBARPUR], UP_BOX);
      expect(view.mode).toBe("point");
      expect(view.points).toEqual([AKBARPUR]);
    });

    it("several pins on one spot count as one point, not a zero-size box", () => {
      const view = FarmGeo.mapView([AKBARPUR, [...AKBARPUR], AKBARPUR.map(String)], UP_BOX);
      expect(view.mode).toBe("point");
    });

    it("ignores holes in the list", () => {
      const view = FarmGeo.mapView([null, undefined, AKBARPUR, FARM_1], UP_BOX);
      expect(view.mode).toBe("bounds");
      expect(view.points).toHaveLength(2);
    });

    it("works with numeric strings, as some JSON carries them", () => {
      const view = FarmGeo.mapView([["26.43", "82.53"], ["26.46", "82.58"]], UP_BOX);
      expect(view.mode).toBe("bounds");
      expect(view.points[0]).toEqual([26.43, 82.53]);
    });
  });
});

describe("a 'Nearest' badge claims a verified position", () => {
  const row = (id, distance_km, snap_status = "ok") => ({ id, distance_km, snap_status });

  it("goes to the closest farm whose position checked out", () => {
    const near = FarmGeo.nearestRow([row(1, 12.0), row(2, 4.9, "review"), row(3, 7.3)]);
    expect(near.id).toBe(3);
    expect(near.verified).toBe(true);
  });

  it("says when a shorter figure belongs to a position that needs checking", () => {
    const near = FarmGeo.nearestRow([row(1, 12.0), row(2, 4.9, "review"), row(3, 7.3)]);
    expect(near.closerUnverified).toEqual([2]);
  });

  it("does not count a farm with no road, or a rejected or invalid position", () => {
    const near = FarmGeo.nearestRow([row(1, null, "invalid"), row(2, null, "rejected"), row(3, 20.0), row(4, 3.0, "rejected")]);
    expect(near.id).toBe(3);
    expect(near.closerUnverified).toEqual([4]);
  });

  it("when every reached farm needs checking, still names one but marks it unverified", () => {
    const near = FarmGeo.nearestRow([row(1, 9.0, "review"), row(2, 5.5, "review")]);
    expect(near).toEqual({ id: 2, verified: false, closerUnverified: [] });
  });

  it("treats 'warning', 'ok' and 'unknown' as verified enough to name", () => {
    expect(FarmGeo.needsCheck({ snap_status: "warning" })).toBe(false);
    expect(FarmGeo.needsCheck({ snap_status: "ok" })).toBe(false);
    expect(FarmGeo.needsCheck({ snap_status: "unknown" })).toBe(false);
    for (const status of ["review", "rejected", "invalid"]) {
      expect(FarmGeo.needsCheck({ snap_status: status })).toBe(true);
    }
  });

  it("returns nothing when no farm was reached", () => {
    expect(FarmGeo.nearestRow([row(1, null, "invalid")])).toBeNull();
    expect(FarmGeo.nearestRow([])).toBeNull();
    expect(FarmGeo.nearestRow(undefined)).toBeNull();
  });

  it("a distance of exactly zero is a distance, not 'no road'", () => {
    expect(FarmGeo.nearestRow([row(1, 0), row(2, 3)]).id).toBe(1);
  });
});

describe("D3: the planner says what its figures are", () => {
  it("OSRM answered: road distances, and who measured them", () => {
    const said = FarmGeo.basisSentence({ estimated: false, basis: "road", provider: "osrm" });
    expect(said).toBe("The distances along it are road distances (osrm).");
  });

  it("road distances without a provider name still read cleanly", () => {
    expect(FarmGeo.basisSentence({ estimated: false, basis: "road" })).toBe("The distances along it are road distances.");
  });

  it("the straight-line fallback never claims to be road", () => {
    const said = FarmGeo.basisSentence({ estimated: true, basis: "straight", provider: "" });
    expect(said).toMatch(/straight-line estimates/i);
    expect(said).toMatch(/not road distances/i);
    expect(said).not.toMatch(/are road distances/i);
  });

  it("an estimate flag wins even if a stale basis says road", () => {
    expect(FarmGeo.basisSentence({ estimated: true, basis: "road", provider: "osrm" })).toMatch(/straight-line/i);
  });

  it("anything that is not clearly road is not called road", () => {
    expect(FarmGeo.basisSentence({ basis: "straight" })).toMatch(/straight-line/i);
    expect(FarmGeo.basisSentence({})).toMatch(/not road distances/i);
    expect(FarmGeo.basisSentence(null)).toMatch(/not road distances/i);
  });

  it("agrees with the banner wording the summary already shows for an estimate", () => {
    // The banner says "straight-line figures with a road allowance, not road distances".
    expect(FarmGeo.basisSentence({ estimated: true })).toMatch(/road allowance/i);
  });
});
