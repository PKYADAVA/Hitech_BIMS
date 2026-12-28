import {
  advanceProbe, birdReceiptProbe, birdSaleProbe, chickSaleProbe, deliveryChallanProbe, eggPurchaseProbe,
  generalPurchaseProbe, medicineEntryProbes, noteProbes, paymentProbes, probesForDocument, receiptProbes,
  salesInvoiceProbe, DOCUMENT_PROBES,
} from "./duplicateProbes";

describe("Stock Transfer", () => {
  const rows = {
    rows: [
      { date: "2026-12-28", dc_no: "DC1", item: "5", quantity: "50",
        from_location_type: "warehouse", from_location_id: "3", to_location_type: "farm", to_location_id: "9" },
      { date: "2026-12-28", dc_no: "", item: "", quantity: "0",
        from_location_type: "warehouse", from_location_id: "3", to_location_type: "farm", to_location_id: "9" },
    ],
  };

  it("asks once per row that has an item, naming each place by its type", () => {
    expect(probesForDocument("inventory-stock-transfers", rows)).toEqual([{
      key: "stock_transfer", exclude: undefined,
      params: { date: "2026-12-28", item: "5", quantity: "50", dc_no: "DC1", from_warehouse: "3", to_farm: "9" },
    }]);
  });

  it("reads a single edited transfer, and leaves it out of its own twins", () => {
    const flat = rows.rows[0];
    const [probe] = probesForDocument("inventory-stock-transfers", flat, 41);
    expect(probe.exclude).toBe(41);
    expect(probe.params).toMatchObject({ item: "5", from_warehouse: "3", to_farm: "9" });
  });

  it("sends no place when none was chosen, which widens the match rather than hiding a twin", () => {
    const [probe] = probesForDocument("inventory-stock-transfers", { rows: [{ date: "d", item: "1", quantity: "2" }] });
    expect(Object.keys(probe.params)).not.toContain("from_warehouse");
    expect(Object.keys(probe.params)).not.toContain("to_farm");
  });
});

describe("the other stock documents", () => {
  it("Stock Receive and Stock Issue carry the place on each line", () => {
    const body = { date: "2026-12-28", items: [{ item: "2", quantity: "10", location_type: "farm", location_id: "7" }] };
    expect(probesForDocument("inventory-stock-receives", body)[0]).toMatchObject(
      { key: "stock_receive", params: { date: "2026-12-28", item: "2", quantity: "10", farm: "7" } });
    expect(probesForDocument("inventory-stock-issues", body)[0].key).toBe("stock_issue");
  });

  it("Medicine Transfer takes both places from the header and the item from each line", () => {
    const body = { date: "d", dc_no: "X1", from_location_type: "warehouse", from_location_id: "1",
      to_location_type: "farm", to_location_id: "2", items: [{ item: "8", quantity: "4" }, { item: "", quantity: "1" }] };
    const probes = probesForDocument("inventory-medicine-transfers", body);
    expect(probes).toHaveLength(1);
    expect(probes[0].params).toMatchObject({ item: "8", quantity: "4", from_warehouse: "1", to_farm: "2", dc_no: "X1" });
  });

  it("Inventory Adjustment has one place on the header and a Bill No", () => {
    const body = { date: "d", bill_no: "B9", location_type: "warehouse", location_id: "4",
      items: [{ item: "3", quantity: "5", adjustment_type: "Add" }] };
    expect(probesForDocument("inventory-adjustments", body)[0].params).toMatchObject(
      { warehouse: "4", item: "3", quantity: "5", bill_no: "B9" });
  });

  it("Chicks Placement is found by farm, item and quantity", () => {
    const body = { rows: [{ date: "d", dc_no: "P1", item: "6", quantity: "5000", to_location_type: "farm", to_location_id: "9" }] };
    expect(probesForDocument("broiler-chicks-placement", body)[0]).toMatchObject(
      { key: "chicks_placement", params: { to_farm: "9", item: "6", quantity: "5000", dc_no: "P1" } });
  });

  it("GC Payment asks once per payment line", () => {
    const body = { date: "d", lines: [{ farm: "9", amount: "1000", reference_no: "R1" }, { farm: "", amount: "5" }] };
    expect(probesForDocument("broiler-gc-payments", body)).toHaveLength(1);
  });

  it("Chicks Purchase asks only about a typed Bill No, since the amount is worked out on the server", () => {
    expect(probesForDocument("purchase-chicks-purchases", { date: "d", supplier: "1", bill_no: "" })).toEqual([]);
    expect(probesForDocument("purchase-chicks-purchases", { date: "d", supplier: "1", bill_no: "B1" })[0].params)
      .toEqual({ date: "d", supplier: "1", bill_no: "B1" });
  });

  it("an unknown document asks nothing", () => {
    expect(probesForDocument("something-else", { rows: [{ item: "1" }] })).toEqual([]);
  });

  it("every generic document names the thing in plain words", () => {
    for (const [key, spec] of Object.entries(DOCUMENT_PROBES)) expect([key, spec.noun.length > 0]).toEqual([key, true]);
  });
});

