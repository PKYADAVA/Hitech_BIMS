# user/middleware.py
import json
import logging

from django.conf import settings
from django.contrib import messages
from django.core.cache import cache
from django.db import transaction
from django.http import HttpResponseRedirect, JsonResponse
from django.http.request import RawPostDataException
from django.shortcuts import redirect
from django.urls import reverse
from django.utils.http import url_has_allowed_host_and_scheme

from api.middleware import _requesting_user

from .access import (LIMITED_ACCESS, MASTER_REFERENCE_URLS, METHOD_ACTIONS, PRINT_URLS, PUBLIC_URL_NAMES,
                     SHARED_TAB_URLS, UNMAPPED_WRITES, UNSAFE_METHODS, URLNAME_TO_TAB, derive_tab,
                     missing_write_right, resolve_action, upload_tabs_for, user_can,
                     web_picker_allowed, write_operation)
from .services import place_guard
from .services.record_reach import BY_URL, reach, record_for
from .services.scoping import is_unscoped

logger = logging.getLogger(__name__)

# Apps whose views are matrix-controlled. Anything outside these (Django admin,
# static, third-party) is not this middleware's business.
GUARDED_APPS = {
    "account", "alerts", "broiler", "environmental_monitoring", "hatchery",
    "hr", "inventory", "layer", "notification", "purchase", "sales", "tracking",
    "user", "api",
}

# One audit row per (url, method, user) per this many seconds. The point is to
# learn *which* endpoints are reached, not to count every hit, and a write on
# every request to a busy JSON list endpoint would not be free.
AUDIT_THROTTLE_SECONDS = 600


