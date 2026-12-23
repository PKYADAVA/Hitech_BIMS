"""Farm Map & Route Planner — the page and the endpoints behind it.

Kept in its own module rather than added to ``broiler.views``, which is
already several thousand lines: everything here is about pins, roads and
rounds, and none of it is needed by any other broiler screen.

Three things this module is careful about.

**It shows a user only their own farms.** Every query goes through
``user.services.scoping``, the same helpers the reports use, so a supervisor
scoped to one branch cannot see another branch's pins by calling the endpoint
directly. The filter bar narrowing what it offers is a convenience; the
scoping is the rule.

**It never invents a coordinate.** A farm with no pin comes back in its own
list with a link to Farm Location Capture, and is refused entry to a route.

**It does not save while you think.** Calculating a route writes nothing;
saving is a separate, deliberate call. A planner that recorded every drag of a
filter would fill the table with rounds nobody drove.
"""
from __future__ import annotations

import json
import math
from decimal import Decimal

from django.conf import settings
from django.contrib.auth.decorators import login_required
from django.db import transaction
from django.db.models import Count, Max, OuterRef, Q, Subquery
from django.http import JsonResponse
from django.shortcuts import render
from django.utils import timezone
from django.utils.dateparse import parse_date
from django.views.decorators.http import require_POST

from broiler.models import (BirdSale, Branch, BroilerBatch, BroilerFarm,
                            DailyEntry, FarmRoute, FarmRouteStop, Supervisor)
from broiler.services.route_planner import (PlannerError, farm_point, plan_fields,
                                            plan_route, save_route, split_by_gps,
                                            stop_rows)
from alerts.constants import Action, EventType
from alerts.services import emit_event
from broiler.services import farm_distance
from broiler.services import routing_control
from broiler.services.routing import RoutingError, coverage_box
from user.access import missing_write_right, user_can
from user.services.scoping import branches_for, farms_for, supervisors_for
from Hitech_BIMS.entry_dates import date_from_query
from user.services.record_reach import records_in_reach


def _visible_farms(user):
    """Farms this login may see, with everything the map needs joined in."""
    return (farms_for(user, BroilerFarm.objects.all())
            .select_related("branch", "supervisor", "farmer"))


def _int(value):
    value = (value or "").strip() if isinstance(value, str) else value
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


#: What FarmRoute's start label, name and template name hold.
LABEL_LENGTH = 150


class RouteRefused(Exception):
    """A save or change that is not allowed. The message is for the screen."""

    def __init__(self, message, status=400):
        super().__init__(message)
        self.status = status


def _coordinate(latitude, longitude):
    """``(lat, lng)``, or None when that is not a position on the ground."""
    try:
        lat, lng = float(latitude), float(longitude)
    except (TypeError, ValueError, OverflowError):
        return None
    if not (math.isfinite(lat) and math.isfinite(lng)):
        return None
    if not (-90 <= lat <= 90) or not (-180 <= lng <= 180) or (lat == 0 and lng == 0):
        return None
    return (lat, lng)


def _refusal(exc):
    return JsonResponse({"error": str(exc)}, status=exc.status)


def _posted(request):
    try:
        payload = json.loads(request.body or "{}")
    except ValueError:
        payload = None
    if not isinstance(payload, dict):
        raise RouteRefused("Could not read the request.")
    return payload


def _places(user, payload):
    """The branch and supervisor named. Naming one that is not yours is refused:
    dropping it instead would leave a round every branch can open."""
    chosen = []
    for key, within, model in (("branch", branches_for, Branch),
                               ("supervisor", supervisors_for, Supervisor)):
        if payload.get(key) in (None, ""):
            chosen.append(None)
            continue
        found = within(user, model.objects.filter(id=_int(payload.get(key)))).first()
        if found is None:
            raise RouteRefused(f"That {key} is not available to you.", 403)
        chosen.append(found)
    return chosen


def _shared_branch(user, plan):
    """The one branch every farm on a round belongs to, or None."""
    ids = [stop["farm_id"] for stop in plan["stops"] if stop["farm_id"]]
    branches = set(_visible_farms(user).filter(id__in=ids).values_list("branch_id", flat=True))
    if len(branches) != 1 or None in branches:
        return None
    return Branch.objects.filter(id=branches.pop()).first()


def _route_date(payload):
    raw = payload.get("date")
    if not raw:
        return timezone.localdate()
    try:
        date = parse_date(str(raw))
    except ValueError:
        date = None
    if date is None:
        raise RouteRefused("Enter a valid date.")
    return date


def _route_name(value):
    name = str(value or "").strip()
    if len(name) > LABEL_LENGTH:
        raise RouteRefused(f"The name is longer than {LABEL_LENGTH} characters.")
    return name


def _limited(request):
    """A 429 answer when this login has used up its minute of routing requests, else None.

    Counted in the table every worker shares, so the limit is the same however
    many workers there are. The phone app comes through the same views.
    """
    try:
        routing_control.throttle_request(request.user)
    except RoutingError as exc:
        return JsonResponse({"error": str(exc)}, status=exc.status)
    return None


def _rebuilt_round(user, payload):
    """The round worked out again on the server, for saving.

    The browser decides which farms, in what order, where the day starts and
    whether it returns there. Every kilometre, minute, line and farm detail is
    worked out here; nothing else in the posted plan is kept.
    Returns ``(plan, start, mode, roundtrip)``.
    """
    posted = payload.get("plan")
    posted = posted if isinstance(posted, dict) else {}
    stops = posted.get("stops")
    if not isinstance(stops, list) or not stops:
        raise RouteRefused("Calculate a route before saving it.")

    farm_ids = []
    for stop in stops:
        farm_id = stop.get("farm_id") if isinstance(stop, dict) else False
        if farm_id is None:
            continue
        # type(), because True is an int and would name farm number 1.
        if type(farm_id) is not int or not 0 < farm_id < 2 ** 62:
            raise RouteRefused("That route could not be read. Calculate it again.")
        if farm_id not in farm_ids:
            farm_ids.append(farm_id)
    if not farm_ids:
        raise RouteRefused("Calculate a route before saving it.")

    found = {f.id: f for f in _visible_farms(user).filter(id__in=farm_ids)}
    if len(found) != len(farm_ids):
        raise RouteRefused("Some farms on this route are not available to you. "
                           "Refresh the map and calculate it again.", 403)
    routable, missing = split_by_gps([found[i] for i in farm_ids])
    if missing:
        names = ", ".join(f.farm_name for f in missing[:5])
        raise RouteRefused(f"No GPS position for: {names}. Capture it, then calculate again.", 422)

    given = posted.get("start")
    given = given if isinstance(given, dict) else {}
    start = _start_point(user, None, {"start_label": given.get("label"),
                                      "start_latitude": given.get("latitude"),
                                      "start_longitude": given.get("longitude")})
    if start is None:
        raise RouteRefused("This route has no valid starting point. Calculate it again.")

    mode = str(payload.get("mode") or "distance").strip()
    if mode not in dict(FarmRoute.MODE_CHOICES):
        mode = "distance"
    roundtrip = bool(payload.get("roundtrip", True))
    try:
        plan = plan_route(start=start, farms=routable, mode=mode, roundtrip=roundtrip,
                          keep_order=True)
    except PlannerError as exc:
        raise RouteRefused(str(exc)) from None
    except RoutingError as exc:
        raise RouteRefused(str(exc), exc.status) from None
    # An estimate must not quietly take the place of the road route on screen.
    if plan["estimated"] and not posted.get("estimated"):
        raise RouteRefused("The routing service could not be reached, so the route was not "
                           "saved. Try again in a few minutes.", 503)
    plan["start"] = {"label": start[0], "latitude": start[1], "longitude": start[2]}
    return plan, start, mode, roundtrip


