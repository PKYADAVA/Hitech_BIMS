import {
  inSendOrder, messageSegments, missingNames, missingParameters, parameterValues, quickRange,
  sentViaLines, smsMetrics,
  templateFits, templateForRow,
} from "./sms";

const t = (id: number, module: string, transaction: string) => ({
  id, module, transaction, name: `T${id}`, body: "",
});

describe("smsMetrics", () => {
  it("counts parts as the web page does", () => {
    expect(smsMetrics("a".repeat(160))).toMatchObject({ parts: 1, remaining: 0, unicode: false });
    expect(smsMetrics("a".repeat(161))).toMatchObject({ parts: 2, remaining: 145 });
    expect(smsMetrics("₹".repeat(71))).toMatchObject({ parts: 2, unicode: true });
  });
});

describe("the message preview", () => {
  it("fills what it can and marks what it cannot", () => {
    const body = "Dear {CustomerName}, Rs {Amount}";
    expect(messageSegments(body, { CustomerName: "Ram", Amount: "" })).toEqual([
      { text: "Dear " }, { text: "Ram" }, { text: ", Rs " }, { text: "✕", missing: true },
    ]);
    expect(missingNames(body, { CustomerName: "Ram" })).toEqual(["Amount"]);
  });
});

describe("choosing a template", () => {
  const sale = { module: "broiler", transaction: "broiler_sale" };

  it("offers general and exact templates for a document, not another module's", () => {
    expect(templateFits(t(1, "broiler", ""), sale)).toBe(true);
    expect(templateFits(t(2, "broiler", "bird_receipt"), sale)).toBe(false);
    expect(templateFits(t(3, "sales", ""), sale)).toBe(false);
  });

  it("previews with the exact one over the general, and none when two are exact", () => {
    const general = t(1, "broiler", "");
    const exact = t(2, "broiler", "broiler_sale");
    expect(templateForRow([general, exact], sale, undefined)).toBe(exact);
    expect(templateForRow([exact, t(3, "broiler", "broiler_sale")], sale, undefined)).toBeUndefined();
    expect(templateForRow([general, exact], sale, general)).toBe(general);
  });
});

describe("Sent Via", () => {
  const sent = [{ template_id: 1, sent_at: "01-12-2026 10:00" }];

  it("says which channel has gone, and whether with this template", () => {
    expect(sentViaLines([], [], "", false)).toEqual(["Not sent"]);
    expect(sentViaLines(sent, [], "2", true)).toEqual(["SMS: sent (other template)", "WhatsApp not sent"]);
    expect(sentViaLines([...sent, ...sent], sent, "1", true)).toEqual([
      "SMS sent 01-12-2026 10:00 ×2", "WhatsApp sent 01-12-2026 10:00",
    ]);
  });
});

describe("sending order", () => {
  it("goes oldest first, then by number within the day", () => {
    const listed = [
      { date: "2026-12-02", doc_no: "INV-11" },
      { date: "2026-12-01", doc_no: "INV-10" },
      { date: "2026-12-01", doc_no: "INV-9" },
    ];
    expect(inSendOrder(listed).map((r) => r.doc_no)).toEqual(["INV-9", "INV-10", "INV-11"]);
  });
});

describe("quickRange", () => {
  it("counts the days including today", () => {
    const now = new Date(2026, 11, 14);
    expect(quickRange("today", now)).toEqual({ from: "2026-12-14", to: "2026-12-14" });
    expect(quickRange("7", now)).toEqual({ from: "2026-12-08", to: "2026-12-14" });
    expect(quickRange("month", now)).toEqual({ from: "2026-12-01", to: "2026-12-14" });
  });
});

describe("the WhatsApp side", () => {
  it("names its own channel first in Sent Via", () => {
    const gone = [{ template_id: 1, sent_at: "01-01-2026 10:00" }];
    expect(sentViaLines(gone, [], "1", true, "whatsapp")).toEqual(
      ["WhatsApp sent 01-01-2026 10:00", "SMS not sent"]);
  });

  it("lists what fills each numbered field and names the blanks once", () => {
    const values = parameterValues(["PartyName", "Amount", "Amount"], { PartyName: "Ram" });
    expect(values.map((v) => v.value)).toEqual(["Ram", "", ""]);
    expect(missingParameters(values)).toEqual(["Amount"]);
  });
});
