import {
  dayLabel, directionsUrl, inVisitOrder, pinColour, Plan, PlannerFarm, searchFarms, shareText, visitColour,
  VISIT_NEVER, VISIT_OVERDUE,
} from "./farmPlanner";
import { drawScript, MapState, plannerMapHtml } from "./plannerMap";

const farm = (id: number, name: string, over: Partial<PlannerFarm> = {}): PlannerFarm => ({
  id, name, code: `F${id}`, branch: "North", supervisor: "Ravi", farmer: "", status: "active",
  priority: "normal", active_batches: 1, batch_code: "", batch_age: null, live_birds: 0,
  last_visit: null, location: "", latitude: 26, longitude: 82, ...over,
});

const plan = {
  farm_count: 2, distance_km: 12.34, minutes: 40, basis: "road", provider: "OSRM", estimated: false,
  geometry: null,
  stops: [
    { sequence: 1, kind: "start", farm_id: null, label: "Office", latitude: 26, longitude: 82 },
    { sequence: 2, kind: "farm", farm_id: 2, label: "Bravo", latitude: 26.1, longitude: 82.1 },
    { sequence: 3, kind: "farm", farm_id: 1, label: "Alpha", latitude: 26.2, longitude: 82.2 },
  ],
} as unknown as Plan;

const now = new Date("2026-12-13T06:00:00Z");

describe("farm planner", () => {
  it("colours a pin as the web does", () => {
    expect(pinColour(farm(1, "A"), true, "priority", now)).toBe("#16a34a");
    expect(pinColour(farm(1, "A", { status: "inactive" }), false, "priority", now)).toBe("#94a3b8");
    expect(pinColour(farm(1, "A", { priority: "critical" }), false, "priority", now)).toBe("#dc2626");
    expect(visitColour(null, now)).toBe(VISIT_NEVER);
    expect(visitColour("2026-12-12", now)).toBe("#16a34a");
    expect(visitColour("2026-10-01", now)).toBe(VISIT_OVERDUE);
  });

  it("never lets the search hide a selected farm", () => {
    const farms = [farm(1, "Alpha"), farm(2, "Bravo"), farm(3, "Charlie")];
    expect(searchFarms(farms, "brav", new Set([3])).map((f) => f.name)).toEqual(["Bravo", "Charlie"]);
  });

  it("reads in visiting order once there is a route", () => {
    const farms = [farm(1, "Alpha"), farm(2, "Bravo"), farm(3, "Charlie")];
    expect(inVisitOrder(farms, plan).map((f) => f.name)).toEqual(["Bravo", "Alpha", "Charlie"]);
    expect(inVisitOrder(farms, null)).toBe(farms);
  });

  it("shares the route with its stops and a maps link", () => {
    expect(directionsUrl(plan)).toBe("https://www.google.com/maps/dir/26,82/26.1,82.1/26.2,82.2");
    expect(shareText(plan, "40m")).toContain("Farm Route (2 farms, 12.3 km, ~40m)\n1. Bravo\n2. Alpha");
    expect(directionsUrl(null)).toBeNull();
  });

  it("writes a date the way the web table does", () => {
    expect(dayLabel("2026-12-09")).toBe("09/12/2026");
    expect(dayLabel(null)).toBe("—");
  });
});

describe("planner map", () => {
  it("builds a page whose own script parses", () => {
    const html = plannerMapHtml({ url: "https://t/{z}/{x}/{y}", attribution: "</script>", max_zoom: 19 });
    const script = html.slice(html.lastIndexOf("<script>") + 8, html.lastIndexOf("</script>"));
    expect(() => new Function(script)).not.toThrow();
  });

  it("hands the page its picture as one statement", () => {
    const state: MapState = {
      pins: [], labels: true, satellite: false, picking: false, start: null, plan: null, live: [],
      fit: "farms:", focus: null,
    };
    expect(() => new Function(drawScript(state))).not.toThrow();
  });
});
