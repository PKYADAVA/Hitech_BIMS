/**
 * The Live Tracking Dashboard: how old a position is, whether the page is still
 * getting updates, and which reply may draw.
 *
 * The behaviour lives inside tracking/templates/tracking_dashboard.html, as a
 * script of its own with no template tags (id trk-live-logic) plus the page's
 * main script. Neither is a module, so they are read out of the template and
 * evaluated into jsdom. The page's main script is run against a Leaflet stand-in
 * that records every pin, which lets these tests watch what is drawn and what is
 * requested, the two things a supervisor depends on.
 *
 * What a pin's shade means is pinned here: it follows the age of the GPS fix and
 * nothing else. Whether someone is offline is the server's status, drawn as a
 * badge, and the two must not be confused.
 */
const fs = require("fs");
const path = require("path");

const TEMPLATE = path.join(__dirname, "..", "..", "..", "tracking", "templates", "tracking_dashboard.html");
const html = fs.readFileSync(TEMPLATE, "utf8");

const LOGIC = html.match(/<script id="trk-live-logic">([\s\S]*?)<\/script>/)[1];
// The page's main script: the one that starts with the IIFE after the logic block.
const MAIN = html.slice(html.indexOf("</script>", html.indexOf('id="trk-live-logic"')) + 9)
  .match(/<script>([\s\S]*?)<\/script>/)[1]
  .replace(/\{%\s*url\s+'([^']+)'\s*%\}/g, "/u/$1/")
  .replace(/\{\{\s*refresh_seconds\s*\}\}/g, "120");

const T0 = Date.parse("2026-12-21T10:00:00Z");

function load(win) {
  win.eval(LOGIC);
  return win.TrackingLive;
}

/** A row as the live API now returns it (age_seconds and received_at are the new fields). */
function person(id, over = {}) {
  return Object.assign({
    employee_id: id, employee_code: 100 + id, name: "Person " + id, photo: "", designation: "", warehouse: "",
    group: "", latitude: 20 + id, longitude: 70 + id, accuracy_m: 12.4, speed_kmh: 0, battery_pct: 80,
    network: "4g", gps_enabled: true, status: "online", is_checked_in: true, address: "", near: "",
    current_customer: "", recorded_at: new Date(T0 - 10000).toISOString(),
    received_at: new Date(T0 - 8000).toISOString(), age_seconds: 10, seen_age_seconds: 10,
    last_seen: new Date(T0 - 10000).toISOString(), today_distance_km: 0, today_stops: 0, today_visits: 0,
    phone: null, app_punch: null,
  }, over);
}

const reply = (people) => ({ ok: true, json: async () => ({
  enabled: true, refresh_seconds: 120, tiles: { online: people.length }, employees: people,
  generated_at: new Date(Date.now()).toISOString(),
}) });

