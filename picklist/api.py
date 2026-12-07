"""Mobile API for pick lists.

The web renders a field bound to a pick list as a drop-down of the admin's own choices
(``render_picklist_field``). The phone drew every one of them as a free-text box, so a user could
type a value the web would not offer — and could not fill a required one at all when the choice list
was the only valid input. This hands the phone the same answer the web template uses.
"""
from __future__ import annotations

from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from api.viewsets import V1ViewMixin

from .bindable_fields import BINDABLE_FIELDS
from .services import get_field_config


class PicklistFieldConfigView(V1ViewMixin, APIView):
    """GET /picklists/field-config — how every pick-list-able field should be entered.

    ``{"sales.Customer.party_category": {"mode": "PICKLIST", "required": true,
    "options": [{"value": "Retail", "label": "Retail"}]}, ...}``

    One call for all of them: there are only a handful, and the phone caches the answer rather than
    asking again for every form it opens. Read-only and open to any signed-in user, like the web's
    own drop-downs, which render for anyone who can open the form.
    """

    permission_classes = [IsAuthenticated]

    def get(self, request):
        out = {}
        for entry in BINDABLE_FIELDS:
            path = f'{entry["app_label"]}.{entry["model_name"]}.{entry["field_name"]}'
            cfg = get_field_config(entry["app_label"], entry["model_name"], entry["field_name"])
            out[path] = {
                "mode": cfg["mode"],
                "required": bool(cfg["required"]),
                "options": [{"value": v, "label": label or v} for v, label in cfg["options"]],
            }
        return Response(out)
