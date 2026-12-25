"""Broiler > Utilities > Farm Distance Finder — the page and its endpoints.

Farms come from the Farm Master through the same data-scope helpers the Route
Planner uses, so a login limited to one branch cannot measure to another's farm
by naming it. A farm with no pin is listed as such and never given one.

The finder writes one thing: a login's own saved pickup points. Multi-stop
rounds are the Route Planner's, which this page hands over to.
"""
from __future__ import annotations

import io
import json

from django.contrib.auth.decorators import login_required
from django.db import IntegrityError, transaction
from django.db.models import Count, Q
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.urls import reverse
from django.utils import timezone
from django.utils.dateparse import parse_datetime
from django.views.decorators.http import require_GET, require_POST

from broiler.models import (Branch, BroilerFarm, DailyEntryGeofenceSettings,
                            FarmPickupPoint)
from broiler.services import farm_distance, geocoding
from broiler.services.route_planner import farm_point
from broiler.services import routing_control
from broiler.services.routing import RoutingError, coverage_box, snap_note
from user.access import menu_view_tabs, user_can
from user.services.scoping import branches_for, farms_for

TAB = "farm_distance_finder"

#: ``?view=`` values the page can open on.
VIEWS = ("single", "compare", "matrix", "map", "location", "geofence", "converter")

MAX_COMPARE_FARMS = 500
MAX_MATRIX_FARMS = 100


class _Refused(Exception):
    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def _json_errors(view):
    """Every failure the person can act on comes back as a sentence."""
    def wrapped(request, *args, **kwargs):
        try:
            return view(request, *args, **kwargs)
        except _Refused as exc:
            return JsonResponse({"error": str(exc)}, status=exc.status)
        except RoutingError as exc:
            return JsonResponse({"error": str(exc)}, status=exc.status)
        except geocoding.GeocodingError as exc:
            return JsonResponse({"error": str(exc)}, status=503)
    wrapped.__name__ = view.__name__
    wrapped.__doc__ = view.__doc__
    return wrapped


def _throttle(user):
    """Count this request against the login's minute, in the table every worker shares."""
    try:
        routing_control.throttle_request(user)
    except RoutingError as exc:
        raise _Refused(str(exc), exc.status) from None


def _body(request):
    try:
        data = json.loads(request.body or "{}")
    except ValueError:
        raise _Refused("Could not read the request.")
    if not isinstance(data, dict):
        raise _Refused("Could not read the request.")
    return data


def _position(raw):
    """``(lat, lng)`` from ``{"latitude": .., "longitude": ..}``."""
    try:
        lat, lng = float(raw["latitude"]), float(raw["longitude"])
    except (KeyError, TypeError, ValueError):
        raise _Refused("Choose a pickup point first.")
    if not (-90 <= lat <= 90 and -180 <= lng <= 180) or (lat == 0 and lng == 0):
        raise _Refused("That is not a usable position.")
    return (lat, lng)


def _ids(raw, limit):
    try:
        ids = list(dict.fromkeys(int(v) for v in (raw or [])))
    except (TypeError, ValueError):
        raise _Refused("Could not read the farm list.")
    if not ids:
        raise _Refused("Select at least one farm.")
    if len(ids) > limit:
        raise _Refused(f"Select no more than {limit} farms at a time.")
    return ids


def _visible_farms(user):
    return (farms_for(user, BroilerFarm.objects.all())
            .select_related("branch")
            .annotate(open_batches=Count(
                "broiler_batches",
                filter=Q(broiler_batches__end_date__isnull=True,
                         broiler_batches__is_closed=False),
                distinct=True)))


