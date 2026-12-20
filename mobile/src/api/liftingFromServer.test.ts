import { getResource } from "@/api/resources";
import { draftFromServer } from "./lifting";

jest.mock("@/api/resources", () => ({
  ...jest.requireActual("@/api/resources"), getResource: jest.fn(),
}));
jest.mock("@/api/client", () => ({ http: {} }));

const stroke = [[0.1, 0.2], [0.3, 0.4]];
const full = {
  id: 7, client_uuid: "u-1", date: "2026-12-20", challan_no: "BL-2026-000007", status: "posted", sale_type: "customer",
  farm: 1, batch: 2, customer: 3, vehicle: "MP09 AB 1234", weighments: [],
  checklist: { buyer: true, vehicle: true }, supervisor_signature: [stroke], buyer_signature: [], remarks: "Truck left 6pm",
};

describe("opening a challan the server holds", () => {
  beforeEach(() => (getResource as jest.Mock).mockResolvedValue(full));

  it("brings down what was verified, signed and remarked at the farm", async () => {
    const d = await draftFromServer({ id: 7 } as never, "2026-12-20T10:00:00Z");
    expect(d.checklist.buyer).toBe(true);
    expect(d.checklist.weighment).toBeFalsy();          // ticks the server did not hold stay unticked
    expect(d.supervisorSignature).toEqual([stroke]);
    expect(d.buyerSignature).toBeNull();                 // an empty drawing is no signature
    expect(d.remarks).toBe("Truck left 6pm");
    expect(d.status).toBe("posted");
  });
});
