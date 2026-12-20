import {
  checkEntry, checkHeader, checklistComplete, CHECKLIST, cleanStrokes, confirmFields, createFields,
  emptyChecklist, Header, kg, lastPage, nextSerial, OTHER, pageOf, parseBirds, parseWeight,
  renumber, rowsLeft, stockImpact, totals, Weighment, weighmentFields,
} from "./lifting";

const row = (serial: number, birds: number, weight: string): Weighment => ({
  uuid: `u${serial}`, serial, birds, weight, source: "manual", deviceId: "", capturedAt: "2026-12-20T05:00:00Z",
});

const header = (over: Partial<Header> = {}): Header => ({
  date: "2026-12-20", farm: "7", batch: "3", shed: "", saleType: "customer", customer: "9",
  vehicle: "UP45 AT 0563", driver: "", supervisor: "12", supervisorOther: "", ...over,
});

describe("weights", () => {
  it("keeps three decimals", () => {
    expect(parseWeight("34.25")).toBe("34.250");
    expect(parseWeight("34")).toBe("34.000");
    expect(parseWeight(".5")).toBe("0.500");
    expect(parseWeight("34,250")).toBe("34.250");
  });
  it("refuses what is not a positive weight", () => {
    for (const bad of ["", "0", "0.000", "-3", "abc", "1.2.3", null, undefined]) {
      expect(parseWeight(bad as never)).toBeNull();
    }
  });
  it("rounds a fourth decimal off, to the gram", () => {
    expect(parseWeight("1.2346")).toBe("1.235");
  });
  it("takes only whole, positive birds", () => {
    expect(parseBirds("15")).toBe(15);
    for (const bad of ["", "0", "1.5", "-2", "x"]) expect(parseBirds(bad)).toBeNull();
  });
});

describe("totals", () => {
  it("sums in grams, so sixty rows never drift", () => {
    const rows = Array.from({ length: 60 }, (_, i) => row(i + 1, 15, "0.100"));
    expect(totals(rows).weight).toBe("6.000");        // a float sum gives 6.000000000000001
    expect(totals(rows).birds).toBe(900);
  });
  it("matches the example on the mockup", () => {
    const t = totals([row(1, 15, "35.250"), row(2, 15, "34.150"), row(3, 15, "31.400")]);
    expect(t).toEqual({ rows: 3, birds: 45, weight: "100.800", average: "2.240" });
  });
  it("says zero, not NaN, with nothing weighed", () => {
    expect(totals([])).toEqual({ rows: 0, birds: 0, weight: "0.000", average: "0.000" });
  });
});

describe("rows", () => {
  it("numbers the next row after the highest", () => {
    expect(nextSerial([])).toBe(1);
    expect(nextSerial([row(1, 1, "1"), row(4, 1, "1")])).toBe(5);
  });
  it("closes the gap a delete leaves", () => {
    const out = renumber([row(1, 1, "1.000"), row(3, 1, "1.000"), row(4, 1, "1.000")]);
    expect(out.map((r) => r.serial)).toEqual([1, 2, 3]);
    expect(out[1].uuid).toBe("u3");                    // the row keeps its identity
  });
  it("flags a missing or bad entry", () => {
    expect(checkEntry("15", "34.250")).toEqual({});
    expect(checkEntry("", "0")).toEqual({ birds: "Enter the number of birds", weight: "Enter the weight in kg" });
  });
  it("never asks for all sixty", () => {
    expect(rowsLeft(0)).toBe(60);
    expect(rowsLeft(75)).toBe(0);
  });
});

describe("pages of ten", () => {
  const rows = Array.from({ length: 23 }, (_, i) => row(i + 1, 1, "1.000"));
  it("slices ten at a time and clamps the page", () => {
    expect(pageOf(rows, 1).rows).toHaveLength(10);
    expect(pageOf(rows, 3).rows.map((r) => r.serial)).toEqual([21, 22, 23]);
    expect(pageOf(rows, 99).page).toBe(3);
    expect(pageOf(rows, 0).page).toBe(1);
  });
  it("finds a serial", () => {
    expect(pageOf(rows, 1, "17").rows.map((r) => r.serial)).toEqual([17]);
    expect(pageOf(rows, 1, "1").total).toBe(12);        // 1, 10-19, 21? -> 1,10..19 = 11, plus 21 = 12
  });
  it("jumps to the last page", () => {
    expect(lastPage(23)).toBe(3);
    expect(lastPage(0)).toBe(1);
    expect(lastPage(60)).toBe(6);
  });
});

