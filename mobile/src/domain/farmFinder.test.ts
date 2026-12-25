import {
  accuracyLabel, CompareRow, describeFailure, directionsLink, fixIsFresh, gpsFailure, guarded, hasWork,
  locateOnce, LocateDeps, lossWorthAsking, makeEpoch, nearestRow, outsideCoverage, parseCoordinates,
  parseLatLng, parseWithin, permissionProblem, searchFarms, validPoint, visibleRows, basisLine, isEstimate, timePart,
} from "./farmFinder";

const row = (id: number, km: number | null, snap = "ok"): CompareRow => ({
  id, code: `F${id}`, name: `Farm ${id}`, branch: "North", branch_id: 1, address: "", active: true,
  latitude: 20, longitude: 70, distance_km: km, straight_km: km, minutes: km === null ? null : km * 2,
  snap_m: 0, snap_status: snap as CompareRow["snap_status"], snap_note: "", needs_correction: snap !== "ok",
});

describe("typed positions", () => {
  test("decimal pair, either separator", () => {
    expect(parseCoordinates("26.4358, 82.5246")).toEqual({ latitude: 26.4358, longitude: 82.5246 });
    expect(parseCoordinates("26.4358 82.5246")).toEqual({ latitude: 26.4358, longitude: 82.5246 });
    expect(parseCoordinates("-12.5; 130.25")).toEqual({ latitude: -12.5, longitude: 130.25 });
  });
  test("google maps links", () => {
    expect(parseCoordinates("https://www.google.com/maps/@26.435800,82.524600,15z"))
      .toEqual({ latitude: 26.4358, longitude: 82.5246 });
    expect(parseCoordinates("https://maps.google.com/?q=x/data=!3d26.4358!4d82.5246"))
      .toEqual({ latitude: 26.4358, longitude: 82.5246 });
  });
  test("degrees minutes seconds, in either order", () => {
    const p = parseCoordinates(`26°30'00"N 82°15'00"E`);
    expect(p).toEqual({ latitude: 26.5, longitude: 82.25 });
    expect(parseCoordinates(`82°15'00"E 26°30'00"N`)).toEqual(p);
    expect(parseCoordinates(`10°30'00"S 20°00'00"W`)).toEqual({ latitude: -10.5, longitude: -20 });
  });
  test("refuses what cannot be a pickup", () => {
    for (const bad of ["", "hello", "0, 0", "91, 10", "10, 181", "12.5", "NaN, 4", "1,2,3"]) {
      expect(parseCoordinates(bad)).toBeNull();
    }
  });
  test("two boxes", () => {
    expect(parseLatLng("26.4", "82.5")).toEqual({ latitude: 26.4, longitude: 82.5 });
    expect(parseLatLng("", "82.5")).toBeNull();
    expect(parseLatLng("0", "0")).toBeNull();
    expect(validPoint(Infinity, 1)).toBe(false);
  });
});

