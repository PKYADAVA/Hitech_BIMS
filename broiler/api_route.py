"""The supervisor's own round, for the phone.

The planner is planned in the office and driven in the field, and the field
half is what this is: the day's route as a list of calls, and the two actions a
supervisor takes at each one — arriving and leaving. There is deliberately no
map here. A supervisor checking in is standing at the farm gate; what they need
is the next farm's name, its distance, and a button, not a tile layer over a
patchy signal.

Everything reuses ``broiler.services.route_trip``, which the web side uses too,
so a check-in from a phone and a check-in from a desk are the same write. What
is different is only the authentication — JWT here, a session there — and who
the caller is allowed to be.

**A supervisor sees their own round.** The web endpoints scope by branch
because a manager is looking at other people's days; here the caller *is* the
supervisor, so the default is their own routes and nobody else's. A back-office
login with no employee record behind it falls back to the branch scope, which
is what makes this usable from a tablet in the office as well.
"""
from __future__ import annotations

from django.utils import timezone
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from api.viewsets import V1ViewMixin
from broiler.models import Branch, FarmRoute, format_minutes
from broiler.services.route_planner import PlannerError
from broiler.services.routing import RoutingError
from broiler.services.supervisor_round import (accept_round, start_options,
                                               suggest_round)
from broiler.services.route_trip import TripError, check_in, check_out, create_trip, deviation


def _my_supervisor(user):
    """The Supervisor record behind this login, if there is one.

    Farm → Supervisor → Employee → User is the chain the ERP already keeps;
    this walks it backwards from the login.
    """
    from broiler.models import Supervisor

    return (Supervisor.objects.filter(employee__user=user)
            .select_related("employee", "branch").first())


def _visible_routes(user):
    """Routes this caller may act on.

    Their own if they are a supervisor; otherwise whatever their branch scope
    allows, so the office can drive the same endpoints.
    """
    from user.services.scoping import branches_for

    routes = (FarmRoute.objects
              .select_related("branch", "supervisor", "trip")
              .prefetch_related("stops__farm"))
    supervisor = _my_supervisor(user)
    if supervisor is not None:
        return routes.filter(supervisor=supervisor)
    allowed = set(branches_for(user, Branch.objects.all()).values_list("id", flat=True))
    return routes.filter(branch_id__in=allowed)


def _checked_out_farm_ids(route):
    """Farms this round has already been checked out of.

    One query for the whole round rather than one per stop: the phone polls
    this payload, so a dozen farms was a dozen extra queries every time a
    supervisor's screen refreshed.
    """
    if not route.trip_id:
        return set()
    return set(route.trip.visits
               .filter(checked_out_at__isnull=False)
               .values_list("farm_id", flat=True))


def _stop_payload(stop, left_ids):
    farm = stop.farm
    return {
        "sequence": stop.sequence,
        "kind": stop.kind,
        "farm_id": stop.farm_id,
        "farm_code": farm.farm_code if stop.farm_id else "",
        "label": stop.label or (farm.farm_name if stop.farm_id else ""),
        "latitude": stop.latitude,
        "longitude": stop.longitude,
        "leg_distance_km": float(stop.leg_distance_km or 0),
        "leg_minutes": stop.leg_minutes,
        "cumulative_distance_km": float(stop.cumulative_distance_km or 0),
        "priority": stop.priority or "",
        "visited_at": stop.visited_at.isoformat() if stop.visited_at else None,
        # What the phone puts on the button. Worked out here rather than in the
        # app so the two cannot disagree about whether a call is still open.
        "state": ("done" if stop.visited_at and stop.farm_id in left_ids
                  else "here" if stop.visited_at else "pending"),
    }


def _route_payload(route):
    stops = list(route.stops.all())
    left_ids = _checked_out_farm_ids(route)
    return {
        "id": route.id,
        "route_no": route.route_no,
        "date": route.date.isoformat(),
        "status": route.status,
        "supervisor": route.supervisor.name if route.supervisor_id else "",
        "branch": route.branch.branch_name if route.branch_id else "",
        "start_label": route.start_label,
        "start_latitude": route.start_latitude,
        "start_longitude": route.start_longitude,
        "farm_count": route.farm_count,
        "distance_km": float(route.planned_distance_km or 0),
        "minutes": route.planned_minutes,
        "duration_label": route.duration_label,
        # An estimate says so all the way down to the phone, so a supervisor is
        # never quoted a straight-line figure as though it were a road one.
        "estimated": route.distance_basis == FarmRoute.BASIS_STRAIGHT,
        "trip_id": route.trip_id,
        "trip_no": route.trip.trip_no if route.trip_id else "",
        "stops": [_stop_payload(s, left_ids) for s in stops],
    }


