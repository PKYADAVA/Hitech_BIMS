"""The phone's WhatsApp screens: Transaction Messaging, Templates, Settings,
History and Conversations.

As with the SMS screens, lists, figures and sends run through the web views, so
what a user may see and what is refused are the same on both.
"""
from __future__ import annotations

import json

from django.http import QueryDict
from rest_framework.exceptions import NotFound
from rest_framework.response import Response

from user.access import may_send_document, user_can

from . import views as web
from .api_phone import _refuse, _web
from .api_phone_sms import _options, _SmsView as _PhoneView, transaction_filters
from .comm_sources import (DOC_SOURCES, GENERIC_VARIABLE_KEYS, SMS_VARIABLES,
                           TRANSACTION_VARIABLES, common_context, document_row, rows_in_reach)
from .constants import (SMS_MODULE_CHOICES, SMS_MODULE_TRANSACTIONS,
                        WHATSAPP_HEADER_TYPE_CHOICES)
from .models import SmsTemplateCategory, WhatsappMessage, WhatsappTemplate


def _through(view, request, *args, accept=(200,), body=None):
    """Run a web view and hand its JSON back, refusing anything it refused."""
    if body is not None:
        request._request._body = json.dumps(body).encode()
    status, payload = _web(lambda r: view(r, *args), request)
    if status not in accept:
        _refuse(status, payload)
    return payload


class WhatsappTransactionOptionsView(_PhoneView):
    """GET /whatsapp/transaction/options — the filter bar on the WhatsApp side."""

    tab_code = "whatsapp_transaction"

    def get(self, request):
        return Response({
            **transaction_filters(request.user),
            "templates": [
                {"id": t.id, "name": t.name, "template_name": t.template_name,
                 "parameter_map": t.parameter_map or [], "body_preview": t.body_preview,
                 "module": t.module, "module_display": t.get_module_display(),
                 "transaction": t.transaction}
                for t in WhatsappTemplate.objects.filter(is_active=True).order_by("name")
            ],
            "generics": common_context(request.user),
            "may_send": may_send_document(request.user, "", "whatsapp"),
        })


class WhatsappTransactionDocumentsView(_PhoneView):
    """GET /whatsapp/transaction/documents — the web page's rows."""

    tab_code = "whatsapp_transaction"

    def get(self, request):
        return Response(_through(web.whatsapp_transaction_source, request))


class WhatsappTransactionSendView(_PhoneView):
    """POST /whatsapp/transaction/send ``{module, doc_id, template_id, force}``."""

    tab_code = "whatsapp_transaction"
    document_action = "view"  # the web view checks the sending right itself

    def post(self, request):
        data = request.data if isinstance(request.data, dict) else {}
        module = str(data.get("module") or "")
        try:
            doc_id = int(data.get("doc_id"))
        except (TypeError, ValueError):
            raise NotFound("Document not found.")
        # Nothing the list would not have shown: the user's places and party groups.
        if module in DOC_SOURCES and may_send_document(request.user, module):
            row = document_row(module, doc_id)
            if row is None or not rows_in_reach(request.user, module, [row]):
                raise NotFound("Document not found.")
        # A repeat within a minute and a refusal by the gateway are answers the
        # screen acts on, not failures of the request.
        payload = _through(web.whatsapp_transaction_send, request, accept=(200, 409, 502),
                           body={"module": module, "doc_id": doc_id,
                                 "template_id": data.get("template_id"),
                                 "force": bool(data.get("force"))})
        return Response({
            "sent": bool(payload.get("success")),
            "duplicate": bool(payload.get("duplicate")),
            "status": payload.get("status") or "",
            "error": payload.get("error") or "",
        })


class WhatsappContactCheckView(_PhoneView):
    """GET /whatsapp/contact-check?phone= — has the provider seen this number before?"""

    tab_code = "whatsapp_transaction"

    def get(self, request):
        return Response(_through(web.check_whatsapp_contact, request))


class WhatsappHistoryView(_PhoneView):
    """GET /whatsapp/history — the web History page: rows, today's figures and its filters."""

    tab_code = "whatsapp_history"

    def get(self, request):
        payload = _through(web.whatsapp_history, request)
        payload["filters"] = {
            "modules": _options((key, src["label"]) for key, src in DOC_SOURCES.items()),
            "templates": _options(
                WhatsappTemplate.objects.order_by("name").values_list("id", "name")),
            "statuses": _options(WhatsappMessage.STATUS_CHOICES),
        }
        payload["may_retry"] = user_can(request.user, "whatsapp_history", "edit")
        return Response(payload)


class WhatsappHistoryRetryView(_PhoneView):
    tab_code = "whatsapp_history"
    document_action = "edit"

    def post(self, request, pk: int):
        payload = _through(web.whatsapp_history_retry, request, pk, accept=(200, 502))
        return Response({"sent": bool(payload.get("success")),
                         "status": payload.get("status") or "",
                         "error": payload.get("error") or ""})


class WhatsappHistoryRefreshView(_PhoneView):
    """POST /whatsapp/history/<pk>/refresh-status — asks again how one message fared."""

    tab_code = "whatsapp_history"
    document_action = "view"  # as on the web: nothing is sent or changed by the user

    def post(self, request, pk: int):
        return Response(_through(web.whatsapp_history_refresh_status, request, pk))


