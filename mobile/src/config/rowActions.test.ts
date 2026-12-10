import { MaterialCommunityIcons } from "@expo/vector-icons";

import { extraRowActions, RowActionNavigate, orderActions } from "./rowActions";
import { fileName } from "@/utils/printing";
import { Row } from "@/api/types";

/**
 * The register's extra actions are the ones nothing else can reach: a trip is
 * only ended from its row, and a lifting's photographs are only added from
 * theirs. Both are one string away from being silently absent — a resource key
 * that no longer matches returns an empty list and the button simply is not
 * there, which reads as "this record has no such action".
 */

const nav: RowActionNavigate = () => {};
const all = { add: true, edit: true, delete: true };
const readOnly = { add: false, edit: false, delete: false };

const sale = { id: 7, sale_no: "BS-0007" } as unknown as Row;

describe("extraRowActions", () => {
  it("offers Upload on a bird sale row", () => {
    const actions = extraRowActions("broiler-bird-sales", sale, nav, all);
    expect(actions.map((a) => a.key)).toEqual(["upload"]);
    expect(actions[0].label).toBe("Upload");
  });

  it("withholds Upload from someone who may only look", () => {
    expect(extraRowActions("broiler-bird-sales", sale, nav, readOnly)).toEqual([]);
  });

  it("offers Upload to someone who may add but not edit", () => {
    const addOnly = { add: true, edit: false, delete: false };
    const actions = extraRowActions("broiler-bird-sales", sale, nav, addOnly);
    expect(actions.map((a) => a.key)).toEqual(["upload"]);
  });

  it("withholds Upload when the Upload right is off, whatever Add says", () => {
    expect(extraRowActions("broiler-bird-sales", sale, nav, { ...all, upload: false })).toEqual([]);
    expect(extraRowActions("broiler-bird-sales", sale, nav, { ...all, upload: true })).toHaveLength(1);
  });

  it("opens the photo screen with the sale it was pressed on", () => {
    const seen: { screen: string; row: Row }[] = [];
    const spy: RowActionNavigate = (screen, params) =>
      seen.push({ screen, row: params.row as Row });
    extraRowActions("broiler-bird-sales", sale, spy, all)[0].onPress();
    expect(seen).toEqual([{ screen: "BirdSalePhotos", row: sale }]);
  });

  it("offers End Trip to someone who may add but not edit", () => {
    const addOnly = { add: true, edit: false, delete: false };
    const trip = { id: 1, status: "In Progress" } as unknown as Row;
    const actions = extraRowActions("hr-supervisor-trips", trip, nav, addOnly);
    expect(actions.map((a) => a.key)).toEqual(["end-trip"]);
    expect(actions[0].disabled).toBe(false);
  });

  it("withholds End Trip from someone with no add or edit", () => {
    const trip = { id: 1, status: "In Progress" } as unknown as Row;
    expect(extraRowActions("hr-supervisor-trips", trip, nav, readOnly)).toEqual([]);
  });

  it("leaves a resource with no extra actions alone", () => {
    expect(extraRowActions("broiler-daily-entry", sale, nav, all)).toEqual([]);
  });

  it("asks only for icons the set actually has", () => {
    const keys = ["hr-supervisor-trips", "broiler-bird-sales",
                  "broiler-farm-location-capture"];
    const missing = keys
      .flatMap((k) => extraRowActions(k, sale, nav, all,
                                      { clearLocation: () => {} }))
      .filter((a) => a.icon && !(a.icon in MaterialCommunityIcons.glyphMap))
      .map((a) => `${a.key}: ${a.icon}`);
    expect(missing).toEqual([]);
  });
});

