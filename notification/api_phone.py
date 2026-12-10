"""The phone's WhatsApp button on a document.

Both addresses hand over to the web button's own views, so who may send, which
documents are in reach, the duplicate guard and the WhatsApp History log are the
ones the website already has.  Sending has no Mobile Access column of its own:
it follows the register's WhatsApp tick on Web Access.
"""
from __future__ import annotations

import json

from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from api.permissions import DocumentPermission
from api.viewsets import V1ViewMixin
from user.access import SEND_COLUMNS

from . import views as web


def _web(view, request) -> tuple[int, dict]:
    """Run a web view as the signed-in phone user: (status, its JSON)."""
    django_request = request._request
    django_request.user = request.user
    response = view(django_request)
    return response.status_code, json.loads(response.content or b"{}")


def _refuse(status: int, payload: dict):
    message = payload.get("error") or "Could not send the message."
    if status == 403:
        raise PermissionDenied(message)
    if status == 404:
        raise NotFound(message)
    raise ValidationError(message)


class _DocumentWhatsappView(V1ViewMixin, APIView):
    """GET: who the message goes to, the templates and what was sent before.
    POST ``{template_id, force}``: send it.  A subclass names the document."""

    permission_classes = [IsAuthenticated, DocumentPermission]
    #: Sending changes no record: seeing the register is what the screen asks,
    #: and the WhatsApp tick is checked by the web view itself.
    document_action = "view"

    @property
    def module(self) -> str:
        return SEND_COLUMNS["whatsapp"]["screens"][self.tab_code]

    def get(self, request, doc_id: int):
        module = self.module
        django_request = request._request
        query = django_request.GET.copy()
        query["module"], query["doc_id"] = module, str(doc_id)
        django_request.GET = query
        status, payload = _web(web.whatsapp_transaction_document, request)
        if status != 200:
            _refuse(status, payload)
        return Response(payload)

    def post(self, request, doc_id: int):
        module = self.module
        body = request.data if isinstance(request.data, dict) else {}
        django_request = request._request
        # The web view reads its JSON body; give it one naming the document in
        # the address, whatever the body says.
        django_request._body = json.dumps({
            "module": module, "doc_id": doc_id,
            "template_id": body.get("template_id"), "force": bool(body.get("force")),
        }).encode()
        status, payload = _web(web.whatsapp_transaction_send, request)
        # A repeat within a minute and a refusal by the gateway are answers the
        # screen acts on, not failures of the request.
        if status in (200, 409, 502):
            return Response({
                "success": bool(payload.get("success")),
                "duplicate": bool(payload.get("duplicate")),
                "status": payload.get("status") or "",
                "error": payload.get("error") or "",
            })
        _refuse(status, payload)


class BirdSaleWhatsappView(_DocumentWhatsappView):
    tab_code = "bird_sale_list"


class BirdReceiptWhatsappView(_DocumentWhatsappView):
    tab_code = "bird_sale_receipt_list"


class ChickSaleWhatsappView(_DocumentWhatsappView):
    tab_code = "chick_sale_list"


class ChickReceiptWhatsappView(_DocumentWhatsappView):
    tab_code = "chick_sale_receipt_list"


class DeliveryChallanWhatsappView(_DocumentWhatsappView):
    tab_code = "delivery_challan_list"
