"""The "already on the books?" check, for the phone's entry screens.

The website asks ``/duplicate-check/<key>/`` while a form is being typed. This is the same question for
the phone: it runs the very same rules (``Hitech_BIMS.duplicate_check``), so the two can never disagree
about what makes two entries alike, and the answer is advisory in the same way: the phone lists what it
found and asks before saving; it never refuses.
"""
from rest_framework.exceptions import NotFound
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from api.viewsets import V1ViewMixin
from Hitech_BIMS.duplicate_check import RULES, find_duplicates


def _exclude(raw):
    try:
        return int(str(raw).strip())
    except (TypeError, ValueError):
        return None


class DuplicateCheckView(V1ViewMixin, APIView):
    """GET /api/v1/duplicate-check/<key>?date=…&farm=…: ``{"matches": [{id, date, text, number}]}``.

    ``key`` is the web's own entry-type key (``bird_sale``, ``stock_transfer``…). An empty list means
    nothing like it is on the books yet, or that the form has not said enough to ask. ``exclude`` is the
    record being edited, so it is never reported as its own twin.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request, key):
        if key not in RULES:
            raise NotFound("Unknown entry type.")
        found = find_duplicates(key, request.query_params, exclude=_exclude(request.query_params.get("exclude")))
        # The web's list address is left out: it is a page of the website, not of the phone.
        return Response({"matches": [
            {"id": m["id"], "date": m["date"], "text": m["text"], "number": bool(m.get("number"))}
            for m in found]})
