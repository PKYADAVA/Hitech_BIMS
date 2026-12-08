"""Mobile report endpoints.

Each returns the same generic shape so one mobile screen renders any report::

    { "generated": "2026-07-25",
      "totals": { "<label>": <number>, ... },
      "rows":   [ { "<field>": <value>, ... }, ... ] }
"""
from __future__ import annotations

from datetime import date, timedelta
from decimal import Decimal

from django.db.models import Count, Sum
from django.utils import formats, timezone
from rest_framework.response import Response
from rest_framework.views import APIView

from account import petty_api
from account.models import BankCashMaster
from account.services import petty_expense
from api.permissions import ReportPermission
from api.viewsets import V1ViewMixin, scope_api_queryset
from broiler.models import BirdSale, Branch, BroilerBatch, BroilerFarm, DailyEntry
from broiler.views_farmer_ledger import _ledger, _reconciliation, _visible_farmers
from Hitech_BIMS.entry_dates import date_from_query
from hr.models import Department, Designation, Employee, PayrollPeriod
from hr.services import reports as hr_reports
from hr.services.leave_balance import leave_balance
from hr.views import (_attendance_kpis, _attendance_rows, _employees_for, _month_of,
                      team_attendance_data)
from hatchery.models import (
    ChickSale,
    DeliveryChallan,
    EggPurchase,
    EggPurchaseItem,
    HatchEntry,
    TraySetting,
)
from inventory.models import StockTransfer, Warehouse
from inventory.views import _charge_type_options, transfer_charges_data
from purchase.models import Supplier
from purchase.templatetags.purchase_extras import indian_currency
from sales.models import Customer, CustomerGroup
from sales.views import customer_receipt_data
from user.services.party_list import party_list_data
from user.services.scoping import branches_for, customers_for, farms_for, suppliers_for


def _f(x) -> float:
    """Decimal/None → rounded float for JSON."""
    return round(float(x or 0), 2)


def _i(x) -> int:
    """Decimal/None → int for JSON (birds, eggs, chicks…)."""
    return int(float(x or 0))


class ReportView(V1ViewMixin, APIView):
    """A report is read only with its own tab right, and over the user's own data.

    ``tab_code`` is the web report's tab; ``scoped`` applies the same branch,
    farm and warehouse limits the phone's lists of the same records do.
    """

    permission_classes = [ReportPermission]
    tab_code = ""

    def scoped(self, queryset):
        return scope_api_queryset(self.request.user, queryset)


class PartyListReportView(ReportView):
    """A party master as a report: the web page's own filters, rows and totals.

    The answer describes its filters so the phone's report screen can draw them,
    and says its cells are ``formatted`` already (the web's dd-mm-yyyy dates and
    grouped amounts must not be read again on the phone).
    """

    group_label = ""
    group_field = ""

    def party_queryset(self):
        raise NotImplementedError

    def group_choices(self):
        raise NotImplementedError

    def get(self, request):
        queryset = self.party_queryset()
        data = party_list_data(request.query_params, model=queryset.model,
                               queryset=queryset, group_field=self.group_field)
        columns, totals = data["columns"], data["totals"]

        # The name heads each card; the rest follow in the master's own order.
        order = sorted(range(len(columns)), key=lambda i: columns[i]["name"] != "name")
        rows = [{columns[i]["name"]: row["cells"][i] for i in order if row["cells"][i] != ""}
                for row in data["rows"]]
        return Response({
            "generated": str(timezone.localdate()),
            "formatted": True,
            "labels": {c["name"]: c["label"] for c in columns},
            "filters": [
                {"name": "q", "label": "Search", "type": "search", "value": data["q"],
                 "placeholder": "Name, code, GSTIN or mobile"},
                {"name": "group", "label": self.group_label, "type": "select", "value": data["group"],
                 "options": [{"value": v, "label": label} for v, label in self.group_choices()]},
                {"name": "gst", "label": "GSTIN", "type": "select", "value": data["gst"],
                 "options": [{"value": "with", "label": "With GSTIN"},
                             {"value": "without", "label": "Without GSTIN"}]},
            ],
            "totals": {
                "Listed": totals["count"],
                "With GSTIN": totals["with_gstin"],
                "Credit Limit": f"{totals['credit_limit']:,.2f}",
                "Opening": f"{totals['opening']:,.2f}",
            },
            "rows": rows,
        })


class CustomerListReportView(PartyListReportView):
    """GET /reports/customer-list — Sales > Reports > Customer List."""

    tab_code = "customer_list_report"
    group_label = "Customer Group"
    group_field = "customer_group_id"

    def party_queryset(self):
        return customers_for(self.request.user,
                             Customer.objects.select_related("customer_group").order_by("name"))

    def group_choices(self):
        return [(str(g.id), g.description or g.code)
                for g in CustomerGroup.objects.order_by("description", "code")]


class SupplierListReportView(PartyListReportView):
    """GET /reports/supplier-list — Purchase > Reports > Supplier List."""

    tab_code = "supplier_list_report"
    group_label = "Supplier Group"
    group_field = "supplier_group"

    def party_queryset(self):
        return suppliers_for(self.request.user, Supplier.objects.order_by("name"))

    def group_choices(self):
        return [(g, g) for g in Supplier.objects
                .exclude(supplier_group__isnull=True).exclude(supplier_group="")
                .values_list("supplier_group", flat=True).distinct().order_by("supplier_group")]


def _choices(pairs):
    return [{"value": str(value), "label": label} for value, label in pairs]