def _farms_all_visible(user, route):
    """Whether every farm on a round is this login's: needed to change or copy it."""
    return not (route.stops.filter(farm__isnull=False)
                .exclude(farm_id__in=_visible_farms(user).values("id")).exists())


def _locked_reason(route):
    """Why a saved round can no longer be edited or deleted, or ""."""
    if route.trip_id:
        return (f"Route {route.route_no} has been driven as trip {route.trip.trip_no}, which is "
                f"compared against it. Duplicate it instead.")
    if route.status in (FarmRoute.STATUS_STARTED, FarmRoute.STATUS_COMPLETED):
        return f"Route {route.route_no} has already been started. Duplicate it instead."
    return ""


def _uneditable_reason(route):
    reason = _locked_reason(route)
    if not reason and route.status == FarmRoute.STATUS_CANCELLED:
        reason = f"Route {route.route_no} is cancelled. Duplicate it instead."
    return reason


def _saved_route(user, route_id):
    """A round in Route History this login may change, or a refusal."""
    route = _route_for(user, route_id)
    if route is None or route.is_template or not _farms_all_visible(user, route):
        raise RouteRefused("Route not found, or not one you may change.", 404)
    return route


def _stop_names(route):
    return [s.label or f"Farm {s.farm_id}" for s in route.stops.all().order_by("sequence")
            if s.farm_id]


def _editing(request):
    """``(data, refusal)`` for ``?edit=<id>``: the saved round the planner is to open."""
    route_id = _int(request.GET.get("edit"))
    if not route_id:
        return None, ""
    try:
        return editing_data(request.user, route_id), ""
    except RouteRefused as exc:
        return None, str(exc)


def editing_data(user, route_id):
    """A saved round as the editor opens it. Raises ``RouteRefused`` with the reason
    when it cannot be edited. The planner's edit page and the phone's edit sheet
    both start here."""
    if missing_write_right(user, "route_history", "change") is not None:
        raise RouteRefused("You do not have the right to edit saved routes.", 403)
    route = _saved_route(user, route_id)
    reason = _uneditable_reason(route)
    if reason:
        raise RouteRefused(reason)
    return {
        "id": route.id,
        "route_no": route.route_no,
        "name": route.name,
        "date": route.date.isoformat(),
        "branch_id": route.branch_id or "",
        "branch": route.branch.branch_name if route.branch_id else "",
        "supervisor_id": route.supervisor_id or "",
        "supervisor": route.supervisor.name if route.supervisor_id else "",
        "mode": route.mode,
        "roundtrip": route.returns_to_start,
        "version": route.updated_at.isoformat(),
        "start": ({"label": route.start_label or "Start", "latitude": route.start_latitude,
                   "longitude": route.start_longitude}
                  if route.start_latitude is not None and route.start_longitude is not None
                  else None),
        "farm_ids": [s.farm_id for s in route.stops.all().order_by("sequence") if s.farm_id],
    }


def _start_point(user, branch_id, payload=None):
    """Where the day begins.

    A start point given explicitly wins — a supervisor may set off from home.
    Otherwise it is the chosen branch, if somebody has pinned it; the branch
    is the head office for this purpose. With neither, the caller is told to
    pick one rather than being routed from the middle of the Bay of Bengal,
    which is where (0, 0) is.
    """
    payload = payload or {}
    lat, lng = payload.get("start_latitude"), payload.get("start_longitude")
    if lat is not None and lng is not None:
        # A start that was given and is nonsense is refused, not swapped for
        # the branch office behind the user's back.
        pin = _coordinate(lat, lng)
        if pin is None:
            return None
        return (str(payload.get("start_label") or "Start")[:LABEL_LENGTH], *pin)

    branch = None
    if branch_id:
        branch = branches_for(user, Branch.objects.filter(id=branch_id)).first()
    if branch and getattr(branch, "latitude", None) and getattr(branch, "longitude", None):
        return (branch.branch_name, float(branch.latitude), float(branch.longitude))
    return None


@login_required
def farm_map_planner(request):
    """Broiler > Utilities > Map & Route Planner."""
    user = request.user
    farms = _visible_farms(user)
    routable, missing = split_by_gps(farms)
    branch_rows = list(branches_for(user, Branch.objects.order_by("branch_name")))
    # Head-office pins, so the page can start a round at the chosen branch
    # without another request. A branch nobody has pinned simply is not in the
    # map, and the planner asks for a start point instead of guessing one.
    branch_points = {b.id: {"name": b.branch_name,
                            "latitude": b.latitude, "longitude": b.longitude}
                     for b in branch_rows
                     if b.latitude is not None and b.longitude is not None}
    editing, edit_refusal = _editing(request)
    return render(request, "farm_map_planner.html", {
        "active_tab": "farm_map_planner",
        "editing": editing,
        "max_stops": int((getattr(settings, "ROUTING", {}) or {}).get("MAX_WAYPOINTS") or 25),
        "edit_refusal": edit_refusal,
        "branches": branch_rows,
        "branch_points_json": json.dumps(branch_points),
        "supervisors": supervisors_for(user, Supervisor.objects.order_by("name")),
        "priorities": BroilerFarm.VISIT_PRIORITY_CHOICES,
        "route_modes": FarmRoute.MODE_CHOICES,
        "total_farms": len(routable) + len(missing),
        "mapped_farms": len(routable),
        "missing_farms": len(missing),
        "today": timezone.localdate(),
    })


