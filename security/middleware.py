"""The website under the module: each signed-in browser is a session, checked on every request."""
from __future__ import annotations

import uuid

from django.conf import settings
from django.contrib import messages
from django.contrib.auth import logout
from django.http import JsonResponse
from django.shortcuts import redirect
from django.urls import reverse

from . import services
from .client import web_client

#: In the browser's session: the number of its row, and the mark of a page opened inside the app.
SESSION_KEY = "security_session"
FROM_APP_KEY = "opened_from_app"
BROWSER_COOKIE = "bims_browser"


class SecuritySessionMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        # The mark of "this request's session" must not outlive the request on a reused thread.
        mark = services.current_session.set(None)
        try:
            return self._checked(request)
        finally:
            services.current_session.reset(mark)

    def _checked(self, request):
        user = getattr(request, "user", None)
        # "View as" is the administrator's own session, not the viewed person's device. The page
        # that signs the app's browser in decides for itself (user.views.mobile_login_link).
        if (not user or not user.is_authenticated or request.session.get("impersonator_id")
                or request.path.startswith("/mobile-login/")):
            return self.get_response(request)

        session = services.find_session(pk=request.session.get(SESSION_KEY), user=user)
        new_cookie = ""
        if session is None:
            if request.session.get(FROM_APP_KEY):
                return self.get_response(request)
            key = request.COOKIES.get(BROWSER_COOKIE, "")[:64]
            if not key:
                key = new_cookie = uuid.uuid4().hex
            try:
                session, _ = services.sign_in(user, web_client(request, key))
            except services.Refused as refusal:
                response = self._end(request, str(refusal))
                return self._cookie(response, new_cookie)
            request.session[SESSION_KEY] = session.pk
        else:
            code = services.check(session)
            if code:
                return self._end(request, services.MESSAGES[code])

        services.current_session.set(session.pk)
        return self._cookie(self.get_response(request), new_cookie)

    @staticmethod
    def _cookie(response, value):
        """A browser keeps one identity, so it is one device however often it signs in."""
        if value:
            response.set_cookie(BROWSER_COOKIE, value, max_age=365 * 24 * 3600, httponly=True,
                                secure=settings.SESSION_COOKIE_SECURE, samesite="Lax")
        return response

    @staticmethod
    def _end(request, reason):
        logout(request)
        if request.path.startswith("/api/") \
                or request.headers.get("x-requested-with") == "XMLHttpRequest" \
                or request.headers.get("accept", "").startswith("application/json"):
            return JsonResponse({"error": reason}, status=401)
        messages.warning(request, reason)
        return redirect(reverse("login"))