class CustomerReceiptReportView(ReportView):
    """GET /reports/customer-receipt — Sales > Reports > Customer Receipt Report.

    The web page's own rows, filters and totals; a receipt's proof files ride
    along as ``_files`` so the phone can open them.
    """

    tab_code = "customer_receipt_report"

    def get(self, request):
        data = customer_receipt_data(request.user, request.query_params)

        def day(value):
            return value.strftime("%d-%m-%Y") if value else ""

        def moment(value):
            if not value:
                return ""
            return formats.date_format(timezone.localtime(value), "d-m-Y h:i A")

        rows = []
        for r in data["rows"]:
            account = r["account"]
            row = {
                "customer": r["party_name"],
                "date": day(r["date"]),
                "receipt_no": r["receipt_no"],
                "amount": indian_currency(r["amount"]),
                "source": r["source"],
                "mode": r["mode"],
                "payment_method": f"{account.code} - {account.description}" if account else "",
                "balance": f"{indian_currency(r['balance'])} {r['balance_cr_dr']}",
                "dc_no": r["dc_no"],
                "location": r["location"],
                "remarks": r["remarks"],
                "added_by": r["added_by"],
                "added_time": moment(r["added_time"]),
            }
            row = {key: value for key, value in row.items() if value not in ("", None)}
            if r["attachments"]:
                row["_files"] = [{"name": a["caption"] or a["name"], "url": a["url"]}
                                 for a in r["attachments"]]
            rows.append(row)

        def select(name, label, options, value, **extra):
            return {"name": name, "label": label, "type": "select", "value": value,
                    "options": _choices(options), **extra}

        return Response({
            "generated": str(timezone.localdate()),
            "formatted": True,
            "labels": {"receipt_no": "Receipt No.", "dc_no": "DC No.",
                       "payment_method": "Payment Method"},
            "filters": [
                {"name": "from_date", "label": "From Date", "type": "date",
                 "value": data["from_date"]},
                {"name": "to_date", "label": "To Date", "type": "date",
                 "value": data["to_date"]},
                select("customer", "Customer", [(c.id, c.name) for c in data["customers"]],
                       data["customer"]),
                select("source", "Source",
                       [("sales", "Sales Receipt"), ("bird_sale", "Bird Sale Receipt"),
                        ("chick_sale", "Chick Sale Receipt")],
                       data["source"]),
                select("customer_group", "Group",
                       [(g["id"], g["name"]) for g in data["customer_groups"]],
                       data["group"], more=True),
                select("mode", "Mode", data["modes"], data["mode"], more=True),
                select("account", "Payment Method",
                       [(a.id, f"{a.code} - {a.description}") for a in data["accounts"]],
                       data["account"], more=True),
                select("location", "Location", [(w.id, w.name) for w in data["locations"]],
                       data["location"], more=True),
                select("added_by", "Added Employee",
                       [(u.id, u.get_full_name() or u.username) for u in data["added_by_users"]],
                       data["added_by"], more=True),
            ],
            "totals": {
                "Total Receipts": data["total_count"],
                "Total Amount": indian_currency(data["total_amount"]),
                "Bank / Transfer": indian_currency(data["bank_amount"]),
                "Cash Receipts": indian_currency(data["cash_amount"]),
                "Avg Receipt Amount": indian_currency(data["avg_amount"]),
            },
            "rows": rows,
        })


class FarmerLedgerReportView(ReportView):
    """GET /reports/farmer-ledger — one farmer's running account, month by month."""

    tab_code = "farmer_ledger_report"

    def get(self, request):
        farmer_id = (request.query_params.get("farmer") or "").strip()
        from_date = (request.query_params.get("from_date") or "").strip()
        to_date = (request.query_params.get("to_date") or "").strip()
        farmers = _visible_farmers(request.user)
        # An id outside the user's farms resolves to nobody, as on the web page.
        farmer = farmers.filter(id=farmer_id).first() if farmer_id.isdigit() else None

        body = {
            "generated": str(timezone.localdate()),
            "formatted": True,
            "labels": {"detail": "Detail", "balance": "Balance"},
            "filters": [
                {"name": "farmer", "label": "Farmer", "type": "select",
                 "value": str(farmer.id) if farmer else "", "placeholder": "Choose",
                 "options": _choices((f.id, f.farmer_name) for f in farmers)},
                {"name": "from_date", "label": "From", "type": "date", "value": from_date},
                {"name": "to_date", "label": "To", "type": "date", "value": to_date},
            ],
            "totals": {},
            "rows": [],
            "empty": "Choose a farmer to see their account.",
        }
        if farmer is None:
            return Response(body)

        data = _ledger(request.user, farmer,
                       date_from_query(from_date), date_from_query(to_date))
        rows = []
        for group in data["groups"]:
            rows.append({"entry": f"{group['label']} — month total",
                         "debit": indian_currency(group["debit"]),
                         "credit": indian_currency(group["credit"])})
            for r in group["rows"]:
                row = {
                    "entry": r["particulars"],
                    "date": r["date"].strftime("%d-%m-%Y") if r["date"] else "",
                    "voucher": r["voucher"],
                    "farm": r["farm"],
                    "debit": indian_currency(r["debit"]) if r["debit"] else "",
                    "credit": indian_currency(r["credit"]) if r["credit"] else "",
                    "balance": indian_currency(r["balance"]),
                    "detail": r["detail"],
                }
                rows.append({k: v for k, v in row.items() if v not in ("", None)})
        totals = data["totals"]
        body.update({
            "totals": {
                "Opening": indian_currency(data["opening"]),
                f"Growing charges ({totals['settlements']})": indian_currency(totals["credit"]),
                f"Paid ({totals['payments']})": indian_currency(totals["debit"]),
                "Still owed": indian_currency(data["closing"]),
            },
            "rows": rows,
            "empty": "Nothing on this account in that date range.",
        })
        return Response(body)


class FarmerReconciliationReportView(ReportView):
    """GET /reports/farmer-reconciliation — records beside the posted accounts."""

    tab_code = "farmer_reconciliation_report"

    def get(self, request):
        data = _reconciliation(request.user, request.query_params)
        rows = []
        for r in data["rows"]:
            ledger = r["ledger"]
            difference = r["difference"]
            rows.append({
                "farmer": r["farmer"].farmer_name,
                "status": f"Out by {indian_currency(difference)}" if difference else "Agrees",
                "from_the_records": indian_currency(r["operational"]),
                "on_the_accounts": indian_currency(r["posted"]),
                "settlements": str(r["settlements"]),
                "payments": str(r["payments"]),
                "ledger_account": f"{ledger.code} — {ledger.description}" if ledger else "no ledger",
            })
        totals = data["totals"]
        return Response({
            "generated": str(timezone.localdate()),
            "formatted": True,
            "note": (
                "While posting is switched off, every balance shows as a difference: the "
                "records are right and the accounts are simply empty."
                if data["payable"] else
                "Farmer Payable is not in the chart of accounts, so there is nothing to "
                "reconcile against. Ask your administrator."
            ),
            "filters": [
                {"name": "as_on", "label": "As on", "type": "date", "value": data["as_on"]},
                {"name": "only_diff", "label": "Show", "type": "select",
                 "value": "1" if data["only_diff"] else "",
                 "options": [{"value": "1", "label": "Only rows that disagree"}]},
            ],
            "totals": {
                "From the records": indian_currency(totals["operational"]),
                "On the accounts": indian_currency(totals["posted"]),
                "Difference": indian_currency(totals["difference"]),
                "Farmers out": data["out_by"],
            },
            "rows": rows,
            "empty": "Every farmer agrees." if data["only_diff"] else "No farmers to reconcile.",
        })


def _select(name, label, options, value, **extra):
    return {"name": name, "label": label, "type": "select", "value": value,
            "options": _choices(options), **extra}


