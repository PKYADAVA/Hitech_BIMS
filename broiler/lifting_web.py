"""Ready Bird Lifting on the website: the register, the one-page transaction and the pink challan.

The page itself does its work through the same ``/api/v1/broiler/lifting-challans/`` endpoints the
phone uses, so there is one set of rules (posting, stock, reopening, audit) and two front ends.
These views only hand the page its masters and render what is printed.
"""
from __future__ import annotations

import json
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth.decorators import login_required
from django.db.models import Q
from django.http import Http404
from django.shortcuts import get_object_or_404, render
from django.utils import timezone

from .models import BroilerFarm, LiftingChallan
from .services import lifting as svc

#: Rows on one printed page of the challan. The pink form has sixty lines; a longer lifting
#: continues on further sheets rather than shrinking the type.
PRINT_ROWS_PER_PAGE = 60


def _scoped(user, qs):
    from .views import _scope_rows

    return _scope_rows(user, qs)


def _can(user, action):
    from user.access import user_can

    return user_can(user, "ready_bird_lifting_list", action)


@login_required
def lifting_list(request):
    """The register: every challan the user may see, newest first."""
    qs = _scoped(request.user, LiftingChallan.objects.select_related(
        "farm", "batch", "customer", "bird_sale"))
    from user.services.list_filters import apply_place_filters, place_filter_options

    status = (request.GET.get("status") or "").strip()
    text = (request.GET.get("q") or "").strip()
    from_date = (request.GET.get("from") or "").strip()
    to_date = (request.GET.get("to") or "").strip()
    # A register opened fresh shows the last 7 days, like the other lists, not one narrow day.
    if "from" not in request.GET and "to" not in request.GET:
        to_date = timezone.localdate().isoformat()
        from_date = (timezone.localdate() - timedelta(days=6)).isoformat()
    qs = apply_place_filters(request, qs, branch="farm__branch")
    if status:
        qs = qs.filter(status=status)
    if text:
        qs = qs.filter(Q(challan_no__icontains=text) | Q(vehicle__icontains=text)
                       | Q(farm__farm_name__icontains=text) | Q(customer__name__icontains=text))
    if from_date:
        qs = qs.filter(date__gte=from_date)
    if to_date:
        qs = qs.filter(date__lte=to_date)
    rows = list(qs.order_by("-date", "-id")[:500])
    return render(request, "lifting_list.html", {
        "rows": rows,
        "statuses": LiftingChallan.STATUS_CHOICES,
        "f": {"status": status, "q": text, "from": from_date, "to": to_date,
              "branch": (request.GET.get("branch") or "").strip()},
        **place_filter_options(request.user),
        "can_add": _can(request.user, "add"),
        "totals": {"birds": sum(r.total_birds for r in rows if r.status == "posted"),
                   "weight": sum((r.total_weight for r in rows if r.status == "posted"), Decimal("0"))},
    })


def _master_json(user):
    """The pick-lists of Section A, narrowed to what this user may work with."""
    from hr.models import Employee
    from sales.models import Customer

    from user.services.scoping import branches_for

    from .models import Branch
    from .views import customers_for, farms_for

    farms = farms_for(user, BroilerFarm.objects.select_related("branch", "farmer").order_by("farm_name"))
    customers = customers_for(user, Customer.objects.order_by("name"))
    return {
        "branches": [{"id": b.id, "name": b.branch_name}
                     for b in branches_for(user, Branch.objects.order_by("branch_name"))],
        "farms": [{"id": f.id, "name": f.farm_name, "code": getattr(f, "farm_code", "") or "",
                   "branch": f.branch_id, "branch_name": f.branch.branch_name if f.branch_id else "",
                   "farmer": f.farmer_id, "farmer_name": f.farmer.farmer_name if f.farmer_id else "",
                   "farmer_code": (f.farmer.farmer_code or "") if f.farmer_id else ""} for f in farms],
        "customers": [{"id": c.id, "name": c.name, "code": c.code or ""} for c in customers],
        "employees": [{"id": e.id, "name": e.full_name}
                      for e in Employee.objects.filter(relieve=False).order_by("full_name")],
    }


