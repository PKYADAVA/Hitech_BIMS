"""Holds the pause for every web page and phone request. See ``databackup.pause``."""
from django.db import connection
from django.http import HttpResponse, JsonResponse
from django.template.loader import render_to_string

from databackup import pause

SAFE_METHODS = ("GET", "HEAD", "OPTIONS", "TRACE")

#: Addresses that go on working during a pause: the backup page itself, signing in and out, and readings sent
#: by devices, which have no one to press Save again.
ALWAYS_OPEN = (
    "/data-backup/", "/static/", "/login/", "/logout/", "/admin/login/", "/admin/logout/",
    "/stop-viewing-as/",
    "/api/v1/auth/login", "/api/v1/auth/refresh", "/api/v1/auth/logout", "/api/v1/sync/heartbeat",
    "/api/tracking/webhook/", "/environmental-monitoring/api/ingest/",
)
#: Called by an outside clock. Told "skipped" rather than refused: nothing is wrong, and it will call again.
SCHEDULED = "/tasks/"


def _wants_json(request):
    destination = request.headers.get("sec-fetch-dest", "")
    if destination == "document":
        return False
    return (destination == "empty"
            or request.headers.get("x-requested-with") == "XMLHttpRequest"
            or "application/json" in request.headers.get("accept", "")
            or (request.content_type or "") == "application/json")


def refusal(request, state):
    message = state.message
    if request.path_info.startswith("/api/v1/"):
        response = JsonResponse(
            {"error": {"code": "backup_in_progress", "message": message, "fields": {}}}, status=503)
    elif _wants_json(request):
        response = JsonResponse(
            {"success": False, "message": message, "error": message, "code": "backup_in_progress"},
            status=503)
    else:
        # Rendered without the request: the usual page furniture reads and writes the database.
        response = HttpResponse(render_to_string("data_backup_refused.html", {"message": message}),
                                status=503)
    response["Retry-After"] = "60"
    response["X-Entries-Paused"] = "1"
    return response


class EntriesPauseMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        path = request.path_info
        if path.startswith(ALWAYS_OPEN):
            return self.get_response(request)

        if request.method in SAFE_METHODS:
            state = pause.current()
            if not state.paused:
                return self.get_response(request)
            with connection.execute_wrapper(pause.refuse_writes(state)):
                return self.get_response(request)

        with pause.writing() as state:
            if state is None:
                return self.get_response(request)
            if path.startswith(SCHEDULED):
                return JsonResponse({"ok": True, "skipped": "entries are paused for a backup"})
            return refusal(request, state)

    def process_exception(self, request, exception):
        if isinstance(exception, pause.EntriesPaused):
            return refusal(request, pause.current())
        return None