def _chosen_farms(user, ids):
    """The named farms, in the order named. Every one has to be visible to this
    login and have a pin."""
    found = {f.id: f for f in _visible_farms(user).filter(id__in=ids)}
    if len(found) < len(ids):
        raise _Refused("Some selected farms are not available to you. "
                       "Refresh the page and try again.", 403)
    farms = [found[i] for i in ids]
    missing = [f.farm_name for f in farms if not farm_point(f)]
    if missing:
        names = ", ".join(missing[:5])
        more = f" and {len(missing) - 5} more" if len(missing) > 5 else ""
        raise _Refused(f"No GPS position is recorded for {names}{more}. "
                       f"Capture it in Farm Geo Positioning first.", 422)
    return farms


def _address(farm):
    parts = [farm.farm_address, farm.area, farm.district, farm.state]
    return ", ".join(dict.fromkeys(p.strip() for p in parts if p and p.strip()))


def _farm_row(farm):
    point = farm_point(farm)
    return {
        "id": farm.id,
        "code": farm.farm_code or "",
        "name": farm.farm_name,
        "branch": farm.branch.branch_name if farm.branch_id else "",
        "branch_id": farm.branch_id,
        "address": _address(farm),
        "active": bool(farm.open_batches),
        "latitude": point[0] if point else None,
        "longitude": point[1] if point else None,
    }


@login_required
def farm_distance_finder(request):
    user = request.user
    view = request.GET.get("view")
    branches = list(branches_for(user, Branch.objects.order_by("branch_name")))
    # A read, so not get_solo(): that creates the row.
    rule = DailyEntryGeofenceSettings.objects.filter(pk=1).first()
    viewable = menu_view_tabs(user)
    return render(request, "farm_distance_finder.html", {
        "active_tab": TAB,
        "branches": branches,
        "page_config": {
            "view": view if view in VIEWS else "single",
            "userId": user.pk,
            "preferences": farm_distance.preferences(),
            "geofenceRadius": rule.radius_m if rule and rule.enabled else None,
            "offices": [{"label": f"{b.branch_name} office",
                         "latitude": b.latitude, "longitude": b.longitude}
                        for b in branches
                        if b.latitude is not None and b.longitude is not None],
            "can": {a: user_can(user, TAB, a) for a in ("add", "edit", "delete", "print")},
            "urls": {
                "farms": reverse("farm_distance_farms"),
                "search": reverse("farm_distance_search"),
                "reverse": reverse("farm_distance_reverse"),
                "calculate": reverse("farm_distance_calculate"),
                "compare": reverse("farm_distance_compare"),
                "matrix": reverse("farm_distance_matrix"),
                "export": reverse("farm_distance_export"),
                "points": reverse("farm_distance_point_list"),
                "pointCreate": reverse("farm_distance_point_create"),
                "pointEdit": reverse("farm_distance_point_edit", args=[0]),
                "pointDelete": reverse("farm_distance_point_delete", args=[0]),
                # Offered only to somebody who can open what they lead to.
                "planner": (reverse("farm_map_planner")
                            if "farm_map_planner" in viewable else ""),
                "farmMaster": (reverse("branch_farm") if "branch_farm" in viewable else ""),
                "capture": (reverse("farm_location_capture_add")
                            if "farm_location_capture_list" in viewable else ""),
            },
        },
    })


@login_required
@require_GET
def farm_distance_farms(request):
    rows = [_farm_row(f) for f in _visible_farms(request.user).order_by("farm_name")]
    return JsonResponse({
        "farms": [r for r in rows if r["latitude"] is not None],
        "gps_missing": [r for r in rows if r["latitude"] is None],
        # Where the router works. The map frames only positions inside it.
        "coverage": coverage_box(),
    })


@login_required
@require_POST
@_json_errors
def farm_distance_search(request):
    _throttle(request.user)
    return JsonResponse({"results": geocoding.search(str(_body(request).get("q") or ""))})


@login_required
@require_POST
@_json_errors
def farm_distance_reverse(request):
    _throttle(request.user)
    lat, lng = _position(_body(request))
    return JsonResponse({"address": geocoding.reverse(lat, lng)})


