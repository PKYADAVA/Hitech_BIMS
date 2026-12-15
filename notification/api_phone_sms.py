"""The phone's SMS screens: the website's own SMS pages, answered for the app.

Lists, filters, figures and saves all run through the web views, so what a user
may see and what is refused are the same on both.  Each address names its web
tab, because the guard that protects the web page by URL never runs here.
"""
from __future__ import annotations

import json

from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from api.permissions import DocumentPermission
from api.viewsets import V1ViewMixin
from user.access import may_send_document, user_can

from . import views as web
from .api_phone import _refuse, _web
from .comm_sources import (DOC_SOURCES, GENERIC_VARIABLE_KEYS, LOCATION_SOURCES, PARTY_TYPES,
                           SMS_VARIABLES, TRANSACTION_VARIABLES, common_context,
                           location_choices, party_choices)
from .constants import SMS_MODULE_CHOICES, SMS_MODULE_TRANSACTIONS
from .models import SmsMessage, SmsTemplate, SmsTemplateCategory


def _options(pairs) -> list:
    return [{"id": value, "name": label} for value, label in pairs]


def transaction_filters(user) -> dict:
    """The Module, Party and Branch choices both channels of Transaction Messaging share."""
    parties = party_choices(user)
    return {
        "sources": [
            {"key": key, "label": src["label"], "party_type": src["party_type"],
             "module": src.get("module", ""), "transaction": src.get("transaction", ""),
             "has_location": key in LOCATION_SOURCES}
            for key, src in DOC_SOURCES.items()
        ],
        "party_types": [
            {"key": key, "label": label, "options": _options(parties.get(key, []))}
            for key, label in PARTY_TYPES.items()
        ],
        "locations": [{"label": label, "options": _options(rows)}
                      for label, rows in location_choices(user)],
    }


class _SmsView(V1ViewMixin, APIView):
    permission_classes = [IsAuthenticated, DocumentPermission]


class SmsTransactionDocumentsView(_SmsView):
    """GET /sms/transaction/documents — the web Transaction page's rows."""

    tab_code = "sms_transaction"

    def get(self, request):
        status, payload = _web(web.sms_transaction_source, request)
        if status != 200:
            _refuse(status, payload)
        return Response(payload)


class SmsTransactionOptionsView(_SmsView):
    """GET /sms/transaction/options — everything the web page's filter bar offers."""

    tab_code = "sms_transaction"

    def get(self, request):
        return Response({
            **transaction_filters(request.user),
            # Sending a document asks only for the sending right, so the templates come
            # here and not from the Templates list, which has its own View tick.
            "templates": [
                {"id": t.id, "name": t.name, "body": t.body, "module": t.module,
                 "module_display": t.get_module_display(), "transaction": t.transaction}
                for t in SmsTemplate.objects.filter(is_active=True).order_by("name")
            ],
            # What the server fills in itself, so the preview reads as the message will.
            "generics": common_context(request.user),
            "may_send": may_send_document(request.user, "", "sms"),
        })


class SmsHistoryView(_SmsView):
    """GET /sms/history — the web History page: rows, today's figures and its filters."""

    tab_code = "sms_history"

    def get(self, request):
        status, payload = _web(web.sms_history, request)
        if status != 200:
            _refuse(status, payload)
        payload["filters"] = {
            "modules": _options((key, src["label"]) for key, src in DOC_SOURCES.items()),
            "templates": _options(SmsTemplate.objects.order_by("name").values_list("id", "name")),
            "statuses": _options(SmsMessage.STATUS_CHOICES),
        }
        payload["may_retry"] = user_can(request.user, "sms_history", "edit")
        return Response(payload)


class SmsSettingsPhoneView(_SmsView):
    """GET / POST /sms/settings-page — the web Settings page."""

    tab_code = "sms_settings"
    document_action = "edit"  # one record: saving it is a change, never an addition

    def get(self, request):
        state = web.settings_context(request.user)
        row = state.pop("row")
        state.update({
            "enabled": row.enabled, "mock": row.mock, "sender_id": row.sender_id,
            "entity_id": row.entity_id, "default_country_code": row.default_country_code,
        })
        return Response(state)

    def post(self, request):
        request._request._body = json.dumps(request.data).encode()
        status, payload = _web(web.SmsSettingsPageView.as_view(), request)
        if status != 200:
            _refuse(status, payload)
        return Response(payload)


class SmsSettingsTestView(_SmsView):
    """POST /sms/settings-page/test — Send Test SMS."""

    tab_code = "sms_settings"
    document_action = "edit"

    def post(self, request):
        request._request._body = json.dumps(request.data).encode()
        status, payload = _web(web.sms_settings_test, request)
        # A refusal by the gateway is the answer the test is run to read.
        if status not in (200, 502):
            _refuse(status, payload)
        return Response(payload)


class SmsTemplateOptionsView(_SmsView):
    """GET /sms/template-options — the drop-downs and variables of the web's template form."""

    tab_code = "sms_templates"

    def get(self, request):
        return Response({
            "modules": _options(SMS_MODULE_CHOICES),
            "transactions": {module: _options(rows)
                             for module, rows in SMS_MODULE_TRANSACTIONS.items()},
            "categories": _options(SmsTemplateCategory.CHOICES),
            "sms_types": _options((("transactional", "Transactional"),
                                   ("promotional", "Promotional"))),
            "variables": [{"name": name, "hint": hint} for name, hint in SMS_VARIABLES.items()],
            "transaction_variables": TRANSACTION_VARIABLES,
            "generic_variables": GENERIC_VARIABLE_KEYS,
            "can_send": user_can(request.user, "sms_transaction", "add"),
            # The list's Module filter, in the shape the phone's filter bar reads.
            "years": [],
            "places": {"module": _options(SMS_MODULE_CHOICES)},
        })