class WebAccessMiddleware:
    """Enforces the Web-Access matrix per request:

    * list/detail pages (url-name is a tab code) require the tab's *view* right;
    * create/edit/delete pages (``customer_add``, ``branch_edit``, …) require the
      matching *add/edit/delete* right on the owning tab.

    Url-names that map to neither are currently left open — most of the URL
    surface is in that state, including JSON list endpoints and some mutations.
    Closing it is the goal, but doing so blind would lock users out of endpoints
    nobody realised were in use, so those requests are *recorded* rather than
    refused (see :class:`user.models.WebAccessAudit`). Set
    ``WEB_ACCESS_ENFORCE=True`` once the audit table has been reviewed and the
    mapping filled in; until then this middleware behaves exactly as before.

    Superusers, ``admin`` access-profiles, and users whose groups have no matrix
    configuration all bypass (see ``user.access``).
    """

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        # Django admin is reserved for the super admin (full ERP rights). An
        # authenticated non-superuser is bounced even if they type /admin/ —
        # anonymous users still get the admin login page.
        if request.path.startswith("/admin"):
            user = getattr(request, "user", None)
            if user and user.is_authenticated and not user.is_superuser:
                messages.error(request, "The Django admin is restricted to the super admin.")
                return redirect("home")
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        user = getattr(request, "user", None)
        if not user or not user.is_authenticated:
            return None

        # Read-only while viewing the ERP as someone else, unless that has been
        # switched on too. Enforced here rather than per view because a write
        # can leave through any of several hundred of them, and one missed view
        # is a saved document attributed to the wrong person.
        blocked = self._impersonation_write_block(request)
        if blocked is not None:
            return blocked

        match = getattr(request, "resolver_match", None)
        if match is None:
            return None

        url_name = match.url_name
        # A record named by its number has to be within the user's limits,
        # whatever the screen's own rights go on to say.
        refusal = self._check_reach(request, view_func, url_name, view_kwargs, user)
        if refusal is not None:
            return refusal

        # Sending a file needs Upload, on top of whatever else the request
        # needs. Asked first, because the checks below let a request through.
        if request.method in UNSAFE_METHODS and self._carries_files(request):
            refusal = self._check_upload(request, view_func, url_name, user)
            if refusal is not None:
                return refusal

        if url_name in SHARED_TAB_URLS:
            return self._check_shared(request, view_func, url_name, user)

        if url_name in PRINT_URLS:
            tab = PRINT_URLS[url_name]
            if user_can(user, tab, "print"):
                return None
            self._record(request, view_func, url_name, user, "denied", tab, "print")
            return self._deny(request, "print")

        tab = URLNAME_TO_TAB.get(url_name)
        if tab is not None:
            action = "view"
        else:
            # Explicit action urls first, then the naming convention: most of
            # what is left is the JSON behind a page the matrix already governs
            # and is named for it.
            resolved = resolve_action(url_name) or derive_tab(url_name)
            if resolved is None and request.method in UNSAFE_METHODS \
                    and url_name in UNMAPPED_WRITES:
                return self._unmapped_write(request, view_func, url_name,
                                            view_kwargs, user)
            if resolved is None:
                return self._unmapped(request, view_func, url_name, user)
            tab, action = resolved

        # A request that changes something is judged by what it does, not by
        # which address it arrived on: an address listed under a screen used to
        # ask for View, so looking at a page was enough to change it.
        if request.method in UNSAFE_METHODS:
            operation = write_operation(
                url_name, request.method,
                self._names_a_record(request, view_kwargs))
            if operation is None:
                action = "view"
            else:
                missing = missing_write_right(user, tab, operation)
                if missing is None:
                    return None
                if self._limited(request, url_name, user, operation):
                    return None
                self._record(request, view_func, url_name, user, "denied", tab, missing)
                return self._deny(request, missing)

        # Exporting is the "print" column, which nothing had ever checked.
        # Every report asks for it the same way (?export=excel|pdf|csv), so it
        # is enforced here rather than in each of the eighteen views.
        if action == "view" and self._is_export(request):
            action = "print"

        if user_can(user, tab, action):
            return None

        if (action == "view" and request.method in ("GET", "HEAD")
                and self._limited(request, url_name, user, None)):
            return None

        # Reading a master to fill a picker is part of using the transaction
        # that asks for it. See MASTER_REFERENCE_URLS — writes still need the
        # master's own rights, and what comes back is still data-scoped.
        if action == "view" and self._is_reference_read(request, url_name):
            return None

        # Masters outside that set (accounts, customers, ...) are not safe to
        # open to anyone merely logged in. A transaction page may still ask for
        # the few it needs; see WEB_PICKER_URLS. Never the master's own pages.
        if (request.method in ("GET", "HEAD") and action == "view"
                and web_picker_allowed(user, url_name)):
            return None

        self._record(request, view_func, url_name, user, "denied", tab, action)
        return self._deny(request, action)

    # ---- a second screen, for its own records only ---------------------------

    @staticmethod
    def _limited(request, url_name, user, operation):
        """Let a second screen's rights open an address, marking the request so
        the view keeps to that screen's records. *operation* is None to read."""
        tab = LIMITED_ACCESS.get(url_name)
        if tab is None:
            return False
        if operation is None:
            allowed = user_can(user, tab, "view")
        else:
            allowed = missing_write_right(user, tab, operation) is None
        if allowed:
            request.limited_to = tab
        return allowed

    # ---- one record, by its number -------------------------------------------

    def _check_reach(self, request, view_func, url_name, view_kwargs, user):
        """View when any limited place on the record is the user's; change only
        when all of them are. See user.services.record_reach."""
        record, lines = record_for(url_name, view_kwargs)
        if record is None:
            return None
        may_view, may_change = reach(user, record, lines)
        reading = request.method not in UNSAFE_METHODS
        if may_view and (reading or may_change):
            return None
        action = "view" if reading else "change"
        self._record(request, view_func, url_name, user, "denied",
                     BY_URL[url_name][0][:100], action)
        if may_view:
            return JsonResponse(
                {"error": "This record also covers places outside your limits, "
                          "so you can open it but not change it."}, status=403)
        # Not theirs at all: answered as though it were not there, which is
        # what the scoped screens already do for another branch's record.
        return JsonResponse({"error": "Record not found."}, status=404)

    # ---- files ---------------------------------------------------------------

    @staticmethod
    def _carries_files(request):
        if not (request.content_type or "").startswith("multipart/"):
            return False
        return bool(request.FILES)

    def _check_upload(self, request, view_func, url_name, user):
        resolved = URLNAME_TO_TAB.get(url_name)
        if resolved is None:
            found = resolve_action(url_name) or derive_tab(url_name)
            resolved = found[0] if found else None
        tabs = upload_tabs_for(url_name, resolved)
        if not tabs or any(user_can(user, tab, "upload") for tab in tabs):
            return None
        self._record(request, view_func, url_name, user, "denied", tabs[0], "upload")
        return self._deny(request, "upload")

    # ---- endpoints two tabs share ------------------------------------------

    def _check_shared(self, request, view_func, url_name, user):
        """Allow the request when any of the sharing tabs grants its action."""
        tabs = SHARED_TAB_URLS[url_name]
        action = METHOD_ACTIONS.get(request.method, "view")
        if action == "view" and self._is_export(request):
            action = "print"
        if request.method in UNSAFE_METHODS:
            operation = {"add": "create", "edit": "change"}.get(action, action)
            missing = [missing_write_right(user, tab, operation) for tab in tabs]
            if None in missing:
                return None
            action = missing[0]
        elif any(user_can(user, tab, action) for tab in tabs):
            return None
        self._record(request, view_func, url_name, user, "denied", tabs[0], action)
        return self._deny(request, action)

    @staticmethod
    def _names_a_record(request, view_kwargs):
        """Whether a POST says which saved record it is about."""
        keys = ("id", "pk")
        if any(k in keys or k.endswith(("_id", "_pk")) for k in view_kwargs or {}):
            return True
        if request.GET.get("id"):
            return True
        if (request.content_type or "").startswith("application/json"):
            try:
                body = json.loads(request.body or b"{}")
            except (ValueError, RawPostDataException):
                return False
            return isinstance(body, dict) and bool(body.get("id"))
        # The user and group forms say which one in these fields.
        match = request.resolver_match
        field = {"user_groups": "group"}.get(match.url_name, "id")
        return bool(request.POST.get(field))

    # ---- read-only impersonation ------------------------------------------

    # The two ways out of an impersonated session. Never blocked, whatever the
    # write setting says: the alternative is an administrator who cannot stop
    # viewing as someone else without being refused by this very check.
    IMPERSONATION_EXITS = frozenset({"impersonate_stop", "logout"})

    def _impersonation_write_block(self, request):
        """Refuse a state-changing request made while viewing as another user.

        Returns ``None`` when the request may proceed. GET/HEAD/OPTIONS pass
        regardless — this is about writes, and a report that reads with GET is
        exactly what impersonation is for.
        """
        if not request.session.get("impersonator_id"):
            return None
        if request.method in ("GET", "HEAD", "OPTIONS", "TRACE"):
            return None

        match = getattr(request, "resolver_match", None)
        if match is not None and match.url_name in self.IMPERSONATION_EXITS:
            return None

        # The mode chosen when this impersonation began, not the global
        # setting: switching the setting on must not quietly grant write
        # access to a session that was started read-only.
        if request.session.get("impersonator_can_write"):
            return None

        logger.warning(
            "impersonation: refused %s %s for %s (viewing as, read-only)",
            request.method, request.path, request.user.get_username(),
        )
        message = ("You are viewing the ERP as another user, which is "
                   "read-only. Stop viewing as them to make changes.")
        is_ajax = request.headers.get("x-requested-with") == "XMLHttpRequest"
        if is_ajax or request.headers.get("accept", "").startswith("application/json"):
            return JsonResponse({"error": message}, status=403)
        # A refusal must not itself blow up. The messages framework needs its
        # middleware to have run, which is true for every real request but not
        # for one built by hand, and a 500 here would read as a broken ERP
        # rather than a refused write.
        try:
            messages.error(request, message)
        except Exception:
            logger.debug("impersonation: could not queue the refusal message")
        return redirect(request.META.get("HTTP_REFERER") or "home")

    @staticmethod
    def _is_reference_read(request, url_name):
        return (request.method in ("GET", "HEAD")
                and url_name in MASTER_REFERENCE_URLS)

    @staticmethod
    def _is_export(request):
        value = (request.GET.get("export") or "").strip().lower()
        return bool(value) and value != "display"

    # ---- the unmapped surface --------------------------------------------

    def _unmapped_write(self, request, view_func, url_name, view_kwargs, user):
        """A change at an address no screen claims, held to its screen's right."""
        tab, operation = UNMAPPED_WRITES[url_name]
        operation = operation or write_operation(
            url_name, request.method, self._names_a_record(request, view_kwargs))
        if operation is None:
            return None
        missing = missing_write_right(user, tab, operation)
        if missing is None:
            return None
        self._record(request, view_func, url_name, user, "denied", tab, missing)
        return self._deny(request, missing)

    def _unmapped(self, request, view_func, url_name, user):
        """A URL no tab claims. Recorded always; refused only once enforcing."""
        if not self._is_guarded(view_func) or url_name in PUBLIC_URL_NAMES:
            return None

        self._record(request, view_func, url_name, user, "unmapped", "", "")
        if not getattr(settings, "WEB_ACCESS_ENFORCE", False):
            return None            # audit only — behaviour unchanged
        logger.warning("web-access: refusing unmapped url %r for %s",
                       url_name, user.get_username())
        return self._deny(request, "open")

    @staticmethod
    def _is_guarded(view_func):
        module = getattr(view_func, "__module__", "") or ""
        cls = getattr(view_func, "cls", None) or getattr(view_func, "view_class", None)
        if cls is not None:
            module = getattr(cls, "__module__", module) or module
        return module.split(".")[0] in GUARDED_APPS

    def _record(self, request, view_func, url_name, user, verdict, tab, action):
        username = user.get_username()
        throttle = f"wa:audit:{verdict}:{url_name}:{request.method}:{username}"
        if cache.get(throttle):
            return
        cache.set(throttle, 1, AUDIT_THROTTLE_SECONDS)

        from django.db.models import F
        from .models import WebAccessAudit

        try:
            updated = WebAccessAudit.objects.filter(
                url_name=url_name, method=request.method, verdict=verdict,
                username=username).update(hits=F("hits") + 1)
            if not updated:
                WebAccessAudit.objects.create(
                    url_name=url_name, method=request.method, verdict=verdict,
                    username=username, path=request.path[:300],
                    view=self._view_path(view_func), tab_code=tab, action=action)
        except Exception:
            # Auditing must never be the reason a page fails to load.
            logger.exception("web-access: could not record %s for %r", verdict, url_name)

    @staticmethod
    def _view_path(view_func):
        cls = getattr(view_func, "cls", None) or getattr(view_func, "view_class", None)
        target = cls or view_func
        module = getattr(target, "__module__", "")
        name = getattr(target, "__qualname__", getattr(target, "__name__", ""))
        return f"{module}.{name}"[:200]

    def _deny(self, request, action):
        # AJAX / non-GET (e.g. delete) gets a clean 403; page loads redirect home.
        is_ajax = request.headers.get("x-requested-with") == "XMLHttpRequest"
        if is_ajax or request.method != "GET":
            message = f"You do not have permission to {action} this record."
            # Save and Update are tick boxes with those names; saying which one
            # is missing is what lets an administrator put it right.
            if action in ("save", "update", "upload"):
                message = (f"You do not have {action.capitalize()} permission on "
                           "this screen.")
            return JsonResponse({"error": message}, status=403)
        messages.error(
            request, "You do not have permission to access that page."
        )
        return redirect("home")