@login_required
@require_POST
@_json_errors
def farm_distance_calculate(request):
    _throttle(request.user)
    payload = _body(request)
    origin = _position(payload.get("origin") or {})
    farm = _chosen_farms(request.user, _ids([payload.get("farm_id")], 1))[0]
    result = farm_distance.single(origin, farm_point(farm),
                                  str(payload.get("preference") or "fastest"))
    if result.get("basis") != "road":
        result = {**result, "minutes": None}        # a ruler gives no travel time: never invent one
    return JsonResponse({**result, "farm": _farm_row(farm)})


def _snap_fields(answer, index, name):
    """How far farm ``index``'s recorded position was moved to reach a road, and what to
    tell the person. ``needs_correction`` marks a farm whose position should be
    checked or fixed in Farm Geo Positioning (it is never changed here)."""
    invalid = (answer.get("invalid_destinations") or {}).get(str(index))
    if invalid:
        return {"snap_m": None, "snap_status": "invalid", "snap_note": invalid,
                "needs_correction": True}
    snaps = answer.get("destination_snaps") or []
    snap = snaps[index] if index < len(snaps) else None
    if not snap:
        return {"snap_m": None, "snap_status": "unknown", "snap_note": "",
                "needs_correction": False}
    return {"snap_m": snap["snap_m"], "snap_status": snap["status"],
            "snap_note": snap_note(snap, f"{name}'s recorded position"),
            "needs_correction": snap["status"] in ("review", "rejected")}


def _without_invented_times(answer):
    """A straight-line estimate has a distance (labelled) but no travel time: the ruler knows nothing
    about roads or speed, so any minutes would be made up. Only a road answer keeps its minutes."""
    if answer.get("basis") == "road":
        return answer
    return {**answer, "minutes": [[None for _ in row] for row in answer["minutes"]]}


def _compare(user, payload):
    origin = _position(payload.get("origin") or {})
    farms = _chosen_farms(user, _ids(payload.get("farm_ids"), MAX_COMPARE_FARMS))
    answer = farm_distance.table([origin], [farm_point(f) for f in farms])
    answer = _without_invented_times(answer)
    rows = [{**_farm_row(farm),
             "distance_km": answer["distance_km"][0][i],
             "straight_km": answer["straight_km"][0][i],
             "minutes": answer["minutes"][0][i],
             **_snap_fields(answer, i, farm.farm_name)}
            for i, farm in enumerate(farms)]
    # A farm no road reaches goes last, and is left out of the averages.
    rows.sort(key=lambda r: (r["distance_km"] is None, r["distance_km"] or 0, r["name"]))
    reached = [r for r in rows if r["distance_km"] is not None]
    summary = None
    if reached:
        summary = {
            "count": len(rows),
            "nearest": reached[0]["id"],
            "farthest": reached[-1]["id"],
            "average_km": round(sum(r["distance_km"] for r in reached) / len(reached), 1),
            "average_minutes": (round(sum(r["minutes"] or 0 for r in reached) / len(reached))
                                if answer["basis"] == "road" else None),
        }
    origin_snaps = answer.get("origin_snaps") or []
    return {"rows": rows, "summary": summary, "basis": answer["basis"],
            "provider": answer["provider"], "calculated_at": answer["calculated_at"],
            "estimate_reason": answer.get("estimate_reason", ""),
            "pickup_snap": ({**origin_snaps[0],
                             "note": snap_note(origin_snaps[0], "The pickup point")}
                            if origin_snaps else None),
            "needs_correction": sum(1 for r in rows if r["needs_correction"])}


@login_required
@require_POST
@_json_errors
def farm_distance_compare(request):
    payload = _body(request)
    _throttle(request.user)
    return JsonResponse(_compare(request.user, payload))


