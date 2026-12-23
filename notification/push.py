"""Expo push helper — sends notifications to registered device tokens.

Uses Expo's HTTP push API (https://exp.host/--/api/v2/push/send), so no
Firebase/APNs credentials are needed for Expo-managed builds. Best-effort:
network/gateway errors are swallowed into the return value, never raised.
"""
from __future__ import annotations

import logging
import re
from typing import Iterable, Optional

import requests

logger = logging.getLogger(__name__)

_EXPO_URL = "https://exp.host/--/api/v2/push/send"
_RECEIPTS_URL = "https://exp.host/--/api/v2/push/getReceipts"
_HEADERS = {"Content-Type": "application/json", "Accept": "application/json"}
#: Expo refuses a whole request above these sizes.
_SEND_LIMIT = 100
_RECEIPT_LIMIT = 300
#: Expo's word for a phone that will never accept another message.
DEAD_DEVICE = "DeviceNotRegistered"

# The app's high-importance Android channel (mobile/src/push.ts). A phone whose
# app has not created it yet still shows the push, on its fallback channel.
_ANDROID_CHANNEL = "alerts"


#: Expo's words for a message it could not get to a phone, by whose fault it is. Only used to
#: label a log line: nothing here decides what is sent, retried or deleted.
_PHONE_GONE = {DEAD_DEVICE}
_PROVIDER_SETUP = {"DeveloperError", "InvalidCredentials", "MismatchSenderId", "InvalidProviderToken"}
_PAYLOAD = {"MessageTooBig"}
_RATE = {"MessageRateExceeded"}

_DETAIL_LIMIT = 200
_TOKEN = re.compile(r"Expo(?:nent)?PushToken\[[^\]]*\]", re.I)
#: Things a provider's error text could quote back that must never reach a log.
_SECRETS = re.compile(
    r"-----BEGIN[\s\S]*?(?:-----END[^-]*-----|$)"       # a pasted private key
    r"|(?i:authorization)\s*[:=]\s*(?:(?i:bearer|basic)\s+)?\S+"   # an Authorization header
    r"|(?i:bearer)\s+\S+"
    r"|(?i:api[_-]?key|private[_-]?key|secret|password)\s*[:=]\s*\S+"
    r"|ya29\.[\w.\-]+|AIza[\w\-]{20,}"                  # Google access token / API key
    r"|[A-Za-z0-9+/_\-]{40,}={0,2}"                       # any other long opaque string
)


def refusal_kind(error: str) -> str:
    """Whose problem an Expo error code is, in words for a log line."""
    if error in _PHONE_GONE:
        return "phone no longer registered"
    if error in _PROVIDER_SETUP:
        return "provider setup"
    if error in _PAYLOAD:
        return "message payload"
    if error in _RATE:
        return "rate limit"
    return "other"


def _clean(value, limit: int = _DETAIL_LIMIT) -> str:
    """Provider text made safe to log: no tokens or keys, one line, short."""
    text = _TOKEN.sub("[token]", str(value))
    text = _SECRETS.sub("[redacted]", text)
    text = re.sub(r"\s+", " ", re.sub(r"[\x00-\x1f\x7f]", " ", text)).strip()
    return text[:limit] + ("..." if len(text) > limit else "")


class Refusal(str):
    """An Expo error code that also carries what Expo said about it.

    It *is* the code — equal to it, hashed as it, written to JSON as it — so every
    comparison and every stored report is exactly what it was. ``detail`` is the
    extra, already cleaned for a log line.
    """

    detail: str = ""


def _refusal(ticket: dict) -> str:
    """The code Expo gave for a refused ticket or receipt, with ``.detail`` for the log.

    ``detail`` uses only the code, Expo's message and the fault/status — never the
    ticket's ``details`` as a whole, which can hold the phone's push token.
    """
    details = ticket.get("details") or {}
    # With no code, Expo's own sentence stands in for one, and it can quote a push token back.
    # It is stored on the alert and put in the log, so it is cleaned here, at the source.
    error = _clean(details.get("error") or ticket.get("message") or "refused")
    refusal = Refusal(error)

    parts = ["%s [%s]" % (_clean(error, 60), refusal_kind(error))]
    if details.get("fault"):
        parts.append("fault=%s" % _clean(details["fault"], 40))
    if isinstance(details.get("httpStatus"), int):
        parts.append("http=%d" % details["httpStatus"])
    message = _clean(ticket.get("message") or "")
    if message and message != error:        # not when the sentence already stood in for the code
        parts.append("- %s" % message)
    refusal.detail = " ".join(parts)
    return refusal