@login_required
def farm_map_data(request):
    """The pins, and everything the popup shows.

    One request for the whole map rather than one per farm: a district has a
    few hundred farms and a popup that fetched on click would be a request per
    marker on a phone signal.
    """
    user = request.user
    farms = _visible_farms(user)

    branch_id = _int(request.GET.get("branch"))
    supervisor_id = _int(request.GET.get("supervisor"))
    farm_id = _int(request.GET.get("farm"))
    # "Active"/"Inactive" here means has-an-open-batch, same as everywhere
    # else in the app (see BroilerFarm.computed_status) — applied below,
    # once active_batches has been annotated, not against the deprecated
    # farm_status column.
    status = (request.GET.get("farm_status") or "").strip().lower()
    priority = (request.GET.get("priority") or "").strip()
    batch_status = (request.GET.get("batch_status") or "").strip()

    if branch_id:
        farms = farms.filter(branch_id=branch_id)
    if supervisor_id:
        farms = farms.filter(supervisor_id=supervisor_id)
    if farm_id:
        farms = farms.filter(id=farm_id)
    if priority:
        farms = farms.filter(visit_priority=priority)

    # Live flocks per farm, plus the flock's own name and the last time anybody
    # called there. All annotated rather than fetched per row: this is the
    # query that would otherwise make a 300-farm map 900 queries, and the farm
    # list wants every one of these columns.
    from django.db.models import IntegerField, Sum, Value
    from django.db.models.functions import Coalesce
    from hr.models import SupervisorTripVisit
    from inventory.models import StockTransfer

    from broiler.views import chick_items

    # Birds standing on the farm: placed, less lost, less lifted. Three
    # aggregates, all as subqueries against the farm's live flock, so the map
    # stays one query however many farms it draws. It is the same arithmetic
    # the Live Flock Summary does, at the resolution a map marker needs.
    chick_ids = list(chick_items().values_list("id", flat=True))
    placed = (StockTransfer.objects
              .filter(to_farm=OuterRef("pk"), item_id__in=chick_ids,
                      to_batch__end_date__isnull=True, to_batch__is_closed=False)
              .values("to_farm").annotate(n=Sum("quantity")).values("n")[:1])
    lost = (DailyEntry.objects
            .filter(farm=OuterRef("pk"), batch__end_date__isnull=True,
                    batch__is_closed=False)
            .values("farm").annotate(n=Sum("mortality") + Sum("culls")).values("n")[:1])
    lifted = (BirdSale.objects
              .filter(farm=OuterRef("pk"), batch__end_date__isnull=True,
                      batch__is_closed=False)
              .values("farm").annotate(n=Sum("birds")).values("n")[:1])

    live = BroilerBatch.objects.filter(
        broiler_farm=OuterRef("pk"), end_date__isnull=True, is_closed=False)
    farms = farms.annotate(
        active_batches=Count("broiler_batches",
                             filter=Q(broiler_batches__end_date__isnull=True,
                                      broiler_batches__is_closed=False),
                             distinct=True),
        batch_code=Subquery(live.order_by("start_date").values("batch_name")[:1]),
        batch_started=Subquery(live.order_by("start_date").values("start_date")[:1]),
        last_visit=Subquery(
            SupervisorTripVisit.objects
            .filter(farm=OuterRef("pk"), checked_in_at__isnull=False)
            .order_by("-checked_in_at").values("checked_in_at")[:1]),
        placed_birds=Coalesce(Subquery(placed, output_field=IntegerField()), Value(0)),
        lost_birds=Coalesce(Subquery(lost, output_field=IntegerField()), Value(0)),
        lifted_birds=Coalesce(Subquery(lifted, output_field=IntegerField()), Value(0)),
    )
    if batch_status == "active":
        farms = farms.filter(active_batches__gt=0)
    elif batch_status == "empty":
        farms = farms.filter(active_batches=0)
    if status == "active":
        farms = farms.filter(active_batches__gt=0)
    elif status == "inactive":
        farms = farms.filter(active_batches=0)

    rows, missing = [], []
    for farm in farms.order_by("farm_name"):
        point = farm_point(farm)
        common = {
            "id": farm.id,
            "code": farm.farm_code or "",
            "name": farm.farm_name,
            "branch": farm.branch.branch_name if farm.branch_id else "",
            "branch_id": farm.branch_id,
            "supervisor": farm.supervisor.name if farm.supervisor_id else "",
            "supervisor_id": farm.supervisor_id,
            "farmer": farm.farmer.farmer_name if farm.farmer_id else "",
            "status": "active" if farm.active_batches else "inactive",
            "priority": farm.visit_priority,
            "active_batches": farm.active_batches,
            "batch_code": farm.batch_code or "",
            "batch_age": ((timezone.localdate() - farm.batch_started).days
                          if farm.batch_started else None),
            # Never negative: a farm whose recorded sales exceed what its
            # entries say survived is a data problem to fix, not a negative
            # head count to print on a map.
            "live_birds": (max(int(farm.placed_birds - farm.lost_birds
                                   - farm.lifted_birds), 0)
                           if farm.active_batches else 0),
            "last_visit": (timezone.localtime(farm.last_visit).date().isoformat()
                           if farm.last_visit else None),
            "location": ", ".join(p for p in (farm.area, farm.district, farm.state) if p),
        }
        if point:
            rows.append({**common, "latitude": point[0], "longitude": point[1],
                         "gps_accuracy": farm.gps_accuracy,
                         "location_captured_at": (farm.location_captured_at.isoformat()
                                                  if farm.location_captured_at else None),
                         "location_verified": farm.location_verified})
        else:
            missing.append(common)

    return JsonResponse({"farms": rows, "gps_missing": missing,
                         "counts": {"total": len(rows) + len(missing),
                                    "mapped": len(rows), "missing": len(missing)},
                         # Where the router works; the map frames only positions inside it.
                         "coverage": coverage_box()})


@login_required
def farm_map_batch(request, farm_id):
    """The live flock behind a marker popup — the production half of section 7.

    Fetched on demand rather than with the pins, because it is several joins
    per farm and most markers are never opened.
    """
    farm = _visible_farms(request.user).filter(id=farm_id).first()
    if farm is None:
        return JsonResponse({"error": "Farm not found, or not one you may see."},
                            status=404)

    from broiler.views import _build_batch_report

    batches = []
    live = (BroilerBatch.objects
            .filter(broiler_farm=farm, end_date__isnull=True, is_closed=False)
            .select_related("breed", "shed").order_by("start_date"))
    for batch in live:
        costing = (_build_batch_report(batch) or {}).get("batch_costing") or {}
        placed = costing.get("chicks_placed") or 0
        batches.append({
            "id": batch.id,
            "batch_no": batch.batch_name or batch.lot_no or "",
            "age": ((timezone.localdate() - batch.start_date).days
                    if batch.start_date else None),
            "bird_type": (batch.breed.bird_category.name
                          if batch.breed_id and batch.breed.bird_category_id else ""),
            "breed": batch.breed.description if batch.breed_id else "",
            "shed": (batch.shed.shed_name or batch.shed.shed_code) if batch.shed_id else "",
            "opening_birds": placed,
            # What is still standing: placed, less lost, less lifted. The
            # costing engine calls it excess_birds.
            "live_birds": costing.get("excess_birds"),
            "mortality_pct": costing.get("total_mort_pct"),
            "avg_weight": costing.get("avg_body_weight"),
            "fcr": costing.get("fcr"),
            "cfcr": costing.get("cfcr"),
        })

    from hr.models import SupervisorTripVisit

    last = (SupervisorTripVisit.objects.filter(farm=farm, checked_in_at__isnull=False)
            .order_by("-checked_in_at").values_list("checked_in_at", flat=True).first())
    return JsonResponse({
        "farm": {"id": farm.id, "name": farm.farm_name, "code": farm.farm_code or ""},
        "batches": batches,
        "last_visit": last.isoformat() if last else None,
    })


