"""Brute-force protection for the website's two password forms.

The phone's sign-in is rate-limited (``api/auth.py``); the website's ``/login/`` and
Django admin's ``/admin/login/`` were not, so a password could be guessed as fast as the
server would answer. This refuses the next try once too many have failed.

It reads the failed sign-ins the security app already records in ``LoginHistory``
instead of keeping counters of its own. That table is the database, so the count is
the same on every worker and every instance; a per-process cache counter would allow
the limit times the number of workers.

Two limits, because the recorded address is not fully trustworthy (it is the left-most
``X-Forwarded-For`` entry, which a client can write itself):

* the same username from the same address: ``LOGIN_GUARD_PER_IP`` failures, which is
  what stops an ordinary guessing script and costs a person who mistypes nothing;
* the same username from anywhere: ``LOGIN_GUARD_PER_USERNAME`` failures, which still
  caps an attacker who changes the address on every try.

A refusal applies to the next try only for as long as the failures stay inside the
window, and it counts website failures only: the phone has its own limit, so somebody
guessing against the phone cannot lock the office out of the website.
"""
from datetime import timedelta

from django.conf import settings
from django.contrib import messages
from django.http import HttpResponse
from django.shortcuts import render
from django.utils import timezone

from .client import client_ip
from .models import Channel, LoginHistory

#: The two forms this guards, by path. Only a POST is a try.
GUARDED_PATHS = ("/login/", "/admin/login/")

MESSAGE = "Too many failed sign-in attempts. Please wait a few minutes and try again."


def _setting(name, default):
    return getattr(settings, name, default)


def enabled():
    return bool(_setting("LOGIN_GUARD_ENABLED", True))


def window():
    return timedelta(minutes=int(_setting("LOGIN_GUARD_WINDOW_MINUTES", 15)))


def blocked(username, ip):
    """Whether another try for ``username`` from ``ip`` should be refused right now."""
    username = (username or "").strip()
    if not enabled() or not username:
        return False
    recent = LoginHistory.objects.filter(
        event_type="failed", login_type=Channel.WEB, username__iexact=username,
        event_time__gte=timezone.now() - window())
    per_username = int(_setting("LOGIN_GUARD_PER_USERNAME", 15))
    per_ip = int(_setting("LOGIN_GUARD_PER_IP", 5))
    if per_username and recent.count() >= per_username:
        return True
    if per_ip and ip and recent.filter(ip_address=ip).count() >= per_ip:
        return True
    return False


class LoginGuardMiddleware:
    """Answers 429 to a password try the limits say to refuse, before any password is checked."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.method == "POST" and request.path in GUARDED_PATHS:
            username = request.POST.get("username", "")
            if blocked(username, client_ip(request)):
                return self._refuse(request, username)
        return self.get_response(request)

    @staticmethod
    def _refuse(request, username):
        retry = int(window().total_seconds())
        if request.path == "/login/":
            messages.error(request, MESSAGE)
            response = render(request, "login.html", {"username": username}, status=429)
        else:
            response = HttpResponse(MESSAGE, status=429, content_type="text/plain")
        response["Retry-After"] = str(retry)
        return response