def _request_errors(answer) -> list:
    errors = answer.get("errors") if isinstance(answer, dict) else None
    return [e for e in errors or [] if isinstance(e, dict)]


def _smaller(batch: list, status: int, answer) -> list:
    """Parts to send a wholly refused request in, or [] when that would not help.

    Expo turns away the whole request when it mixes phones of two Expo projects
    (the app has moved account once, so old registrations are still about) or
    holds one token it cannot read. One such phone must not silence the rest.
    """
    if status != 400 or len(batch) < 2:
        return []
    for error in _request_errors(answer):
        if error.get("code") == "PUSH_TOO_MANY_EXPERIENCE_IDS":
            # Expo lists which token belongs to which project.
            listed = [set(tokens) for tokens in (error.get("details") or {}).values()]
            parts = [[t for t in batch if t in tokens] for tokens in listed]
            if len(parts) > 1 and sorted(sum(parts, [])) == sorted(batch):
                return parts
    return [[t] for t in batch]


def _why(status: int, answer) -> str:
    first = (_request_errors(answer) or [{}])[0]
    reason = _clean(first.get("message") or first.get("code") or "")
    if reason:
        return "Expo answered %s: %s" % (status, reason)
    return "Expo answered %s with no ticket." % status


def send_push(tokens: Iterable[str], title: str, body: str,
              data: Optional[dict] = None) -> dict:
    """Hand one message per token to Expo.

    "sent" counts what Expo accepted, which is not yet delivered: ``ids`` (ticket
    id to token) is what ``get_receipts`` asks about afterwards. ``dead`` lists
    tokens Expo says no longer exist, ``refused`` the rest that were turned away.
    """
    valid = [t for t in tokens if t]
    if not valid:
        return {"sent": 0, "error": "No device tokens."}
    ids, dead, refused, errors, status, accepted = {}, [], [], set(), None, 0
    why = set()          # what Expo said about each refusal, cleaned, for one log line each
    queue = [valid[start:start + _SEND_LIMIT] for start in range(0, len(valid), _SEND_LIMIT)]
    while queue:
        batch = queue.pop(0)
        messages = [
            {"to": t, "title": title, "body": body, "data": data or {}, "sound": "default",
             "channelId": _ANDROID_CHANNEL, "priority": "high"}
            for t in batch
        ]
        try:
            resp = requests.post(_EXPO_URL, json=messages, timeout=15, headers=_HEADERS)
            answer = resp.json() if resp.content else None
        except (requests.RequestException, ValueError) as exc:
            logger.warning("push: Expo could not be reached: %s", exc)
            refused += batch
            errors.add(str(exc))
            continue
        status = resp.status_code
        # Expo answers 200 even when it refuses a message: each has its own ticket, in the order sent.
        tickets = answer.get("data") if isinstance(answer, dict) else None
        if not isinstance(tickets, list) or not tickets:
            parts = _smaller(batch, status, answer)
            if parts:
                queue[:0] = parts
                continue
            refused += batch
            errors.add(_why(status, answer))
            continue
        for token, ticket in zip(batch, tickets):
            if ticket.get("status") == "ok":
                accepted += 1
                if ticket.get("id"):
                    ids[str(ticket["id"])] = token
                continue
            reason = _refusal(ticket)
            errors.add(str(reason))
            why.add(reason.detail)
            (dead if reason == DEAD_DEVICE else refused).append(token)

    result = {"sent": accepted, "status": status, "ids": ids, "dead": dead, "refused": refused}
    if errors:
        result["error"] = "; ".join(sorted(errors))
        logger.warning("push: %s of %s not accepted by Expo: %s",
                       len(valid) - accepted, len(valid), result["error"])
        for detail in sorted(why):
            logger.warning("push: Expo refused a message: %s", detail)
    return result


def get_receipts(ids: Iterable[str]) -> dict:
    """What became of accepted messages: {ticket id: "" when delivered, else the error}.

    A message Expo has not finished with is left out, to be asked about later.
    """
    ids = [i for i in ids if i]
    found = {}
    for start in range(0, len(ids), _RECEIPT_LIMIT):
        try:
            resp = requests.post(_RECEIPTS_URL, json={"ids": ids[start:start + _RECEIPT_LIMIT]},
                                 timeout=15, headers=_HEADERS)
            answer = resp.json()
        except (requests.RequestException, ValueError) as exc:
            logger.warning("push: receipts could not be fetched: %s", exc)
            continue
        receipts = answer.get("data") if isinstance(answer, dict) else None
        for key, receipt in (receipts or {}).items():
            found[key] = "" if receipt.get("status") == "ok" else _refusal(receipt)
    return found