@login_required
@require_POST
def farm_route_calculate(request):
    """Work out a round. Writes nothing.

    Every failure here is something the person on the screen can act on, so
    each comes back as a sentence rather than a status code: which farms have
    no GPS, that the provider is down, that the round is too long.
    """
    limited = _limited(request)
    if limited:
        return limited
    try:
        payload = json.loads(request.body or "{}")
    except ValueError:
        return JsonResponse({"error": "Could not read the request."}, status=400)

    farm_ids = [i for i in (_int(v) for v in (payload.get("farm_ids") or [])) if i]
    if not farm_ids:
        return JsonResponse(
            {"error": "Select the farms to visit before calculating a route."},
            status=400)

    farms = list(_visible_farms(request.user).filter(id__in=farm_ids))
    found = {f.id for f in farms}
    if len(found) < len(set(farm_ids)):
        return JsonResponse(
            {"error": "Some selected farms are not available to you any more. "
                      "Refresh the map and try again."}, status=403)
    # Keep the order the user picked; the optimiser decides the real order.
    farms.sort(key=lambda f: farm_ids.index(f.id))

    routable, missing = split_by_gps(farms)
    if missing:
        names = ", ".join(f.farm_name for f in missing[:5])
        more = f" and {len(missing) - 5} more" if len(missing) > 5 else ""
        return JsonResponse({
            "error": (f"{len(missing)} selected farm"
                      f"{'s do' if len(missing) != 1 else ' does'} not have GPS "
                      f"coordinates ({names}{more}). Capture their farm locations "
                      f"before generating the route."),
            "gps_missing": [{"id": f.id, "name": f.farm_name,
                             "code": f.farm_code or "",
                             "supervisor": (f.supervisor.name
                                            if f.supervisor_id else "")}
                            for f in missing],
        }, status=422)

    branch_id = _int(payload.get("branch"))
    start = _start_point(request.user, branch_id, payload)
    if start is None:
        return JsonResponse(
            {"error": "This route has no starting point. Choose a branch that has "
                      "a location, or set a start point on the map."}, status=400)

    mode = str(payload.get("mode") or "distance").strip()
    if mode not in dict(FarmRoute.MODE_CHOICES):
        mode = "distance"
    roundtrip = bool(payload.get("roundtrip", True))
    keep_order = bool(payload.get("keep_order", False))
    try:
        plan = plan_route(start=start, farms=routable, mode=mode, roundtrip=roundtrip,
                          keep_order=keep_order)
    except PlannerError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    except RoutingError as exc:
        return JsonResponse({"error": str(exc)}, status=exc.status)

    plan["start"] = {"label": start[0], "latitude": start[1], "longitude": start[2]}
    return JsonResponse(plan)


@login_required
@require_POST
def farm_route_save(request):
    """Keep a round, so it can be driven, repeated or compared."""
    limited = _limited(request)
    if limited:
        return limited
    try:
        payload = _posted(request)
        branch, supervisor = _places(request.user, payload)
        date = _route_date(payload)
        name = _route_name(payload.get("name"))
        plan, start, mode, roundtrip = _rebuilt_round(request.user, payload)
    except RouteRefused as exc:
        return _refusal(exc)
    branch = branch or _shared_branch(request.user, plan)
    route = save_route(plan, name=name, date=date, branch=branch, supervisor=supervisor,
                       mode=mode, start=start, roundtrip=roundtrip, created_by=request.user)
    return JsonResponse({"id": route.id, "route_no": route.route_no, "status": route.status,
                         "distance_km": plan["distance_km"], "estimated": plan["estimated"]})


def apply_route_update(user, route_id, payload):
    """Change a saved round that has not been driven, measured again here.

    Returns the answer to send. Raises ``RouteRefused`` (a refusal with its own
    sentence and status) or ``FarmRoute.DoesNotExist`` (deleted meanwhile). The
    website and the phone both come through here, so the same checks apply.
    """
    try:
        routing_control.throttle_request(user)
    except RoutingError as exc:
        raise RouteRefused(str(exc), exc.status) from None
    route = _saved_route(user, route_id)
    reason = _uneditable_reason(route)
    if reason:
        raise RouteRefused(reason)
    branch, supervisor = _places(user, payload)
    date = _route_date(payload)
    name = _route_name(payload.get("name"))
    plan, start, mode, roundtrip = _rebuilt_round(user, payload)
    with transaction.atomic():
        # Held so a trip cannot be started from it while it is rewritten.
        route = FarmRoute.objects.select_for_update().get(id=route_id)
        reason = _uneditable_reason(route)
        if reason:
            raise RouteRefused(reason)
        if payload.get("version") != route.updated_at.isoformat():
            raise RouteRefused("This route was changed after you opened it. "
                               "Open it again from Route History.", 409)
        before = {"stops": _stop_names(route), "distance_km": float(route.planned_distance_km)}
        route.name, route.date = name, date
        route.branch = branch or _shared_branch(user, plan)
        route.supervisor = supervisor
        for field, value in plan_fields(plan, mode=mode, start=start,
                                        roundtrip=roundtrip).items():
            setattr(route, field, value)
        route.save()
        route.stops.all().delete()
        FarmRouteStop.objects.bulk_create(stop_rows(route, plan))
    # The route's own fields are audited by the alerts module; its stops are
    # rewritten in bulk, so the change to them is recorded here.
    emit_event(action=Action.UPDATE, event_type=EventType.OBJECT_UPDATED, instance=route,
               title=f"Route {route.route_no} edited",
               changed_fields={
                   "stops": {"old": before["stops"], "new": _stop_names(route)},
                   "distance_km": {"old": before["distance_km"], "new": plan["distance_km"]}})
    return {"id": route.id, "route_no": route.route_no,
            "version": route.updated_at.isoformat(),
            "distance_km": plan["distance_km"], "estimated": plan["estimated"]}


@login_required
@require_POST
def route_update(request, route_id):
    """Change a saved round that has not been driven. Measured again here."""
    try:
        return JsonResponse(apply_route_update(request.user, route_id, _posted(request)))
    except RouteRefused as exc:
        return _refusal(exc)
    except FarmRoute.DoesNotExist:
        return JsonResponse({"error": "That route has been deleted."}, status=404)


@login_required
@require_POST
def route_delete(request, route_id):
    """Remove a saved round that was never driven. Its audit entry keeps what it was."""
    try:
        _saved_route(request.user, route_id)
        with transaction.atomic():
            route = FarmRoute.objects.select_for_update().get(id=route_id)
            reason = _locked_reason(route)
            if reason:
                raise RouteRefused(reason)
            number = route.route_no
            # The alerts module records the deletion of the route and of each
            # stop, with who did it.
            route.delete()
    except RouteRefused as exc:
        return _refusal(exc)
    except FarmRoute.DoesNotExist:
        return JsonResponse({"error": "That route has already been deleted."}, status=404)
    return JsonResponse({"deleted": number})


# --- the round as it is actually driven -----------------------------------


def _route_for(user, route_id):
    """A saved route this login may act on.

    Scoped through the branch and the supervisor rather than by who created
    it: a round is the branch's work, and a manager standing in for somebody
    on leave has to be able to open it.
    """
    routes = FarmRoute.objects.select_related("supervisor", "branch", "trip")
    route = routes.filter(id=route_id).first()
    if route is None:
        return None
    allowed_branches = branches_for(user, Branch.objects.all()).values_list("id", flat=True)
    if route.branch_id and route.branch_id not in set(allowed_branches):
        return None
    return route


def history_routes(user, params):
    """Saved rounds this user may see, narrowed by Route History's filters.

    One query for the web page and the phone's screen, so the two cannot list
    different rounds. Returns ``(routes, branch_id, supervisor_id, status,
    from_date, to_date)``; the ids are 0 when not asked for."""
    routes = (FarmRoute.objects.select_related("branch", "supervisor", "trip",
                                               "created_by")
              .prefetch_related("stops"))
    allowed = set(branches_for(user, Branch.objects.all())
                  .values_list("id", flat=True))
    routes = routes.filter(Q(branch__isnull=True) | Q(branch_id__in=allowed))
    # And by the farms on the round, which a farm limit is about.
    routes = records_in_reach(user, routes)
    routes = routes.filter(is_template=False)

    branch_id = _int(params.get("branch"))
    supervisor_id = _int(params.get("supervisor"))
    status = (params.get("status") or "").strip()
    from_date = (params.get("from_date") or "").strip()
    to_date = (params.get("to_date") or "").strip()
    if branch_id:
        routes = routes.filter(branch_id=branch_id)
    if supervisor_id:
        routes = routes.filter(supervisor_id=supervisor_id)
    if status:
        routes = routes.filter(status=status)
    if from_date:
        routes = routes.filter(date__gte=date_from_query(from_date))
    if to_date:
        routes = routes.filter(date__lte=date_from_query(to_date))
    return routes, branch_id, supervisor_id, status, from_date, to_date


