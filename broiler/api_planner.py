"""The Farm Map & Route Planner, for the phone's own screen.

Every figure and every write is the web planner's: each view here checks the right the web page
asks for and hands the request to the web view behind the same button, so a route calculated or
saved from a phone and one from a desk cannot differ.
"""
from __future__ import annotations

from django.conf import settings
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from api.viewsets import V1ViewMixin
from broiler import views_route_planner as web
from broiler.models import Branch, BroilerFarm, FarmRoute, Supervisor
from user.access import missing_write_right, user_can
from user.api import _web_answer
from user.services.scoping import branches_for, supervisors_for

TAB = "farm_map_planner"


class _Planner(V1ViewMixin, APIView):
    """Only for somebody who may open the planner."""

    permission_classes = [IsAuthenticated]

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if not user_can(request.user, TAB, "view"):
            raise PermissionDenied("You do not have access to the Map & Route Planner.")

    def need_to_save(self):
        if missing_write_right(self.request.user, TAB, "create") is not None:
            raise PermissionDenied("You do not have the right to save routes.")


class PlannerOptionsView(_Planner):
    """GET /broiler/planner/options — the filters' choices and what this user may do."""

    def get(self, request):
        user = request.user
        branches = branches_for(user, Branch.objects.order_by("branch_name"))
        supervisors = supervisors_for(user, Supervisor.objects.order_by("name"))
        return Response({
            "branches": [{"id": b.id, "name": b.branch_name,
                          "latitude": b.latitude, "longitude": b.longitude} for b in branches],
            "supervisors": [{"id": s.id, "name": s.name, "branch_id": s.branch_id} for s in supervisors],
            "priorities": [{"value": v, "label": str(n)} for v, n in BroilerFarm.VISIT_PRIORITY_CHOICES],
            "modes": [{"value": v, "label": str(n)} for v, n in FarmRoute.MODE_CHOICES],
            # The website's own street map.
            "tiles": {"url": settings.MAP_TILE_URL, "attribution": settings.MAP_TILE_ATTRIBUTION,
                      "max_zoom": settings.MAP_TILE_MAX_ZOOM},
            "can": {
                "save": missing_write_right(user, TAB, "create") is None,
                "capture": user_can(user, "farm_location_capture_list", "view"),
                "farm": user_can(user, "branch_farm", "view"),
            },
        })


class PlannerFarmsView(_Planner):
    """GET /broiler/planner/farms — the pins and the farms with no GPS, filtered as the web filters."""

    def get(self, request):
        return _web_answer(web.farm_map_data(request._request))


class PlannerBatchView(_Planner):
    """GET /broiler/planner/farms/<id>/batch — the live flock behind a pin."""

    def get(self, request, farm_id):
        return _web_answer(web.farm_map_batch(request._request, farm_id))


class PlannerCalculateView(_Planner):
    """POST /broiler/planner/calculate — work out a round. Writes nothing."""

    def post(self, request):
        return _web_answer(web.farm_route_calculate(request._request))


class PlannerSaveView(_Planner):
    """POST /broiler/planner/save — Save Route."""

    def post(self, request):
        self.need_to_save()
        return _web_answer(web.farm_route_save(request._request))


class PlannerTemplatesView(_Planner):
    """GET the saved templates; POST saves the calculated round as one."""

    def get(self, request):
        return _web_answer(web.route_templates_list(request._request))

    def post(self, request):
        self.need_to_save()
        return _web_answer(web.route_save_as_template(request._request))


class PlannerTemplateView(_Planner):
    """GET /broiler/planner/templates/<id> — the farms a template picks."""

    def get(self, request, route_id):
        return _web_answer(web.route_load_template(request._request, route_id))


class PlannerSuggestView(_Planner):
    """GET /broiler/planner/suggest — the farms most overdue for a visit."""

    def get(self, request):
        return _web_answer(web.auto_suggest_farms(request._request))


class PlannerDistancesView(_Planner):
    """GET /broiler/planner/distances?lat=&lng= — road distance from the start to each farm."""

    def get(self, request):
        return _web_answer(web.farm_distances_from_start(request._request))


class PlannerLiveView(_Planner):
    """GET /broiler/planner/live — supervisors out on a started route today."""

    def get(self, request):
        return _web_answer(web.supervisor_live_positions(request._request))


def planner_urls() -> list:
    from django.urls import path

    base = "broiler/planner/"
    return [path(base + route, view.as_view(), name=f"broiler-planner-{name}") for route, view, name in (
        ("options", PlannerOptionsView, "options"),
        ("farms", PlannerFarmsView, "farms"),
        ("farms/<int:farm_id>/batch", PlannerBatchView, "batch"),
        ("calculate", PlannerCalculateView, "calculate"),
        ("save", PlannerSaveView, "save"),
        ("templates", PlannerTemplatesView, "templates"),
        ("templates/<int:route_id>", PlannerTemplateView, "template"),
        ("suggest", PlannerSuggestView, "suggest"),
        ("distances", PlannerDistancesView, "distances"),
        ("live", PlannerLiveView, "live"),
    )]