describe("how old a position is", () => {
  let TL;
  beforeEach(() => { TL = load(window); });

  it("is fresh, then fades, then goes grey, by the age of the GPS fix", () => {
    expect(TL.freshness(30)).toMatchObject({ state: "fresh", opacity: 1, grey: false });
    expect(TL.freshness(TL.FRESH_S)).toMatchObject({ state: "fresh" });
    const early = TL.freshness(TL.FRESH_S + 60), late = TL.freshness(TL.STALE_S - 60);
    expect(early.state).toBe("aging");
    expect(late.state).toBe("aging");
    expect(early.grey).toBe(false);
    expect(late.opacity).toBeLessThan(early.opacity);   // gradually fainter
    expect(early.opacity).toBeLessThan(1);
    expect(late.opacity).toBeGreaterThan(0.5);
    expect(TL.freshness(TL.STALE_S)).toMatchObject({ state: "stale", grey: true });
    expect(TL.freshness(86400)).toMatchObject({ state: "stale", grey: true });
    expect(TL.freshness(null)).toMatchObject({ state: "unknown", grey: true });
  });

  it("does not depend on the person's status: an old fix is not 'offline', an offline person can have a new fix", () => {
    const still = person(1, { status: "online", age_seconds: 3000 });
    const offlineButNew = person(2, { status: "offline", age_seconds: 20 });
    expect(TL.freshness(TL.ageNow(still, "fix", T0)).state).toBe("stale");
    expect(TL.freshness(TL.ageNow(offlineButNew, "fix", T0)).state).toBe("fresh");
    expect(still.status).toBe("online");         // the shade never rewrites the status
    expect(offlineButNew.status).toBe("offline");
  });

  it("adds the time since the reply arrived, so the browser's clock is never compared with the phone's", () => {
    const e = Object.assign(person(1, { age_seconds: 40 }), { _fetchedAt: T0 });
    expect(TL.ageNow(e, "fix", T0)).toBe(40);
    expect(TL.ageNow(e, "fix", T0 + 90000)).toBe(130);
    // A wildly wrong browser clock changes nothing: only the elapsed time is used.
    const skewed = Object.assign(person(1, { age_seconds: 40, recorded_at: "2020-01-01T00:00:00Z" }), { _fetchedAt: T0 });
    expect(TL.ageNow(skewed, "fix", T0)).toBe(40);
  });

  it("still labels a reply from an older server that has no ages", () => {
    const e = { recorded_at: new Date(T0 - 5 * 60000).toISOString() };
    expect(TL.ageNow(e, "fix", T0)).toBeCloseTo(300, 0);
    expect(TL.ageNow({ recorded_at: "nonsense" }, "fix", T0)).toBeNull();
  });

  it("says plainly how long ago", () => {
    expect(TL.ageLabel(5)).toBe("just now");
    expect(TL.ageLabel(60)).toBe("1 min ago");
    expect(TL.ageLabel(59 * 60)).toBe("59 min ago");
    expect(TL.ageLabel(3 * 3600)).toBe("3 h ago");
    expect(TL.ageLabel(3 * 86400)).toBe("3 d ago");
    expect(TL.ageLabel(null)).toBe("unknown");
  });
});

describe("GPS time and server time, kept apart", () => {
  let TL;
  beforeEach(() => { TL = load(window); });

  it("shows both times and the upload delay", () => {
    const d = TL.describe(Object.assign(person(1), { _fetchedAt: T0 }), T0);
    expect(d.recordedClock).not.toBe(d.receivedClock);
    expect(d.receivedClock).not.toBeNull();
    expect(d.delayText).toBe("2 s");
  });

  it("copes with no receipt time", () => {
    const d = TL.describe(Object.assign(person(1, { received_at: null }), { _fetchedAt: T0 }), T0);
    expect(d.receivedClock).toBeNull();
    expect(d.delayText).toBeNull();
    expect(d.recordedClock).not.toBe("–");
  });

  it("does not show a negative delay when the phone's clock runs ahead", () => {
    const e = person(1, { recorded_at: "2026-12-21T10:00:05Z", received_at: "2026-12-21T10:00:03Z" });
    expect(TL.delayText(e)).toBe("0 s");
  });

  it("writes a long delay in minutes", () => {
    const e = person(1, { recorded_at: "2026-12-21T10:00:00Z", received_at: "2026-12-21T10:41:14Z" });
    expect(TL.delayText(e)).toBe("41 min 14 s");
  });
});

describe("a pin's shade", () => {
  let TL;
  const pin = () => {
    const el = document.createElement("div");
    return { opacity: 1, el, setOpacity(o) { this.opacity = o; }, getElement() { return el; } };
  };
  beforeEach(() => { TL = load(window); });

  it("greys a stale pin and leaves a fresh one alone", () => {
    const a = pin(), b = pin();
    TL.stylePin(a, [Object.assign(person(1, { age_seconds: 20 }), { _fetchedAt: T0 })], T0);
    TL.stylePin(b, [Object.assign(person(2, { age_seconds: 1200 }), { _fetchedAt: T0 })], T0);
    expect(a.el.classList.contains("trk-pin-stale")).toBe(false);
    expect(a.opacity).toBe(1);
    expect(b.el.classList.contains("trk-pin-stale")).toBe(true);
    expect(b.opacity).toBeLessThan(1);
  });

  it("takes the freshest of the people sharing a pin", () => {
    const p = pin();
    TL.stylePin(p, [
      Object.assign(person(1, { age_seconds: 5000 }), { _fetchedAt: T0 }),
      Object.assign(person(2, { age_seconds: 10 }), { _fetchedAt: T0 }),
    ], T0);
    expect(p.el.classList.contains("trk-pin-stale")).toBe(false);
  });

  it("does not fail for a pin that is not on the map yet", () => {
    const p = { setOpacity() {}, getElement: () => null };
    expect(() => TL.stylePin(p, [Object.assign(person(1), { _fetchedAt: T0 })], T0)).not.toThrow();
  });
});