class MyRouteView(V1ViewMixin, APIView):
    """GET /api/v1/broiler/my-route[?date=YYYY-MM-DD] — the day's round.

    Answers with the route rather than a list of them: a supervisor drives one
    round a day, and a screen that made them pick from a list before showing
    the first farm would be a screen in the way. When there is more than one
    the earliest unfinished wins, which is the one they are on.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        day = (request.query_params.get("date") or "").strip()
        routes = _visible_routes(request.user)
        routes = routes.filter(date=day) if day else routes.filter(
            date=timezone.localdate())
        route = (routes.exclude(status=FarmRoute.STATUS_CANCELLED)
                 .order_by("status", "id").first())
        if route is None:
            return Response({"route": None,
                             "message": "No round is planned for this day."})
        return Response({"route": _route_payload(route),
                         "deviation": deviation(route)})


def _suggestion_payload(result):
    plan = result["plan"]
    if plan is None:
        return None
    return {
        "farms": result["farms"],
        "stops": plan["stops"],
        "farm_count": plan["farm_count"],
        "distance_km": plan["distance_km"],
        "minutes": plan["minutes"],
        "duration_label": format_minutes(plan["minutes"]),
        # An estimate says so on the phone, as it does on a saved round.
        "estimated": plan["estimated"],
        # True when the branch has no pin and the middle of the farms stood in for it.
        "start_derived": plan.get("start_derived", False),
        "start_note": plan.get("start_note", ""),
        # Which starting point this is (branch, centre or here).
        "start_choice": plan.get("start_choice", "branch"),
        "notes": plan["priority_notes"],
        "left_out": result["left_out"],
        "max_farms": result["max_farms"],
        "max_km": result["max_km"],
    }


def _start_args(data):
    """The starting point asked for: ``(choice, (lat, lng) or None)``."""
    choice = str(data.get("start") or "").strip() or None
    lat, lng = data.get("lat"), data.get("lng")
    here = (lat, lng) if lat not in (None, "") and lng not in (None, "") else None
    return choice, here


def _planned_today(supervisor):
    return (FarmRoute.objects
            .filter(supervisor=supervisor, date=timezone.localdate(), is_template=False)
            .exclude(status=FarmRoute.STATUS_CANCELLED))


def _supervisors_in_scope(user):
    """Supervisors in the branches this login may see, by name."""
    from broiler.models import Supervisor
    from user.services.scoping import branches_for

    allowed = branches_for(user, Branch.objects.all()).values_list("id", flat=True)
    return list(Supervisor.objects.filter(branch_id__in=list(allowed))
                .select_related("branch").order_by("name"))


class RoundSuggestionView(V1ViewMixin, APIView):
    """GET /api/v1/broiler/my-route/suggestion: a round for today, chosen for the supervisor.

    Only offered to a supervisor with nothing planned for today. The GET writes
    nothing: the same farms are saved as the day's round by the POST, when the
    supervisor says yes.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        supervisor = _my_supervisor(request.user)
        if supervisor is None:
            return self._office_preview(request)
        if _planned_today(supervisor).exists():
            return Response({"suggestion": None, "has_round": True,
                             "message": "A round is already planned for today."})
        choice, here = _start_args(request.query_params)
        result = suggest_round(supervisor, start_choice=choice, here=here)
        return Response({"suggestion": _suggestion_payload(result),
                         "start_options": start_options(supervisor),
                         "message": result["message"],
                         "gps_missing": result["gps_missing"]})

    def _office_preview(self, request):
        """A login with no supervisor behind it: look at a supervisor's suggestion.

        Read-only. The office sees what the supervisor will be offered, so a
        missing branch pin or farm location can be fixed before the morning.
        Saving the round stays with the supervisor's own login.
        """
        choices = _supervisors_in_scope(request.user)
        base = {"suggestion": None, "preview": True, "supervisors": [
            {"id": s.id, "name": s.name, "branch": s.branch.branch_name}
            for s in choices]}
        wanted = (request.query_params.get("supervisor") or "").strip()
        if not wanted:
            base["message"] = ("Choose a supervisor to see the round the phone "
                               "would suggest for them today."
                               if choices else
                               "There is no supervisor in your branches to show a round for.")
            return Response(base)
        try:
            supervisor = next(s for s in choices if str(s.id) == wanted)
        except StopIteration:
            base["message"] = "That supervisor is not in your branches."
            return Response(base)
        base["supervisor"] = {"id": supervisor.id, "name": supervisor.name,
                              "branch": supervisor.branch.branch_name}
        if _planned_today(supervisor).exists():
            base["has_round"] = True
            base["message"] = f"{supervisor.name} already has a round planned for today."
            return Response(base)
        # The office has no position that means anything for a supervisor's day.
        choice, _here = _start_args(request.query_params)
        result = suggest_round(supervisor, start_choice=choice)
        base.update({"suggestion": _suggestion_payload(result),
                     "start_options": start_options(supervisor, allow_here=False),
                     "message": result["message"],
                     "gps_missing": result["gps_missing"]})
        return Response(base)

    def post(self, request):
        """Accept: save the chosen farms as today's round."""
        supervisor = _my_supervisor(request.user)
        if supervisor is None:
            return Response({"error": "A suggested round is made for a supervisor's own login."},
                            status=404)
        if _planned_today(supervisor).exists():
            return Response({"error": "A round is already planned for today."}, status=409)
        ids = request.data.get("farm_ids")
        if not isinstance(ids, list):
            return Response({"error": "Choose the farms for the round."}, status=400)
        choice, here = _start_args(request.data)
        try:
            route = accept_round(supervisor, [int(i) for i in ids], user=request.user,
                                 start_choice=choice, here=here)
        except (TypeError, ValueError):
            return Response({"error": "Those farm ids are not numbers."}, status=400)
        except PlannerError as exc:
            return Response({"error": str(exc)}, status=400)
        except RoutingError as exc:
            return Response({"error": str(exc)}, status=503)
        route = _visible_routes(request.user).get(pk=route.pk)
        return Response({"route": _route_payload(route)}, status=201)


