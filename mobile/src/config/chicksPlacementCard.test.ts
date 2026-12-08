import { chicksPlacementCard } from "./chicksPlacementCard";

const placement = {
  id: 7, trnum: "ST-2627-0004", date: "2026-12-04", to_farm_label: "Green Valley", to_batch_label: "GV-2 (Green Valley)",
  from_warehouse_label: "Main Store", source_name: "Sunrise Hatchery", item_label: "CHK1 - Broiler Chicks",
  dc_no: "DC9", vehicle_no: "UP32", driver_name: "Ramesh", quantity: "980.00", rate: "30.00",
  chicks_ordered: "1000.00", transit_mortality: "12.00", shortage: "0.00", culls: null, remarks: "Hot day",
};

describe("chicksPlacementCard", () => {
  it("shows the register's columns, the counts side by side and what was placed", () => {
    const card = chicksPlacementCard(placement);
    expect(card.title).toBe("ST-2627-0004");
    expect(card.trailing?.caption).toBe("Placed");
    const fields = Object.fromEntries((card.fields ?? []).map((f) => [f.label, f.value]));
    expect(fields["To Farm"]).toBe("Green Valley");
    expect(fields.Batch).toBe("GV-2");
    expect(fields.Amount).toContain("29,400");
    // A recorded zero is shown; a count never entered is not.
    expect(card.figures?.map(([label]) => label)).toEqual(["Ordered", "Transit Mort.", "Shortage"]);
    expect(JSON.stringify(card)).not.toContain("Hot day");
  });
});