#: Phone addresses (after /api/v1/) open before Punch In: signing in and out, the
#: punch itself, and what keeps the app and its saved entries alive.
PHONE_OPEN = ("auth/", "app-version", "health", "ready", "hr/my-attendance",
              "tracking/app-", "devices/", "monitoring/", "sync/heartbeat")
#: Web pages open before Punch In.
WEB_OPEN = frozenset({
    "login", "logout", "impersonate_stop", "toggle_theme", "toggle_nav_layout",
    "self_attendance", "self_attendance_check_in", "self_attendance_check_out",
    "self_attendance_timesheet_csv", "self_attendance_location_blocked",
})


class PunchGateMiddleware:
    """Keeps a ticked person out until they punch in. See tracking.services.punch_gate."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        return self.get_response(request)

    def process_view(self, request, view_func, view_args, view_kwargs):
        from tracking.services import punch_gate

        phone = request.path.startswith("/api/v1/")
        if phone:
            rest = request.path[len("/api/v1/"):]
            # An entry saved earlier and only now being sent is never turned
            # away: the phone would be left holding work it cannot deliver.
            if rest.startswith(PHONE_OPEN) or request.headers.get("x-sync-origin") == "offline-queue":
                return None
        elif (request.path.startswith(("/static/", "/media/"))
              or getattr(request.resolver_match, "url_name", None) in WEB_OPEN):
            return None
        # The phone signs in with a token the view has not read yet.
        if not punch_gate.in_use() or not punch_gate.must_punch_in(_requesting_user(request)):
            return None
        if phone:
            return JsonResponse({
                "success": False, "data": None, "meta": {},
                "error": {"code": "punch_in_required", "message": punch_gate.MESSAGE, "fields": {}},
            }, status=403)
        if (request.method == "GET"
                and request.headers.get("x-requested-with") != "XMLHttpRequest"
                and "text/html" in request.headers.get("accept", "")):
            messages.info(request, punch_gate.MESSAGE)
            return redirect("self_attendance")
        return JsonResponse({"error": punch_gate.MESSAGE}, status=403)


OUTSIDE_LIMITS = ("That would put a record outside your limits (a branch, farm, "
                  "line or warehouse that is not yours), so nothing was saved.")


class PlaceGuardMiddleware:
    """Runs a limited user's save in one transaction, and undoes it when it
    would leave a record outside their places.  See services.place_guard."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.method not in UNSAFE_METHODS:
            return self.get_response(request)
        # The phone signs in with a token the view has not read yet.
        user = _requesting_user(request)
        if user is None or is_unscoped(user):
            return self.get_response(request)

        with transaction.atomic():
            with place_guard.watching() as watch:
                response = self.get_response(request)
            # Already being undone: there is nothing left to look at.
            if not transaction.get_rollback() and watch.refused(user):
                transaction.set_rollback(True)
                response = self._refusal(request)
        return response

    @staticmethod
    def _refusal(request):
        if request.path.startswith("/api/v1/"):
            return JsonResponse({"code": "permission_denied",
                                 "message": OUTSIDE_LIMITS, "fields": {}}, status=403)
        # Whatever the view had to say about saving is no longer true.
        list(messages.get_messages(request))
        wants_json = (request.headers.get("x-requested-with") == "XMLHttpRequest"
                      or "json" in (request.content_type or "")
                      or "json" in request.headers.get("accept", ""))
        if wants_json:
            return JsonResponse({"error": OUTSIDE_LIMITS}, status=403)
        messages.error(request, OUTSIDE_LIMITS)
        back = request.META.get("HTTP_REFERER", "")
        if not url_has_allowed_host_and_scheme(
                back, allowed_hosts={request.get_host()},
                require_https=request.is_secure()):
            back = reverse("home")
        response = HttpResponseRedirect(back)
        response.nothing_saved = True
        return response
