"""The Farm Distance Finder, for the phone's own screen.

Every figure is the website Finder's: each view here checks the right the web page asks for and hands
the request to the web view behind the same button, so a distance measured from a phone and one
measured at a desk cannot differ. That includes the routing allowance, the per-login request limit,
the snap checks and the straight-line fallback, none of which is repeated here.

Nothing here writes: the phone screen only reads farms and saved points and asks for distances.
(Saving, renaming and deleting a pickup point stay on the website.)
"""
from __future__ import annotations

from django.conf import settings
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from api.viewsets import V1ViewMixin
from broiler import views_farm_distance as web
from broiler.models import Branch
from broiler.services.routing import coverage_box
from user.access import user_can
from user.api import _web_answer
from user.services.scoping import branches_for

TAB = "farm_distance_finder"


class _Finder(V1ViewMixin, APIView):
    """Only for somebody who may open the Finder."""

    permission_classes = [IsAuthenticated]

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if not user_can(request.user, TAB, "view"):
            raise PermissionDenied("You do not have access to the Farm Distance Finder.")


class FinderOptionsView(_Finder):
    """GET /broiler/finder/options — the branch offices, the map and what this user may open."""

    def get(self, request):
        user = request.user
        offices = branches_for(user, Branch.objects.order_by("branch_name"))
        return Response({
            "offices": [{"id": b.id, "name": b.branch_name, "latitude": b.latitude, "longitude": b.longitude}
                        for b in offices if b.latitude is not None and b.longitude is not None],
            "tiles": {"url": settings.MAP_TILE_URL, "attribution": settings.MAP_TILE_ATTRIBUTION,
                      "max_zoom": settings.MAP_TILE_MAX_ZOOM},
            "coverage": coverage_box(),
            "can": {"planner": user_can(user, "farm_map_planner", "view")},
        })


class FinderFarmsView(_Finder):
    """GET /broiler/finder/farms — the farms with a pin, and those without."""

    def get(self, request):
        return _web_answer(web.farm_distance_farms(request._request))


class FinderPointsView(_Finder):
    """GET /broiler/finder/points — this login's saved pickup points."""

    def get(self, request):
        return _web_answer(web.farm_distance_point_list(request._request))


class FinderCalculateView(_Finder):
    """POST /broiler/finder/calculate — one farm from a pickup point."""

    def post(self, request):
        return _web_answer(web.farm_distance_calculate(request._request))


class FinderCompareView(_Finder):
    """POST /broiler/finder/compare — several farms from a pickup point, nearest first."""

    def post(self, request):
        return _web_answer(web.farm_distance_compare(request._request))


class FinderSearchView(_Finder):
    """POST /broiler/finder/search — an address, town or landmark to a position."""

    def post(self, request):
        return _web_answer(web.farm_distance_search(request._request))


class FinderReverseView(_Finder):
    """POST /broiler/finder/reverse — a position to an address."""

    def post(self, request):
        return _web_answer(web.farm_distance_reverse(request._request))


def finder_urls() -> list:
    from django.urls import path

    base = "broiler/finder/"
    return [path(base + route, view.as_view(), name=f"broiler-finder-{name}") for route, view, name in (
        ("options", FinderOptionsView, "options"),
        ("farms", FinderFarmsView, "farms"),
        ("points", FinderPointsView, "points"),
        ("calculate", FinderCalculateView, "calculate"),
        ("compare", FinderCompareView, "compare"),
        ("search", FinderSearchView, "search"),
        ("reverse", FinderReverseView, "reverse"),
    )]