describe("the nearest farm", () => {
  test("is the shortest road among positions that checked out", () => {
    const n = nearestRow([row(1, 9), row(2, 4), row(3, 6)]);
    expect(n).toEqual({ id: 2, verified: true, closerUnverified: [] });
  });
  test("a closer farm that needs checking is named but never called nearest", () => {
    const n = nearestRow([row(1, 9), row(2, 2, "review"), row(3, 6)]);
    expect(n).toEqual({ id: 3, verified: true, closerUnverified: [2] });
  });
  test("when none checked out the shortest is offered as unverified", () => {
    expect(nearestRow([row(1, 9, "rejected"), row(2, 5, "invalid")]))
      .toEqual({ id: 2, verified: false, closerUnverified: [] });
  });
  test("a farm no road reaches is never nearest, and nothing reached gives nothing", () => {
    expect(nearestRow([row(1, null), row(2, 8)])?.id).toBe(2);
    expect(nearestRow([row(1, null)])).toBeNull();
    expect(nearestRow([])).toBeNull();
  });
  test("the within filter", () => {
    const rows = [row(1, 9), row(2, 4), row(3, null)];
    expect(visibleRows(rows, null)).toHaveLength(3);
    expect(visibleRows(rows, 5).map((r) => r.id)).toEqual([2]);
    expect(parseWithin("")).toEqual({ ok: true, value: null });
    expect(parseWithin(" 12.5 ")).toEqual({ ok: true, value: 12.5 });
    expect(parseWithin("-3")).toEqual({ ok: false });
    expect(parseWithin("abc")).toEqual({ ok: false });
  });
  test("an estimate shows its distance and never a travel time", () => {
    const fmt = (m: number) => `${m} min`;
    expect(timePart(null, fmt)).toBe("");
    expect(timePart(undefined, fmt)).toBe("");
    expect(timePart(0, fmt)).toBe(" · 0 min");          // a real zero from a road answer is still shown
    expect(timePart(95, fmt)).toBe(" · 95 min");
  });
  test("estimates are said to be estimates", () => {
    expect(isEstimate({ basis: "straight" })).toBe(true);
    expect(isEstimate({ basis: "road" })).toBe(false);
    expect(basisLine({ basis: "straight", provider: "x", estimate_reason: "Routing service is down." }))
      .toMatch(/Straight-line estimate, not a road distance\. Routing service is down\./);
    expect(basisLine({ basis: "road", provider: "osrm" })).toMatch(/^Road distance \(osrm\)/);
  });
  test("farm search", () => {
    const list = [{ name: "Alpha Farm", code: "A1" }, { name: "Bravo", code: "ZZ9" }];
    expect(searchFarms(list, "zz")).toEqual([list[1]]);
    expect(searchFarms(list, "  ")).toEqual(list);
  });
});