describe("polling health", () => {
  let TL, banner, fetchFn, applier, poller, healths;
  const make = () => {
    applier = TL.createApplier();
    poller = TL.createPoller({
      applier, fetchFn, url: () => "/api/tracking/live/?", timeoutMs: 20000, now: () => Date.now(),
      onData: () => {}, onHealth: (h) => { healths.push(h); TL.renderWarning(banner, h, 15); },
    });
  };
  beforeEach(() => {
    jest.useFakeTimers();
    jest.setSystemTime(T0);
    TL = load(window);
    document.body.innerHTML = '<div id="b" class="alert alert-danger d-none"></div>';
    banner = document.getElementById("b");
    healths = [];
    fetchFn = jest.fn();
    make();
  });
  afterEach(() => jest.useRealTimers());

  it("stays quiet after one failed try and warns after two in a row", async () => {
    fetchFn.mockRejectedValue(new Error("down"));
    await poller.poll();
    expect(banner.classList.contains("d-none")).toBe(true);
    await poller.poll();
    expect(banner.classList.contains("d-none")).toBe(false);
    expect(banner.textContent).toMatch(/may be out of date/);
    expect(banner.textContent).toMatch(/No update received yet/);
  });

  it("clears the warning at the next good reply", async () => {
    fetchFn.mockRejectedValue(new Error("down"));
    await poller.poll(); await poller.poll(); await poller.poll();
    expect(banner.classList.contains("d-none")).toBe(false);
    fetchFn.mockResolvedValue(reply([person(1)]));
    await poller.poll();
    expect(banner.classList.contains("d-none")).toBe(true);
    expect(banner.textContent).toBe("");
    expect(poller.failures()).toBe(0);
  });

  it("does not count a good try between two failures as 'in a row'", async () => {
    fetchFn.mockRejectedValueOnce(new Error("x"));
    await poller.poll();
    fetchFn.mockResolvedValueOnce(reply([person(1)]));
    await poller.poll();
    fetchFn.mockRejectedValueOnce(new Error("x"));
    await poller.poll();
    expect(banner.classList.contains("d-none")).toBe(true);
  });

  it.each([
    ["a server error", { ok: false, status: 500, json: async () => ({}) }],
    ["a page that is not JSON (the login page once the session ends)", { ok: true, json: async () => { throw new SyntaxError("Unexpected token <"); } }],
    ["a reply without the expected parts", { ok: true, json: async () => ({ error: "nope" }) }],
  ])("counts %s as a failed try", async (_name, response) => {
    fetchFn.mockResolvedValue(response);
    await poller.poll(); await poller.poll();
    expect(banner.classList.contains("d-none")).toBe(false);
  });

  it("counts a request that never answers as a failed try", async () => {
    fetchFn.mockImplementation((_url, init) => new Promise((_resolve, reject) => {
      init.signal.addEventListener("abort", () => reject(new Error("aborted")));
    }));
    const first = poller.poll();
    await jest.advanceTimersByTimeAsync(20000);
    await first;
    const second = poller.poll();
    await jest.advanceTimersByTimeAsync(20000);
    await second;
    expect(poller.failures()).toBe(2);
    expect(banner.classList.contains("d-none")).toBe(false);
  });

  it("names the time of the last good update in the warning", async () => {
    fetchFn.mockResolvedValueOnce(reply([person(1)]));
    await poller.poll();
    fetchFn.mockRejectedValue(new Error("down"));
    await poller.poll(); await poller.poll();
    expect(banner.textContent).toMatch(/Last update \d/);
    expect(banner.textContent).toMatch(/every 15 s/);
  });
});