@login_required
def route_history(request):
    """Broiler > Utilities > Route History — the rounds that have been saved."""
    routes, branch_id, supervisor_id, status, from_date, to_date = history_routes(
        request.user, request.GET)

    user = request.user
    may_edit = (missing_write_right(user, "route_history", "change") is None
                and user_can(user, "farm_map_planner", "view"))
    may_delete = missing_write_right(user, "route_history", "delete") is None

    return render(request, "farm_route_history.html", {
        "active_tab": "route_history",
        "may_edit": may_edit,
        "may_delete": may_delete,
        "routes": routes[:300],
        "branches": branches_for(request.user, Branch.objects.order_by("branch_name")),
        "supervisors": supervisors_for(request.user, Supervisor.objects.order_by("name")),
        "statuses": FarmRoute.STATUS_CHOICES,
        "branch_id": branch_id or "",
        "supervisor_id": supervisor_id or "",
        "status": status,
        "from_date": from_date,
        "to_date": to_date,
    })


@login_required
def my_route_today(request):
    """Broiler > Utilities > My Route Today — a day's rounds, and who has reached which farm.

    The website's side of the app screen of the same name. It only shows: checking in is done on
    the phone, at the farm. A supervisor's own login opens on their own round; anyone else, and
    a supervisor who picks All, sees every round in the same reach as Route History.
    """
    allowed = set(branches_for(request.user, Branch.objects.all()).values_list("id", flat=True))
    routes = (FarmRoute.objects.select_related("branch", "supervisor", "trip")
              .prefetch_related("stops__farm", "trip__visits")
              .filter(Q(branch__isnull=True) | Q(branch_id__in=allowed), is_template=False)
              .exclude(status=FarmRoute.STATUS_CANCELLED))
    routes = records_in_reach(request.user, routes)

    day = date_from_query(request.GET.get("date")) or timezone.localdate()
    if "supervisor" in request.GET:
        supervisor_id = _int(request.GET.get("supervisor"))
    else:
        supervisor_id = (Supervisor.objects.filter(employee__user=request.user)
                         .values_list("id", flat=True).first())
    routes = routes.filter(date=day)
    if supervisor_id:
        routes = routes.filter(supervisor_id=supervisor_id)

    rounds = [_day_round(route) for route in routes.order_by("supervisor__name", "id")]
    return render(request, "farm_my_route.html", {
        "active_tab": "my_route_today",
        "rounds": rounds,
        "day": day.isoformat(),
        "is_today": day == timezone.localdate(),
        "supervisors": supervisors_for(request.user, Supervisor.objects.order_by("name")),
        "supervisor_id": supervisor_id or "",
        "farm_total": sum(r["farm_total"] for r in rounds),
        "reached_total": sum(r["reached"] for r in rounds),
        "map_rounds": [{"route_no": r["route"].route_no, "stops": r["map_stops"]} for r in rounds],
    })


def _day_round(route):
    """One round with each call's state, read from the trip's visit rows as the check-in writes them."""
    visits = {}
    if route.trip_id:
        for visit in sorted(route.trip.visits.all(), key=lambda v: v.id):
            visits.setdefault(visit.farm_id, visit)
    stops, map_stops, reached = [], [], 0
    for stop in route.stops.all():
        visit = visits.get(stop.farm_id) if stop.farm_id else None
        arrived = (visit.checked_in_at if visit else None) or stop.visited_at
        left = visit.checked_out_at if visit else None
        state = "visited" if left else "here" if arrived else "pending"
        is_farm = stop.kind == FarmRouteStop.KIND_FARM
        label = stop.label or (stop.farm.farm_name if stop.farm_id else "")
        if is_farm and arrived:
            reached += 1
        stops.append({"stop": stop, "label": label, "is_farm": is_farm, "state": state,
                      "arrived": arrived, "left": left,
                      "minutes": visit.duration_minutes if left else None})
        if stop.latitude is not None and stop.longitude is not None:
            map_stops.append({"lat": float(stop.latitude), "lng": float(stop.longitude),
                              "seq": stop.sequence, "label": label, "farm": is_farm,
                              "reached": bool(arrived)})
    return {"route": route, "stops": stops, "map_stops": map_stops, "reached": reached,
            "farm_total": sum(1 for s in stops if s["is_farm"])}


@login_required
def route_detail(request, route_id):
    """One round: what was planned, what was driven, and the gap."""
    from broiler.services.route_trip import deviation

    route = _route_for(request.user, route_id)
    if route is None:
        return JsonResponse({"error": "Route not found, or not one you may see."},
                            status=404)
    stops = route.stops.select_related("farm").order_by("sequence")
    return JsonResponse({
        "route": {
            "id": route.id, "route_no": route.route_no, "name": route.name,
            "date": route.date.isoformat(), "status": route.status,
            "mode": route.get_mode_display(),
            "branch": route.branch.branch_name if route.branch_id else "",
            "supervisor": route.supervisor.name if route.supervisor_id else "",
            "distance_km": float(route.planned_distance_km),
            "minutes": route.planned_minutes,
            "duration_label": route.duration_label,
            "basis": route.distance_basis, "provider": route.provider,
            "trip_no": route.trip.trip_no if route.trip_id else "",
            "geometry": route.geometry,
            "version": route.updated_at.isoformat(),
        },
        "stops": [{
            "sequence": s.sequence, "kind": s.kind,
            "farm_id": s.farm_id,
            "label": s.label or (s.farm.farm_name if s.farm_id else ""),
            "latitude": s.latitude, "longitude": s.longitude,
            "leg_distance_km": float(s.leg_distance_km),
            "leg_minutes": s.leg_minutes,
            "cumulative_distance_km": float(s.cumulative_distance_km),
            "cumulative_minutes": s.cumulative_minutes,
            "priority": s.priority,
            "visited_at": s.visited_at.isoformat() if s.visited_at else None,
            "actual_sequence": s.actual_sequence,
        } for s in stops],
        "deviation": deviation(route),
    })


@login_required
@require_POST
def route_start_trip(request, route_id):
    """Create the Supervisor Daily Trip this round is driven as."""
    from broiler.services.route_trip import TripError, create_trip

    route = _route_for(request.user, route_id)
    if route is None or not _farms_all_visible(request.user, route):
        return JsonResponse({"error": "Route not found, or not one you may see."},
                            status=404)
    try:
        trip = create_trip(route, created_by=request.user)
    except TripError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    return JsonResponse({"trip_id": trip.id, "trip_no": trip.trip_no,
                         "route_status": route.status})


@login_required
@require_POST
def route_check_in(request, route_id):
    """GPS check-in at a farm on the round."""
    from broiler.services.route_trip import TripError, check_in

    return _check(request, route_id, check_in, TripError)


@login_required
@require_POST
def route_check_out(request, route_id):
    """GPS check-out, which is what makes the visit a duration."""
    from broiler.services.route_trip import TripError, check_out

    return _check(request, route_id, check_out, TripError)