class WhatsappHistoryRefreshAllView(_PhoneView):
    """POST /whatsapp/history/refresh-status — Refresh Pending Status."""

    tab_code = "whatsapp_history"
    document_action = "view"

    def post(self, request):
        return Response(_through(web.whatsapp_history_bulk_refresh_status, request))


class WhatsappTemplateOptionsView(_PhoneView):
    """GET /whatsapp/template-options — the drop-downs of the web's template form."""

    tab_code = "whatsapp_templates"

    def get(self, request):
        return Response({
            "modules": _options(SMS_MODULE_CHOICES),
            "transactions": {module: _options(rows)
                             for module, rows in SMS_MODULE_TRANSACTIONS.items()},
            "categories": _options(SmsTemplateCategory.CHOICES),
            "header_types": _options(WHATSAPP_HEADER_TYPE_CHOICES),
            "variables": [{"name": name, "hint": hint} for name, hint in SMS_VARIABLES.items()],
            "transaction_variables": TRANSACTION_VARIABLES,
            "generic_variables": GENERIC_VARIABLE_KEYS,
            "can_send": user_can(request.user, "whatsapp_transaction", "add"),
            # The list's Module filter, in the shape the phone's filter bar reads.
            "years": [],
            "places": {"module": _options(SMS_MODULE_CHOICES)},
        })


class WhatsappTemplateSendView(_PhoneView):
    """POST /whatsapp/templates/<pk>/send ``{phone, values}`` — the list's Send button."""

    tab_code = "whatsapp_templates"
    document_action = "view"  # the web view checks the sending right itself

    def post(self, request, pk: int):
        data = request.data if isinstance(request.data, dict) else {}
        values = data.get("values") if isinstance(data.get("values"), dict) else {}
        form = QueryDict(mutable=True)
        form["phone"] = str(data.get("phone") or "")
        for name, value in values.items():
            form[f"var_{name}"] = str(value)
        request._request.POST = form
        # The web answers a gateway refusal with 400 and says so in "success".
        status, payload = _web(lambda r: web.send_whatsapp_template(r, pk), request)
        if status != 200 and "success" not in payload:
            _refuse(status, payload)
        return Response({"sent": bool(payload.get("success")),
                         "status": payload.get("status") or "",
                         "error": payload.get("error") or "",
                         "message_id": payload.get("message_id") or ""})


class WhatsappSettingsPhoneView(_PhoneView):
    """GET / POST /whatsapp/settings-page — the web Settings page."""

    tab_code = "whatsapp_settings"
    document_action = "edit"  # one record: saving it is a change, never an addition

    def get(self, request):
        state = web.whatsapp_settings_context(request.user)
        row = state.pop("row")
        templates = state.pop("templates")
        state.update({
            "enabled": row.enabled, "mock": row.mock,
            "templates": [{"id": t.id, "name": t.name, "template_name": t.template_name,
                           "parameter_map": t.parameter_map or []}
                          for t in templates.order_by("name")],
        })
        return Response(state)

    def post(self, request):
        data = request.data if isinstance(request.data, dict) else {}
        return Response(_through(web.WhatsappSettingsPageView.as_view(), request, body=data))


class WhatsappSettingsTestView(_PhoneView):
    """POST /whatsapp/settings-page/test — Send Test Template."""

    tab_code = "whatsapp_settings"
    document_action = "edit"

    def post(self, request):
        data = request.data if isinstance(request.data, dict) else {}
        # A refusal by the gateway is the answer the test is run to read.
        return Response(_through(web.whatsapp_settings_test, request, accept=(200, 502),
                                 body=data))


class _ConversationView(_PhoneView):
    """The web Conversations page.  Each web view behind it asks its own right too:
    reading a thread needs History, replying needs the sending right."""

    tab_code = "whatsapp_conversations"
    document_action = "view"


class WhatsappContactsView(_ConversationView):
    """GET /whatsapp/conversations/contacts — numbers messaged most recently."""

    def get(self, request):
        return Response(_through(web.whatsapp_recent_contacts, request))


class WhatsappThreadView(_ConversationView):
    """GET /whatsapp/conversations/thread?phone= — the messages with one number."""

    def get(self, request):
        return Response(_through(web.whatsapp_conversation, request))


class WhatsappMediaLinkView(_ConversationView):
    """GET /whatsapp/conversations/media?media_id= — a short-lived link to a file."""

    def get(self, request):
        return Response(_through(web.whatsapp_media_link, request))


def _as_form(request, *names):
    """Give the web view the form fields it reads, from the phone's JSON."""
    data = request.data if isinstance(request.data, dict) else {}
    form = QueryDict(mutable=True)
    for name in names:
        form[name] = str(data.get(name) or "")
    request._request.POST = form


class WhatsappReplyView(_ConversationView):
    """POST /whatsapp/conversations/reply ``{phone, body}`` — free text inside 24 hours."""

    def post(self, request):
        _as_form(request, "phone", "body")
        status, payload = _web(web.whatsapp_send_service_message, request)
        if status != 200 and "success" not in payload:
            _refuse(status, payload)
        return Response({"sent": bool(payload.get("success")),
                         "status": payload.get("status") or "",
                         "error": payload.get("error") or ""})


class WhatsappSyncContactView(_ConversationView):
    """POST /whatsapp/conversations/sync-contact ``{name, phone, party_type}``."""

    def post(self, request):
        _as_form(request, "name", "phone", "party_type")
        status, payload = _web(web.whatsapp_sync_contact, request)
        if status != 200:
            _refuse(status, payload)
        return Response(payload)