describe("which reply may draw", () => {
  let TL;
  beforeEach(() => { TL = load(window); });

  it("never lets an older fix replace a newer one for the same person", () => {
    const a = TL.createApplier();
    const newer = person(1, { latitude: 21, recorded_at: "2026-12-21T10:00:00Z", age_seconds: 5 });
    const older = person(1, { latitude: 99, recorded_at: "2026-12-21T09:50:00Z", age_seconds: 605 });
    a.accept(a.begin(), [newer], T0);
    const [kept] = a.accept(a.begin(), [older], T0 + 1000);
    expect(kept.latitude).toBe(21);
    expect(kept.recorded_at).toBe("2026-12-21T10:00:00Z");
    expect(a.get(1).latitude).toBe(21);
  });

  it("takes a newer fix", () => {
    const a = TL.createApplier();
    a.accept(a.begin(), [person(1, { latitude: 21, recorded_at: "2026-12-21T10:00:00Z" })], T0);
    const [e] = a.accept(a.begin(), [person(1, { latitude: 22, recorded_at: "2026-12-21T10:01:00Z" })], T0 + 1000);
    expect(e.latitude).toBe(22);
  });

  it("drops a reply to an older request that arrives after a newer one", () => {
    const a = TL.createApplier();
    const first = a.begin(), second = a.begin();
    expect(a.accept(second, [person(1)], T0)).not.toBeNull();
    expect(a.accept(first, [person(1)], T0 + 500)).toBeNull();
  });

  it("keeps each person's fix apart", () => {
    const a = TL.createApplier();
    a.accept(a.begin(), [person(1, { latitude: 21, recorded_at: "2026-12-21T10:00:00Z" }),
      person(2, { latitude: 31, recorded_at: "2026-12-21T10:00:00Z" })], T0);
    const out = a.accept(a.begin(), [person(1, { latitude: 22, recorded_at: "2026-12-21T10:02:00Z" }),
      person(2, { latitude: 99, recorded_at: "2026-12-21T09:00:00Z" })], T0 + 1000);
    expect(out.map((e) => e.latitude)).toEqual([22, 31]);
  });

  it("keeps the server's status even when it keeps the newer position", () => {
    const a = TL.createApplier();
    a.accept(a.begin(), [person(1, { status: "online", recorded_at: "2026-12-21T10:00:00Z" })], T0);
    const [e] = a.accept(a.begin(), [person(1, { status: "offline", recorded_at: "2026-12-21T09:00:00Z" })], T0 + 1000);
    expect(e.status).toBe("offline");
  });
});