def _check(request, route_id, action, error_class):
    route = _route_for(request.user, route_id)
    if route is None:
        return JsonResponse({"error": "Route not found, or not one you may see."},
                            status=404)
    try:
        payload = json.loads(request.body or "{}")
    except ValueError:
        return JsonResponse({"error": "Could not read the request."}, status=400)
    farm_id = _int(payload.get("farm_id"))
    if not farm_id:
        return JsonResponse({"error": "Which farm?"}, status=400)
    try:
        visit = action(route, farm_id,
                       latitude=payload.get("latitude"),
                       longitude=payload.get("longitude"))
    except error_class as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    return JsonResponse({
        "farm_id": visit.farm_id,
        "checked_in_at": visit.checked_in_at.isoformat() if visit.checked_in_at else None,
        "checked_out_at": visit.checked_out_at.isoformat() if visit.checked_out_at else None,
        "duration_minutes": visit.duration_minutes,
    })


# --- reports ---------------------------------------------------------------


@login_required
def route_reports(request):
    """Broiler > Utilities > Route & Visit Reports.

    One page and one permission for the nine reports, because they are nine
    questions about the same three tables. Nine pages would be nine filter
    bars and nine places for the scoping to be got wrong.
    """
    from broiler.services import route_reports as reports

    key = (request.GET.get("report") or reports.REPORTS[0][0]).strip()
    if key not in reports.BUILDERS:
        key = reports.REPORTS[0][0]
    filters = {
        "branch": _int(request.GET.get("branch")),
        "supervisor": _int(request.GET.get("supervisor")),
        "from_date": (request.GET.get("from_date") or "").strip() or None,
        "to_date": (request.GET.get("to_date") or "").strip() or None,
    }
    submitted = any(request.GET.get(k) for k in
                    ("report", "branch", "supervisor", "from_date", "to_date"))

    columns, rows, summary = ([], [], {})
    if submitted:
        columns, rows, summary = reports.build(key, request.user, filters)
        if (request.GET.get("export") or "").strip().lower() == "excel":
            return _route_report_excel(key, columns, rows)

    return render(request, "farm_route_reports.html", {
        "active_tab": "route_reports",
        "reports": reports.REPORTS,
        "report_key": key,
        "report_label": dict(reports.REPORTS)[key],
        "columns": columns, "rows": rows, "summary": summary,
        "submitted": submitted,
        "branches": branches_for(request.user, Branch.objects.order_by("branch_name")),
        "supervisors": supervisors_for(request.user, Supervisor.objects.order_by("name")),
        "branch_id": filters["branch"] or "",
        "supervisor_id": filters["supervisor"] or "",
        "from_date": filters["from_date"] or "",
        "to_date": filters["to_date"] or "",
    })


