"""Whether the request being served comes from the phone app.

Mobile Access decides what the phone may do, on its own, once a group has been set up on that page.
The rights checks are scattered (the API permission classes, the web views the phone's save addresses
hand over to, the Layer API), and every one of them asks ``user.access.user_can``.  So the phone's
rule is switched in at that one question: while a phone request is being served ``user_can`` answers
from the group's Mobile Access, and for everything else it answers from the web matrix as before.

The phone talks to ``/api/v1/`` with a token.  A browser page on the website that calls the same
addresses carries its session cookie and no token, and is the website, not the phone.
"""
from __future__ import annotations

import contextlib
import contextvars

from django.conf import settings

_ACTIVE = contextvars.ContextVar("phone_mode", default=False)


def in_phone_mode() -> bool:
    return _ACTIVE.get()


@contextlib.contextmanager
def phone_mode():
    """Answer rights questions as the phone's, for the code inside."""
    token = _ACTIVE.set(True)
    try:
        yield
    finally:
        _ACTIVE.reset(token)


def request_is_from_phone(request) -> bool:
    if not request.path.startswith("/api/v1/"):
        return False
    if request.META.get("HTTP_AUTHORIZATION"):
        return True
    # No token: a signed-in browser page (session cookie) is the website.
    return not request.COOKIES.get(settings.SESSION_COOKIE_NAME)


class PhoneRequestMiddleware:
    """Marks a phone request for the length of the request."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if not request_is_from_phone(request):
            return self.get_response(request)
        with phone_mode():
            return self.get_response(request)
