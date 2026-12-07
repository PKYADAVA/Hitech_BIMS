import { birdSaleCard } from "./birdSaleCard";

const sale = {
  id: 50,
  sale_no: "BS-2627-0011",
  date: "2026-06-13",
  sale_type: "customer",
  customer_label: "Sample Customer",
  farm_label: "Green Valley Farm",
  batch_label: "FARMDE2-2 (Green Valley Farm)",
  birds: 80,
  net_weight: "169.60",
  round_off: "0.00",
  amount: "17130.00",
  doc_no: "",
  vehicle: "UP 42 AT 6037",
  remarks: "Weighed at the gate",
  entry_by_label: "clerk1",
  entry_time: "2026-09-16T13:57:45+05:30",
};

const fields = (card: ReturnType<typeof birdSaleCard>) =>
  (card.fields ?? []).map(({ label, value }) => `${label}: ${value}`);

describe("bird sale card", () => {
  it("shows what was filled in, without remarks or who entered it and when", () => {
    const card = birdSaleCard(sale);
    expect(card.title).toBe("BS-2627-0011");
    expect(fields(card)).toEqual([
      "Customer: Sample Customer",
      "Farm: Green Valley Farm",
      "Batch: FARMDE2-2",
      "Vehicle: UP 42 AT 6037",
    ]);
    expect(card.figures?.map(([label]) => label)).toEqual(["Birds", "Net Wt. (kg)"]);
    expect(JSON.stringify(card)).not.toMatch(/gate|13:57|clerk1/);
  });

  it("carries the uploaded pictures with what each one shows", () => {
    expect(birdSaleCard(sale).pictures).toEqual([]);
    const card = birdSaleCard({
      ...sale,
      files: [{ id: 1, kind: "truck", label: "Truck Photo", url: "/media/bird_sale/a.jpg" }],
    });
    expect(card.pictures).toEqual([{ url: "/media/bird_sale/a.jpg", label: "Truck Photo" }]);
  });

  it("names a farmer buyer and a supervisor written by hand", () => {
    const card = birdSaleCard({
      ...sale,
      customer_label: null,
      farmer_label: "Ram Lal",
      lifting_supervisor_other: "Contractor's man",
    });
    expect(fields(card)).toContain("Farmer: Ram Lal");
    expect(fields(card)).toContain("Lifting Supervisor: Contractor's man");
  });

  it("shows the pin when no place name was saved", () => {
    const card = birdSaleCard({ ...sale, lift_latitude: 26.4, lift_longitude: 82.5 });
    expect(fields(card)).toContain("Lifting Place: 26.4, 82.5");
  });
});