def _matrix(user, payload):
    raw = payload.get("origins")
    if not isinstance(raw, list) or not raw:
        raise _Refused("Choose at least one pickup point.")
    if len(raw) > farm_distance.MAX_ORIGINS:
        raise _Refused(f"Choose no more than {farm_distance.MAX_ORIGINS} pickup points.")
    origins = [(str((o or {}).get("label") or "Pickup point")[:100], _position(o or {}))
               for o in raw]
    farms = _chosen_farms(user, _ids(payload.get("farm_ids"), MAX_MATRIX_FARMS))
    answer = farm_distance.table([p for _label, p in origins],
                                 [farm_point(f) for f in farms])
    answer = _without_invented_times(answer)
    return {
        "origins": [label for label, _p in origins],
        "farms": [{**_farm_row(f), **_snap_fields(answer, i, f.farm_name)}
                  for i, f in enumerate(farms)],
        "origin_snaps": [{**s, "note": snap_note(s, label)} if s else None
                         for s, (label, _p) in zip(answer.get("origin_snaps") or [], origins)],
        "distance_km": answer["distance_km"], "minutes": answer["minutes"],
        "basis": answer["basis"], "provider": answer["provider"],
        "calculated_at": answer["calculated_at"],
        "estimate_reason": answer.get("estimate_reason", ""),
    }


@login_required
@require_POST
@_json_errors
def farm_distance_matrix(request):
    payload = _body(request)
    _throttle(request.user)
    return JsonResponse(_matrix(request.user, payload))


# --- export ----------------------------------------------------------------

def _stamp(data):
    when = timezone.localtime(parse_datetime(data["calculated_at"]))
    how = ("by road" if data["basis"] == "road"
           else "STRAIGHT-LINE ESTIMATE, not road distance")
    return f"Calculated {when:%d-%m-%Y %H:%M} · {how} · provider: {data['provider']}"


def _export_rows(user, payload):
    """``(title, columns, rows, stamp)`` — the same figures the screen showed."""
    if payload.get("kind") == "matrix":
        data = _matrix(user, payload)
        columns = ["Pickup Point"] + [f["name"] for f in data["farms"]]
        rows = []
        for i, label in enumerate(data["origins"]):
            cells = []
            for km, minutes in zip(data["distance_km"][i], data["minutes"][i]):
                cells.append("No road" if km is None
                             else f"{km:.1f} km" if minutes is None else f"{km:.1f} km / {minutes} min")
            rows.append([label] + cells)
        return "Farm Distance Matrix", columns, rows, _stamp(data)
    data = _compare(user, payload)
    pickup = str((payload.get("origin") or {}).get("label") or "Pickup point")[:100]
    road = "Road Distance (km)" if data["basis"] == "road" else "Estimated Distance (km)"
    columns = ["Farm", "Code", "Branch", road, "Straight Distance (km)", "Time (min)"]
    rows = [[r["name"], r["code"], r["branch"],
             "No road" if r["distance_km"] is None else round(r["distance_km"], 1),
             r["straight_km"],
             "" if r["minutes"] is None else r["minutes"]] for r in data["rows"]]
    return f"Farm Distances from {pickup}", columns, rows, _stamp(data)


def _xlsx(title, columns, rows, stamp):
    from openpyxl import Workbook
    from openpyxl.styles import Font

    book = Workbook()
    sheet = book.active
    sheet.title = "Distances"
    for line in ([title], [stamp], [], columns, *rows):
        sheet.append(line)
    for row in sheet.iter_rows():
        for cell in row:
            # A name starting with "=" is text, not a formula to run.
            if isinstance(cell.value, str):
                cell.data_type = "s"
    for cell in sheet[4]:
        cell.font = Font(bold=True)
    sheet.column_dimensions["A"].width = 30
    for index in range(2, len(columns) + 1):
        sheet.column_dimensions[sheet.cell(4, index).column_letter].width = 20
    out = io.BytesIO()
    book.save(out)
    return out.getvalue()


