"""The printed Growing Charges settlement for the phone.

The page is the one the website's Print opens, rendered by the same view, so the
two cannot drift apart. The phone only needs it without the web toolbar, inside
the shell its print screen draws and reads back.
"""
import re

from django.template.loader import render_to_string
from rest_framework.exceptions import PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from api.permissions import DocumentPermission
from api.viewsets import V1ViewMixin
from user.access import user_can

from . import views as web
from .models import GrowingChargeSettlement

#: The registers the app prints from here. Printing follows the Print tick on Web Access.
PRINT_TABS = ("gc_settlement",)


def phone_sheet(page: str) -> tuple[str, str]:
    """The styles and body of a finished web print page, without its toolbar and scripts."""
    styles = "\n".join(re.findall(r"<style[^>]*>(.*?)</style>", page, flags=re.S))
    body = re.search(r"<body[^>]*>(.*)</body>", page, flags=re.S)
    body = body.group(1) if body else page
    body = re.sub(r'<div class="toolbar no-print">.*?</div>', "", body, flags=re.S)
    body = re.sub(r"<script\b.*?</script>", "", body, flags=re.S)
    return styles, body


class GCSettlementPrintView(V1ViewMixin, APIView):
    """GET /api/v1/broiler/gc-settlements/print/<pk> -> ``{name, html}``."""

    permission_classes = [IsAuthenticated, DocumentPermission]
    tab_code = "gc_settlement"
    record_model = GrowingChargeSettlement

    def get(self, request, pk: int):
        if not user_can(request.user, self.tab_code, "print"):
            raise PermissionDenied("You do not have permission to print here.")
        # The web view scopes the settlement to this user's farms and 404s the rest.
        response = web.gc_settlement_print(request._request, pk)
        styles, body = phone_sheet(response.content.decode("utf-8"))
        settlement = GrowingChargeSettlement.objects.get(pk=pk)
        name = f"GC-{settlement.settlement_code}".replace("/", "-")
        return Response({
            "name": name,
            "html": render_to_string("print_html_document.html", {
                "title": name, "styles": styles, "body": body}),
        })
