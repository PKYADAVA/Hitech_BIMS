import { axisLabel, axisTop, homeSections, segment } from "./dashboard";

describe("homeSections", () => {
  const all = { quick_actions: 0, action_required: 1, alerts_widget: 2, live_flock: 3, field_team: 12 };

  it("follows the website's order", () => {
    expect(homeSections({ panels: all, widgets_order: 1 })).toEqual(
      ["quick_actions", "action_required", "alerts_widget", "widgets", "field_team"]);
  });

  it("moves the data cards up when one of them is set first", () => {
    expect(homeSections({ panels: { ...all, live_flock: 0 }, widgets_order: 0 })).toEqual(
      ["quick_actions", "widgets", "action_required", "alerts_widget", "field_team"]);
  });

  it("leaves out what is switched off", () => {
    expect(homeSections({ panels: { alerts_widget: 2 }, widgets_order: 2 })).toEqual(
      ["alerts_widget", "widgets"]);
  });

  it("has no field team until the server says so", () => {
    expect(homeSections(undefined)).not.toContain("field_team");
  });
});

describe("chart scales", () => {
  it("rounds the top of the axis up to a readable step", () => {
    expect([axisTop(0), axisTop(7), axisTop(2874), axisTop(15721)]).toEqual([1, 10, 5000, 20000]);
  });

  it("speaks large figures the way they are said", () => {
    expect([axisLabel(500), axisLabel(20000), axisLabel(400000), axisLabel(15000000)])
      .toEqual(["500", "20K", "4L", "1.5Cr"]);
  });

  it("joins two points", () => {
    const s = segment(0, 0, 30, 40, 2);
    expect(s.width).toBe(50);
    expect([s.left + s.width / 2, s.top + 1]).toEqual([15, 20]);
  });
});