class RouteActionView(V1ViewMixin, APIView):
    """Base for the three things a supervisor does to a round from the road."""

    permission_classes = [IsAuthenticated]

    def get_route(self, request, pk):
        return _visible_routes(request.user).filter(pk=pk).first()

    def fail(self, message, status=400):
        return Response({"error": message}, status=status)


class StartTripView(RouteActionView):
    """POST /api/v1/broiler/routes/<pk>/start-trip — raise the day's trip."""

    def post(self, request, pk):
        route = self.get_route(request, pk)
        if route is None:
            return self.fail("That round is not yours to start.", 404)
        try:
            trip = create_trip(route, created_by=request.user)
        except TripError as exc:
            return self.fail(str(exc))
        return Response({"trip_id": trip.id, "trip_no": trip.trip_no,
                         "route": _route_payload(route)})


class CheckInView(RouteActionView):
    """POST /api/v1/broiler/routes/<pk>/check-in — arrived at a farm.

    The phone sends its own fix. It is recorded as given: where the supervisor
    actually was is the evidence, and correcting it towards the farm's pin
    would destroy the only thing that makes a check-in worth anything.
    """

    def post(self, request, pk):
        return self._act(request, pk, check_in)

    def _act(self, request, pk, action):
        route = self.get_route(request, pk)
        if route is None:
            return self.fail("That round is not yours.", 404)
        farm_id = request.data.get("farm_id")
        if not farm_id:
            return self.fail("Which farm?")
        try:
            visit = action(route, int(farm_id),
                           latitude=request.data.get("latitude"),
                           longitude=request.data.get("longitude"))
        except TripError as exc:
            return self.fail(str(exc))
        except (TypeError, ValueError):
            return self.fail("That farm id is not a number.")
        route.refresh_from_db()
        payload = {
            "farm_id": visit.farm_id,
            "checked_in_at": (visit.checked_in_at.isoformat()
                              if visit.checked_in_at else None),
            "checked_out_at": (visit.checked_out_at.isoformat()
                               if visit.checked_out_at else None),
            "duration_minutes": visit.duration_minutes,
            "route": _route_payload(route),
        }
        lat = request.data.get("latitude")
        lng = request.data.get("longitude")
        if lat is not None and lng is not None and visit.farm:
            farm = visit.farm
            if farm.farm_latitude is not None and farm.farm_longitude is not None:
                from tracking.services.geo import haversine_km
                from broiler.services.route_trip import GEOFENCE_RADIUS_M
                dist_m = haversine_km(
                    float(lat), float(lng),
                    farm.farm_latitude, farm.farm_longitude) * 1000
                payload["distance_from_farm_m"] = round(dist_m, 1)
                payload["geofence_ok"] = dist_m <= GEOFENCE_RADIUS_M
        return Response(payload)


class CheckOutView(CheckInView):
    """POST /api/v1/broiler/routes/<pk>/check-out — leaving the farm."""

    def post(self, request, pk):
        response = self._act(request, pk, check_out)
        if response.status_code == 200:
            farm_id = request.data.get("farm_id")
            route = self.get_route(request, pk)
            if route and farm_id:
                try:
                    current = (route.stops.filter(farm_id=int(farm_id))
                               .order_by("sequence").first())
                    if current:
                        nxt = (route.stops
                               .filter(sequence__gt=current.sequence,
                                       farm__isnull=False,
                                       visited_at__isnull=True)
                               .order_by("sequence").first())
                        if nxt:
                            response.data["next_farm"] = {
                                "farm_id": nxt.farm_id,
                                "label": nxt.label,
                                "distance_km": float(nxt.leg_distance_km or 0),
                                "eta_minutes": nxt.leg_minutes or 0,
                            }
                except Exception:
                    pass
        return response


def route_urls() -> list:
    """URL patterns for the supervisor's own round."""
    from django.urls import path

    return [
        path("broiler/my-route", MyRouteView.as_view(), name="broiler-my-route"),
        path("broiler/my-route/suggestion", RoundSuggestionView.as_view(),
             name="broiler-my-route-suggestion"),
        path("broiler/routes/<int:pk>/start-trip", StartTripView.as_view(),
             name="broiler-route-start-trip"),
        path("broiler/routes/<int:pk>/check-in", CheckInView.as_view(),
             name="broiler-route-check-in"),
        path("broiler/routes/<int:pk>/check-out", CheckOutView.as_view(),
             name="broiler-route-check-out"),
    ]
