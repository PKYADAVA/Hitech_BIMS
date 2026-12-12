"""The phone's half of the website's global search.

Pages are matched on the phone, from the menu it already holds. Records come from here: the website's
own search (``user.services.global_search``), answered with the phone's rights and narrowed by the
same data scope as the registers, so it never names a record the register would not list.
"""
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from user.services.global_search import search_records

from .viewsets import V1ViewMixin, scope_api_queryset


class GlobalSearchView(V1ViewMixin, APIView):
    """``GET search?q=`` — master records matching every word typed (two letters or more)."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        query = (request.query_params.get("q") or "").strip()
        hits = [] if len(query) < 2 else search_records(
            request.user, query, narrow=lambda qs: scope_api_queryset(request.user, qs))
        return Response({"records": [
            {"kind": h["kind"], "id": h["id"], "title": h["title"], "subtitle": h["subtitle"]}
            for h in hits]})