describe("GPS problems", () => {
  test("permission, never asked again, and the Location switch are told apart", () => {
    expect(permissionProblem({ status: "denied", canAskAgain: true }, true)).toBe("denied");
    expect(permissionProblem({ status: "denied", canAskAgain: false }, true)).toBe("blocked");
    expect(permissionProblem({ status: "granted", canAskAgain: true }, false)).toBe("services_off");
    expect(permissionProblem({ status: "granted", canAskAgain: true }, true)).toBeNull();
    expect(gpsFailure("blocked").settings).toBe(true);
    expect(gpsFailure("services_off").settings).toBe(true);
    expect(gpsFailure("denied").settings).toBe(false);
    expect(gpsFailure("timeout").message).toMatch(/too long/);
  });
  test("each failure names the settings page that can fix it, or none", () => {
    expect(gpsFailure("blocked").action).toBe("app");
    expect(gpsFailure("services_off").action).toBe("location");
    for (const p of ["denied", "timeout", "stale", "impossible", "unavailable"] as const) {
      expect(gpsFailure(p).action).toBeNull();
    }
  });
  test("an old fix is not a current one", () => {
    const now = 1_000_000_000;
    expect(fixIsFresh(now - 1000, now)).toBe(true);
    expect(fixIsFresh(now - 10 * 60_000, now)).toBe(false);
    expect(fixIsFresh(now + 10 * 60_000, now)).toBe(false);
    expect(fixIsFresh(undefined, now)).toBe(false);
  });

  const NOW = 2_000_000_000_000;
  const deps = (over: Partial<LocateDeps> = {}): LocateDeps & { asked: number; read: number } => {
    const d = {
      asked: 0, read: 0,
      getPermission: async () => ({ status: "granted", canAskAgain: true }),
      requestPermission: async () => { d.asked += 1; return { status: "granted", canAskAgain: true }; },
      servicesEnabled: async () => true,
      currentPosition: async () => { d.read += 1; return { latitude: 26.4, longitude: 82.5, accuracy: 7.4, timestamp: NOW - 500 }; },
      now: () => NOW, timeoutMs: 50, ...over,
    };
    return d as LocateDeps & { asked: number; read: number };
  };

  test("a good fix is returned with its accuracy and no question when permission is already given", async () => {
    const d = deps();
    expect(await locateOnce(d)).toEqual({ ok: true, point: { latitude: 26.4, longitude: 82.5 }, accuracy: 7.4 });
    expect(d.asked).toBe(0);
  });
  test("asks once when not yet decided, and carries on if allowed", async () => {
    const d = deps({ getPermission: async () => ({ status: "undetermined", canAskAgain: true }) });
    expect((await locateOnce(d)).ok).toBe(true);
    expect(d.asked).toBe(1);
  });
  test("the reason is given first, and only when the phone is about to ask", async () => {
    const asked: string[] = [];
    const undecided = { getPermission: async () => ({ status: "undetermined", canAskAgain: true }) };
    const yes = deps({ ...undecided, explain: async () => { asked.push("yes"); return true; } });
    expect((await locateOnce(yes)).ok).toBe(true);
    expect([asked.length, yes.asked]).toEqual([1, 1]);
    // Already allowed, or blocked for good: the phone is not going to ask, so there is nothing to explain.
    const granted = deps({ explain: async () => { asked.push("granted"); return true; } });
    await locateOnce(granted);
    const blocked = deps({ getPermission: async () => ({ status: "denied", canAskAgain: false }),
                           explain: async () => { asked.push("blocked"); return true; } });
    await locateOnce(blocked);
    expect(asked).toEqual(["yes"]);
  });
  test("Not now: nothing is asked of the phone and no position is read", async () => {
    const d = deps({ getPermission: async () => ({ status: "undetermined", canAskAgain: true }),
                     explain: async () => false });
    expect(await locateOnce(d)).toEqual({ ok: false, problem: "cancelled" });
    expect([d.asked, d.read]).toEqual([0, 0]);
  });
  test("denied: does not read the position at all", async () => {
    const d = deps({ getPermission: async () => ({ status: "denied", canAskAgain: true }),
                     requestPermission: async () => ({ status: "denied", canAskAgain: true }) });
    expect(await locateOnce(d)).toEqual({ ok: false, problem: "denied" });
    expect(d.read).toBe(0);
  });
  test("permanently denied: does not ask again", async () => {
    const d = deps({ getPermission: async () => ({ status: "denied", canAskAgain: false }) });
    expect(await locateOnce(d)).toEqual({ ok: false, problem: "blocked" });
    expect(d.asked).toBe(0);
    expect(d.read).toBe(0);
  });
  test("Location switched off", async () => {
    const d = deps({ servicesEnabled: async () => false });
    expect(await locateOnce(d)).toEqual({ ok: false, problem: "services_off" });
    expect(d.read).toBe(0);
  });
  test("a fix that never comes", async () => {
    const d = deps({ currentPosition: () => new Promise(() => undefined) });
    expect(await locateOnce(d)).toEqual({ ok: false, problem: "timeout" });
  });
  test("an old fix is refused, not quietly used", async () => {
    const d = deps({ currentPosition: async () => ({ latitude: 26.4, longitude: 82.5, accuracy: 5, timestamp: NOW - 3_600_000 }) });
    expect(await locateOnce(d)).toEqual({ ok: false, problem: "stale" });
  });
  test("a fix of 0, 0 is refused", async () => {
    const d = deps({ currentPosition: async () => ({ latitude: 0, longitude: 0, accuracy: 5, timestamp: NOW }) });
    expect(await locateOnce(d)).toEqual({ ok: false, problem: "impossible" });
  });
  test("any other failure", async () => {
    const d = deps({ currentPosition: async () => { throw new Error("boom"); } });
    expect(await locateOnce(d)).toEqual({ ok: false, problem: "unavailable" });
  });
  test("accuracy words", () => {
    expect(accuracyLabel(7.4)).toBe("about 7 m");
    expect(accuracyLabel(1500)).toBe("about 1.5 km");
    expect(accuracyLabel(null)).toBe("");
  });
});

