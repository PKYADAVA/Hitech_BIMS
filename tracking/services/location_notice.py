"""What happens when the website is refused location.

The page shows a box saying how to allow it, and the person's phone is told to
punch in from the app. Only for staff who could punch in on the website: not
admins, not people who must punch in on the phone anyway, and not anyone whose
day is already started.
"""
from __future__ import annotations

from notification.models import DeviceToken
from notification.push import send_push
from tracking.services import app_tracking, punch_gate

PUSH_TITLE = "Punch In"
PUSH_BODY = "Punch in from the BIMS app."


def applies_to(user) -> bool:
    """Whether *user* is someone to tell."""
    from user.access import _user_is_unrestricted, user_can

    employee = getattr(user, "employee", None)
    if employee is None:
        return False
    if _user_is_unrestricted(user) or not user_can(user, "self_attendance", "view"):
        return False
    return not (app_tracking.must_punch_in_on_phone(employee) or punch_gate.day_started(employee))


def tell_phone(user) -> bool:
    """Push "punch in from the app" to the person's phones. True when it was sent."""
    tokens = list(DeviceToken.objects.filter(user=user).values_list("token", flat=True))
    return bool(send_push(tokens, PUSH_TITLE, PUSH_BODY, data={"type": "punch_in"}).get("sent"))