def _day(value):
    """A date or ISO date string as the web prints it."""
    if not value:
        return ""
    if isinstance(value, str):
        value = date.fromisoformat(value)
    return value.strftime("%d-%m-%Y")


def _month(value):
    """"2026-12" as "December 2026"."""
    return date.fromisoformat(f"{value}-01").strftime("%B %Y")


def _filled(row):
    return {key: value for key, value in row.items() if value not in ("", None)}


def _this_month(params):
    """The page's own opening range: the first of this month to today."""
    get = {key: params.get(key) for key in params}
    if not get.get("from") and not get.get("to"):
        today = timezone.localdate()
        get["from"], get["to"] = today.replace(day=1).isoformat(), today.isoformat()
    return get


def _range_filters(get):
    return [
        {"name": "from", "label": "Date From", "type": "date", "value": get.get("from") or ""},
        {"name": "to", "label": "Date To", "type": "date", "value": get.get("to") or ""},
    ]


class TransferChargesReportView(ReportView):
    """GET /reports/transfer-charges — posted charges: the register or a breakdown."""

    tab_code = "transfer_charges_report"
    BREAKDOWNS = {
        "monthly_trend": "By month",
        "by_charge_type": "By charge type",
        "by_farm": "By farm",
        "by_vehicle": "By vehicle",
        "by_branch": "By branch",
    }

    def get(self, request):
        params = request.query_params
        data = transfer_charges_data(request.user, params)
        view = params.get("view") if params.get("view") in self.BREAKDOWNS else ""
        if view:
            rows = [{"name": _month(r["month"]) if view == "monthly_trend" else r["name"],
                     "amount": indian_currency(r["amount"])} for r in data[view]]
        else:
            rows = [_filled({
                "transfer_no": r["dc_no"] or "—",
                "date": _day(r["date"]),
                "total_charges": indian_currency(r["total_charges"]),
                "from": r["from_location"],
                "to_farm": r["to_farms"],
                "vehicle": r["vehicle_no"],
                "transport": indian_currency(r["transport"]),
                "loading": indian_currency(r["loading"]),
                "unloading": indian_currency(r["unloading"]),
                "other": indian_currency(r["other"]),
            }) for r in reversed(data["detail"])]

        def value(name):
            return params.get(name) or ""

        kpis = data["kpis"]
        return Response({
            "generated": str(timezone.localdate()),
            "formatted": True,
            "labels": {"transfer_no": "Transfer No."},
            "filters": [
                {"name": "from_date", "label": "Date From", "type": "date", "value": value("from_date")},
                {"name": "to_date", "label": "Date To", "type": "date", "value": value("to_date")},
                _select("view", "Show", self.BREAKDOWNS.items(), view, placeholder="Register"),
                {"name": "transfer_no", "label": "Transfer No.", "type": "search",
                 "value": value("transfer_no"), "placeholder": "Transfer No."},
                _select("branch", "Branch",
                        [(b.id, b.branch_name) for b in branches_for(
                            request.user, Branch.objects.order_by("branch_name"))],
                        value("branch"), more=True),
                _select("farm", "Destination Farm",
                        [(f.id, f.farm_name) for f in farms_for(
                            request.user, BroilerFarm.objects.order_by("farm_name"))],
                        value("farm"), more=True),
                _select("charge_type", "Charge Type",
                        [(c["id"], c["name"]) for c in _charge_type_options()],
                        value("charge_type"), more=True),
                _select("charge_scope", "Charge Scope",
                        [("Common", "Common / Fixed"), ("Farm-wise", "Farm-wise")],
                        value("charge_scope"), more=True),
                {"name": "vehicle", "label": "Vehicle No.", "type": "search",
                 "value": value("vehicle"), "placeholder": "Vehicle No.", "more": True},
            ],
            "totals": {
                "Total Transfer Charges": indian_currency(kpis["total_charges"]),
                "Transport": indian_currency(kpis["transport"]),
                "Loading": indian_currency(kpis["loading"]),
                "Unloading": indian_currency(kpis["unloading"]),
                "Other": indian_currency(kpis["other"]),
            },
            "rows": rows,
            "empty": "No posted transfer charges match these filters.",
        })


class PettyExpenseReportView(ReportView):
    """GET /reports/petty-expense — the page's register, or its summary one way."""

    tab_code = "petty_expense_report"

    def get(self, request):
        get = _this_month(request.query_params)
        view = "summary" if get.get("view") == "summary" else ""
        group_by = get.get("group_by") or "category"
        data = petty_expense.report(petty_api._report_expenses(request, get), group_by=group_by)

        if view:
            summary = data["main"]
            rows = [{
                "group": _month(r["label"]) if summary["group_by"] == "month" else r["label"],
                "amount": indian_currency(r["amount"]),
                "share": f"{r['share']}%",
                "expenses": str(r["expenses"]),
                "lines": str(r["lines"]),
            } for r in summary["rows"]]
        else:
            rows = []
            for r in data["rows"]:
                row = _filled({
                    "paid_to": r["paid_to"] or r["expense_no"] or "—",
                    "date": _day(r["date"]),
                    "amount": indian_currency(r["amount"]),
                    "status": r["status"],
                    "expense_no": r["expense_no"],
                    "category": r["category"],
                    "sub_category": r["sub_category"],
                    "description": r["description"],
                    "branch": r["branch"],
                    "farm": r["farm"],
                    "shed": r["shed"],
                    "batch": r["batch"],
                    "mode": r["mode"],
                    "paid_from": r["paid_from"],
                    "box_balance": (indian_currency(r["balance"])
                                    if r["balance"] is not None else ""),
                    "voucher_no": r["voucher_no"],
                    "narration": r["narration"],
                })
                if r["bills"]:
                    row["_files"] = [{"name": b["name"], "url": b["url"]} for b in r["bills"]]
                rows.append(row)

        masters = petty_api._masters(request.user)
        branch = str(get.get("branch") or "")
        farm = str(get.get("farm") or "")

        def value(name):
            return get.get(name) or ""

        filters = _range_filters(get) + [
            _select("view", "Show", [("summary", "Summary")], view, placeholder="Entries"),
        ]
        if view:
            filters.append(_select(
                "group_by", "Group by",
                [(k, v) for k, v in petty_expense.SUMMARY_GROUPS.items() if k != "category"],
                "" if group_by == "category" else group_by, placeholder="Category"))
        filters += [
            _select("branch", "Branch",
                    [(b["id"], b["branch_name"]) for b in masters["branches"]], branch),
            _select("farm", "Farm / Location",
                    [(f["id"], f["farm_name"]) for f in masters["farms"]
                     if not branch or str(f["branch_id"]) == branch], farm),
            _select("shed", "Shed / Unit",
                    [(s["id"], s["label"]) for s in masters["sheds"]
                     if not farm or str(s["farm_id"]) == farm], value("shed"), more=True),
            _select("account", "Sub Category",
                    [(i["id"], i["name"]) for c in masters["categories"] for i in c["items"]],
                    value("account"), more=True),
            _select("centre", "Cost Centre",
                    [(c["id"], c["name"]) for c in masters["centres"]], value("centre"), more=True),
            _select("paid_from", "Paid From",
                    [(a["id"], a["label"]) for a in masters["paid_from"]],
                    value("paid_from"), more=True),
            _select("mode", "Payment Mode",
                    [(m["id"], m["name"]) for m in masters["modes"]], value("mode"), more=True),
            _select("status", "Status",
                    [(s, s) for s in ("Posted", "Draft", "Cancelled")], value("status"), more=True),
            {"name": "paid_to", "label": "Paid To", "type": "search", "value": value("paid_to"),
             "placeholder": "Paid To", "more": True},
        ]

        kpi = data["kpi"]
        return Response({
            "generated": str(timezone.localdate()),
            "formatted": True,
            "labels": {"expense_no": "Expense No.", "voucher_no": "Voucher",
                       "box_balance": "Box balance that day", "mode": "Payment Mode"},
            "filters": filters,
            "totals": {
                f"Total Expenses ({kpi['count']} posted)": indian_currency(kpi["total"]),
                f"Today ({kpi['today_count']})": indian_currency(kpi["today"]),
                f"Farm Wise ({kpi['farms']})": indian_currency(kpi["farm_total"]),
                "Petty Cash Balance": indian_currency(
                    round(sum(b["balance"] or 0 for b in kpi["boxes"]), 2)),
            },
            "rows": rows,
            "empty": "No petty expenses match these filters.",
        })


