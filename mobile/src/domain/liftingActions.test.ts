import { liftActions, LiftActionFacts, LiftActionPerms } from "./liftingActions";

const all: LiftActionPerms = { add: true, edit: true, delete: true };
const none: LiftActionPerms = { add: false, edit: false, delete: false };
const fact = (over: Partial<LiftActionFacts>): LiftActionFacts => ({
  status: "draft", waiting: false, queued: false, serverId: 5, ...over,
});
const keys = (f: LiftActionFacts, p: LiftActionPerms) => liftActions(f, p).map((a) => a.key);

describe("liftActions", () => {
  it("offers Edit, Print, Cancel and Delete on a draft", () => {
    expect(keys(fact({}), all)).toEqual(["open", "print", "cancel", "delete"]);
    expect(liftActions(fact({}), all)[0].label).toBe("Edit");
  });

  it("an in-progress or pending challan can be cancelled but not deleted", () => {
    expect(keys(fact({ status: "in_progress" }), all)).toEqual(["open", "print", "cancel"]);
    expect(keys(fact({ status: "pending_confirmation" }), all)).toEqual(["open", "print", "cancel"]);
  });

  it("a posted challan is viewed, printed and, with the Edit tick, reopened", () => {
    const a = liftActions(fact({ status: "posted" }), all);
    expect(a.map((x) => x.key)).toEqual(["open", "print", "reopen"]);
    expect(a[0].label).toBe("View");
    expect(keys(fact({ status: "posted" }), { ...all, edit: false })).toEqual(["open", "print"]);
  });

  it("a posted challan with a Bird Sale on it cannot be reopened", () => {
    expect(keys(fact({ status: "posted", hasSale: true }), all)).toEqual(["open", "print"]);
  });

  it("a posted challan this phone has only queued cannot be reopened yet", () => {
    expect(keys(fact({ status: "posted", queued: true, waiting: true, serverId: null }), all)).toEqual(["open", "print"]);
  });

  it("a cancelled challan is viewed or deleted, never printed", () => {
    expect(keys(fact({ status: "cancelled" }), all)).toEqual(["open", "delete"]);
  });

  it("without the ticks, Cancel and Delete are not offered and Edit reads View", () => {
    const a = liftActions(fact({}), none);
    expect(a.map((x) => x.key)).toEqual(["open", "print"]);
    expect(a[0].label).toBe("View");
  });

  it("Add alone still lets the supervisor pick their own lifting up", () => {
    expect(liftActions(fact({}), { ...none, add: true })[0].label).toBe("Edit");
  });

  it("a lifting waiting in the sync queue is read-only with nothing to cancel or delete", () => {
    const q = fact({ status: "pending_confirmation", waiting: true, queued: true, serverId: null });
    expect(keys(q, all)).toEqual(["open", "print"]);
    expect(liftActions(q, all)[0].label).toBe("View");
  });

  it("a lifting only this phone knows can be thrown away in any open status", () => {
    expect(keys(fact({ status: "in_progress", waiting: true, serverId: null }), all)).toContain("delete");
  });

  it("one the server holds in progress cannot be deleted from the phone either", () => {
    expect(keys(fact({ status: "in_progress", waiting: true, serverId: 9 }), all)).not.toContain("delete");
  });
});

describe("liftActions — deleted on the website", () => {
  const gone = (over: Partial<LiftActionFacts> = {}) => fact({ waiting: true, gone: true, ...over });

  it("leaves only View and Delete, whatever the status", () => {
    for (const status of ["draft", "in_progress", "pending_confirmation", "posted", "cancelled"]) {
      expect(keys(gone({ status }), all)).toEqual(["open", "delete"]);
      expect(liftActions(gone({ status }), all)[0].label).toBe("View");
    }
  });

  it("a queued copy can be cleared too, which a normal queued lifting cannot", () => {
    expect(keys(gone({ status: "pending_confirmation", queued: true }), all)).toEqual(["open", "delete"]);
  });

  it("is clearable without the Delete tick, since it removes nothing anyone else can see", () => {
    expect(keys(gone(), none)).toEqual(["open", "delete"]);
  });

  it("a lifting the website still has is unchanged", () => {
    expect(keys(fact({ gone: false }), all)).toEqual(["open", "print", "cancel", "delete"]);
  });
});