@login_required
def lifting_form(request, id=None):
    """The one-page transaction. ``id`` opens an existing challan; none starts a new one."""
    challan = None
    if id is not None:
        challan = get_object_or_404(_scoped(request.user, LiftingChallan.objects.all()), id=id)
    return render(request, "lifting_form.html", {
        "challan_id": challan.id if challan else None,
        "masters_json": json.dumps(_master_json(request.user)),
        "today": timezone.localdate().isoformat(),
        "checklist": [(k, label) for k, label in CHECKLIST_LABELS],
        "sig_parties": [("farmer", "Farmer"), ("buyer", "Buyer"), ("supervisor", "Lifting Supervisor")],
        "can_add": _can(request.user, "add"),
        "can_edit": _can(request.user, "edit"),
        "can_sale": _can_sale(request.user),
        "can_upload": _can(request.user, "upload"),
    })


def _can_sale(user):
    from user.access import user_can

    return user_can(user, "bird_sale_list", "add")


CHECKLIST_LABELS = [
    ("farm_batch", "Farm and batch verified"),
    ("buyer", "Buyer verified"),
    ("vehicle", "Vehicle verified"),
    ("weighment", "Weighment completed"),
    ("total_birds", "Total quantity verified"),
    ("total_weight", "Total weight verified"),
    ("signatures", "Required signatures obtained"),
]


def _stroke_paths(strokes, width=170, height=54):
    """A drawn signature (strokes in a 0..1 box) as SVG polyline points for the printed challan."""
    out = []
    for stroke in strokes or []:
        pts = " ".join("%.1f,%.1f" % (float(x) * width, float(y) * height) for x, y in stroke)
        if pts:
            out.append(pts)
    return out


def _challan_context(request, challan):
    from account.models import CompanyProfile

    company = CompanyProfile.objects.filter(is_default=True).first() or CompanyProfile.objects.first()
    rows = list(challan.weighments.order_by("serial"))
    pages = []
    for start in range(0, max(len(rows), 1), PRINT_ROWS_PER_PAGE):
        chunk = rows[start:start + PRINT_ROWS_PER_PAGE]
        lines = [{"w": w, "no": w.serial} for w in chunk]
        # The form always shows its sixty lines, filled or not.
        for n in range(len(lines), PRINT_ROWS_PER_PAGE):
            lines.append({"w": None, "no": start + n + 1})
        half = PRINT_ROWS_PER_PAGE // 2
        pages.append({"left": lines[:half], "right": lines[half:]})
    feed = []
    try:
        feed = svc.feed_balance(challan.farm_id, challan.date)
    except Exception:
        feed = []
    supervisor = (challan.lifting_supervisor.full_name if challan.lifting_supervisor_id
                  else challan.lifting_supervisor_other)
    return {
        "challan": challan, "company": company, "pages": pages, "page_count": len(pages),
        "supervisor": supervisor,
        "farmer": challan.farmer or challan.farm.farmer,
        "feed": feed,
        "feed_total": sum((Decimal(f["balance"]) for f in feed), Decimal("0")),
        "balance_birds": challan.birds_after,
        "sig_supervisor": _stroke_paths(challan.supervisor_signature),
        "sig_buyer": _stroke_paths(challan.buyer_signature),
        "sig_farmer": _stroke_paths(challan.farmer_signature),
        "paper": set(challan.paper_signatures or []),
        "printed_at": timezone.localtime(),
        "preview": challan.status != LiftingChallan.STATUS_POSTED,
    }


@login_required
def lifting_print(request, id):
    """The Ready Bird Delivery Challan, on the pink form. A draft prints marked as a preview."""
    challan = get_object_or_404(
        _scoped(request.user, LiftingChallan.objects.select_related(
            "farm__branch", "farm__farmer", "batch", "customer", "farmer", "lifting_supervisor")), id=id)
    if challan.status == LiftingChallan.STATUS_CANCELLED:
        raise Http404("This challan was cancelled.")
    return render(request, "lifting_print.html", _challan_context(request, challan))
