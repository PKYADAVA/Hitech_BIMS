import { farmCaptureCard } from "./farmCaptureCard";
import { setupRequestCard } from "./setupRequestCard";

describe("the Farm Geo Positioning & Photos card", () => {
  it("counts the files and pictures only the photos, not the identity papers", () => {
    const card = farmCaptureCard({
      id: 1, capture_no: "C-1", date: "2026-12-01", farm_label: "Farm A", farmer_label: "Asha",
      branch_label: "East", latitude: 26.5, longitude: 82.25, address: "",
      files: [
        { kind: "photo", url: "/m/a.jpg", label: "Farm Picture" },
        { kind: "pan", url: "/m/pan.jpg", label: "PAN Card" },
      ],
    });
    expect(card.figures).toEqual([["Photos", "1"], ["Documents", "1"]]);
    expect(card.pictures).toEqual([{ url: "/m/a.jpg", label: "Farm Picture" }]);
    expect(card.fields?.map((f) => f.label)).toEqual(["Farm", "Farmer", "Branch", "Geo Position"]);
    expect(card.badge?.label).toBe("pinned");
  });
});

describe("the New Farm Setup Request card", () => {
  it("shows the web columns and keeps who submitted it off", () => {
    const card = setupRequestCard({
      id: 2, request_no: "R-1", created_at: "2026-12-01T10:00:00Z", status: "approved",
      farmer_name: "Arun", farm_name: "North Farm", branch_label: "East",
      farmer_address: "Village road", submitted_by_label: "clerk", files: [],
    });
    expect(card.fields?.map((f) => f.label)).toEqual(["Farmer", "Farm", "Branch", "Address"]);
    expect(card.badge).toEqual({ label: "Approved", tone: "success" });
    expect(card.pictures).toEqual([]);
    expect(JSON.stringify(card)).not.toContain("clerk");
  });
});