class PettyCashStatementReportView(ReportView):
    """GET /reports/petty-cash — one cash box: opening, movements, running balance."""

    tab_code = "petty_cash_statement"

    def get(self, request):
        get = _this_month(request.query_params)
        # Only the cash boxes the page offers: never a bank account by its number.
        boxes = petty_expense.paid_from_accounts(user=request.user)
        offered = {str(b["id"]): b for b in boxes}
        chosen = str(get.get("box") or (boxes[0]["id"] if boxes else ""))
        by_day = get.get("group") == "day"

        filters = [
            _select("box", "Cash box", [(b["id"], b["label"]) for b in boxes],
                    chosen if chosen in offered else "", placeholder="Choose"),
            _select("group", "Show", [("day", "One line per day")],
                    "day" if by_day else "", placeholder="Every entry"),
        ] + _range_filters(get)
        body = {
            "generated": str(timezone.localdate()),
            "formatted": True,
            "labels": {"voucher_no": "Voucher", "in": "In", "out": "Out"},
            "filters": filters,
            "totals": {},
            "rows": [],
            "empty": "Choose a cash box." if boxes else "No cash box has been set up.",
        }
        if chosen not in offered:
            return Response(body)

        box = BankCashMaster.objects.get(pk=chosen)
        movement = petty_expense.statement(
            box, date_from=date_from_query(get.get("from") or ""),
            date_to=date_from_query(get.get("to") or ""), by_day=by_day)
        body.update({
            "totals": {
                "Opening": indian_currency(movement["opening"]),
                "Received": indian_currency(movement["received"]),
                "Spent": indian_currency(movement["spent"]),
                "Closing": indian_currency(movement["closing"]),
            },
            "rows": [_filled({
                "particulars": r["particulars"] or r["voucher_no"] or "—",
                "date": _day(r["date"]),
                "in": indian_currency(r["debit"]) if r["debit"] else "",
                "out": indian_currency(r["credit"]) if r["credit"] else "",
                "balance": indian_currency(r["balance"]),
                "voucher_no": r["voucher_no"],
            }) for r in movement["rows"]],
            "empty": "No movement in this box in that date range.",
        })
        return Response(body)


class DailyAttendanceReportView(ReportView):
    """GET /reports/daily-attendance — everyone's attendance for one date."""

    tab_code = "daily_attendance"

    def get(self, request):
        data, filters, options, on_date = _attendance_rows(request.query_params)
        rows = [_filled({
            "employee": r["employee"].full_name,
            "status": r["status"] or "Not marked",
            "code": r["emp_code"],
            "check_in": r["check_in"].strftime("%I:%M %p") if r["check_in"] else "",
            "check_out": r["check_out"].strftime("%I:%M %p") if r["check_out"] else "",
            "working_hours": r["working_hours"] if r["working_hours"] != "00:00" else "",
            "designation": r["designation"],
            "department": r["department"],
            "shift": r["shift"].name if r["shift"] else "",
            "source": r["source"],
            "remarks": r["remarks"],
        }) for r in data]
        kpi = _attendance_kpis(data)
        return Response({
            "generated": str(timezone.localdate()),
            "formatted": True,
            "filters": [
                {"name": "date", "label": "Date", "type": "date", "value": filters["date"]},
                _select("department", "Department",
                        [(d.id, d.name) for d in options["departments"]], filters["department"]),
                _select("branch", "Branch", [(w.id, w.name) for w in options["branches"]],
                        filters["branch"]),
                _select("shift", "Shift", [(s.id, s.name) for s in options["shifts"]],
                        filters["shift"]),
            ],
            "totals": {
                "Employees": kpi["total"],
                "Present": kpi["present"],
                "Absent": kpi["absent"],
                "On Leave": kpi["on_leave"],
                "Half Day": kpi["half_day"],
                "Overtime": kpi["ot"],
            },
            "rows": rows,
            "empty": "No employees match these filters.",
        })


class TeamAttendanceReportView(ReportView):
    """GET /reports/team-attendance — today, for the viewer's own branch."""

    tab_code = "team_attendance"

    def get(self, request):
        data = team_attendance_data(request.user)
        body = {
            "generated": str(timezone.localdate()),
            "formatted": True,
            "filters": [],
            "totals": {},
            "rows": [],
        }
        if data is None:
            body["empty"] = ("Your login is not linked to an employee with a branch, "
                             "so there is no team to show. Ask HR.")
            return Response(body)

        rows = [_filled({
            "employee": f"{r['employee'].full_name}{' (you)' if r['is_me'] else ''}",
            "status": r["status"],
            "check_in": r["check_in_display"].replace("-", ""),
            "check_out": r["check_out_display"] if r["check_out_display"] != "-" else "",
            "hours": r["hours_display"] if r["hours_display"] != "-" else "",
            "designation": r["employee"].designation.title if r["employee"].designation_id else "",
            "waiting_approval": r["pending_reason"] if r["approval_pending"] else "",
        }) for r in data["rows"]]
        absent = sum(1 for r in data["rows"] if r["status"] == "Absent")
        body.update({
            "note": f"{data['branch_name']} — today.",
            "totals": {"Team": len(rows), "Checked in": len(rows) - absent, "Absent": absent},
            "rows": rows,
            "empty": "Nobody is listed in this branch.",
        })
        return Response(body)