def _pdf(title, columns, rows, stamp):
    from xml.sax.saxutils import escape

    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import getSampleStyleSheet
    from reportlab.platypus import Paragraph, SimpleDocTemplate, Table, TableStyle

    styles = getSampleStyleSheet()
    small = styles["BodyText"].clone("cell", fontSize=8, leading=10)
    out = io.BytesIO()
    document = SimpleDocTemplate(out, pagesize=landscape(A4), leftMargin=28, rightMargin=28,
                                 topMargin=28, bottomMargin=28, title=title)
    story = [Paragraph(escape(title), styles["Title"]),
             Paragraph(escape(stamp), styles["BodyText"])]
    # A wide matrix is printed a few farms at a time, the first column repeated.
    step = 7
    for start in range(1, max(len(columns), 2), step):
        keep = [0] + list(range(start, min(start + step, len(columns))))
        if len(columns) <= 8:
            keep = list(range(len(columns)))
        cells = [[Paragraph(escape(str(line[i])), small) for i in keep]
                 for line in [columns, *rows]]
        first = 150
        table = Table(cells, repeatRows=1,
                      colWidths=[first] + [(785 - first) / max(len(keep) - 1, 1)] * (len(keep) - 1))
        table.setStyle(TableStyle([
            ("GRID", (0, 0), (-1, -1), .4, colors.HexColor("#cbd5e1")),
            ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#e2e8f0")),
            ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ]))
        story += [Paragraph("&nbsp;", styles["BodyText"]), table]
        if len(columns) <= 8:
            break
    document.build(story)
    return out.getvalue()


EXPORTS = {
    "xlsx": (_xlsx, "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"),
    "pdf": (_pdf, "application/pdf"),
}


@login_required
@require_POST
@_json_errors
def farm_distance_export(request):
    payload = _body(request)
    fmt = str(payload.get("format") or "xlsx")
    if fmt not in EXPORTS:
        raise _Refused("Export is offered as Excel or PDF.")
    _throttle(request.user)
    title, columns, rows, stamp = _export_rows(request.user, payload)
    build, content_type = EXPORTS[fmt]
    response = HttpResponse(build(title, columns, rows, stamp), content_type=content_type)
    response["Content-Disposition"] = f'attachment; filename="farm-distances.{fmt}"'
    return response


# --- saved pickup points ---------------------------------------------------

def _point_row(point):
    return {"id": point.id, "name": point.name, "latitude": point.latitude,
            "longitude": point.longitude, "address": point.address}


def _own_points(user):
    return FarmPickupPoint.objects.filter(created_by=user)


def _save_point(point, payload):
    name = " ".join(str(payload.get("name") or "").split())
    if not name:
        raise _Refused("Give the pickup point a name.")
    point.name = name[:100]
    if "latitude" in payload or point.pk is None:
        point.latitude, point.longitude = _position(payload)
    if "address" in payload:
        point.address = str(payload.get("address") or "")[:300]
    try:
        with transaction.atomic():
            point.save()
    except IntegrityError:
        raise _Refused("You already have a pickup point with that name.")
    return JsonResponse(_point_row(point))


@login_required
@require_GET
def farm_distance_point_list(request):
    return JsonResponse({"points": [_point_row(p) for p in _own_points(request.user)]})


@login_required
@require_POST
@_json_errors
def farm_distance_point_create(request):
    return _save_point(FarmPickupPoint(created_by=request.user), _body(request))


@login_required
@require_POST
@_json_errors
def farm_distance_point_edit(request, point_id):
    point = _own_points(request.user).filter(id=point_id).first()
    if point is None:
        raise _Refused("Pickup point not found.", 404)
    return _save_point(point, _body(request))


@login_required
@require_POST
@_json_errors
def farm_distance_point_delete(request, point_id):
    deleted, _detail = _own_points(request.user).filter(id=point_id).delete()
    if not deleted:
        raise _Refused("Pickup point not found.", 404)
    return JsonResponse({"deleted": point_id})