describe("late answers", () => {
  const later = <T,>(value: T) => {
    let go!: () => void;
    const promise = new Promise<T>((resolve) => { go = () => resolve(value); });
    return { promise, go };
  };

  test("an answer that arrives after Clear is dropped", async () => {
    const epoch = makeEpoch();
    const slow = later("distance");
    const pending = guarded(epoch, () => slow.promise);
    epoch.bump();                       // Clear
    slow.go();
    expect(await pending).toEqual({ stale: true });
  });
  test("an old answer cannot overwrite a newer one", async () => {
    const epoch = makeEpoch();
    const first = later("first"), second = later("second");
    const a = guarded(epoch, () => first.promise);
    epoch.bump();                       // a newer search began
    const b = guarded(epoch, () => second.promise);
    second.go();
    first.go();
    expect(await b).toEqual({ stale: false, ok: true, value: "second" });
    expect(await a).toEqual({ stale: true });
  });
  test("a late failure is dropped too, and a current one is reported", async () => {
    const epoch = makeEpoch();
    const lateFail = guarded(epoch, () => new Promise((_, reject) => setTimeout(() => reject(new Error("x")), 5)));
    epoch.bump();
    expect(await lateFail).toEqual({ stale: true });
    const live = await guarded(epoch, async () => { throw new Error("y"); });
    expect(live.stale).toBe(false);
    expect(live.stale === false && live.ok).toBe(false);
  });
});

describe("failures in words", () => {
  test("offline is not a server fault", () => {
    const f = describeFailure({ code: "network_error", message: "Network error" }, "The distance");
    expect(f.kind).toBe("offline");
    expect(f.message).toMatch(/nothing was saved or queued/);
  });
  test("rate limit", () => expect(describeFailure({ status: 429, message: "x" }).kind).toBe("limit"));
  test("refusals keep the server's sentence", () => {
    expect(describeFailure({ status: 422, message: "That farm has no GPS recorded." }))
      .toEqual({ kind: "refused", message: "That farm has no GPS recorded." });
    expect(describeFailure({ status: 400, message: "Choose a pickup point first." }).kind).toBe("refused");
  });
  test("no access and server trouble", () => {
    expect(describeFailure({ status: 403, message: "No." }).kind).toBe("no_access");
    expect(describeFailure({ status: 503, message: "Address search is switched off." }).message)
      .toBe("Address search is switched off.");
    expect(describeFailure({ status: 500 }).kind).toBe("server");
  });
});

describe("Clear", () => {
  const empty = { pickup: null, chosen: 0, term: "", branch: "", within: "", coords: "", address: "",
                  single: null, compared: null, notice: null, pickedFarm: null };
  test("nothing to clear on a fresh screen", () => expect(hasWork(empty)).toBe(false));
  test("each kind of work counts", () => {
    for (const patch of [{ chosen: 2 }, { term: "a" }, { branch: "3" }, { within: "5" }, { coords: "1,2" },
                         { address: "x" }, { pickup: { latitude: 1 } }, { single: {} }, { compared: {} },
                         { notice: {} }, { pickedFarm: [] }]) {
      expect(hasWork({ ...empty, ...patch })).toBe(true);
    }
  });
  test("asks only when something would be lost that is not obvious", () => {
    expect(lossWorthAsking(3, false)).toEqual([]);
    expect(lossWorthAsking(10, false)).toEqual(["10 ticked farms will be unticked"]);
    expect(lossWorthAsking(2, true)).toHaveLength(1);
  });
});

describe("small helpers", () => {
  test("coverage box [south, west, north, east]", () => {
    const box = [8, 68, 37, 97];
    expect(outsideCoverage({ latitude: 26, longitude: 82 }, box)).toBe(false);
    expect(outsideCoverage({ latitude: 51, longitude: 0 }, box)).toBe(true);
    expect(outsideCoverage({ latitude: 51, longitude: 0 }, null)).toBe(false);
  });
  test("directions link", () => {
    expect(directionsLink({ latitude: 1, longitude: 2 }, { latitude: 3, longitude: 4 }))
      .toBe("https://www.google.com/maps/dir/?api=1&travelmode=driving&origin=1,2&destination=3,4");
  });
});