def _month_filters(year, month):
    today = timezone.localdate()
    return [
        _select("month", "Month",
                [(i, date(2000, i, 1).strftime("%B")) for i in range(1, 13)],
                str(month), placeholder="This month"),
        _select("year", "Year",
                [(y, str(y)) for y in range(today.year - 5, today.year + 1)],
                str(year), placeholder="This year"),
    ]


def _staff_filters(params):
    """The employee pickers every HR register's web filter bar offers."""
    def value(name):
        return params.get(name) or ""

    return [
        _select("department", "Department",
                [(d.id, d.name) for d in
                 Department.objects.filter(is_active=True).order_by("name")],
                value("department")),
        _select("employee", "Employee",
                [(e.id, e.full_name) for e in
                 Employee.objects.exclude(relieve=True).order_by("full_name")],
                value("employee")),
        _select("designation", "Designation",
                [(d.id, d.title) for d in Designation.objects.order_by("title")],
                value("designation"), more=True),
        _select("warehouse", "Warehouse",
                [(w.id, w.name) for w in Warehouse.objects.order_by("name")],
                value("warehouse"), more=True),
        _select("include_relieved", "Relieved staff", [("1", "Include relieved")],
                value("include_relieved"), placeholder="Leave out", more=True),
    ]


class AttendanceRegisterReportView(ReportView):
    """GET /reports/attendance-register — a month, one card per employee.

    The web page is an employee-by-day grid, which cannot be read on a phone, so
    each card names the days against each mark instead.
    """

    tab_code = "hr_attendance_report"
    MARKS = (("P", "present_on"), ("H", "half_day_on"), ("F", "first_half_on"),
             ("S", "second_half_on"), ("A", "absent_on"), ("L", "leave_on"))

    def get(self, request):
        params = request.query_params
        year, month = _month_of(params)
        days, data = hr_reports.attendance_register(year, month, list(_employees_for(params)))

        rows = []
        for r in data:
            row = {
                "employee": r["employee"].full_name,
                "present_days": f"{float(r['present_days']):g}",
                "leave_days": f"{float(r['leave_days']):g}",
                "worked_hours": f"{r['worked_hours']:g}",
                "ot_hours": f"{r['ot_hours']:g}",
            }
            for mark, key in self.MARKS:
                row[key] = ", ".join(str(slot["day"]) for slot, cell in zip(days, r["cells"])
                                     if cell["code"] == mark)
            rows.append(_filled(row))

        today = timezone.localdate()
        return Response({
            "generated": str(today),
            "formatted": True,
            "labels": {"ot_hours": "Overtime Hours"},
            "filters": _month_filters(year, month) + _staff_filters(params),
            "totals": {
                "Employees": len(rows),
                "Present days": f"{float(sum(r['present_days'] for r in data)):g}",
                "Leave days": f"{float(sum(r['leave_days'] for r in data)):g}",
                "Worked hours": f"{round(sum(r['worked_hours'] for r in data), 1):g}",
                "Overtime hours": f"{round(sum(r['ot_hours'] for r in data), 1):g}",
            },
            "note": f"{date(year, month, 1):%B %Y}. Day numbers are listed against each mark.",
            "rows": rows,
            "empty": "No employees match these filters.",
        })


class LeaveRegisterReportView(ReportView):
    """GET /reports/leave-register — HR > Reports > Leave Register.

    The web page's rows and filters, opening on this calendar year as it does.
    Narrowed to one person, it also states their balances.
    """

    tab_code = "hr_leave_report"

    def get(self, request):
        params = request.query_params
        today = timezone.localdate()
        from_raw = (params.get("from_date") or "").strip()
        to_raw = (params.get("to_date") or "").strip()
        if not from_raw and not to_raw:
            from_raw = date(today.year, 1, 1).isoformat()
            to_raw = date(today.year, 12, 31).isoformat()
        from_date, to_date = date_from_query(from_raw), date_from_query(to_raw)
        status = (params.get("status") or "").strip()

        employees = list(_employees_for(params))
        data = hr_reports.leave_register(from_date, to_date, employees, status=status)
        rows = [_filled({
            "employee": r["employee"].full_name,
            "status": r["status"],
            "code": f"#{r['employee'].employee_id}",
            "leave_type": r["category"],
            "duration": r["duration"],
            "days": str(r["day_count"]),
            "paid": "Paid" if r["counts_paid"] else "Unpaid",
            "dates": ", ".join(d.strftime("%d %b") for d in r["dates"]),
            "reason": r["reason"],
        }) for r in data]

        note = ""
        if len(employees) == 1:
            year = (to_date or today).year
            lines = [f"{b['name']}: {float(b['entitled']):g} entitled, {float(b['taken']):g} taken, "
                     f"{float(b['balance']):g} left"
                     for b in leave_balance(employees[0], year)]
            if lines:
                note = "\n".join([f"{employees[0].full_name} — balance for {year}"] + lines)

        return Response({
            "generated": str(today),
            "formatted": True,
            "filters": [
                {"name": "from_date", "label": "Date From", "type": "date", "value": from_raw},
                {"name": "to_date", "label": "Date To", "type": "date", "value": to_raw},
                _select("status", "Status",
                        [(s, s) for s in ("Approved", "Pending", "Rejected")], status),
            ] + _staff_filters(params),
            "totals": {"Requests": len(rows), "Days": sum(r["day_count"] for r in data)},
            "note": note,
            "rows": rows,
            "empty": "No leave requests match these filters.",
        })