describe("Bird Sale and Bird Receipt", () => {
  const sale = { date: "2026-12-28", sale_type: "customer", farm: "9", batch: "4", customer: "12",
    birds: "1250", net_weight: "2625", doc_no: "L-1" };

  it("compares by weight when there is one, by bird count when there is not", () => {
    expect(birdSaleProbe(sale)[0].params).toMatchObject({ net_weight: "2625", birds: "", customer: "12" });
    expect(birdSaleProbe({ ...sale, net_weight: "0" })[0].params).toMatchObject({ net_weight: "", birds: "1250" });
  });

  it("sends no customer on a farmer's sale but says it is one, so the server reads the farmer off the farm", () => {
    const [probe] = birdSaleProbe({ ...sale, sale_type: "farmer", customer: null });
    expect(probe.params).toMatchObject({ customer: "", sale_type: "farmer", farm: "9" });
  });

  it("leaves the edited sale out of its own twins", () => {
    expect(birdSaleProbe(sale, 77)[0].exclude).toBe(77);
  });

  it("a receipt is date, party and amount, with its Reference No", () => {
    expect(birdReceiptProbe({ date: "d", customer: "3", farmer: null, amount: "500", reference_no: "UTR1" }, 5)[0])
      .toEqual({ key: "bird_receipt", exclude: 5,
        params: { date: "d", customer: "3", farmer: "", amount: "500", reference_no: "UTR1" } });
  });
});

describe("money documents and typed numbers", () => {
  it("a supplier payment asks per line, and an employee payment under its own key", () => {
    const body = { date: "d", lines: [{ supplier: "4", amount: "900", reference_no: "C1" }, { supplier: "", amount: "1" }] };
    expect(paymentProbes(body, "supplier")).toHaveLength(1);
    expect(paymentProbes(body, "supplier")[0].key).toBe("supplier_payment");
    expect(paymentProbes({ date: "d", lines: [{ employee: "2", amount: "10" }] }, "employee")[0].key).toBe("employee_payment");
  });

  it("an advance needs an employee", () => {
    expect(advanceProbe({ date: "d", employee: "", amount: "5" })).toEqual([]);
    expect(advanceProbe({ date: "d", employee: "8", amount: "500", reference_no: "A1" })[0].params)
      .toEqual({ date: "d", employee: "8", amount: "500", reference_no: "A1" });
  });

  it("receipts pick the sales or the chick key by screen", () => {
    const rows = [{ date: "d", customer: "1", amount: "50", reference_no: "" }];
    expect(receiptProbes("sales-receipts", rows)[0].key).toBe("sales_receipt");
    expect(receiptProbes("hatchery-chick-sale-receipts", rows)[0].key).toBe("chick_sale_receipt");
    expect(receiptProbes("nothing", rows)).toEqual([]);
  });

  it("the four notes use their own keys and their own party", () => {
    expect(noteProbes("purchase-debit-notes", [{ date: "d", supplier: "3", amount: "10" }])[0])
      .toMatchObject({ key: "debit_note", params: { supplier: "3" } });
    expect(noteProbes("sales-customer-credit-notes", [{ date: "d", customer: "3", amount: "10" }])[0].key)
      .toBe("customer_credit_note");
  });

  it("an invoice sends its worked-out total and both typed numbers", () => {
    expect(salesInvoiceProbe({ date: "d", customer: "2", reference_no: "PO-5", eway_bill_no: "E1" }, 11800)[0].params)
      .toEqual({ date: "d", customer: "2", amount: "11800", reference_no: "PO-5", eway_bill_no: "E1" });
    expect(salesInvoiceProbe({ date: "d", customer: "2" }, 0)[0].params.amount).toBe("");
  });

  it("a chick sale sends its final amount", () => {
    expect(chickSaleProbe({ date: "d", customer: "2" }, 4200.5)[0].params.amount).toBe("4200.5");
  });

  it("a delivery challan, egg purchase and general purchase ask only about their typed numbers", () => {
    expect(deliveryChallanProbe({ date: "d" })).toEqual([]);
    expect(deliveryChallanProbe({ date: "d", eway_bill_no: "E7" })[0].key).toBe("delivery_challan");
    expect(eggPurchaseProbe({ date: "d", supplier: "1", dc_no: "" })).toEqual([]);
    expect(eggPurchaseProbe({ date: "d", supplier: "1", dc_no: "D1" })[0].key).toBe("egg_purchase");
    expect(generalPurchaseProbe({ date: "d", supplier: "1" })).toEqual([]);
    expect(generalPurchaseProbe({ date: "d", supplier: "1", bill_no: "B2" })[0].params).toMatchObject({ bill_no: "B2" });
  });

  it("a medicine entry asks once per line with an item", () => {
    const probes = medicineEntryProbes({ date: "d", farm: "9", batch: "4" }, [{ item: "1" }, { item: "" }, { item: "2" }]);
    expect(probes.map((p) => p.params.item)).toEqual(["1", "2"]);
  });
});