def _route_report_excel(key, columns, rows):
    """The same columns the screen shows, so the two cannot disagree."""
    import io as _io

    from django.http import HttpResponse
    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    sheet.title = key[:31]
    sheet.append(columns)
    for row in rows:
        sheet.append(["" if cell is None else cell for cell in row])
    buffer = _io.BytesIO()
    book.save(buffer)
    response = HttpResponse(
        buffer.getvalue(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response["Content-Disposition"] = f'attachment; filename="{key}.xlsx"'
    return response


@login_required
@require_POST
def route_duplicate(request, route_id):
    """Copy a round onto another day, unstarted.

    The most common way a route is made is that last week's worked. Copying
    leaves the original's journey alone — the trip, the check-ins and the
    deviation all stay attached to the round that was actually driven — and the
    copy comes back as a draft nobody has started.

    The stored geometry and distances come with it: the roads have not moved,
    and re-measuring would spend a provider call to be told the same thing.
    Recalculate is there for when they have.
    """
    from broiler.models import FarmRouteStop

    route = _route_for(request.user, route_id)
    if route is None or not _farms_all_visible(request.user, route):
        return JsonResponse({"error": "Route not found, or not one you may see."},
                            status=404)
    try:
        try:
            posted = _posted(request)
        except RouteRefused:
            posted = {}
        date = _route_date(posted)
    except RouteRefused as exc:
        return _refusal(exc)
    stops = list(route.stops.all().order_by("sequence"))

    copy = FarmRoute.objects.create(
        name=route.name, date=date,
        branch=route.branch, supervisor=route.supervisor,
        start_label=route.start_label, start_latitude=route.start_latitude,
        start_longitude=route.start_longitude,
        end_label=route.end_label, end_latitude=route.end_latitude,
        end_longitude=route.end_longitude,
        returns_to_start=route.returns_to_start, mode=route.mode,
        status=FarmRoute.STATUS_PLANNED,
        distance_basis=route.distance_basis, provider=route.provider,
        planned_distance_km=route.planned_distance_km,
        planned_minutes=route.planned_minutes, geometry=route.geometry,
        created_by=request.user,
    )
    FarmRouteStop.objects.bulk_create([
        FarmRouteStop(
            route=copy, sequence=s.sequence, kind=s.kind, farm_id=s.farm_id,
            label=s.label, latitude=s.latitude, longitude=s.longitude,
            leg_distance_km=s.leg_distance_km, leg_minutes=s.leg_minutes,
            cumulative_distance_km=s.cumulative_distance_km,
            cumulative_minutes=s.cumulative_minutes, priority=s.priority,
        ) for s in stops
    ])
    return JsonResponse({"id": copy.id, "route_no": copy.route_no,
                         "date": copy.date.isoformat()})


@login_required
@require_POST
def route_recalculate(request, route_id):
    """Measure the same farms again, in case the roads or the pins have moved.

    The same stops in the same order are measured again, never re-optimised:
    the order may have been arranged by hand. To have the planner suggest a new
    one, edit the round and press Calculate Route.

    A round that has already been driven is refused outright: its distances are
    what its trip was compared against, and quietly re-measuring them would
    change a deviation report after the fact.
    """
    from broiler.services.route_planner import PlannerError, plan_route, split_by_gps
    from broiler.services.routing import RoutingError

    limited = _limited(request)
    if limited:
        return limited

    route = _route_for(request.user, route_id)
    if route is None or not _farms_all_visible(request.user, route):
        return JsonResponse({"error": "Route not found, or not one you may see."},
                            status=404)
    if route.trip_id:
        return JsonResponse(
            {"error": f"Route {route.route_no} has already been driven as trip "
                      f"{route.trip.trip_no}. Its distances are what that trip is "
                      f"measured against. Duplicate it instead."}, status=400)

    stops = list(route.stops.filter(farm__isnull=False).order_by("sequence")
                 .select_related("farm"))
    farms = [s.farm for s in stops]
    routable, missing = split_by_gps(farms)
    if missing:
        return JsonResponse(
            {"error": f"{len(missing)} farm(s) on this round no longer have GPS "
                      f"coordinates: {', '.join(f.farm_name for f in missing)}."},
            status=422)
    if route.start_latitude is None or route.start_longitude is None:
        return JsonResponse({"error": "This round has no starting point to "
                                      "measure from."}, status=400)

    try:
        plan = plan_route(
            start=(route.start_label or "Start", route.start_latitude,
                   route.start_longitude),
            farms=routable, mode=route.mode, roundtrip=route.returns_to_start,
            keep_order=True)
    except PlannerError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    except RoutingError as exc:
        return JsonResponse({"error": str(exc)}, status=exc.status)

    before = float(route.planned_distance_km or 0)
    with transaction.atomic():
        route.stops.all().delete()
        route.planned_distance_km = Decimal(str(plan["distance_km"]))
        route.planned_minutes = int(plan["minutes"])
        route.geometry = plan["geometry"]
        route.provider = plan["provider"] or ""
        route.distance_basis = (FarmRoute.BASIS_ROAD if plan["basis"] == "road"
                                else FarmRoute.BASIS_STRAIGHT)
        route.save()
        FarmRouteStop.objects.bulk_create([
            FarmRouteStop(
                route=route, sequence=s["sequence"], kind=s["kind"],
                farm_id=s["farm_id"], label=s["label"],
                latitude=s["latitude"], longitude=s["longitude"],
                leg_distance_km=Decimal(str(s["leg_distance_km"])),
                leg_minutes=s["leg_minutes"],
                cumulative_distance_km=Decimal(str(s["cumulative_distance_km"])),
                cumulative_minutes=s["cumulative_minutes"],
                priority=s.get("priority") or "",
            ) for s in plan["stops"]
        ])
    return JsonResponse({
        "id": route.id, "route_no": route.route_no,
        "distance_km": plan["distance_km"], "minutes": plan["minutes"],
        "was_km": round(before, 2),
        "changed_km": round(plan["distance_km"] - before, 2),
        "estimated": plan["estimated"],
    })


# --- route templates -------------------------------------------------------


@login_required
def route_templates_list(request):
    """GET — templates the current user may see, for the Load Template picker."""
    allowed = set(branches_for(request.user, Branch.objects.all())
                  .values_list("id", flat=True))
    templates = (FarmRoute.objects
                 .filter(is_template=True)
                 .filter(Q(branch_id__isnull=True) | Q(branch_id__in=allowed))
                 .select_related("branch", "supervisor")
                 .order_by("template_name", "-created_at"))
    return JsonResponse({"templates": [
        {
            "id": t.id,
            "name": t.template_name or t.route_no,
            "branch": t.branch.branch_name if t.branch_id else "",
            "supervisor": t.supervisor.name if t.supervisor_id else "",
            "farm_count": t.farm_count,
            "distance_km": float(t.planned_distance_km),
            "mode": t.mode,
        } for t in templates
    ]})


@login_required
@require_POST
def route_save_as_template(request):
    """POST — mark an existing route as a template, or save the current plan
    as a new template route."""
    try:
        payload = _posted(request)
        template_name = _route_name(payload.get("template_name"))
        if not template_name:
            raise RouteRefused("Give the template a name.")

        route_id = _int(payload.get("route_id"))
        if route_id:
            route = _route_for(request.user, route_id)
            if route is None or not _farms_all_visible(request.user, route):
                raise RouteRefused("Route not found.", 404)
            route.is_template = True
            route.template_name = template_name
            route.save(update_fields=["is_template", "template_name"])
            return JsonResponse({"id": route.id, "template_name": route.template_name})

        if not (isinstance(payload.get("plan"), dict) and payload["plan"].get("stops")):
            raise RouteRefused("Calculate a route before saving it as a template.")
        branch, supervisor = _places(request.user, payload)
        date = _route_date(payload)
        plan, start, mode, roundtrip = _rebuilt_round(request.user, payload)
    except RouteRefused as exc:
        return _refusal(exc)

    branch = branch or _shared_branch(request.user, plan)
    route = save_route(plan, name=template_name, date=date, branch=branch, supervisor=supervisor,
                       mode=mode, start=start, roundtrip=roundtrip, created_by=request.user,
                       status=FarmRoute.STATUS_DRAFT)
    route.is_template = True
    route.template_name = template_name
    route.save(update_fields=["is_template", "template_name"])
    return JsonResponse({"id": route.id, "template_name": route.template_name})


@login_required
def supervisor_live_positions(request):
    """GET — live GPS of supervisors with active routes, for the map overlay."""
    from tracking.models import EmployeeLiveLocation

    today = timezone.localdate()
    active_routes = (FarmRoute.objects
                     .filter(status=FarmRoute.STATUS_STARTED, date=today,
                             supervisor__isnull=False)
                     .select_related("supervisor", "branch"))
    allowed = set(branches_for(request.user, Branch.objects.all())
                  .values_list("id", flat=True))
    active_routes = [r for r in active_routes
                     if r.branch_id is None or r.branch_id in allowed]
    if not active_routes:
        return JsonResponse({"supervisors": []})

    emp_to_route = {}
    for r in active_routes:
        if r.supervisor.employee_id:
            emp_to_route[r.supervisor.employee_id] = r

    if not emp_to_route:
        return JsonResponse({"supervisors": []})

    locations = (EmployeeLiveLocation.objects
                 .filter(employee_id__in=emp_to_route.keys())
                 .select_related("employee"))
    result = []
    for loc in locations:
        route = emp_to_route[loc.employee_id]
        result.append({
            "supervisor_id": route.supervisor_id,
            "name": route.supervisor.name,
            "branch": route.branch.branch_name if route.branch_id else "",
            "route_no": route.route_no,
            "latitude": float(loc.latitude),
            "longitude": float(loc.longitude),
            "speed_kmh": loc.speed_kmh,
            "battery_pct": loc.battery_pct,
            "status": loc.status,
            "recorded_at": loc.recorded_at.isoformat() if loc.recorded_at else None,
        })
    return JsonResponse({"supervisors": result})


@login_required
def auto_suggest_farms(request):
    """GET — rank farms by visit urgency for auto-scheduling.

    Farms with active batches that have not been visited recently score highest.
    Priority weight amplifies the score so a critical farm always beats a normal
    one at the same staleness.
    """
    from hr.models import SupervisorTripVisit

    user = request.user
    farms = _visible_farms(user).annotate(
        active_batches=Count("broiler_batches",
                             filter=Q(broiler_batches__end_date__isnull=True,
                                      broiler_batches__is_closed=False),
                             distinct=True)).filter(active_batches__gt=0)

    branch_id = _int(request.GET.get("branch"))
    supervisor_id = _int(request.GET.get("supervisor"))
    if branch_id:
        farms = farms.filter(branch_id=branch_id)
    if supervisor_id:
        farms = farms.filter(supervisor_id=supervisor_id)

    max_farms = min(_int(request.GET.get("limit")) or 15, 50)

    today = timezone.localdate()
    last_visits = dict(
        SupervisorTripVisit.objects
        .filter(farm__in=farms, checked_in_at__isnull=False)
        .values("farm_id")
        .annotate(last=Max("checked_in_at"))
        .values_list("farm_id", "last")
    )

    PRIORITY_WEIGHT = {"critical": 3.0, "high": 2.0, "normal": 1.0}

    scored = []
    for farm in farms:
        if farm.farm_latitude is None or farm.farm_longitude is None:
            continue
        has_batch = farm.active_batches > 0
        last = last_visits.get(farm.id)
        if last:
            days_since = (today - timezone.localdate(last)).days
        else:
            days_since = 999
        weight = PRIORITY_WEIGHT.get(farm.visit_priority, 1.0)
        batch_boost = 2.0 if has_batch else 1.0
        score = days_since * weight * batch_boost
        scored.append((score, days_since, farm))

    scored.sort(key=lambda t: -t[0])
    top = scored[:max_farms]

    return JsonResponse({"farms": [
        {
            "id": farm.id,
            "name": farm.farm_name,
            "code": farm.farm_code or "",
            "branch": farm.branch.branch_name if farm.branch_id else "",
            "supervisor": farm.supervisor.name if farm.supervisor_id else "",
            "priority": farm.visit_priority,
            "days_since_visit": days_since,
            "score": round(score, 1),
        }
        for score, days_since, farm in top
    ]})


@login_required
def visit_analytics(request):
    """Broiler > Utilities > Visit Analytics Dashboard."""
    return render(request, "farm_visit_analytics.html", {
        "active_tab": "visit_analytics",
        "branches": branches_for(request.user, Branch.objects.order_by("branch_name")),
        "supervisors": supervisors_for(request.user, Supervisor.objects.order_by("name")),
    })


@login_required
def visit_analytics_data(request):
    """GET — aggregated visit metrics for the analytics charts."""
    from django.db.models import Avg, F
    from django.db.models.functions import ExtractWeekDay, TruncDate
    from hr.models import SupervisorTripVisit

    user = request.user
    branch_id = _int(request.GET.get("branch"))
    supervisor_id = _int(request.GET.get("supervisor"))
    from_date = (request.GET.get("from_date") or "").strip()
    to_date = (request.GET.get("to_date") or "").strip()

    allowed = set(farms_for(user, BroilerFarm.objects.all())
                  .values_list("id", flat=True))
    visits = (SupervisorTripVisit.objects
              .filter(farm_id__in=allowed, checked_in_at__isnull=False)
              .select_related("trip", "farm", "farm__branch", "farm__supervisor"))
    if branch_id:
        visits = visits.filter(farm__branch_id=branch_id)
    if supervisor_id:
        visits = visits.filter(farm__supervisor_id=supervisor_id)
    if from_date:
        visits = visits.filter(trip__date__gte=from_date)
    if to_date:
        visits = visits.filter(trip__date__lte=to_date)

    # 1. Visits per day (line chart)
    daily = list(
        visits.annotate(day=TruncDate("checked_in_at"))
        .values("day").annotate(count=Count("id"))
        .order_by("day")
    )

    # 2. Visit duration distribution (bar chart — bucketed)
    durations = list(visits.filter(duration_minutes__gt=0)
                     .values_list("duration_minutes", flat=True))
    buckets = {"0-10": 0, "10-20": 0, "20-30": 0, "30-45": 0,
               "45-60": 0, "60+": 0}
    for d in durations:
        if d <= 10:
            buckets["0-10"] += 1
        elif d <= 20:
            buckets["10-20"] += 1
        elif d <= 30:
            buckets["20-30"] += 1
        elif d <= 45:
            buckets["30-45"] += 1
        elif d <= 60:
            buckets["45-60"] += 1
        else:
            buckets["60+"] += 1

    # 3. Visits by day of week
    weekday = list(
        visits.annotate(dow=ExtractWeekDay("checked_in_at"))
        .values("dow").annotate(count=Count("id"))
        .order_by("dow")
    )

    # 4. Supervisor coverage (top 15)
    sup_coverage = list(
        visits.filter(farm__supervisor__isnull=False)
        .values(name=F("farm__supervisor__name"))
        .annotate(visit_count=Count("id"),
                  avg_duration=Avg("duration_minutes"))
        .order_by("-visit_count")[:15]
    )

    # 5. Route efficiency — planned vs actual distance
    routes = (FarmRoute.objects.filter(trip__isnull=False)
              .select_related("trip", "supervisor"))
    route_allowed = set(branches_for(user, Branch.objects.all())
                        .values_list("id", flat=True))
    routes = routes.filter(Q(branch__isnull=True) | Q(branch_id__in=route_allowed))
    if branch_id:
        routes = routes.filter(branch_id=branch_id)
    if supervisor_id:
        routes = routes.filter(supervisor_id=supervisor_id)
    if from_date:
        routes = routes.filter(date__gte=from_date)
    if to_date:
        routes = routes.filter(date__lte=to_date)

    efficiency = []
    for r in routes.order_by("date")[:100]:
        planned = float(r.planned_distance_km or 0)
        actual = float(getattr(r.trip, "distance_km", 0) or 0)
        if planned > 0:
            efficiency.append({
                "date": r.date.isoformat(),
                "route_no": r.route_no,
                "planned_km": round(planned, 1),
                "actual_km": round(actual, 1),
                "efficiency": round(planned / actual * 100, 1) if actual else None,
            })

    # 6. Summary stats
    total_visits = visits.count()
    avg_dur = visits.filter(duration_minutes__gt=0).aggregate(
        avg=Avg("duration_minutes"))["avg"]
    unique_farms = visits.values("farm_id").distinct().count()
    total_farms = len(allowed)

    return JsonResponse({
        "daily": [{"date": d["day"].isoformat(), "count": d["count"]} for d in daily],
        "duration_buckets": buckets,
        "weekday": {d["dow"]: d["count"] for d in weekday},
        "supervisor_coverage": sup_coverage,
        "efficiency": efficiency,
        "summary": {
            "total_visits": total_visits,
            "avg_duration": round(avg_dur, 1) if avg_dur else None,
            "unique_farms_visited": unique_farms,
            "total_farms": total_farms,
            "coverage_pct": round(unique_farms / total_farms * 100, 1) if total_farms else 0,
        },
    })


@login_required
def farm_distances_from_start(request):
    """GET: road distance from a start point to each visible farm."""
    limited = _limited(request)
    if limited:
        return limited
    lat = request.GET.get("lat")
    lng = request.GET.get("lng")
    if lat is None or lng is None:
        return JsonResponse({"error": "Start point required."}, status=400)
    start = _coordinate(lat, lng)
    if start is None:
        return JsonResponse({"error": "Invalid coordinates."}, status=400)

    farms = _visible_farms(request.user)
    branch_id = _int(request.GET.get("branch"))
    supervisor_id = _int(request.GET.get("supervisor"))
    if branch_id:
        farms = farms.filter(branch_id=branch_id)
    if supervisor_id:
        farms = farms.filter(supervisor_id=supervisor_id)

    pins = [(f.id, _coordinate(f.farm_latitude, f.farm_longitude)) for f in farms]
    pins = [(farm_id, pin) for farm_id, pin in pins if pin is not None]
    if not pins:
        return JsonResponse({"distances": {}})

    # One row of the distance table, not the whole square: a paid provider
    # charges for every pair, and caps how many it takes at once.
    try:
        answer = farm_distance.table([start], [pin for _farm_id, pin in pins])
    except RoutingError as exc:
        return JsonResponse({"error": str(exc)}, status=exc.status)
    distances = {farm_id: round(km, 1)
                 for (farm_id, _pin), km in zip(pins, answer["distance_km"][0])
                 if km is not None}
    return JsonResponse({"distances": distances, "basis": answer["basis"]})


@login_required
def route_load_template(request, route_id):
    """GET — return a template's farm IDs so the planner can pre-select them."""
    route = _route_for(request.user, route_id)
    if route is None or not route.is_template:
        return JsonResponse({"error": "Template not found."}, status=404)
    farm_ids = list(route.stops.filter(farm__isnull=False)
                    .order_by("sequence")
                    .values_list("farm_id", flat=True))
    return JsonResponse({
        "id": route.id,
        "template_name": route.template_name or route.route_no,
        "farm_ids": farm_ids,
        "branch_id": route.branch_id,
        "supervisor_id": route.supervisor_id,
        "mode": route.mode,
    })
