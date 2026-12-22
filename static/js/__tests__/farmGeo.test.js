/**
 * The Farm Distance Finder's pure rules: is a position usable, how far is it, is a
 * pickup point inside a farm's circle, and what a failed location request says.
 *
 * These are the sums behind the Geofence Test and the "My Location" buttons, kept in
 * one module (static/broiler/farm_geo.js) that touches no page, so every edge can be
 * pinned here instead of by eye on a map.
 */
const FarmGeo = require("../../broiler/farm_geo.js");

const FARM = { name: "Mau Farm", latitude: 26.0, longitude: 83.0 };

/** A point due north of the farm by the given number of metres. */
function northOf(farm, metres) {
  return { latitude: farm.latitude + metres / 111194.9266, longitude: farm.longitude };
}

describe("a usable position", () => {
  it.each([
    [26.4, 82.5], ["26.4", "82.5"], [-33.9, 151.2], [90, 180], [-90, -180],
  ])("accepts %s, %s", (lat, lng) => {
    expect(FarmGeo.validPoint(lat, lng)).toBe(true);
  });

  it.each([
    [null, 82.5], [26.4, null], [undefined, undefined], ["", "82.5"], ["26.4", "  "],
    [NaN, 82.5], [26.4, Infinity], ["north", "east"], [91, 10], [10, 181], [-90.0001, 0],
    [0, 0],
  ])("refuses %s, %s", (lat, lng) => {
    expect(FarmGeo.validPoint(lat, lng)).toBe(false);
  });
});

describe("the straight-line distance", () => {
  it("is zero for the same place and symmetrical", () => {
    expect(FarmGeo.metresBetween([26, 83], [26, 83])).toBe(0);
    const a = FarmGeo.metresBetween([26, 83], [26.5, 83.5]);
    expect(a).toBeCloseTo(FarmGeo.metresBetween([26.5, 83.5], [26, 83]), 6);
  });

  it("measures a known distance: one degree of latitude is about 111.19 km", () => {
    expect(FarmGeo.metresBetween([26, 83], [27, 83]) / 1000).toBeCloseTo(111.195, 2);
  });
});

describe("the geofence circle", () => {
  const radius = 200;

  it("calls a point well inside, inside", () => {
    const v = FarmGeo.fenceVerdict(northOf(FARM, 50), FARM, radius);
    expect(v.state).toBe("inside");
    expect(v.metres).toBeCloseTo(50, 0);
  });

  it("calls a point well outside, outside", () => {
    expect(FarmGeo.fenceVerdict(northOf(FARM, 900), FARM, radius).state).toBe("outside");
  });

  it("puts a point exactly on the radius inside", () => {
    // Take the radius from the measured distance itself, so the point is on the edge to the last bit.
    const pickup = northOf(FARM, 300);
    const measured = FarmGeo.metresBetween([pickup.latitude, pickup.longitude], [FARM.latitude, FARM.longitude]);
    expect(FarmGeo.fenceVerdict(pickup, FARM, measured).state).toBe("inside");
    expect(FarmGeo.fenceVerdict(pickup, FARM, measured - 0.5).state).toBe("outside");
  });

  it("refuses a farm with no usable position instead of guessing", () => {
    for (const farm of [{ latitude: null, longitude: null }, { latitude: "", longitude: 83 },
                        { latitude: 0, longitude: 0 }, { latitude: 95, longitude: 83 }, null]) {
      expect(FarmGeo.fenceVerdict(northOf(FARM, 10), farm, radius).state).toBe("invalid-farm");
    }
  });

  it("refuses a pickup point with no usable position", () => {
    for (const pickup of [{ latitude: NaN, longitude: 83 }, { latitude: 26, longitude: "x" },
                          { latitude: 0, longitude: 0 }, null]) {
      expect(FarmGeo.fenceVerdict(pickup, FARM, radius).state).toBe("invalid-pickup");
    }
  });

  it("refuses a radius that is missing, tiny or not a number", () => {
    for (const bad of [0, 9, -50, NaN, "abc", undefined]) {
      expect(FarmGeo.fenceVerdict(northOf(FARM, 10), FARM, bad).state).toBe("invalid-radius");
    }
  });

  describe("with the GPS accuracy", () => {
    it("stays inside when the whole error circle is within the fence", () => {
      const pickup = Object.assign(northOf(FARM, 100), { accuracy: 50 });
      expect(FarmGeo.fenceVerdict(pickup, FARM, radius).state).toBe("inside");
    });

    it("stays outside when the whole error circle is beyond the fence", () => {
      const pickup = Object.assign(northOf(FARM, 400), { accuracy: 50 });
      expect(FarmGeo.fenceVerdict(pickup, FARM, radius).state).toBe("outside");
    });

    it("cannot say when the fence edge falls inside the error, on either side of it", () => {
      for (const metres of [180, 200, 230]) {
        const pickup = Object.assign(northOf(FARM, metres), { accuracy: 60 });
        expect(FarmGeo.fenceVerdict(pickup, FARM, radius).state).toBe("uncertain");
      }
    });

    it("treats a missing, zero or nonsense accuracy as an exact point", () => {
      for (const accuracy of [null, 0, -5, NaN, undefined]) {
        const pickup = Object.assign(northOf(FARM, 190), { accuracy });
        expect(FarmGeo.fenceVerdict(pickup, FARM, radius).state).toBe("inside");
      }
    });

    it("reports the accuracy it used", () => {
      const pickup = Object.assign(northOf(FARM, 100), { accuracy: 35 });
      expect(FarmGeo.fenceVerdict(pickup, FARM, radius).accuracy).toBe(35);
    });
  });
});

describe("a failed location request", () => {
  it("names the denial so the user can fix the permission", () => {
    expect(FarmGeo.gpsFailure({ code: 1 }, true)).toMatch(/permission was denied/i);
  });

  it("tells unavailable and timed-out apart", () => {
    expect(FarmGeo.gpsFailure({ code: 2 }, true)).toMatch(/could not get a location/i);
    expect(FarmGeo.gpsFailure({ code: 3 }, true)).toMatch(/took too long/i);
  });

  it("explains a plain-http page, where the browser will not ask at all", () => {
    expect(FarmGeo.gpsFailure(null, false)).toMatch(/secure \(https\)/i);
  });

  it("always offers another way to choose a place", () => {
    for (const error of [{ code: 1 }, { code: 2 }, { code: 3 }, null]) {
      expect(FarmGeo.gpsFailure(error, true)).toMatch(/another way/i);
    }
  });
});
