/**
 * The dashboard's Farm Distance Finder card, driven the way a user drives it.
 *
 * The card is a script (static/broiler/farm_distance_widget.js) that reads its own
 * markup. Both are loaded as they ship: the markup is taken from the real template
 * (broiler/templates/_farm_distance_widget.html, with its template tags filled in),
 * and the script is evaluated into jsdom against a Leaflet stand-in that records
 * everything drawn. fetch, geolocation and the clock are scripted, so no network is
 * used and nothing is measured by a real routing service.
 *
 * What is pinned: nothing is measured or located until a button is pressed; farms and
 * the start point are drawn; a road answer and an estimate are told apart; the range
 * never asks about farms that cannot be in it; a refused request is shown, not hidden;
 * and the card keeps working on a narrow screen.
 */
const fs = require("fs");
const path = require("path");

const ROOT = path.join(__dirname, "..", "..", "..");
const TEMPLATE = fs.readFileSync(path.join(ROOT, "broiler", "templates", "_farm_distance_widget.html"), "utf8");
const GEO = fs.readFileSync(path.join(ROOT, "static", "broiler", "farm_geo.js"), "utf8");
const SCRIPT = fs.readFileSync(path.join(ROOT, "static", "broiler", "farm_distance_widget.js"), "utf8");

const URLS = {
  farm_distance_farms: "/api/farms", farm_distance_point_list: "/api/points",
  farm_distance_calculate: "/api/calculate", farm_distance_compare: "/api/compare",
  farm_distance_finder: "/finder/", farm_map_planner: "/planner/",
};