class PayrollRegisterReportView(ReportView):
    """GET /reports/payroll-register — HR > Reports > Payroll Register."""

    tab_code = "hr_payroll_report"

    def get(self, request):
        params = request.query_params
        year, month = _month_of(params)
        data = hr_reports.payroll_register(year, month, list(_employees_for(params)))
        totals = hr_reports.sum_rows(data, "days", "gross", "payable", "deductions",
                                     "net", "recovered")
        rows = [_filled({
            "employee": r["employee"].full_name,
            "net_pay": indian_currency(r["net"]),
            "code": f"#{r['employee'].employee_id}",
            "days_worked": str(r["days"]),
            "gross": indian_currency(r["gross"]),
            "payable": indian_currency(r["payable"]),
            "deductions": indian_currency(r["deductions"]),
            "advance_recovery": ", ".join(
                f"{x['advance_no']} — ₹{indian_currency(x['amount'])}" for x in r["recoveries"]),
        }) for r in data]
        month_name = date(year, month, 1).strftime("%B %Y")
        note = (f"{month_name} is locked — these figures are final."
                if PayrollPeriod.is_locked(year, month) else f"{month_name}.")
        return Response({
            "generated": str(timezone.localdate()),
            "formatted": True,
            "filters": _month_filters(year, month) + _staff_filters(params),
            "totals": {
                "Employees": len(rows),
                "Days worked": f"{totals['days']:g}",
                "Gross": indian_currency(totals["gross"]),
                "Payable": indian_currency(totals["payable"]),
                "Deductions": indian_currency(totals["deductions"]),
                "Advance recovered": indian_currency(totals["recovered"]),
                "Net Pay": indian_currency(totals["net"]),
            },
            "note": note,
            "rows": rows,
            "empty": "No payroll has been generated for this month.",
        })


class EmployeeMasterReportView(ReportView):
    """GET /reports/employee-master — HR > Reports > Employee Master."""

    tab_code = "hr_employee_report"

    def get(self, request):
        params = request.query_params
        employees = list(_employees_for(params))
        rows = [_filled({
            "employee": e.full_name or f"#{e.employee_id}",
            "status": "Relieved" if e.relieve else "Active",
            "code": f"#{e.employee_id}",
            "designation": e.designation.title if e.designation_id else "",
            "department": e.department.name if e.department_id else "",
            "shift": e.shift.name if e.shift_id else "",
            "branch": e.warehouse.name if e.warehouse_id else "",
            "date_of_joining": _day(e.date_of_joining),
            "salary": indian_currency(e.salary) if e.salary is not None else "",
            "salary_type": e.salary_type,
        }) for e in employees]
        relieved = sum(1 for e in employees if e.relieve)
        return Response({
            "generated": str(timezone.localdate()),
            "formatted": True,
            "filters": _staff_filters(params),
            "totals": {
                "Employees": len(rows),
                "Active": len(rows) - relieved,
                "Relieved": relieved,
                "Total salary": indian_currency(
                    sum((Decimal(str(e.salary or 0)) for e in employees), Decimal("0"))),
            },
            "rows": rows,
            "empty": "No employees match these filters.",
        })


class LiveFlockReportView(ReportView):
    """GET /reports/live-flock — one row per open batch with running aggregates."""

    tab_code = "live_flock_summary_report"

    def get(self, request):
        today = timezone.localdate()
        # Select only the columns we need (avoids depending on every model column
        # being migrated locally, e.g. a newly-added FK not yet migrated).
        batches = self.scoped(BroilerBatch.objects.all()).filter(is_closed=False).values(
            "id", "batch_name", "lot_no", "start_date",
            "broiler_farm__farm_name", "broiler_farm__farm_code",
        )

        rows = []
        for b in batches:
            bid = b["id"]
            agg = DailyEntry.objects.filter(batch_id=bid).aggregate(
                mort=Sum("mortality"),
                culls=Sum("culls"),
                f1=Sum("feed_1_qty"),
                f2=Sum("feed_2_qty"),
                n=Count("id"),
            )
            latest = (
                DailyEntry.objects.filter(batch_id=bid)
                .order_by("-date", "-id")
                .values_list("avg_weight_gms", flat=True)
                .first()
            )
            start = b["start_date"]
            rows.append({
                "batch": b["batch_name"] or f"Batch #{bid}",
                "farm": b["broiler_farm__farm_name"] or b["broiler_farm__farm_code"] or "—",
                "age_days": (today - start).days if start else None,
                "entries": agg["n"] or 0,
                "mortality": int(agg["mort"] or 0),
                "culls": int(agg["culls"] or 0),
                "feed_qty": round(float((agg["f1"] or 0) + (agg["f2"] or 0)), 2),
                "avg_weight_g": round(float(latest), 1) if latest is not None else None,
            })

        totals = {
            "Open batches": len(rows),
            "Mortality": sum(r["mortality"] for r in rows),
            "Culls": sum(r["culls"] for r in rows),
        }
        return Response({"generated": str(today), "totals": totals, "rows": rows})


class HatchPerformanceReportView(ReportView):
    """GET /reports/hatch-performance — recent hatches with egg→chick yield."""

    tab_code = "hatchery_report"

    def get(self, request):
        qs = (
            self.scoped(HatchEntry.objects.all()).order_by("-hatch_date", "-id")
            .values("transaction_no", "hatch_date", "eggs_total", "chicks_total")[:100]
        )
        rows = []
        total_eggs = 0.0
        total_chicks = 0.0
        for e in qs:
            eggs = float(e["eggs_total"] or 0)
            chicks = float(e["chicks_total"] or 0)
            total_eggs += eggs
            total_chicks += chicks
            rows.append({
                "hatch": e["transaction_no"] or "—",
                "hatch_date": str(e["hatch_date"]) if e["hatch_date"] else "",
                "eggs": int(eggs),
                "chicks": int(chicks),
                "hatch_pct": round(chicks / eggs * 100, 1) if eggs else None,
            })

        totals = {
            "Hatches": len(rows),
            "Eggs": int(total_eggs),
            "Chicks": int(total_chicks),
            "Hatch %": round(total_chicks / total_eggs * 100, 1) if total_eggs else 0,
        }
        return Response({"generated": str(timezone.localdate()), "totals": totals, "rows": rows})


class MortalityTrendReportView(ReportView):
    """GET /reports/mortality-trend — daily mortality/culls across all batches (30d)."""

    tab_code = "day_record_report"

    def get(self, request):
        today = timezone.localdate()
        start = today - timedelta(days=29)
        agg = (
            self.scoped(DailyEntry.objects.all()).filter(date__gte=start)
            .values("date")
            .annotate(m=Sum("mortality"), c=Sum("culls"), n=Count("id"))
            .order_by("-date")
        )
        rows = [
            {
                "date": str(r["date"]),
                "mortality": int(r["m"] or 0),
                "culls": int(r["c"] or 0),
                "entries": r["n"],
            }
            for r in agg
        ]
        totals = {
            "Days": len(rows),
            "Mortality": sum(r["mortality"] for r in rows),
            "Culls": sum(r["culls"] for r in rows),
        }
        return Response({"generated": str(today), "totals": totals, "rows": rows})


