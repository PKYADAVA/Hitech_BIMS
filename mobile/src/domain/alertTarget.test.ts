import { alertPage, alertRecord, isAttendancePush, pushedAlertId } from "./alertTarget";
import { SearchPage } from "./globalSearch";

const page = (tab: string): SearchPage => ({
  key: `broiler:${tab}`, title: tab, moduleTitle: "Broiler", section: "Master", tab,
  icon: "bell", route: "BroilerModule", target: { screen: "List" },
});
const tabs = { "broiler-batches": "broiler_batch" };

describe("where an alert leads", () => {
  it("opens the page with the alert's tab", () => {
    expect(alertPage({ tab: "daily_entry_list" }, [page("broiler_batch"), page("daily_entry_list")])?.tab)
      .toBe("daily_entry_list");
  });

  it("finds a report tile by the web page's name", () => {
    const report: SearchPage = {
      ...page("x"), tab: undefined,
      target: { screen: "ReportWebView", params: { webReportName: "negative_stock_report" } },
    };
    expect(alertPage({ tab: "negative_stock_report" }, [page("broiler_batch"), report])).toBe(report);
  });

  it("goes nowhere without a link, or to a page this user cannot open", () => {
    expect(alertPage({}, [page("broiler_batch")])).toBeNull();
    expect(alertPage({ tab: "payroll" }, [page("broiler_batch")])).toBeNull();
  });

  it("opens the record only when the linked list holds that kind of record", () => {
    const alert = { object_label: "broiler.BroilerBatch", object_id: "7" };
    expect(alertRecord(alert, page("broiler_batch"), tabs)).toEqual({ resourceKey: "broiler-batches", id: 7 });
    expect(alertRecord(alert, page("daily_entry_list"), tabs)).toBeNull();
    expect(alertRecord({ ...alert, object_id: "" }, page("broiler_batch"), tabs)).toBeNull();
  });

  it("reads the alert from a tapped push and ignores any other", () => {
    expect(pushedAlertId({ type: "alert", notification_id: 12 })).toBe(12);
    expect(pushedAlertId({ type: "test" })).toBeNull();
    expect(pushedAlertId(undefined)).toBeNull();
  });
});

describe("isAttendancePush", () => {
  it("knows the website punch message from an alert, a test push and nothing", () => {
    expect(isAttendancePush({ type: "attendance", event: "check_in" })).toBe(true);
    expect(isAttendancePush({ type: "alert", notification_id: 3 })).toBe(false);
    expect(isAttendancePush({ type: "test" })).toBe(false);
    expect(isAttendancePush(undefined)).toBe(false);
    expect(isAttendancePush(null)).toBe(false);
  });
});