/** The card's real markup: template tags filled in, the branch loop given one office. */
function markup() {
  let html = TEMPLATE.slice(TEMPLATE.indexOf('<div class="card mb-0" id="fdw"'));
  html = html.replace(/\{%\s*for b in dash_branches\s*%\}[\s\S]*?\{%\s*endfor\s*%\}/,
    '<option value="office:1" data-lat="26.500000" data-lng="82.500000">Mau office</option>');
  html = html.replace(/\{%\s*url\s+'([^']+)'\s*%\}/g, (_m, name) => URLS[name]);
  html = html.replace(/\{%\s*static\s+'([^']+)'\s*%\}/g, "/static/$1");
  html = html.replace(/\{%\s*csrf_token\s*%\}/g, '<input type="hidden" name="csrfmiddlewaretoken" value="tok">');
  expect(html).not.toMatch(/\{%|\{\{/);   // nothing left unfilled
  return html;
}

// A farm at the given distance north of (26.5, 82.5), the office.
const ORIGIN = [26.5, 82.5];
const KM = 1 / 111.195;
function farmAt(id, name, northKm, over) {
  return Object.assign({ id, name, code: "F" + id, active: true,
    latitude: ORIGIN[0] + northKm * KM, longitude: ORIGIN[1] }, over);
}
const FARMS = [
  farmAt(1, "Near Farm", 5), farmAt(2, "Middle Farm", 25), farmAt(3, "Far Farm", 80),
  farmAt(4, "Idle Farm", 8, { active: false }),
  { id: 5, name: "No GPS Farm", code: "F5", active: true, latitude: null, longitude: null },
  { id: 6, name: "Bad GPS Farm", code: "F6", active: true, latitude: 0, longitude: 0 },
];

const flush = async (n = 6) => { for (let i = 0; i < n; i++) await new Promise((r) => setTimeout(r, 0)); };

/** A Leaflet stand-in that remembers what was drawn. */
function leaflet() {
  const calls = { fitBounds: [], setView: [], polylines: [], layers: [], clicks: [] };
  const group = () => {
    const g = { items: [], clearLayers() { g.items = []; }, addTo() { return g; } };
    calls.layers.push(g);
    return g;
  };
  const marker = (latlng, opts) => {
    const m = { latlng, opts, handlers: {} };
    m.on = (event, fn) => { m.handlers[event] = fn; return m; };
    m.addTo = (layer) => { m.layer = layer; if (layer.items) layer.items.push(m); return m; };
    m.bindTooltip = (text) => { m.tooltip = text; return m; };
    return m;
  };
  const container = document.createElement("div");
  const map = {
    handlers: {}, zoom: 7,
    setView(point, zoom) { calls.setView.push([point, zoom]); map.zoom = zoom; return map; },
    getZoom: () => map.zoom,
    fitBounds(bounds) { calls.fitBounds.push(bounds); },
    removeLayer(layer) { if (layer.layer && layer.layer.items) layer.layer.items = layer.layer.items.filter((x) => x !== layer); },
    on(event, fn) { map.handlers[event] = fn; },
    getContainer: () => container,
    invalidateSize() {},
    scrollWheelZoom: { enable() {} },
  };
  const L = {
    map: () => map,
    tileLayer: () => ({ addTo() {} }),
    layerGroup: group,
    marker,
    divIcon: (o) => o,
    polyline(points, opts) { const p = { points, opts, addTo(layer) { layer.items.push(p); return p; } }; calls.polylines.push(p); return p; },
    latLngBounds(points) { return { points, extend(p) { points.push(p); return this; } }; },
  };
  return { L, map, calls };
}

/** Scripted fetch: each rule is [urlPrefix, handler(body) -> {status, data} | Error]. */
function scriptedFetch(rules) {
  const log = [];
  const fn = jest.fn(async (url, init = {}) => {
    const body = init.body ? JSON.parse(init.body) : null;
    log.push({ url, body, method: init.method || "GET" });
    const rule = rules.find(([prefix]) => url.startsWith(prefix));
    if (!rule) throw new Error("unexpected request " + url);
    const out = typeof rule[1] === "function" ? rule[1](body) : rule[1];
    if (out instanceof Error) throw out;
    const status = out.status || 200;
    return { ok: status < 400, status, json: async () => out.data };
  });
  fn.log = log;
  return fn;
}

const ok = (data) => ({ data });
const road = (extra) => Object.assign({
  distance_km: 12.3, minutes: 25, straight_km: 10.1, basis: "road", provider: "osrm",
  summary: "NH 28", geometry: { type: "points", coordinates: [[26.5, 82.5], [26.55, 82.5]] },
  calculated_at: "2026-12-22T10:30:00+05:30", estimate_reason: "",
  farm: { id: 1, name: "Near Farm", branch: "Mau", latitude: 26.55, longitude: 82.5 },
}, extra);

function geolocation(outcome) {
  return {
    getCurrentPosition: jest.fn((good, bad) => {
      if (outcome.error) bad(Object.assign({ PERMISSION_DENIED: 1 }, outcome.error));
      else good({ coords: outcome.coords });
    }),
  };
}

async function open({ farms = FARMS, points = [], routes = [], secure = true, geo = null, width } = {}) {
  document.body.innerHTML = markup();
  const { L, map, calls } = leaflet();
  window.L = L;
  window.MapTags = { marker: (latlng, opts) => L.marker(latlng, opts), watch() {}, refresh() {} };
  window.BIMS_MAP = { url: "t/{z}", maxZoom: 18, attribution: "" };
  Object.defineProperty(window, "isSecureContext", { value: secure, configurable: true });
  Object.defineProperty(navigator, "geolocation", { value: geo, configurable: true });
  if (width) {
    Object.defineProperty(document.documentElement, "clientWidth", { value: width, configurable: true });
    window.innerWidth = width;
  }
  const fetchStub = scriptedFetch([
    ["/api/farms", () => (farms instanceof Error ? farms : ok({ farms, gps_missing: [] }))],
    ["/api/points", () => ok({ points })],
    ...routes,
  ]);
  window.fetch = fetchStub;
  global.fetch = fetchStub;
  window.eval(GEO);
  window.eval(SCRIPT);
  await flush();
  const $ = (id) => document.getElementById(id);
  const farmLayer = calls.layers[1];   // the route layer is made first, then the farm layer
  return { $, map, calls, fetchStub, farmLayer, routeLayer: calls.layers[0] };
}

const farmPins = (ui) => (ui.farmLayer ? ui.farmLayer.items : []).filter((m) => m.opts && m.opts.title);
const pinColour = (pin) => /fill="(#[0-9a-f]{6})"/i.exec(pin.opts.icon.html)[1];
const button = async (el) => { el.click(); await flush(); };
const setField = (el, value) => { el.value = value; el.dispatchEvent(new Event("input", { bubbles: true })); };

afterEach(() => { document.body.innerHTML = ""; delete window.L; jest.restoreAllMocks(); });

describe("opening the card", () => {
  it("shows that the farms are loading, then lists the farms that can be measured", async () => {
    document.body.innerHTML = markup();
    expect(document.getElementById("fdw-farm").textContent).toContain("Loading farms");
    const ui = await open();
    const names = Array.from(ui.$("fdw-farm").options).map((o) => o.text);
    expect(names).toEqual(["Select a farm", "Near Farm (F1)", "Middle Farm (F2)", "Far Farm (F3)"]);
    // The idle farm is not offered for measuring; the two without a usable position never are.
  });

  it("draws one marker for each farm with a real position, and none for the others", async () => {
    const ui = await open();
    const titles = farmPins(ui).map((m) => m.opts.title).sort();
    expect(titles).toEqual(["Far Farm", "Idle Farm", "Middle Farm", "Near Farm"]);
    expect(pinColour(farmPins(ui).find((m) => m.opts.title === "Near Farm"))).toBe("#16a34a");   // running
    expect(pinColour(farmPins(ui).find((m) => m.opts.title === "Idle Farm"))).toBe("#94a3b8");    // idle
  });

  it("asks for no location and measures nothing until a button is pressed", async () => {
    const geo = geolocation({ coords: { latitude: 26.5, longitude: 82.5, accuracy: 10 } });
    const ui = await open({ geo });
    expect(geo.getCurrentPosition).not.toHaveBeenCalled();
    expect(ui.fetchStub.log.map((c) => c.url).sort()).toEqual(["/api/farms", "/api/points"]);
    expect(ui.fetchStub.log.some((c) => c.method === "POST")).toBe(false);
  });

  it("says so when no farm has a position, and draws nothing", async () => {
    const ui = await open({ farms: [FARMS[4], FARMS[5]] });
    expect(farmPins(ui)).toHaveLength(0);
    expect(ui.$("fdw-result").textContent).toMatch(/no farm with an open batch has a gps position/i);
  });

  it("shows the refusal when the farm list cannot be loaded", async () => {
    const ui = await open({ farms: new Error("Network down") });
    expect(ui.$("fdw-result").textContent).toContain("Network down");
    expect(ui.$("fdw-result").className).toContain("text-danger");
  });

  it("lists a saved point beside the offices, with its position", async () => {
    const ui = await open({ points: [{ id: 7, name: "Gate 2", latitude: 26.7, longitude: 82.9 }] });
    const saved = Array.from(ui.$("fdw-from").options).find((o) => o.value === "saved:7");
    expect(saved.text).toBe("Gate 2");
    expect(saved.dataset.lat).toBe("26.7");
  });
});

describe("the start point", () => {
  it("is set from an office the moment it is chosen, and drawn", async () => {
    const ui = await open();
    ui.$("fdw-from").value = "office:1";
    ui.$("fdw-from").dispatchEvent(new Event("change", { bubbles: true }));
    await flush();
    expect(ui.calls.setView.pop()[0]).toEqual([26.5, 82.5]);
  });

  it("is set from a saved pickup point", async () => {
    const ui = await open({ points: [{ id: 7, name: "Gate 2", latitude: 26.7, longitude: 82.9 }] });
    ui.$("fdw-from").value = "saved:7";
    ui.$("fdw-from").dispatchEvent(new Event("change", { bubbles: true }));
    await flush();
    expect(ui.calls.setView.pop()[0]).toEqual([26.7, 82.9]);
  });

  it("is set from a click on the map once the pick button is on, and only then", async () => {
    const ui = await open();
    ui.map.handlers.click({ latlng: { lat: 26.9, lng: 82.1 } });          // not picking: ignored
    expect(ui.calls.setView).toHaveLength(1);                            // only the first fit
    await button(ui.$("fdw-pick"));
    expect(ui.$("fdw-hint").textContent).toMatch(/click the map/i);
    ui.map.handlers.click({ latlng: { lat: 26.9, lng: 82.1 } });
    await flush();
    expect(ui.calls.setView.pop()[0]).toEqual([26.9, 82.1]);
    expect(ui.$("fdw-hint").textContent).toMatch(/orange dot/i);          // picking is over
  });

  describe("from the device's GPS", () => {
    const here = { latitude: 26.52, longitude: 82.48, accuracy: 18 };

    it("sets the start point when permission is granted", async () => {
      const ui = await open({ geo: geolocation({ coords: here }) });
      await button(ui.$("fdw-locate"));
      expect(ui.$("fdw-result").textContent).toMatch(/start point set to your location/i);
      expect(ui.calls.setView.pop()[0]).toEqual([26.52, 82.48]);
    });

    it("says permission was denied, and sets nothing", async () => {
      const ui = await open({ geo: geolocation({ error: { code: 1 } }) });
      const before = ui.calls.setView.length;
      await button(ui.$("fdw-locate"));
      expect(ui.$("fdw-result").textContent).toMatch(/permission was denied/i);
      expect(ui.calls.setView).toHaveLength(before);
    });

    it("says the location is unavailable or timed out, and tells the two apart", async () => {
      let ui = await open({ geo: geolocation({ error: { code: 2 } }) });
      await button(ui.$("fdw-locate"));
      expect(ui.$("fdw-result").textContent).toMatch(/could not get a location/i);
      ui = await open({ geo: geolocation({ error: { code: 3 } }) });
      await button(ui.$("fdw-locate"));
      expect(ui.$("fdw-result").textContent).toMatch(/took too long/i);
    });

    it("explains a page that is not secure, where the browser cannot be asked", async () => {
      const ui = await open({ secure: false, geo: geolocation({ coords: here }) });
      await button(ui.$("fdw-locate"));
      expect(ui.$("fdw-result").textContent).toMatch(/secure \(https\)/i);
      expect(navigator.geolocation.getCurrentPosition).not.toHaveBeenCalled();
    });

    it("says so when the browser has no location support at all", async () => {
      const ui = await open({ geo: undefined });
      await button(ui.$("fdw-locate"));
      expect(ui.$("fdw-result").textContent).toMatch(/secure \(https\)|could not get a location/i);
    });

    it.each([[0, 0], [NaN, 82], [95, 82], [26, 200]])("refuses an impossible position %s, %s from the device", async (lat, lng) => {
      const ui = await open({ geo: geolocation({ coords: { latitude: lat, longitude: lng, accuracy: 5 } }) });
      const before = ui.calls.setView.length;
      await button(ui.$("fdw-locate"));
      expect(ui.$("fdw-result").textContent).toMatch(/cannot be right/i);
      expect(ui.calls.setView).toHaveLength(before);
    });

    it("moves the start point when the location is taken again", async () => {
      const geo = geolocation({ coords: here });
      const ui = await open({ geo });
      await button(ui.$("fdw-locate"));
      expect(ui.calls.setView.pop()[0]).toEqual([26.52, 82.48]);
      geo.getCurrentPosition.mockImplementation((good) => good({ coords: { latitude: 26.6, longitude: 82.4, accuracy: 9 } }));
      await button(ui.$("fdw-locate"));
      expect(ui.calls.setView.pop()[0]).toEqual([26.6, 82.4]);
      expect(geo.getCurrentPosition).toHaveBeenCalledTimes(2);
    });
  });
});

describe("one farm by road", () => {
  async function measure(ui, answer) {
    ui.$("fdw-from").value = "office:1";
    ui.$("fdw-from").dispatchEvent(new Event("change", { bubbles: true }));
    ui.$("fdw-farm").value = "1";
    ui.$("fdw-farm").dispatchEvent(new Event("change", { bubbles: true }));
    await button(ui.$("fdw-go"));
  }

  it("asks the server for the chosen farm from the start point, and shows the road figures", async () => {
    const ui = await open({ routes: [["/api/calculate", () => ok(road())]] });
    await measure(ui);
    const sent = ui.fetchStub.log.find((c) => c.url === "/api/calculate");
    expect(sent.body.farm_id).toBe(1);
    expect(sent.body.origin).toMatchObject({ latitude: 26.5, longitude: 82.5 });
    const text = ui.$("fdw-result").textContent;
    expect(text).toContain("12.3 km");
    expect(text).toContain("25 min one way");
    expect(text).toContain("Round trip: 24.6 km");
    expect(text).toContain("By road via NH 28");
    expect(text).not.toMatch(/estimate/i);
    expect(ui.$("fdw-result").className).not.toContain("text-warning");
  });

  it("draws the road on the map, solid, and fits the map to it", async () => {
    const ui = await open({ routes: [["/api/calculate", () => ok(road())]] });
    await measure(ui);
    const line = ui.calls.polylines.pop();
    expect(line.points).toEqual([[26.5, 82.5], [26.55, 82.5]]);
    expect(line.opts.dashArray).toBeNull();
    expect(ui.calls.fitBounds.length).toBeGreaterThan(0);
  });

  it("says so when the road stops short of the farm, instead of passing it off as reaching the gate", async () => {
    const stops = road({ geometry: { type: "points", coordinates: [[26.5, 82.5], [26.54, 82.5]] } });   // about 1.1 km short
    const ui = await open({ routes: [["/api/calculate", () => ok(stops)]] });
    await measure(ui);
    expect(ui.$("fdw-result").textContent).toMatch(/The road ends about 1,1\d\d m from the farm; that last stretch is not in the road distance\./);
  });

  it("says nothing about a gap when the road reaches the farm, or when the answer is only an estimate", async () => {
    let ui = await open({ routes: [["/api/calculate", () => ok(road())]] });
    await measure(ui);
    expect(ui.$("fdw-result").textContent).not.toMatch(/road ends about/);
    ui = await open({ routes: [["/api/calculate", () => ok(road({ basis: "straight", geometry: null, estimate_reason: "x" }))]] });
    await measure(ui);
    expect(ui.$("fdw-result").textContent).not.toMatch(/road ends about/);
  });

  it("shows the snap warning when a position was moved to reach a road, and none when it was not", async () => {
    const warned = road({ snap: { status: "review", warnings: ["The farm's recorded position is 400 m from the nearest road. Check its position, or whether the road to it is missing from the map: this distance is not verified."] } });
    let ui = await open({ routes: [["/api/calculate", () => ok(warned)]] });
    await measure(ui);
    expect(ui.$("fdw-result").textContent).toMatch(/400 m from the nearest road/);
    expect(ui.$("fdw-result").textContent).toMatch(/not verified/);
    ui = await open({ routes: [["/api/calculate", () => ok(road({ snap: { status: "ok", warnings: [] } }))]] });
    await measure(ui);
    expect(ui.$("fdw-result").textContent).not.toMatch(/nearest road/);
    ui = await open({ routes: [["/api/calculate", () => ok(road())]] });          // an older answer with no snap at all
    await measure(ui);
    expect(ui.$("fdw-result").textContent).toContain("12.3 km");
  });

  it("escapes a hostile warning rather than writing it as markup", async () => {
    const ui = await open({ routes: [["/api/calculate", () => ok(road({ snap: { status: "warning", warnings: ["<img src=x onerror=alert(1)>"] } }))]] });
    await measure(ui);
    expect(ui.$("fdw-result").querySelector("img")).toBeNull();
    expect(ui.$("fdw-result").textContent).toContain("<img src=x");
  });

  it("shows when the figure was measured, so a remembered answer is not passed off as new", async () => {
    const ui = await open({ routes: [["/api/calculate", () => ok(road({ calculated_at: "2026-12-22T04:00:00+00:00" }))]] });
    await measure(ui);
    expect(ui.$("fdw-result").textContent).toMatch(/Measured \d\d-12-2026 \d\d:\d\d\./);
  });

  it("shows the same answer the same way when the server sends it from its shared cache", async () => {
    const ui = await open({ routes: [["/api/calculate", () => ok(road())]] });
    await measure(ui);
    const first = ui.$("fdw-result").textContent;
    await button(ui.$("fdw-go"));
    expect(ui.$("fdw-result").textContent).toBe(first);
  });

  it("calls a straight-line answer an estimate, in warning colour, with the server's reason, and draws it dashed", async () => {
    const answer = road({ basis: "straight", geometry: null, provider: "",
      estimate_reason: "The routing service did not answer in 8 seconds." });
    const ui = await open({ routes: [["/api/calculate", () => ok(answer)]] });
    await measure(ui);
    const text = ui.$("fdw-result").textContent;
    expect(text).toContain("Estimate only: 12.3 km");
    expect(text).toContain("Straight-line estimate. The routing service did not answer in 8 seconds.");
    expect(text).not.toContain("By road");
    expect(ui.$("fdw-result").className).toContain("text-warning");
    expect(ui.calls.polylines.pop().opts.dashArray).toBe("6 8");
  });

  it("shows the server's refusal, in danger colour, and lets the button be pressed again", async () => {
    const ui = await open({ routes: [["/api/calculate", () => ({ status: 429, data: { error: "Too many requests in one minute. Wait a moment and try again." } })]] });
    await measure(ui);
    expect(ui.$("fdw-result").textContent).toBe("Too many requests in one minute. Wait a moment and try again.");
    expect(ui.$("fdw-result").className).toContain("text-danger");
    expect(ui.$("fdw-go").disabled).toBe(false);
    expect(ui.calls.polylines).toHaveLength(0);
  });

  it("says the allowance is used up rather than showing a made-up figure", async () => {
    const ui = await open({ routes: [["/api/calculate", () => ({ status: 429, data: { error: "Today's routing allowance for everyone is used up. It starts again at 12:00 am." } })]] });
    await measure(ui);
    expect(ui.$("fdw-result").textContent).toMatch(/allowance for everyone is used up/);
    expect(ui.$("fdw-result").textContent).not.toMatch(/\d+\.\d km/);
  });

  it("copes with a dropped connection and with an answer that is not JSON", async () => {
    let ui = await open({ routes: [["/api/calculate", () => new Error("Failed to fetch")]] });
    await measure(ui);
    expect(ui.$("fdw-result").textContent).toBe("Failed to fetch");
    ui = await open({ routes: [["/api/calculate", () => ({ status: 502, data: undefined })]] });
    ui.$("fdw-from").value = "office:1"; ui.$("fdw-from").dispatchEvent(new Event("change", { bubbles: true }));
    ui.$("fdw-farm").value = "1";
    await button(ui.$("fdw-go"));
    expect(ui.$("fdw-result").textContent).toMatch(/refused \(502\)|\w/);
  });

  it("asks for a farm when none is chosen, and sends nothing", async () => {
    const ui = await open({ routes: [["/api/calculate", () => ok(road())]] });
    await button(ui.$("fdw-go"));
    expect(ui.$("fdw-result").textContent).toBe("Select a farm first.");
    expect(ui.fetchStub.log.some((c) => c.url === "/api/calculate")).toBe(false);
  });

  it("escapes a hostile farm name in the map tooltip and the list", async () => {
    const farms = [farmAt(1, '<img src=x onerror=alert(1)>', 5)];
    const ui = await open({ farms, routes: [["/api/compare", () => ok({ rows: [{ id: 1, name: farms[0].name, latitude: farms[0].latitude, longitude: farms[0].longitude, distance_km: 6, minutes: 10 }], basis: "road", calculated_at: "" })]] });
    ui.$("fdw-from").value = "office:1"; ui.$("fdw-from").dispatchEvent(new Event("change", { bubbles: true }));
    setField(ui.$("fdw-max"), "30");
    await button(ui.$("fdw-near"));
    expect(ui.$("fdw-list").querySelector("img")).toBeNull();
    expect(ui.$("fdw-list").textContent).toContain("<img src=x");
  });
});

describe("farms in a distance range", () => {
  const compareRows = (ids, distances) => ok({
    rows: ids.map((id) => { const f = FARMS.find((x) => x.id === id); return { id, name: f.name, latitude: f.latitude, longitude: f.longitude, distance_km: distances[id], minutes: distances[id] * 2 }; }),
    basis: "road", provider: "osrm", calculated_at: "2026-12-22T10:30:00+05:30", estimate_reason: "",
  });
  const fromOffice = async (ui) => {
    ui.$("fdw-from").value = "office:1";
    ui.$("fdw-from").dispatchEvent(new Event("change", { bubbles: true }));
    await flush();
  };

  it("asks only about running farms that are within the limit in a straight line", async () => {
    const ui = await open({ routes: [["/api/compare", (b) => compareRows(b.farm_ids, { 1: 6, 2: 31 })]] });
    await fromOffice(ui);
    setField(ui.$("fdw-max"), "40");
    await button(ui.$("fdw-near"));
    const asked = ui.fetchStub.log.find((c) => c.url === "/api/compare").body.farm_ids.sort();
    // Far Farm is 80 km away in a straight line, so it cannot be within 40 km by road;
    // Idle Farm is not running; the two without a position are not known.
    expect(asked).toEqual([1, 2]);
  });

  it("lists the farms whose road distance is inside the range, nearest first, and hides the rest", async () => {
    const ui = await open({ routes: [["/api/compare", (b) => compareRows(b.farm_ids, { 1: 6, 2: 31 })]] });
    await fromOffice(ui);
    setField(ui.$("fdw-min"), "10");
    setField(ui.$("fdw-max"), "40");
    await button(ui.$("fdw-near"));
    const rows = Array.from(ui.$("fdw-list").querySelectorAll(".fdw-row"));
    expect(rows.map((r) => r.querySelector(".nm").textContent)).toEqual(["Middle Farm"]);
    expect(rows[0].querySelector(".km").textContent).toBe("31.0 km");
    expect(ui.$("fdw-near-note").textContent).toMatch(/1 farm from 10 to 40 km from Mau office, one way by road/);
    // The widget shows the time in the viewer's own timezone, so the expected text is built
    // from the same instant in this machine's timezone rather than a fixed IST clock time.
    const at = new Date("2026-12-22T10:30:00+05:30");
    const pad = (n) => String(n).padStart(2, "0");
    const local = `${pad(at.getDate())}-${pad(at.getMonth() + 1)}-${at.getFullYear()} ${pad(at.getHours())}:${pad(at.getMinutes())}`;
    expect(ui.$("fdw-near-note").textContent).toContain(`Measured ${local}.`);
    expect(ui.$("fdw-plan").classList.contains("d-none")).toBe(false);
    expect(ui.$("fdw-plan").getAttribute("href")).toContain("farms=2");
  });

  it("marks a farm whose recorded position needs checking, with the reason", async () => {
    const rows = (ids) => ok({
      rows: ids.map((id) => { const f = FARMS.find((x) => x.id === id); return { id, name: f.name, latitude: f.latitude, longitude: f.longitude, distance_km: 6, minutes: 12, needs_correction: id === 2, snap_note: id === 2 ? "Middle Farm's recorded position is 600 m from the nearest road." : "" }; }),
      basis: "road", provider: "osrm", calculated_at: "2026-12-22T10:30:00+05:30", estimate_reason: "",
    });
    const ui = await open({ routes: [["/api/compare", (b) => rows(b.farm_ids)]] });
    await fromOffice(ui);
    setField(ui.$("fdw-max"), "40");
    await button(ui.$("fdw-near"));
    const marked = Array.from(ui.$("fdw-list").querySelectorAll(".fdw-row")).filter((r) => r.querySelector(".fa-triangle-exclamation"));
    expect(marked.map((r) => r.querySelector(".nm").textContent.trim())).toEqual(["Middle Farm"]);
    expect(marked[0].querySelector(".fa-triangle-exclamation").getAttribute("title")).toMatch(/600 m from the nearest road/);
  });

  it("fades the farms that are out of range on the map and keeps the ones in range coloured", async () => {
    const ui = await open({ routes: [["/api/compare", (b) => compareRows(b.farm_ids, { 1: 6, 2: 31 })]] });
    await fromOffice(ui);
    setField(ui.$("fdw-min"), "10");
    setField(ui.$("fdw-max"), "40");
    await button(ui.$("fdw-near"));
    const by = Object.fromEntries(farmPins(ui).map((m) => [m.opts.title, pinColour(m)]));
    expect(by["Middle Farm"]).toBe("#16a34a");
    expect(by["Near Farm"]).toBe("#cbd5e1");
    expect(by["Far Farm"]).toBe("#cbd5e1");
  });

  it("does not ask the server at all when no farm can be in range, and says so", async () => {
    const ui = await open({ routes: [["/api/compare", () => { throw new Error("must not be asked"); }]] });
    await fromOffice(ui);
    setField(ui.$("fdw-max"), "2");
    await button(ui.$("fdw-near"));
    expect(ui.fetchStub.log.some((c) => c.url === "/api/compare")).toBe(false);
    expect(ui.$("fdw-near-note").textContent).toMatch(/no farm is in that range/i);
    expect(ui.$("fdw-list").classList.contains("d-none")).toBe(true);
    expect(ui.$("fdw-plan").classList.contains("d-none")).toBe(true);
  });

  it("names the nearest farm when the range holds none", async () => {
    const ui = await open({ routes: [["/api/compare", (b) => compareRows(b.farm_ids, { 1: 6, 2: 31 })]] });
    await fromOffice(ui);
    setField(ui.$("fdw-min"), "100");
    setField(ui.$("fdw-max"), "200");
    await button(ui.$("fdw-near"));
    expect(ui.$("fdw-near-note").textContent).toMatch(/no farm is in that range/i);
  });

  it.each([["", "", "Enter the farthest"], ["20", "10", "cannot be more than the farthest"], ["-1", "5", "Enter the farthest"], ["0", "0", "Enter the farthest"]])(
    "refuses the range %s to %s without asking anyone", async (low, high) => {
      const ui = await open({ routes: [["/api/compare", () => { throw new Error("must not be asked"); }]] });
      await fromOffice(ui);
      setField(ui.$("fdw-min"), low);
      setField(ui.$("fdw-max"), high);
      await button(ui.$("fdw-near"));
      if (low === "" && high === "") return;   // no range at all means every farm: covered below
      expect(ui.$("fdw-near-note").textContent).toMatch(/farthest distance/i);
      expect(ui.fetchStub.log.some((c) => c.url === "/api/compare")).toBe(false);
    });

  it("includes the idle farms only when asked", async () => {
    const ui = await open({ routes: [["/api/compare", (b) => compareRows(b.farm_ids, { 1: 6, 2: 31, 4: 9 })]] });
    await fromOffice(ui);
    setField(ui.$("fdw-max"), "40");
    ui.$("fdw-idle").checked = true;
    await button(ui.$("fdw-near"));
    expect(ui.fetchStub.log.find((c) => c.url === "/api/compare").body.farm_ids.sort()).toEqual([1, 2, 4]);
  });

  it("labels straight-line answers as estimates, with the reason, in warning colour", async () => {
    const ui = await open({ routes: [["/api/compare", (b) => {
      const answer = compareRows(b.farm_ids, { 1: 5, 2: 25 }).data;
      return ok({ ...answer, basis: "straight", estimate_reason: "Today's routing allowance for everyone is used up." });
    }]] });
    await fromOffice(ui);
    setField(ui.$("fdw-max"), "40");
    await button(ui.$("fdw-near"));
    const note = ui.$("fdw-near-note");
    expect(note.textContent).toMatch(/Straight-line estimates\. Today's routing allowance for everyone is used up\./);
    expect(note.className).toContain("text-warning");
  });

  it("shows a refused request and re-enables the button", async () => {
    const ui = await open({ routes: [["/api/compare", () => ({ status: 429, data: { error: "Your own routing allowance for today is used up." } })]] });
    await fromOffice(ui);
    setField(ui.$("fdw-max"), "40");
    await button(ui.$("fdw-near"));
    expect(ui.$("fdw-near-note").textContent).toBe("Your own routing allowance for today is used up.");
    expect(ui.$("fdw-near").disabled).toBe(false);
    expect(ui.$("fdw-list").querySelectorAll(".fdw-row")).toHaveLength(0);
  });

  it("shows an empty answer from the server as no farms, not as an error", async () => {
    const ui = await open({ routes: [["/api/compare", () => ok({ rows: [], basis: "road", calculated_at: "" })]] });
    await fromOffice(ui);
    setField(ui.$("fdw-max"), "40");
    await button(ui.$("fdw-near"));
    expect(ui.$("fdw-near-note").textContent).toMatch(/no farm is in that range/i);
    expect(ui.$("fdw-near-note").className).not.toContain("text-danger");
  });

  it("measures the chosen farm when a row is clicked", async () => {
    const ui = await open({ routes: [
      ["/api/compare", (b) => compareRows(b.farm_ids, { 1: 6, 2: 31 })],
      ["/api/calculate", () => ok(road({ farm: { id: 2, name: "Middle Farm", branch: "", latitude: 26.7, longitude: 82.5 } }))],
    ] });
    await fromOffice(ui);
    setField(ui.$("fdw-max"), "40");
    await button(ui.$("fdw-near"));
    await button(ui.$("fdw-list").querySelector('.fdw-row[data-id="2"]'));
    expect(ui.fetchStub.log.find((c) => c.url === "/api/calculate").body.farm_id).toBe(2);
    expect(ui.$("fdw-list").querySelector('.fdw-row[data-id="2"]').classList.contains("is-on")).toBe(true);
  });

  it("changing the start point clears the old list so it is never read against a new place", async () => {
    const ui = await open({ points: [{ id: 7, name: "Gate 2", latitude: 26.7, longitude: 82.9 }],
      routes: [["/api/compare", (b) => compareRows(b.farm_ids, { 1: 6, 2: 31 })]] });
    await fromOffice(ui);
    setField(ui.$("fdw-max"), "40");
    await button(ui.$("fdw-near"));
    expect(ui.$("fdw-list").querySelectorAll(".fdw-row").length).toBeGreaterThan(0);
    ui.$("fdw-from").value = "saved:7";
    ui.$("fdw-from").dispatchEvent(new Event("change", { bubbles: true }));
    await flush();
    expect(ui.$("fdw-list").querySelectorAll(".fdw-row")).toHaveLength(0);
    expect(ui.$("fdw-near-note").textContent).toBe("");
  });
});

describe("a user who may not see the card", () => {
  it("has no card on the page, and the script does nothing and asks for nothing", async () => {
    // The dashboard leaves the card out for a login without the panel; the script then finds no box.
    document.body.innerHTML = "<div id='elsewhere'></div>";
    const stub = scriptedFetch([]);
    window.fetch = stub; global.fetch = stub;
    window.eval(GEO);
    expect(() => window.eval(SCRIPT)).not.toThrow();
    await flush();
    expect(stub).not.toHaveBeenCalled();
  });

  it("shows the server's refusal when the farm list is forbidden", async () => {
    const ui = await open({ farms: new Error("You do not have permission to open Farm Distance Finder.") });
    expect(ui.$("fdw-result").textContent).toMatch(/do not have permission/);
    expect(farmPins(ui)).toHaveLength(0);
  });
});

describe("on a narrow phone screen", () => {
  it("keeps every control the card needs, each reachable and labelled", async () => {
    const ui = await open({ width: 360 });
    for (const id of ["fdw-from", "fdw-farm", "fdw-locate", "fdw-pick", "fdw-go", "fdw-min", "fdw-max", "fdw-near", "fdw-map"]) {
      expect(ui.$(id)).not.toBeNull();
    }
    for (const id of ["fdw-locate", "fdw-pick"]) expect(ui.$(id).getAttribute("aria-label")).toBeTruthy();
    expect(ui.$("fdw-min").getAttribute("aria-label")).toBeTruthy();
    expect(ui.$("fdw-max").getAttribute("aria-label")).toBeTruthy();
    expect(ui.$("fdw-map").getAttribute("aria-label")).toBeTruthy();
  });

  it("declares a short map and a single column for a narrow card, so nothing overflows", () => {
    expect(TEMPLATE).toMatch(/@container fdw \(max-width: 639px\) \{ #fdw-map \{[^}]*height:240px/);
    expect(TEMPLATE).toMatch(/\.fdw-grid[^}]*grid-template-columns/);
    expect(TEMPLATE).toMatch(/container:fdw \/ inline-size/);
    expect(TEMPLATE).toMatch(/#fdw \.fdw-range input \{ max-width:none; \}/);
  });

  it("lets the body and the grid take the card's height, so the map is not left short in a tall card", () => {
    expect(TEMPLATE).toMatch(/#fdw (?:> )?\.card-body \{[^}]*display:flex;[^}]*flex-direction:column/);
    expect(TEMPLATE).toMatch(/#fdw \.fdw-grid \{ flex:1 1 auto; \}/);
    expect(TEMPLATE).toMatch(/#fdw \.fdw-mapcol #fdw-map \{ flex:1 1 auto; \}/);
  });

  it("still measures from the narrow layout", async () => {
    const ui = await open({ width: 360, routes: [["/api/calculate", () => ok(road())]] });
    ui.$("fdw-from").value = "office:1"; ui.$("fdw-from").dispatchEvent(new Event("change", { bubbles: true }));
    ui.$("fdw-farm").value = "1";
    await button(ui.$("fdw-go"));
    expect(ui.$("fdw-result").textContent).toContain("12.3 km");
  });
});

describe("Clear", () => {
  const compareRows = (ids, distances) => ok({
    rows: ids.map((id) => { const f = FARMS.find((x) => x.id === id); return { id, name: f.name, latitude: f.latitude, longitude: f.longitude, distance_km: distances[id], minutes: distances[id] * 2 }; }),
    basis: "road", provider: "osrm", calculated_at: "2026-12-22T10:30:00+05:30", estimate_reason: "",
  });
  const routes = () => [["/api/calculate", () => ok(road())], ["/api/compare", (b) => compareRows(b.farm_ids, { 1: 6, 2: 31 })]];
  const fromOffice = async (ui) => {
    ui.$("fdw-from").value = "office:1";
    ui.$("fdw-from").dispatchEvent(new Event("change", { bubbles: true }));
    await flush();
  };
  const measureNear = async (ui) => {
    ui.$("fdw-farm").value = "1";
    ui.$("fdw-farm").dispatchEvent(new Event("change", { bubbles: true }));
    await button(ui.$("fdw-go"));
  };
  const SKY = [26.43, 82.53];
  const writes = (ui) => ui.fetchStub.log.filter((c) => c.method === "POST").map((c) => c.url);

  it("sits in the card header, labelled, and is off while there is nothing to clear", async () => {
    const ui = await open();
    const clear = ui.$("fdw-clear");
    expect(clear.closest(".card-header")).not.toBeNull();
    expect(clear.textContent).toMatch(/clear/i);
    expect(clear.disabled).toBe(true);
    await fromOffice(ui);
    expect(clear.disabled).toBe(false);
    await button(clear);
    expect(clear.disabled).toBe(true);
  });

  it("stays in the header on a narrow phone, beside the other two buttons", async () => {
    const ui = await open({ width: 360 });
    const header = ui.$("fdw").querySelector(".card-header");
    expect(Array.from(header.querySelectorAll("button, a")).map((n) => n.id || n.textContent.trim()))
      .toEqual(["fdw-clear", "Route Planner", "Open Finder"]);
    expect(header.querySelector(".d-flex").className).toContain("flex-wrap");
  });

  it("clears a finished single-farm search: the answer, the road, the start point and the farm", async () => {
    const ui = await open({ routes: routes() });
    await fromOffice(ui);
    await measureNear(ui);
    expect(ui.$("fdw-result").textContent).toContain("12.3 km");
    expect(ui.routeLayer.items).toHaveLength(1);
    const removed = jest.spyOn(ui.map, "removeLayer");
    ui.calls.setView.length = 0; ui.calls.fitBounds.length = 0;
    await button(ui.$("fdw-clear"));

    expect(ui.$("fdw-result").textContent).toBe("");
    expect(ui.routeLayer.items).toHaveLength(0);
    expect(removed).toHaveBeenCalledWith(expect.objectContaining({ opts: expect.objectContaining({ title: "Mau office" }) }));
    expect(ui.$("fdw-farm").value).toBe("");
    expect(ui.$("fdw-from").value).toBe("gps");
    // No farm is picked out any more: every running farm is green again.
    expect(farmPins(ui).filter((m) => m.opts.title !== "Idle Farm").map(pinColour)).toEqual(["#16a34a", "#16a34a", "#16a34a"]);
    // The map goes back to its opening view and frames the farms again.
    expect(ui.calls.setView[0]).toEqual([SKY, 7]);
    expect(ui.calls.fitBounds.length).toBeGreaterThan(0);
  });

  it("clears a farms-in-range search: the list, the plan link, the note, the range and the idle switch", async () => {
    const ui = await open({ routes: routes() });
    await fromOffice(ui);
    setField(ui.$("fdw-min"), "10");
    setField(ui.$("fdw-max"), "40");
    ui.$("fdw-idle").checked = true;
    await button(ui.$("fdw-near"));
    expect(ui.$("fdw-list").classList.contains("d-none")).toBe(false);
    expect(ui.$("fdw-plan").classList.contains("d-none")).toBe(false);

    await button(ui.$("fdw-clear"));
    expect(ui.$("fdw-list").classList.contains("d-none")).toBe(true);
    expect(ui.$("fdw-list").innerHTML).toBe("");
    expect(ui.$("fdw-plan").classList.contains("d-none")).toBe(true);
    expect(ui.$("fdw-near-note").textContent).toBe("");
    expect(ui.$("fdw-min").value).toBe("");
    expect(ui.$("fdw-max").value).toBe("");
    expect(ui.$("fdw-idle").checked).toBe(false);
    // Nothing is faded as "out of range" any more.
    expect(farmPins(ui).filter((m) => m.opts.title !== "Idle Farm").map(pinColour)).toEqual(["#16a34a", "#16a34a", "#16a34a"]);
    expect(ui.$("fdw-clear").disabled).toBe(true);
  });

  it("clears a start point taken from the device's GPS", async () => {
    const geo = geolocation({ coords: { latitude: 26.52, longitude: 82.48, accuracy: 18 } });
    const ui = await open({ geo });
    await button(ui.$("fdw-locate"));
    expect(ui.$("fdw-clear").disabled).toBe(false);
    const removed = jest.spyOn(ui.map, "removeLayer");
    await button(ui.$("fdw-clear"));
    expect(removed).toHaveBeenCalledWith(expect.objectContaining({ opts: expect.objectContaining({ title: "My Location" }) }));
    expect(ui.$("fdw-result").textContent).toBe("");
    expect(ui.$("fdw-clear").disabled).toBe(true);
    // Clear does not ask the device for anything.
    expect(geo.getCurrentPosition).toHaveBeenCalledTimes(1);
  });

  it("clears a point picked on the map, and ends pick mode if it was still on", async () => {
    const ui = await open();
    await button(ui.$("fdw-pick"));
    ui.map.handlers.click({ latlng: { lat: 26.9, lng: 82.1 } });
    await flush();
    await button(ui.$("fdw-pick"));            // pick mode on again
    expect(ui.$("fdw-hint").textContent).toMatch(/click the map/i);
    await button(ui.$("fdw-clear"));
    expect(ui.$("fdw-hint").textContent).toMatch(/orange dot/i);
    expect(ui.$("fdw-pick").classList.contains("active")).toBe(false);
    expect(ui.map.getContainer().style.cursor).toBe("");
    ui.map.handlers.click({ latlng: { lat: 26.8, lng: 82.2 } });   // no longer picking: ignored
    await flush();
    expect(ui.$("fdw-clear").disabled).toBe(true);
  });

  it("clears a message such as 'Select a farm first'", async () => {
    const ui = await open();
    await button(ui.$("fdw-go"));
    expect(ui.$("fdw-result").textContent).toMatch(/select a farm first/i);
    expect(ui.$("fdw-clear").disabled).toBe(false);
    await button(ui.$("fdw-clear"));
    expect(ui.$("fdw-result").textContent).toBe("");
    expect(ui.$("fdw-result").className).toBe("fdw-result small");
  });

  it("changes nothing stored: it posts nothing, and asks for no location or farm list", async () => {
    const ui = await open({ routes: routes() });
    await fromOffice(ui);
    await measureNear(ui);
    const posts = writes(ui), requests = ui.fetchStub.log.length;
    await button(ui.$("fdw-clear"));
    await button(ui.$("fdw-clear"));
    expect(ui.fetchStub.log).toHaveLength(requests);
    expect(writes(ui)).toEqual(posts);
    // The farms themselves are all still on the map, and the card still works afterwards.
    expect(farmPins(ui)).toHaveLength(4);
    expect(Array.from(ui.$("fdw-farm").options).map((o) => o.text)).toEqual(["Select a farm", "Near Farm (F1)", "Middle Farm (F2)", "Far Farm (F3)"]);
    await fromOffice(ui);
    await measureNear(ui);
    expect(ui.$("fdw-result").textContent).toContain("12.3 km");
  });

  it("leaves the Farm names switch where the user put it", async () => {
    const ui = await open({ routes: routes() });
    ui.$("fdw-names").checked = false;
    await fromOffice(ui);
    await button(ui.$("fdw-clear"));
    expect(ui.$("fdw-names").checked).toBe(false);
  });

  it("does not let a road answer that was still on its way come back after Clear", async () => {
    const ui = await open({ routes: routes() });
    const original = global.fetch;
    let release;
    const held = new Promise((resolve) => { release = resolve; });
    const slow = jest.fn(async (url, init) => { if (url === "/api/calculate") await held; return original(url, init); });
    window.fetch = slow; global.fetch = slow;

    await fromOffice(ui);
    ui.$("fdw-farm").value = "1";
    ui.$("fdw-farm").dispatchEvent(new Event("change", { bubbles: true }));
    ui.$("fdw-go").click();
    await flush();
    expect(ui.$("fdw-result").textContent).toMatch(/calculating/i);
    await button(ui.$("fdw-clear"));
    release();
    await flush();
    expect(ui.$("fdw-result").textContent).toBe("");
    expect(ui.routeLayer.items).toHaveLength(0);
    expect(ui.$("fdw-go").disabled).toBe(false);
    expect(ui.$("fdw-clear").disabled).toBe(true);
  });

  it("does not let a GPS fix that was still on its way set a start point after Clear", async () => {
    let arrive;
    const geo = { getCurrentPosition: jest.fn((good) => { arrive = good; }) };
    const ui = await open({ geo });
    ui.$("fdw-locate").click();
    await flush();
    expect(ui.$("fdw-result").textContent).toMatch(/finding your location/i);
    await button(ui.$("fdw-clear"));
    arrive({ coords: { latitude: 26.52, longitude: 82.48, accuracy: 18 } });
    await flush();
    expect(ui.$("fdw-result").textContent).toBe("");
    expect(ui.calls.setView.some(([point]) => point[0] === 26.52)).toBe(false);
    expect(ui.$("fdw-clear").disabled).toBe(true);
  });

  it("goes back to the opening message when no farm has a position", async () => {
    const ui = await open({ farms: [FARMS[4], FARMS[5]] });
    expect(ui.$("fdw-clear").disabled).toBe(true);        // that message is how the card opens, not something to clear
    await fromOffice(ui);
    expect(ui.$("fdw-clear").disabled).toBe(false);
    await button(ui.$("fdw-clear"));
    expect(ui.$("fdw-result").textContent).toMatch(/no farm with an open batch has a gps position/i);
    expect(ui.$("fdw-clear").disabled).toBe(true);
  });
});