describe("header", () => {
  it("passes a complete one", () => {
    expect(checkHeader(header(), 1)).toEqual({});
  });
  it("asks which batch when a farm runs two", () => {
    expect(checkHeader(header({ batch: "" }), 2).batch).toBe("Select a batch");
    expect(checkHeader(header({ batch: "" }), 1).batch).toBeUndefined();
    expect(checkHeader(header({ batch: "" }), 0).batch).toBe("This farm has no open batch");
  });
  it("needs a buyer for a customer sale only", () => {
    expect(checkHeader(header({ customer: "" }), 1).customer).toBe("Required");
    expect(checkHeader(header({ customer: "", saleType: "farmer" }), 1).customer).toBeUndefined();
  });
  it("needs a typed name when the supervisor is not on the list", () => {
    expect(checkHeader(header({ supervisor: OTHER }), 1).supervisorOther).toBe("Required");
    expect(checkHeader(header({ supervisor: OTHER, supervisorOther: "Ram" }), 1)).toEqual({});
  });
  it("needs a vehicle", () => {
    expect(checkHeader(header({ vehicle: "  " }), 1).vehicle).toBe("Required");
  });
});

describe("what goes to the server", () => {
  it("sends a typed supervisor as a name and never as an id", () => {
    const f = createFields({ uuid: "x", header: header({ supervisor: OTHER, supervisorOther: " Ram " }) });
    expect(f.lifting_supervisor).toBeNull();
    expect(f.lifting_supervisor_other).toBe("Ram");
    expect(createFields({ uuid: "x", header: header() }).lifting_supervisor).toBe("12");
  });
  it("sends no customer on a farmer sale", () => {
    expect(createFields({ uuid: "x", header: header({ saleType: "farmer" }) }).customer).toBeNull();
  });
  it("carries the row's own uuid and time", () => {
    expect(weighmentFields(row(2, 15, "34.250"))).toMatchObject({
      client_uuid: "u2", serial: 2, birds: 15, weight: "34.250", captured_at: "2026-12-20T05:00:00Z",
    });
  });
  it("leaves out an empty signature", () => {
    const f = confirmFields({
      checklist: emptyChecklist(), supervisorSignature: [], buyerSignature: null,
      liftStart: null, liftEnd: null, vehicleOut: null, remarks: "",
    });
    expect(f.supervisor_signature).toBeNull();
    expect(f.buyer_signature).toBeNull();
  });
  it("drops a dot and caps a scribble", () => {
    const dot: [number, number][] = [[0.1, 0.1]];
    const line: [number, number][] = [[0.1234567, 0.1], [0.5, 0.5]];
    expect(cleanStrokes([dot, line])).toEqual([[[0.123, 0.1], [0.5, 0.5]]]);
    expect(cleanStrokes(Array.from({ length: 80 }, () => line))).toHaveLength(60);
  });
});

describe("checklist and stock", () => {
  it("is complete only with every tick", () => {
    const c = emptyChecklist();
    expect(checklistComplete(c)).toBe(false);
    for (const i of CHECKLIST) c[i.key] = true;
    expect(checklistComplete(c)).toBe(true);
    c.signatures = false;
    expect(checklistComplete(c)).toBe(false);
  });
  it("works out the balance and flags an overdraw", () => {
    expect(stockImpact(9477, 323)).toEqual({ available: 9477, lifted: 323, balance: 9154, over: false });
    expect(stockImpact(300, 323).over).toBe(true);
  });
  it("groups the Indian way", () => {
    expect(kg("719500.5")).toBe("7,19,500.500");
    expect(kg("34.25")).toBe("34.250");
  });
});
