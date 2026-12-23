"""Mobile push transport for business alerts.

The two halves of this already existed and had never been joined: the phone
registers an Expo token with ``/devices/register`` (``notification.DeviceToken``)
and ``notification.push.send_push`` talks to Expo's HTTP API, while alerthub
modelled a ``PUSH`` channel it had no transport for. This is the join.

Three things this module is careful about:

* **It sends to the alert's own audience, never broadcasts.** The recipients
  are the users ``scoping.audience_for`` already resolved, so a push can only
  reach someone who could have opened the alert in the bell.
* **It sends after commit.** A push cannot be recalled, so it must not go out
  for a notification whose transaction then rolls back.
* **It never raises.** Alerting is a side effect of business work; a dead
  network must not be the reason a daily entry fails to save.
"""
from __future__ import annotations

import logging
from datetime import timedelta

from django.db import transaction
from django.utils import timezone

logger = logging.getLogger(__name__)

#: Expo rejects oversized payloads, and a lock-screen line is short anyway.
_BODY_LIMIT = 178


def device_tokens_for(users) -> list[str]:
    """Expo tokens belonging to these users, de-duplicated.

    One person may carry two phones, and one phone may have been handed to
    another supervisor — ``DeviceToken`` is keyed by token and reassigned on
    login, so asking by user is what keeps a push off the previous owner's
    handset.
    """
    from notification.models import DeviceToken

    user_ids = [u.pk for u in users if getattr(u, "pk", None)]
    if not user_ids:
        return []
    return list(
        DeviceToken.objects.filter(user_id__in=user_ids)
        .values_list("token", flat=True)
        .distinct()
    )


def push_recipients(rule, recipients):
    """The subset of `recipients` who accept push for this rule.

    A user preference can only ever narrow what the rule asked for, the same
    contract the other channels follow.
    """
    from .models import NotificationPreference

    opted_out = set(
        NotificationPreference.objects
        .filter(user__in=recipients, receive_push=False)
        .values_list("user_id", flat=True)
    )
    return [u for u in recipients if u.pk not in opted_out]


def send_alert_push(notification, recipients) -> int:
    """Push one alert to its recipients' devices. Returns tokens sent to.

    Returns 0 — rather than raising — when there is nobody to reach, no device
    registered, or the send fails outright. What happened is kept on the alert
    (``metadata["push"]``) so whoever sent it can see who it reached.
    """
    from notification.models import DeviceToken
    from notification.push import send_push

    try:
        tokens = device_tokens_for(recipients)
        devices = dict(
            (token, (pk, user_id)) for pk, token, user_id in
            DeviceToken.objects.filter(token__in=tokens).values_list("pk", "token", "user_id")
        )
        if not tokens:
            logger.debug("alerthub: no devices for notification %s", notification.pk)
            _save_report(notification.pk, _report(devices, {}))
            return 0

        body = (notification.message or "")[:_BODY_LIMIT]
        result = send_push(
            tokens,
            notification.title or "Hitech BIMS",
            body,
            # Enough for the app to open the right thing when the push is
            # tapped, without shipping the whole record through Expo.
            data={
                "type": "alert",
                "notification_id": notification.pk,
                "module": notification.module,
                "priority": notification.priority,
            },
        ) or {}
        sent = result.get("sent", 0)
        logger.info(
            "alerthub: pushed notification %s to %s device(s)", notification.pk, sent
        )
        _save_report(notification.pk, _report(devices, result))
        forget_devices(result.get("dead"))
        return sent
    except Exception:
        # Same rule as the engine: alerting must never break the work that
        # triggered it, and a push that failed is not worth a 500.
        logger.exception(
            "alerthub: push delivery failed for notification %s",
            getattr(notification, "pk", None),
        )
        return 0


#: A person with two phones counts as reached if either of them was.
_RANK = {"failed": 0, "sent": 1, "delivered": 2}