class EggIntakeReportView(ReportView):
    """GET /reports/egg-intake — recent egg purchases with received quantity."""

    tab_code = "egg_purchase_report"

    def get(self, request):
        purchases = list(
            self.scoped(EggPurchase.objects.all()).order_by("-date", "-id")
            .values("id", "transaction_no", "date", "supplier__name")[:100]
        )
        rows = []
        total_recv = 0.0
        for p in purchases:
            it = EggPurchaseItem.objects.filter(egg_purchase_id=p["id"]).aggregate(
                recv=Sum("rcv_qty"), boxes=Sum("no_of_boxes"), amt=Sum("total_amount")
            )
            recv = float(it["recv"] or 0)
            total_recv += recv
            rows.append({
                "purchase": p["transaction_no"] or f"#{p['id']}",
                "date": str(p["date"]) if p["date"] else "",
                "supplier": p["supplier__name"] or "—",
                "received": int(recv),
                "boxes": int(float(it["boxes"] or 0)),
                "amount": round(float(it["amt"] or 0), 2),
            })
        totals = {"Purchases": len(rows), "Eggs received": int(total_recv)}
        return Response({"generated": str(timezone.localdate()), "totals": totals, "rows": rows})


# --------------------------------------------------------------------------- #
# Broiler — mobile snapshots of the web Reports tab (recent rows + totals).    #
# --------------------------------------------------------------------------- #
class BatchSummaryReportView(ReportView):
    """GET /reports/batch-summary — every batch (open + closed) with running
    mortality/culls/feed and latest body weight (web: Batch History Report)."""

    tab_code = "broiler_batch_report"

    def get(self, request):
        today = timezone.localdate()
        batches = list(
            self.scoped(BroilerBatch.objects.all()).order_by("-start_date", "-id").values(
                "id", "batch_name", "start_date", "is_closed",
                "broiler_farm__farm_name", "broiler_farm__farm_code",
            )[:100]
        )
        rows = []
        for b in batches:
            agg = DailyEntry.objects.filter(batch_id=b["id"]).aggregate(
                mort=Sum("mortality"), culls=Sum("culls"),
                f1=Sum("feed_1_qty"), f2=Sum("feed_2_qty"),
            )
            latest = (
                DailyEntry.objects.filter(batch_id=b["id"])
                .order_by("-date", "-id").values_list("avg_weight_gms", flat=True).first()
            )
            start = b["start_date"]
            rows.append({
                "batch": b["batch_name"] or f"Batch #{b['id']}",
                "farm": b["broiler_farm__farm_name"] or b["broiler_farm__farm_code"] or "—",
                "status": "Closed" if b["is_closed"] else "Open",
                "age_days": (today - start).days if start and not b["is_closed"] else None,
                "mortality": _i(agg["mort"]),
                "culls": _i(agg["culls"]),
                "feed_qty": _f((agg["f1"] or 0) + (agg["f2"] or 0)),
                "avg_weight_g": round(float(latest), 1) if latest is not None else None,
            })
        totals = {
            "Batches": len(rows),
            "Open": sum(1 for r in rows if r["status"] == "Open"),
            "Mortality": sum(r["mortality"] for r in rows),
        }
        return Response({"generated": str(today), "totals": totals, "rows": rows})


class ChicksPlacementReportView(ReportView):
    """GET /reports/chicks-placement — chick placements (warehouse→farm stock
    transfers of a chicks-category item) with ordered/received/loss + amount."""

    tab_code = "chicks_placement_report"

    def get(self, request):
        qs = (
            self.scoped(StockTransfer.objects.all())
            .filter(to_location_type="farm", item__category__name__icontains="chick")
            .select_related("to_farm", "to_batch", "source_hatchery", "source_supplier")
            .order_by("-date", "-id")[:100]
        )
        rows, t_ord, t_recv, t_mort = [], 0, 0, 0
        for t in qs:
            ordered = _i(t.chicks_ordered)
            received = _i(t.quantity)
            mortality = _i(t.transit_mortality)
            t_ord += ordered
            t_recv += received
            t_mort += mortality
            rows.append({
                "placement": t.trnum or f"#{t.id}",
                "date": str(t.date) if t.date else "",
                "farm": t.to_farm.farm_name if t.to_farm_id else "—",
                "batch": t.to_batch.batch_name if t.to_batch_id else "—",
                "hatchery": t.source_name or "—",
                "ordered": ordered,
                "received": received,
                "transit_mortality": mortality,
                "culls": _i(t.culls),
                "amount": _f(_f(t.quantity) * _f(t.rate)),
            })
        totals = {"Placements": len(rows), "Ordered": t_ord, "Received": t_recv, "Transit mortality": t_mort}
        return Response({"generated": str(timezone.localdate()), "totals": totals, "rows": rows})


class FeedDispatchReportView(ReportView):
    """GET /reports/feed-dispatch — recent feed-item stock movements (dispatch/
    return) with bag quantity (web: Feed Dispatch & Stock Report, simplified)."""

    tab_code = "feed_dispatch_stock_report"

    def get(self, request):
        qs = (
            self.scoped(StockTransfer.objects.all())
            .filter(item__category__name__icontains="feed")
            .select_related("from_warehouse", "to_farm", "to_warehouse", "item")
            .order_by("-date", "-id")[:100]
        )
        rows, total_bags = [], 0.0
        for t in qs:
            bags = _f(t.quantity)
            total_bags += bags
            dest = (
                t.to_farm.farm_name if t.to_farm_id
                else t.to_warehouse.name if t.to_warehouse_id else "—"
            )
            rows.append({
                "transfer": t.trnum or f"#{t.id}",
                "date": str(t.date) if t.date else "",
                "item": (t.item.description or t.item.item_code) if t.item_id else "—",
                "from": t.from_warehouse.name if t.from_warehouse_id else "—",
                "to": dest,
                "bags": bags,
                "dc_no": t.dc_no or "",
            })
        totals = {"Movements": len(rows), "Total bags": round(total_bags, 2)}
        return Response({"generated": str(timezone.localdate()), "totals": totals, "rows": rows})


