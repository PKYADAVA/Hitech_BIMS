import { birdReceiptCard } from "./birdReceiptCard";

const receipt = {
  id: 3, receipt_no: "RC-2627-0001", date: "2026-12-05", sale_type: "customer",
  customer_label: "Rama Traders", farmer_label: "", balance: "12,500.00 Dr",
  location_label: "Main Store", mode: "UPI", receipt_account_label: "1002 - Bank",
  reference_no: "UTR99", remarks: "Part payment", entry_by_label: "clerk", amount: "5000.00",
  files: [{ id: 1, label: "Payment proof", url: "/media/a/slip.jpg" }],
};

describe("birdReceiptCard", () => {
  it("shows the web register's columns, each under its heading", () => {
    const card = birdReceiptCard(receipt);
    expect(card.title).toBe("RC-2627-0001");
    expect(card.fields).toEqual([
      { label: "Customer", value: "Rama Traders" },
      { label: "Balance", value: "12,500.00 Dr" },
      { label: "Location", value: "Main Store" },
      { label: "Mode", value: "UPI" },
      { label: "Method", value: "1002 - Bank" },
      { label: "Reference", value: "UTR99" },
    ]);
    expect(card.trailing?.caption).toBe("Amount");
    expect(card.pictures).toEqual([{ url: "/media/a/slip.jpg", label: "Payment proof" }]);
  });

  it("leaves out remarks, who entered it, and what was not filled in", () => {
    const card = birdReceiptCard({ ...receipt, sale_type: "farmer", farmer_label: "Suresh", balance: "",
                                   reference_no: "", files: [] });
    const shown = card.fields?.map((f) => `${f.label}: ${f.value}`) ?? [];
    expect(shown[0]).toBe("Farmer: Suresh");
    expect(shown.join()).not.toMatch(/Part payment|clerk|Reference|Balance/);
    expect(card.pictures).toEqual([]);
  });
});