describe("the web's Action column on the challan and chick sale cards", () => {
  const perms = { add: true, edit: true, delete: true, upload: true, print: true, convert: true };
  const card = (key: string, row: object, over: object = {}) => {
    const own = (k: string) => ({ key: k, label: k, icon: "eye-outline" as const, onPress: () => {} });
    return orderActions(key, [
      own("view"), own("edit"), own("delete"),
      ...extraRowActions(key, { id: 4, ...row } as never, () => {}, { ...perms, ...over }),
    ]);
  };
  const keys = (actions: { key: string }[]) => actions.map((a) => a.key);

  it("follows each list's own order", () => {
    expect(keys(card("hatchery-delivery-challans", {}, { whatsapp: "dispatch" }))).toEqual(
      ["view", "print", "share", "upload", "whatsapp", "edit", "convert", "delete"]);
    expect(keys(card("hatchery-chick-sales", {}, { whatsapp: "sales" }))).toEqual(
      ["view", "print", "share", "upload", "whatsapp", "edit", "delete"]);
    expect(keys(card("hatchery-chick-sale-receipts", {}, { print: false, whatsapp: "chick_receipt" })))
      .toEqual(["view", "edit", "upload", "whatsapp", "delete"]);
    expect(keys(card("hatchery-egg-purchases", {}, { print: false }))).toEqual(
      ["view", "upload", "edit", "delete"]);
  });

  it("leaves out what the user may not do", () => {
    expect(keys(card("hatchery-delivery-challans", {}, { print: false, convert: false }))).toEqual(
      ["view", "upload", "edit", "delete"]);
  });

  it("locks Convert once the challan is a sale", () => {
    const convert = (row: object) =>
      card("hatchery-delivery-challans", row).find((a) => a.key === "convert");
    expect(convert({ converted_bill_no: "" })?.disabled).toBe(false);
    expect(convert({ converted_bill_no: "CS-0001" })).toMatchObject(
      { disabled: true, label: "Converted" });
  });

  it("names a shared file without the number's slashes", () => {
    expect(fileName("Challan-HF/DC/26-27/0005", "pdf")).toBe("Challan-HF-DC-26-27-0005.pdf");
  });
});

describe("Stock Transfer history", () => {
  it("opens the transfer's history, and offers it even to someone who may only look", () => {
    const calls: unknown[][] = [];
    const record = (screen: string, params: object) => { calls.push([screen, params]); };
    const row = { id: 12, trnum: "ST-0012" } as unknown as Row;
    const actions = extraRowActions("inventory-stock-transfers", row, record as RowActionNavigate, readOnly);
    const history = actions.find((a) => a.key === "history");
    expect(history?.label).toBe("History");
    history?.onPress();
    expect(calls).toEqual([["TransactionHistory",
      { path: "/inventory/stock-transfers/12/history", title: "History · ST-0012" }]]);
  });

  it("stands right after View, as the web puts the icon beside the number", () => {
    const row = { id: 12, trnum: "ST-0012" } as unknown as Row;
    const keys = orderActions("inventory-stock-transfers", [
      { key: "edit", label: "Edit", icon: "pencil", onPress: () => {} },
      ...extraRowActions("inventory-stock-transfers", row, nav, all),
      { key: "view", label: "View", icon: "eye", onPress: () => {} },
    ] as never).map((a) => a.key);
    expect(keys.slice(0, 2)).toEqual(["view", "history"]);
  });
});

describe("GC Settlement print", () => {
  const row = { id: 9, settlement_code: "GCS-0009" } as unknown as Row;

  it("offers Print and Share when the user holds the Print right, then the scans", () => {
    const keys = extraRowActions("broiler-gc-settlements", row, nav, { ...all, print: true }).map((a) => a.key);
    expect(keys).toEqual(["print", "share", "upload"]);
  });

  it("leaves them out without the right", () => {
    const keys = extraRowActions("broiler-gc-settlements", row, nav, { ...all, print: false }).map((a) => a.key);
    expect(keys).toEqual(["upload"]);
  });

  it("opens the settlement's print page", () => {
    const calls: unknown[][] = [];
    const record = (screen: string, params: object) => { calls.push([screen, params]); };
    extraRowActions("broiler-gc-settlements", row, record as RowActionNavigate, { ...all, print: true })[0].onPress();
    expect(calls).toEqual([["DocumentPrint",
      { path: "/broiler/gc-settlements/print/9", title: "GCS-0009", action: "print" }]]);
  });
});
