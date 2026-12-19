"""Route History and Route & Visit Reports, for the phone's own screens.

Each figure is the web page's own: the history list is the same query
(``views_route_planner.history_routes``), a round's stops and its three actions
are the web views behind the same buttons, and a report is the same builder the
page and its Excel file use. Every address asks for the right the web page asks
for, so what a phone shows and what a desk shows cannot differ.
"""
from __future__ import annotations

from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from api.viewsets import V1ViewMixin
from broiler import views_route_planner as web
from broiler.models import Branch, FarmRoute, Supervisor
from broiler.services import route_reports as reports
from user.access import missing_write_right, user_can
from user.api import _web_answer
from user.services.scoping import branches_for, supervisors_for

HISTORY_TAB = "route_history"
REPORTS_TAB = "route_reports"
ANALYTICS_TAB = "visit_analytics"
#: The most rounds one answer carries, as the web page's.
HISTORY_LIMIT = 300


def _options(user):
    return {
        "branches": [{"id": b.id, "name": b.branch_name}
                     for b in branches_for(user, Branch.objects.order_by("branch_name"))],
        "supervisors": [{"id": s.id, "name": s.name, "branch_id": s.branch_id}
                        for s in supervisors_for(user, Supervisor.objects.order_by("name"))],
    }


class _Screen(V1ViewMixin, APIView):
    """Only for somebody who may open the screen on the web."""

    permission_classes = [IsAuthenticated]
    tab = ""
    refusal = ""

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if not user_can(request.user, self.tab, "view"):
            raise PermissionDenied(self.refusal)

    def need(self, operation, words):
        if missing_write_right(self.request.user, self.tab, operation) is not None:
            raise PermissionDenied(f"You do not have the right to {words}.")


class _History(_Screen):
    tab = HISTORY_TAB
    refusal = "You do not have access to Route History."


def _row(route):
    return {
        "id": route.id, "route_no": route.route_no, "date": route.date.isoformat(),
        "name": route.name,
        "branch": route.branch.branch_name if route.branch_id else "",
        "supervisor": route.supervisor.name if route.supervisor_id else "",
        "farms": sum(1 for stop in route.stops.all() if stop.farm_id),
        "distance_km": float(route.planned_distance_km),
        "estimated": route.distance_basis == "straight",
        "duration": route.duration_label,
        "mode": route.get_mode_display(),
        "status": route.status, "status_label": route.get_status_display(),
        "trip_no": route.trip.trip_no if route.trip_id else "",
        "has_trip": bool(route.trip_id),
        "created_by": route.created_by.username if route.created_by_id else "",
    }


class RouteHistoryView(_History):
    """GET /broiler/route-history — the saved rounds, filtered as the web page filters."""

    def get(self, request):
        routes = web.history_routes(request.user, request.query_params)[0]
        user = request.user
        return Response({
            "routes": [_row(r) for r in routes[:HISTORY_LIMIT]],
            **_options(user),
            "statuses": [{"value": v, "label": str(n)} for v, n in FarmRoute.STATUS_CHOICES],
            "can": {
                "duplicate": missing_write_right(user, HISTORY_TAB, "create") is None,
                "recalculate": missing_write_right(user, HISTORY_TAB, "change") is None,
                # Starting a trip is field work: the web asks no more than the right to open the page.
                "start": True,
            },
        })


class RouteDetailView(_History):
    """GET /broiler/route-history/<id> — one round: its stops and how the drive compared."""

    def get(self, request, route_id):
        return _web_answer(web.route_detail(request._request, route_id))


class RouteDuplicateView(_History):
    """POST /broiler/route-history/<id>/duplicate — copy the round onto today."""

    def post(self, request, route_id):
        self.need("create", "copy a route")
        return _web_answer(web.route_duplicate(request._request, route_id))


class RouteRecalculateView(_History):
    """POST /broiler/route-history/<id>/recalculate — measure the same farms again."""

    def post(self, request, route_id):
        self.need("change", "recalculate a route")
        return _web_answer(web.route_recalculate(request._request, route_id))


class RouteStartTripView(_History):
    """POST /broiler/route-history/<id>/start-trip — create the trip the round is driven as."""

    def post(self, request, route_id):
        return _web_answer(web.route_start_trip(request._request, route_id))


class RouteReportsView(_Screen):
    """GET /broiler/route-reports — the picker's choices, and one report once ``report`` is asked for."""

    tab = REPORTS_TAB
    refusal = "You do not have access to Route & Visit Reports."

    def get(self, request):
        params = request.query_params
        key = (params.get("report") or "").strip()
        answer = {
            "reports": [{"key": k, "label": label} for k, label in reports.REPORTS],
            **_options(request.user),
            "report": None,
        }
        if key not in reports.BUILDERS:
            return Response(answer)
        filters = {
            "branch": web._int(params.get("branch")),
            "supervisor": web._int(params.get("supervisor")),
            "from_date": (params.get("from_date") or "").strip() or None,
            "to_date": (params.get("to_date") or "").strip() or None,
        }
        columns, rows, summary = reports.build(key, request.user, filters)
        answer["report"] = {
            "key": key, "label": dict(reports.REPORTS)[key],
            "columns": columns,
            "rows": [[None if cell is None else str(cell) for cell in row] for row in rows],
            "summary": [{"label": str(label), "value": None if value is None else str(value)}
                        for label, value in summary.items()],
        }
        return Response(answer)


class VisitAnalyticsView(_Screen):
    """GET /broiler/visit-analytics — the Visit Analytics Dashboard's figures, with the filters' choices."""

    tab = ANALYTICS_TAB
    refusal = "You do not have access to Visit Analytics."

    def get(self, request):
        import json

        data = json.loads(web.visit_analytics_data(request._request).content)
        return Response({**data, **_options(request.user)})


def route_screen_urls() -> list:
    from django.urls import path

    return [
        path("broiler/route-history", RouteHistoryView.as_view(), name="broiler-route-history"),
        path("broiler/route-history/<int:route_id>", RouteDetailView.as_view(),
             name="broiler-route-history-detail"),
        path("broiler/route-history/<int:route_id>/duplicate", RouteDuplicateView.as_view(),
             name="broiler-route-history-duplicate"),
        path("broiler/route-history/<int:route_id>/recalculate", RouteRecalculateView.as_view(),
             name="broiler-route-history-recalculate"),
        path("broiler/route-history/<int:route_id>/start-trip", RouteStartTripView.as_view(),
             name="broiler-route-history-start-trip"),
        path("broiler/route-reports", RouteReportsView.as_view(), name="broiler-route-reports"),
        path("broiler/visit-analytics", VisitAnalyticsView.as_view(), name="broiler-visit-analytics"),
    ]
