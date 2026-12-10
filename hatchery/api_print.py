"""The printed Delivery Challan and Chick Sale bill for the phone.

The page is built by the same renderer, stylesheet and record data the web's
Print and Share buttons use, so the two cannot drift apart.
"""
from django.contrib.staticfiles import finders
from django.template.loader import render_to_string
from rest_framework.exceptions import NotFound, PermissionDenied
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from api.permissions import DocumentPermission
from api.viewsets import V1ViewMixin
from user.access import user_can
from user.services.record_reach import records_in_reach

from . import views as web
from .models import ChickSale, DeliveryChallan

#: The registers the app prints from. Printing follows the Print tick on Web
#: Access: Mobile Access has no Print column.
PRINT_TABS = ("chick_sale_list", "delivery_challan_list")


def _asset(path: str) -> str:
    with open(finders.find(path), encoding="utf-8") as handle:
        return handle.read()


class _PrintView(V1ViewMixin, APIView):
    """GET: ``{name, html}`` for one document. A subclass says which."""

    permission_classes = [IsAuthenticated, DocumentPermission]
    model = None
    renderer = ""
    prefix = ""
    number = ""

    def to_dict(self, record) -> dict:
        raise NotImplementedError

    def get(self, request, pk: int):
        if not user_can(request.user, self.tab_code, "print"):
            raise PermissionDenied("You do not have permission to print here.")
        record = records_in_reach(request.user, self.model.objects.all()).filter(pk=pk).first()
        if record is None:
            raise NotFound("That document was not found.")
        name = f"{self.prefix}-{getattr(record, self.number)}"
        return Response({
            "name": name.replace("/", "-"),
            "html": render_to_string("print_document.html", {
                "title": name,
                "data": self.to_dict(record),
                "renderer": self.renderer,
                "css": _asset("css/gst-invoice.css"),
                "script": _asset("js/hatchery/gst_invoice.js"),
            }),
        })


class DeliveryChallanPrintView(_PrintView):
    tab_code = "delivery_challan_list"
    model = record_model = DeliveryChallan
    renderer = "renderChallanViewHtml"
    prefix = "Challan"
    number = "challan_no"

    def to_dict(self, record):
        return web._delivery_challan_to_dict(record)


class ChickSalePrintView(_PrintView):
    tab_code = "chick_sale_list"
    model = record_model = ChickSale
    renderer = "renderSaleViewHtml"
    prefix = "Invoice"
    number = "bill_no"

    def to_dict(self, record):
        return web._chick_sale_to_dict(record)
