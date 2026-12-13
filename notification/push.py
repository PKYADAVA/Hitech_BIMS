"""Expo push helper — sends notifications to registered device tokens.

Uses Expo's HTTP push API (https://exp.host/--/api/v2/push/send), so no
Firebase/APNs credentials are needed for Expo-managed builds. Best-effort:
network/gateway errors are swallowed into the return value, never raised.
"""
from __future__ import annotations

import logging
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


def _refusal(ticket: dict) -> str:
    return (ticket.get("details") or {}).get("error") or ticket.get("message") or "refused"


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
    for start in range(0, len(valid), _SEND_LIMIT):
        batch = valid[start:start + _SEND_LIMIT]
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
            refused += batch
            errors.add("Expo answered %s with no ticket." % status)
            continue
        for token, ticket in zip(batch, tickets):
            if ticket.get("status") == "ok":
                accepted += 1
                if ticket.get("id"):
                    ids[str(ticket["id"])] = token
                continue
            reason = _refusal(ticket)
            errors.add(reason)
            (dead if reason == DEAD_DEVICE else refused).append(token)

    result = {"sent": accepted, "status": status, "ids": ids, "dead": dead, "refused": refused}
    if errors:
        result["error"] = "; ".join(sorted(errors))
        logger.warning("push: %s of %s not accepted by Expo: %s",
                       len(valid) - accepted, len(valid), result["error"])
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