def _mark(users: dict, user_id, state: str) -> None:
    key = str(user_id)
    if key not in users or _RANK[state] > _RANK[users[key]]:
        users[key] = state


def _report(devices: dict, result: dict) -> dict:
    """The record of one push. ``devices`` is {token: (device pk, user id)}."""
    users, pending = {}, {}
    for ticket, token in (result.get("ids") or {}).items():
        if token in devices:
            pending[ticket] = list(devices[token])
            _mark(users, devices[token][1], "sent")
    for token in list(result.get("refused") or []) + list(result.get("dead") or []):
        if token in devices:
            _mark(users, devices[token][1], "failed")
    report = {
        "at": timezone.now().isoformat(),
        "phones": len(devices),
        "accepted": result.get("sent", 0),
        "delivered": 0,
        "users": users,
        "errors": [result["error"]] if result.get("error") else [],
    }
    if pending:
        report["pending"] = pending
    return report


def _save_report(notification_id, report: dict) -> None:
    from .models import Notification

    with transaction.atomic():
        row = Notification.objects.select_for_update().filter(pk=notification_id).first()
        if row is None:
            return
        # update(), not save(): this is bookkeeping about a send, not a change to the alert.
        Notification.objects.filter(pk=notification_id).update(
            metadata={**(row.metadata or {}), "push": report})


def forget_devices(tokens) -> None:
    """Drop registrations Expo says are gone. The app registers again on its next start."""
    from notification.models import DeviceToken

    if tokens:
        gone, _ = DeviceToken.objects.filter(token__in=list(tokens)).delete()
        logger.info("alerthub: removed %s dead device registration(s)", gone)


def check_receipts(notification_ids=None, limit: int = 200) -> int:
    """Ask Expo what became of pushes it accepted. Returns how many it answered for.

    Acceptance only means Expo took the message; the receipt says whether Google
    did, and is where most dead phones and missing-key faults show up.
    """
    from notification.models import DeviceToken
    from notification.push import DEAD_DEVICE, get_receipts

    from .models import Notification

    rows = Notification.objects.filter(metadata__push__has_key="pending")
    if notification_ids is not None:
        rows = rows.filter(pk__in=list(notification_ids))
    else:
        # Expo keeps a receipt for about a day.
        rows = rows.filter(created_at__gte=timezone.now() - timedelta(hours=48))

    answered = 0
    for pk, metadata in list(rows.order_by("-created_at").values_list("pk", "metadata")[:limit]):
        receipts = get_receipts(metadata["push"]["pending"])
        if not receipts:
            continue
        dead = []
        with transaction.atomic():
            row = Notification.objects.select_for_update().get(pk=pk)
            report = (row.metadata or {}).get("push") or {}
            pending = report.get("pending") or {}
            errors = set(report.get("errors") or [])
            for ticket, error in receipts.items():
                if ticket not in pending:
                    continue
                device_pk, user_id = pending.pop(ticket)
                answered += 1
                users = report.setdefault("users", {})
                if not error:
                    _mark(users, user_id, "delivered")
                elif (users.get(str(user_id)) != "delivered"
                      and all(waiting != user_id for _pk, waiting in pending.values())):
                    # A later "no" replaces "sent", unless another of their phones may yet get it.
                    users[str(user_id)] = "failed"
                if not error:
                    report["delivered"] = report.get("delivered", 0) + 1
                    continue
                errors.add(str(error))        # the plain code, as it has always been stored
                # The log line also says what Expo said and whose problem it is (see Refusal).
                logger.warning("alerthub: push for notification %s was not delivered: %s",
                               pk, getattr(error, "detail", "") or error)
                if error == DEAD_DEVICE:
                    dead.append(device_pk)
            report["errors"] = sorted(errors)
            if not pending:
                report.pop("pending", None)
            Notification.objects.filter(pk=pk).update(metadata={**row.metadata, "push": report})
        if dead:
            DeviceToken.objects.filter(pk__in=dead).delete()
    return answered
