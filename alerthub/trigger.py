"""An outside scheduler's way in to the alert scan.

Most of the conditions this module watches are not events. "A flock reached
harvest age" and "an invoice went overdue" happen because a date passed, with
no row being saved, so something has to come along and look. That something is
``run_alert_scan``, and until now nothing ran it: no cron, no scheduled task,
no worker. Every part of the chain worked and the chain was never started.

This is the trigger, and it is an HTTP endpoint rather than a worker process
because App Platform has no cron of its own — its jobs run on deploy, not on a
clock — and a worker exists only to sleep between fifteen-second bursts of
work. A scheduler that already exists (GitHub Actions, see
``.github/workflows/alert-scan.yml``) calls this instead, and nothing new runs
around the clock to be paid for and watched.

The endpoint is public in the sense that the URL is in a public repository, so
it is the token that protects it and nothing else:

* **Off unless configured.** No ``ALERT_SCAN_TOKEN`` in the environment and the
  view 404s. A deployment that has not been given a token has not opted in.
* **404, not 403, on a bad token.** A wrong secret gets exactly what a wrong
  URL gets, so probing cannot tell the difference between "no such endpoint"
  and "right endpoint, wrong key".
* **Constant-time comparison**, so the answer cannot be found a byte at a time.
* **POST only**, because it does work; a crawler following a link must never
  set off a scan.
"""
from __future__ import annotations

import hmac
import logging
import threading
from datetime import timedelta

from django.conf import settings
from django.db import connection
from django.http import Http404, JsonResponse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.http import require_POST

logger = logging.getLogger(__name__)

#: Header the scheduler sends the token in. Not the Authorization header:
#: this is not a user, and nothing about the request should look like a login.
TOKEN_HEADER = "HTTP_X_ALERT_SCAN_TOKEN"

#: How late a scheduled message may still go out by itself. Wide, because the
#: timer that calls this has been seen to run only once or twice a day.
SCHEDULE_GRACE = timedelta(hours=48)

#: Held while a background run is going, so calls cannot pile up on each other.
_running = threading.Lock()


def _authorised(request) -> bool:
    expected = (getattr(settings, "ALERT_SCAN_TOKEN", "") or "").strip()
    if not expected:
        return False
    given = (request.META.get(TOKEN_HEADER) or "").strip()
    return bool(given) and hmac.compare_digest(given, expected)


@csrf_exempt
@require_POST
def run_scan(request):
    """POST /tasks/alert-scan/ — evaluate the active rules once.

    ``?background=1`` answers 202 at once and does the work afterwards, for a
    timer that will not wait: cron-job.org hangs up after 30 seconds, and a run
    here has been taking 40 to 55. What it did is then only in the server log.

    Returns the same counts the management command prints, so a scheduler's
    log says what happened without anyone opening the app. Runs the scan in
    the request rather than handing it off: there is no worker to hand it to,
    the rules take seconds, and the per-rule cooldown means a slow run
    overlapping the next one costs duplicated work rather than duplicated
    alerts.
    """
    if not _authorised(request):
        raise Http404

    if request.GET.get("background") != "1":
        return JsonResponse(_run())

    started = _running.acquire(blocking=False)
    if started:
        threading.Thread(target=_run_in_background, name="alert-scan").start()
    return JsonResponse({"ok": True, "started": started}, status=202)


def _run_in_background() -> None:
    try:
        _run()
    except Exception:
        logger.exception("background alert scan failed")
    finally:
        connection.close()          # a thread's own connection is never closed for it
        _running.release()


def _run() -> dict:
    """One tick of the clock: due messages, the rules, push receipts, Layer's summary."""
    from .dispatch import send_due as send_due_messages
    from .push import check_receipts
    from .services import scan

    # "Schedule for Later" rides on this clock too. Isolated, like the summary below.
    scheduled = None
    try:
        now = timezone.now()
        scheduled = len(send_due_messages(now=now, not_before=now - SCHEDULE_GRACE))
    except Exception:
        logger.exception("scheduled notifications via trigger failed")

    result = scan()
    logger.info("alert scan via trigger: %s", result.summary())

    # What became of earlier pushes, and which phones no longer exist.
    receipts = None
    try:
        receipts = check_receipts()
    except Exception:
        logger.exception("push receipts via trigger failed")

    # Layer's daily WhatsApp summary rides on the same clock: it sends once a day, when it is due.
    # Isolated, so a problem there can never cost the scan its answer.
    layer_summary = None
    try:
        from layer.services.summary import send_due
        layer_summary = send_due()
    except Exception:
        logger.exception("layer daily summary via trigger failed")
    # Forgotten Punch Ins are closed when Tracking Settings says so; off by default.
    auto_punch_out = None
    try:
        from tracking.services.auto_punch_out import close_forgotten

        auto_punch_out = close_forgotten()
    except Exception:
        logger.exception("auto punch out via trigger failed")
    return {
        "ok": True,
        "auto_punch_out": auto_punch_out,
        "layer_summary": layer_summary,
        "scheduled_sent": scheduled,
        "push_receipts": receipts,
        "summary": result.summary(),
        "rules_run": result.rules_run,
        "alerts": result.raised,
        "failed": sorted(set(result.failed)),
        "skipped_unsupported": sorted(set(result.skipped_unsupported)),
        "skipped_no_detector": sorted(set(result.skipped_no_detector)),
    }