describe("the dashboard page itself", () => {
  let markers, requests, banner;

  /** A Leaflet stand-in that records the pins drawn. Employee pins are the ones with no custom icon. */
  function leafletStub() {
    const chain = () => new Proxy({}, { get: (_t, k) => (k === "then" ? undefined : () => chain()) });
    const layerGroup = () => ({ addLayer(m) { this.layers.push(m); }, clearLayers() { this.layers = []; }, layers: [] });
    return {
      map: () => ({
        setView() { return this; }, on() {}, addLayer() {}, removeLayer() {}, fitBounds() {},
        latLngToContainerPoint: ([lat, lng]) => ({ x: lng * 1000, y: lat * 1000, distanceTo(o) { return Math.hypot(this.x - o.x, this.y - o.y); } }),
      }),
      tileLayer: () => ({ addTo() {} }),
      layerGroup,
      popup: chain, divIcon: (o) => o,
      marker(latlng, opts = {}) {
        const el = document.createElement("div");
        const m = {
          latlng, label: !!opts.icon, el, opacity: 1, popup: null,
          setOpacity(o) { this.opacity = o; }, getElement() { return el; },
          bindPopup(f) { this.popup = f; return this; }, on() { return this; }, addTo() { return this; },
        };
        markers.push(m);
        return m;
      },
    };
  }

  const skeleton = `
    <input name="csrfmiddlewaretoken" value="x">
    <div id="trk-poll-warning" class="d-none"></div><span id="trk-updated"></span><span id="trk-count"></span>
    <div id="trk-map"></div><table><tbody id="trk-rows"></tbody></table>
    <button id="trk-refresh"></button><button id="trk-sync-now"></button><button id="trk-clear"></button>
    <input id="trk-q"><select id="trk-warehouse"></select><select id="trk-group"></select>
    <select id="trk-designation"></select><select id="trk-status"></select>
    <input type="checkbox" id="trk-show-farms"><select id="trk-farm-status"></select>
    <div data-tile="online"></div>`;

  const employeePins = () => markers.filter((m) => !m.label);
  const pinAt = (lat) => employeePins().filter((m) => m.latlng[0] === lat).pop();
  const flush = () => jest.advanceTimersByTimeAsync(0);

  async function openDashboard(first) {
    jest.useFakeTimers();
    jest.setSystemTime(T0);
    document.body.innerHTML = skeleton;
    markers = [];
    requests = jest.fn();
    window.fetch = requests;
    window.L = leafletStub();
    window.BIMS_MAP = { url: "x", maxZoom: 18, attribution: "" };
    window.Toastify = () => ({ showToast() {} });
    window.reverseGeocode = undefined;
    requests.mockImplementation(first);
    window.eval(LOGIC);
    window.eval(MAIN);
    await flush();
    banner = document.getElementById("trk-poll-warning");
  }
  afterEach(() => { jest.useRealTimers(); delete window.TrackingLive; });

  it("shows the GPS time and the server time in separate places, and the age", async () => {
    await openDashboard(async () => reply([person(1)]));
    expect(requests).toHaveBeenCalledTimes(1);
    const row = document.getElementById("trk-rows").textContent;
    expect(row).toMatch(/GPS fix \d/);
    expect(row).toMatch(/Reached server \d/);
    const popup = employeePins()[0].popup();
    expect(popup).toMatch(/GPS fix taken:/);
    expect(popup).toMatch(/Reached server:/);
    expect(popup).toMatch(/upload took 2 s/);
    expect(popup).toMatch(/GPS accuracy: ±12 m/);
    expect(popup).toMatch(/Location age:/);
  });

  it("says 'not recorded' where the server sent no receipt time", async () => {
    await openDashboard(async () => reply([person(1, { received_at: null })]));
    expect(employeePins()[0].popup()).toMatch(/Reached server:<\/span> <strong>not recorded/);
  });

  it("relabels ages every 30 seconds without asking the server again", async () => {
    // The page's own refresh is every 120 s, so everything below happens before it.
    await openDashboard(async () => reply([person(1, { age_seconds: 20 })]));
    const label = () => document.querySelector("#trk-rows .trk-age[data-kind=fix]");
    expect(label().textContent).toBe("just now");
    expect(label().getAttribute("data-state")).toBe("fresh");
    await jest.advanceTimersByTimeAsync(30000);                   // first tick: 50 s old
    expect(label().textContent).toBe("just now");
    await jest.advanceTimersByTimeAsync(30000);                   // 60 s: 80 s old
    expect(label().textContent).toBe("1 min ago");
    await jest.advanceTimersByTimeAsync(30000);                   // 90 s: 110 s old, still fresh
    expect(label().textContent).toBe("1 min ago");
    expect(label().getAttribute("data-state")).toBe("fresh");
    expect(requests).toHaveBeenCalledTimes(1);                      // no new request was made at all
  });

  it("fades the pin as the fix ages, with no new data and no new request", async () => {
    await openDashboard(async () => reply([person(1, { age_seconds: 100 })]));
    const label = () => document.querySelector("#trk-rows .trk-age[data-kind=fix]");
    expect(pinAt(21).opacity).toBe(1);                              // 100 s: fresh
    await jest.advanceTimersByTimeAsync(30000);                   // 130 s: aging
    expect(label().textContent).toBe("2 min ago");
    expect(label().getAttribute("data-state")).toBe("aging");
    expect(pinAt(21).opacity).toBeLessThan(1);
    expect(requests).toHaveBeenCalledTimes(1);
  });

  it("greys the pin once the fix is old, and the person's status badge is not touched", async () => {
    await openDashboard(async () => reply([person(1, { age_seconds: 10 })]));
    await jest.advanceTimersByTimeAsync(0);
    expect(pinAt(21).el.classList.contains("trk-pin-stale")).toBe(false);
    // The page is left open with no new data: 11 minutes later (two refresh cycles fail below, so use ticks only).
    requests.mockImplementation(async () => { throw new Error("down"); });
    await jest.advanceTimersByTimeAsync(11 * 60000);
    expect(pinAt(21).el.classList.contains("trk-pin-stale")).toBe(true);
    expect(document.getElementById("trk-rows").textContent).toMatch(/online/);   // status text unchanged by age
  });

  it("warns after two failed tries in a row and clears at the next good reply", async () => {
    await openDashboard(async () => { throw new Error("down"); });         // try 1 (the first load)
    expect(banner.classList.contains("d-none")).toBe(true);
    await jest.advanceTimersByTimeAsync(120000);                           // try 2, at the next refresh
    expect(banner.classList.contains("d-none")).toBe(false);
    expect(banner.textContent).toMatch(/may be out of date/);
    requests.mockImplementation(async () => reply([person(1)]));
    await jest.advanceTimersByTimeAsync(120000);
    expect(banner.classList.contains("d-none")).toBe(true);
  });

  it("updates each person's pin and age on its own", async () => {
    let n = 0;
    const replies = [
      [person(1, { age_seconds: 10 }), person(2, { age_seconds: 1500, status: "online" }), person(3, { age_seconds: 20, status: "offline" })],
      [person(1, { age_seconds: 4, recorded_at: new Date(T0 + 118000).toISOString() }), person(2, { age_seconds: 1620 }), person(3, { age_seconds: 140, status: "offline" })],
    ];
    await openDashboard(async () => reply(replies[Math.min(n++, 1)]));
    expect(pinAt(21).el.classList.contains("trk-pin-stale")).toBe(false);       // person 1: fresh
    expect(pinAt(22).el.classList.contains("trk-pin-stale")).toBe(true);        // person 2: stale, though "online"
    expect(pinAt(23).el.classList.contains("trk-pin-stale")).toBe(false);       // person 3: offline, but the fix is new
    await jest.advanceTimersByTimeAsync(120000);
    expect(pinAt(21).opacity).toBe(1);                                            // person 1 got a new fix
    expect(pinAt(22).el.classList.contains("trk-pin-stale")).toBe(true);
    expect(pinAt(23).opacity).toBeLessThan(1);                                    // person 3 is ageing, still "offline"
    expect(document.getElementById("trk-rows").textContent).toMatch(/offline/);
  });

  it("does not move a pin back when an older fix arrives later", async () => {
    let n = 0;
    const replies = [
      [person(1, { latitude: 21, recorded_at: "2026-12-21T10:00:00Z", age_seconds: 5 })],
      [person(1, { latitude: 50, recorded_at: "2026-12-21T09:40:00Z", age_seconds: 1205 })],
    ];
    await openDashboard(async () => reply(replies[Math.min(n++, 1)]));
    expect(pinAt(21)).toBeDefined();
    await jest.advanceTimersByTimeAsync(120000);
    expect(pinAt(50)).toBeUndefined();                                            // never drawn at the older place
    expect(employeePins().pop().latlng[0]).toBe(21);
  });

  it("ignores the answer to an older request that comes in after a newer one", async () => {
    let release;
    let n = 0;
    await openDashboard(() => {
      n += 1;
      if (n === 1) return Promise.resolve(reply([person(1, { latitude: 21 })]));
      if (n === 2) return new Promise((resolve) => { release = resolve; });     // slow, started first
      return Promise.resolve(reply([person(1, { latitude: 26, recorded_at: "2026-12-21T10:05:00Z" })]));
    });
    document.getElementById("trk-refresh").click();                             // request 2: slow
    document.getElementById("trk-refresh").click();                             // request 3: quick, newer
    await flush();
    expect(employeePins().pop().latlng[0]).toBe(26);
    release(reply([person(1, { latitude: 24, recorded_at: "2026-12-21T09:00:00Z" })]));   // the slow one, late
    await flush();
    expect(employeePins().pop().latlng[0]).toBe(26);
  });
});