class DayRecordReportView(ReportView):
    """GET /reports/day-record — one row per daily entry on the most recent day
    that has entries: mortality/culls/feed consumed/body weight per farm+batch."""

    tab_code = "day_record_report"

    def get(self, request):
        sel_date = (
            self.scoped(DailyEntry.objects.all()).order_by("-date").values_list("date", flat=True).first()
            or timezone.localdate()
        )
        entries = list(
            self.scoped(DailyEntry.objects.all()).filter(date=sel_date).values(
                "farm__farm_name", "farm__farm_code", "batch__batch_name",
                "mortality", "culls", "feed_1_qty", "feed_2_qty", "avg_weight_gms",
            ).order_by("farm__farm_code")
        )
        rows = []
        for e in entries:
            rows.append({
                "farm": e["farm__farm_name"] or e["farm__farm_code"] or "—",
                "batch": e["batch__batch_name"] or "—",
                "mortality": _i(e["mortality"]),
                "culls": _i(e["culls"]),
                "feed_kg": _f((e["feed_1_qty"] or 0) + (e["feed_2_qty"] or 0)),
                "avg_weight_g": _f(e["avg_weight_gms"]) if e["avg_weight_gms"] is not None else None,
            })
        totals = {
            "Entries": len(rows),
            "Mortality": sum(r["mortality"] for r in rows),
            "Culls": sum(r["culls"] for r in rows),
            "Feed (kg)": round(sum(r["feed_kg"] for r in rows), 2),
        }
        return Response({"generated": str(sel_date), "totals": totals, "rows": rows})


class LiftingReportView(ReportView):
    """GET /reports/lifting — register of recent bird sales (liftings): party,
    birds, weight, rate and amount (web: Lifting Report, simplified)."""

    tab_code = "lifting_report"

    def get(self, request):
        qs = (
            self.scoped(BirdSale.objects.all()).select_related("customer", "farmer")
            .order_by("-date", "-id")[:100]
        )
        rows, t_birds, t_wt, t_amt = [], 0, 0.0, 0.0
        for s in qs:
            party = (
                s.customer.name if s.customer_id
                else s.farmer.farmer_name if s.farmer_id else "—"
            )
            birds = _i(s.birds)
            weight = _f(s.net_weight)
            amount = _f(s.amount)
            t_birds += birds
            t_wt += weight
            t_amt += amount
            rows.append({
                "sale_no": s.sale_no or f"#{s.id}",
                "date": str(s.date) if s.date else "",
                "party": party,
                "type": s.sale_type or "",
                "birds": birds,
                "weight": weight,
                "avg_weight": _f(s.avg_weight),
                "rate": _f(s.rate),
                "amount": amount,
            })
        totals = {
            "Liftings": len(rows),
            "Birds": t_birds,
            "Weight": round(t_wt, 2),
            "Amount": round(t_amt, 2),
        }
        return Response({"generated": str(timezone.localdate()), "totals": totals, "rows": rows})


# --------------------------------------------------------------------------- #
# Hatchery — mobile snapshots of the web Reports tab.                          #
# --------------------------------------------------------------------------- #
class IncubationReportView(ReportView):
    """GET /reports/incubation — grading → tray setting → hatch outcome, one row
    per tray setting (eggs set, saleable chicks, hatch %, net cost)."""

    tab_code = "incubation_report"

    def get(self, request):
        qs = (
            self.scoped(TraySetting.objects.all())
            .select_related("hatchery", "grading__supplier", "grading__item")
            .order_by("-setting_date", "-id")[:100]
        )
        rows, t_eggs, t_chicks = [], 0, 0
        for ts in qs:
            g = ts.grading
            try:
                he = ts.hatch_entry
            except HatchEntry.DoesNotExist:
                he = None
            eggs_set = _i(ts.total_eggs_set())
            saleable = _i(he.chicks_total) if he else 0
            t_eggs += eggs_set
            t_chicks += saleable
            rows.append({
                "setting_no": ts.setting_no or "—",
                "setting_date": str(ts.setting_date) if ts.setting_date else "",
                "hatchery": ts.hatchery.hatchery_name if ts.hatchery_id else "—",
                "supplier": g.supplier.name if g and g.supplier_id else "—",
                "eggs_set": eggs_set,
                "saleable_chicks": saleable,
                "hatch_pct": round(saleable / eggs_set * 100, 1) if eggs_set else None,
                "net_cost": _f(he.net_amount) if he else 0,
            })
        totals = {
            "Settings": len(rows),
            "Eggs set": t_eggs,
            "Saleable chicks": t_chicks,
            "Hatch %": round(t_chicks / t_eggs * 100, 1) if t_eggs else 0,
        }
        return Response({"generated": str(timezone.localdate()), "totals": totals, "rows": rows})


class DeliveryChallanReportView(ReportView):
    """GET /reports/delivery-challan — recent chick delivery challans with units,
    quantity, tax and amount."""

    tab_code = "delivery_challan_report"

    def get(self, request):
        qs = (
            self.scoped(DeliveryChallan.objects.all()).select_related("customer")
            .prefetch_related("items", "chick_sales")
            .order_by("-date", "-id")[:100]
        )
        rows, t_qty, t_amt = [], 0.0, 0.0
        for dc in qs:
            units = sum((float(r.units or 0) for r in dc.items.all()), 0.0)
            qty = _f(dc.total_quantity())
            amount = _f(dc.grand_total())
            t_qty += qty
            t_amt += amount
            rows.append({
                "challan_no": dc.challan_no or "—",
                "date": str(dc.date) if dc.date else "",
                "customer": dc.customer.name if dc.customer_id else "—",
                "vehicle": dc.vehicle_no or "",
                "units": round(units, 2),
                "quantity": qty,
                "tax": _f(dc.total_tax()),
                "amount": amount,
                "status": "Billed" if dc.chick_sales.all() else "Pending",
            })
        totals = {"Challans": len(rows), "Quantity": round(t_qty, 2), "Amount": round(t_amt, 2)}
        return Response({"generated": str(timezone.localdate()), "totals": totals, "rows": rows})


class ChickSaleReportView(ReportView):
    """GET /reports/chick-sale — chick sale invoices with quantities, rate,
    freight and final amount."""

    tab_code = "chick_sale_report"

    def get(self, request):
        qs = (
            self.scoped(ChickSale.objects.all()).select_related("customer")
            .prefetch_related("items")
            .order_by("-date", "-id")[:100]
        )
        rows, t_birds, t_amt = [], 0, 0.0
        for cs in qs:
            birds = _i(sum((r.sale_qty or 0) for r in cs.items.all()))
            final = _f(cs.final_amount)
            t_birds += birds
            t_amt += final
            rows.append({
                "bill_no": cs.bill_no or "—",
                "date": str(cs.date) if cs.date else "",
                "customer": cs.customer.name if cs.customer_id else "—",
                "birds": birds,
                "billed_qty": _f(cs.total_net_qty()),
                "avg_rate": _f(cs.avg_amount),
                "freight": _f(cs.freight_amount),
                "final_amount": final,
            })
        totals = {"Sales": len(rows), "Birds": t_birds, "Amount": round(t_amt, 2)}
        return Response({"generated": str(timezone.localdate()), "totals": totals, "rows": rows})
