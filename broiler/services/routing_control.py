"""Limits, shared cache and call isolation for road routing.

Everything here is kept in PostgreSQL, the one thing every web worker already
shares, so no new service is needed:

* **Limits.** A provider call is *reserved* before it is made, against three
  counters at once: the login's requests and cost units in the last minute, the
  login's units today, and the provider's units today for everyone. Each is one
  conditional UPDATE, so two workers cannot both take the last unit. The three
  are taken in one transaction: if any is full, none is charged.
* **Cost units, not requests.** A distance table is charged one unit for every
  origin-destination pair, because that is what a provider bills. Units come
  from the server's own request, never from the browser.
* **Failed calls.** A call that never got an answer (no connection, timeout,
  a 5xx) is refunded; one the provider answered, even to refuse, is not.
* **Days.** A day is the server's local day (TIME_ZONE), so the allowance
  resets at local midnight.
* **Cache.** Road answers live in a table every worker reads. An estimate is
  never stored. Identical questions asked at the same moment are answered by
  one provider call (a PostgreSQL advisory lock), the others wait for it.
* **Isolation.** Each worker lets only a few calls to a provider run at once
  (fewer than its threads), so a slow provider cannot take every thread the
  ERP has. A provider that fails repeatedly is left alone for a short while.

See broiler/ROUTING_PROVIDER.md.
"""
from __future__ import annotations

import contextvars
import hashlib
import logging
import random
import threading
import time
from contextlib import contextmanager
from datetime import datetime, time as dtime, timedelta

from django.conf import settings
from django.db import IntegrityError, connection, transaction
from django.db.models import F, Q
from django.utils import timezone

from broiler.services.routing_errors import (RoutingBusyError, RoutingError,
                                              RoutingLimitError, RoutingRequestTooLargeError,
                                              RoutingUnavailableError)

logger = logging.getLogger(__name__)

#: Used when a setting is absent, which is the case in tests that replace ROUTING.
DEFAULTS = {
    "TIMEOUT": 8,
    "CONNECT_TIMEOUT": 4,
    "RETRIES": 1,
    "BACKOFF_SECONDS": 0.4,
    "REQUEST_BUDGET_SECONDS": 20,
    "MAX_CONCURRENT": 1,
    "GATE_WAIT_SECONDS": 1,
    "BREAKER_FAILURES": 3,
    "BREAKER_SECONDS": 30,
    "SINGLE_FLIGHT_WAIT_SECONDS": 12,
    "USER_REQUESTS_PER_MINUTE": 40,
    "USER_MINUTE_UNITS": 600,
    # The most one request may cost, however long the login waits (one full OSRM table).
    "USER_REQUEST_MAX_UNITS": 2500,
    "USER_DAILY_UNITS": 5000,
    "USER_MAX_SHARE_PERCENT": 25,
    "WARN_PERCENT": 80,
    "CACHE_SECONDS": 3600,
    "TRAFFIC_CACHE_SECONDS": 300,
    # How far (metres) a point may sit from the road the router snapped it to.
    "SNAP_WARN_M": 50,
    "SNAP_REVIEW_M": 150,
    "SNAP_REJECT_M": 1000,
    # south,west,north,east: positions outside it are refused as "swapped or wrong".
    "BBOX": "6.0,68.0,38.0,98.0",
}


def conf(name):
    """A routing setting, with the default when it is absent or empty."""
    value = (getattr(settings, "ROUTING", {}) or {}).get(name)
    return DEFAULTS.get(name) if value is None or value == "" else value


# --- who is asking ----------------------------------------------------------

_UNSET = object()
_actor_override = contextvars.ContextVar("routing_actor", default=_UNSET)


@contextmanager
def acting_as(user):
    """Charge routing in this block to ``user`` (tests, commands, background jobs)."""
    token = _actor_override.set(user)
    try:
        yield
    finally:
        _actor_override.reset(token)


def actor():
    """The signed-in login behind this call, or None when nobody is.

    Read from the request the alerts middleware already publishes, which is
    filled in for the phone API's token logins as well as for browser sessions.
    """
    override = _actor_override.get()
    if override is not _UNSET:
        return override
    try:
        from alerts.context import get_current_user

        return get_current_user()
    except Exception:  # an actor is for fairness, never a reason to fail a call
        return None


# --- windows ----------------------------------------------------------------

def day_start(now=None):
    """Local midnight that began the server's current day."""
    now = timezone.localtime(now or timezone.now())
    return timezone.make_aware(datetime.combine(now.date(), dtime.min),
                               timezone.get_current_timezone())


def next_day_start(now=None):
    start = day_start(now)
    return timezone.make_aware(datetime.combine(start.date() + timedelta(days=1), dtime.min),
                               timezone.get_current_timezone())


def minute_start(now=None):
    return (now or timezone.now()).replace(second=0, microsecond=0)


def _resets_at():
    return timezone.localtime(next_day_start()).strftime("%I:%M %p").lstrip("0").lower()


# --- limits ------------------------------------------------------------------

def daily_limit(provider):
    """Units a day for everyone on ``provider``; 0 means no limit.

    ``PROVIDER_LIMITS`` ({"google": 5000}) wins over ``DAILY_LIMIT``.
    """
    if provider.startswith("geocoding-"):
        return int((getattr(settings, "GEOCODING", {}) or {}).get("DAILY_LIMIT") or 0)
    routing = getattr(settings, "ROUTING", {}) or {}
    specific = (routing.get("PROVIDER_LIMITS") or {}).get(provider)
    if specific is not None:
        return int(specific)
    return int(routing.get("DAILY_LIMIT") or 0)


def user_daily_limit(provider):
    """Units one login may use in a day, never more than a share of the day's limit.

    The share is what stops a single login using the whole allowance for
    everybody; it applies only when the day has a limit.
    """
    own = int(conf("USER_DAILY_UNITS") or 0)
    total = daily_limit(provider)
    if total > 0:
        share = max(1, total * int(conf("USER_MAX_SHARE_PERCENT")) // 100)
        return min(own, share) if own > 0 else share
    return own


class _Full(Exception):
    def __init__(self, scope, message):
        super().__init__(message)
        self.scope = scope
        self.message = message


def _take(model, lookup, field, units, cap, scope, message, first_free=False):
    """Add ``units`` to a counter unless that would pass ``cap`` (0 is no cap).

    One conditional UPDATE: the database decides, so two workers cannot both
    take the last of it.

    ``first_free`` is for a rate window (the login's minute). A request bigger
    than the whole window could otherwise never be let through, however long
    the person waited. With it, the request that finds the window EMPTY is
    admitted whatever its size (the caller has already refused anything past the
    hard per-request ceiling); everything after it in that minute is held to the
    cap as usual. Still one UPDATE, so two workers cannot both take the empty window.
    """
    row, _created = model.objects.get_or_create(**lookup)
    queryset = model.objects.filter(pk=row.pk)
    if cap and cap > 0:
        fits = Q(**{f"{field}__lte": cap - units})
        queryset = queryset.filter(fits | Q(**{field: 0})) if first_free else queryset.filter(fits)
    if not queryset.update(**{field: F(field) + units}):
        # A message may be a function, so the numbers are looked up only on a refusal.
        raise _Full(scope, message() if callable(message) else message)
    return row


class Reservation:
    """Units taken for one provider call, so a call that fails can hand them back."""

    def __init__(self, provider, units, user_id, day, minute, charged_minute=True):
        self.provider, self.units = provider, units
        self.user_id, self.day, self.minute = user_id, day, minute
        #: False when the minute was paid for once by the whole request (admit_request).
        self.charged_minute = charged_minute
        self.settled = False

    def refund(self):
        """Give the units back: the provider never answered."""
        from broiler.models import RoutingUsage, RoutingUserUsage

        if self.settled or self.units <= 0:
            return
        self.settled = True
        try:
            RoutingUsage.objects.filter(
                day=self.day.date() if hasattr(self.day, "date") else self.day,
                provider=self.provider, units__gte=self.units).update(
                units=F("units") - self.units, refunded_units=F("refunded_units") + self.units)
            if self.user_id:
                windows = ((RoutingUserUsage.MINUTE, self.minute), (RoutingUserUsage.DAY, self.day))
                for window, start in (windows if self.charged_minute else windows[1:]):
                    RoutingUserUsage.objects.filter(
                        user_id=self.user_id, window=window, start=start,
                        units__gte=self.units).update(units=F("units") - self.units)
        except Exception:  # a refund that cannot be made must not hide the real error
            logger.warning("routing: could not refund %s units", self.units, exc_info=True)


def reserve(provider, units=1):
    """Take ``units`` for a call to ``provider`` or raise :class:`RoutingLimitError`.

    Checks, in one transaction: the login's minute, the login's day, and the
    provider's day for everyone. All three are charged or none is.
    """
    from broiler.models import RoutingUsage, RoutingUserUsage

    units = max(1, int(units))
    user = actor()
    user_id = getattr(user, "pk", None)
    today = timezone.localdate()
    day, minute = day_start(), minute_start()
    total = daily_limit(provider)
    reset = _resets_at()
    check_size(provider, units, per_request=False)   # one call: only the day limits can bar it
    prepaid = _prepaid.get()
    covered = prepaid is not None and prepaid["left"] >= units
    if covered:
        prepaid["left"] -= units
    try:
        with transaction.atomic():
            if user_id and not covered:    # a covered call's minute was paid by admit_request
                _take(RoutingUserUsage,
                      {"user_id": user_id, "window": RoutingUserUsage.MINUTE, "start": minute},
                      "units", units, int(conf("USER_MINUTE_UNITS") or 0), "user_minute",
                      lambda: _minute_message(user_id, minute, units), first_free=True)
            if user_id:                    # the day is always charged, call by call
                _take(RoutingUserUsage,
                      {"user_id": user_id, "window": RoutingUserUsage.DAY, "start": day},
                      "units", units, user_daily_limit(provider), "user_day",
                      f"Your own routing allowance for today is used up. It starts again at "
                      f"{reset}.")
            _take(RoutingUsage, {"day": today, "provider": provider}, "units", units, total,
                  "global_day",
                  f"Today's routing allowance for everyone is used up. It starts again at "
                  f"{reset}; until then distances are shown as estimates.")
            RoutingUsage.objects.filter(day=today, provider=provider).update(
                calls=F("calls") + 1)
    except _Full as full:
        if covered:
            prepaid["left"] += units
        _note_denied(provider, user_id, today, day, minute, full.scope)
        if full.scope == "global_day":
            _warn(provider, today, total, force=100)
        raise RoutingLimitError(full.message) from None
    _warn(provider, today, total)
    _tidy()
    return Reservation(provider, units, user_id, day, minute, charged_minute=not covered)


# --- size of one request ------------------------------------------------------

_prepaid = contextvars.ContextVar("routing_prepaid", default=None)


def _minute_message(user_id, minute, units):
    """Why the minute is full, with the numbers, and what will let the request through."""
    from broiler.models import RoutingUserUsage

    cap = int(conf("USER_MINUTE_UNITS") or 0)
    row = RoutingUserUsage.objects.filter(
        user_id=user_id, window=RoutingUserUsage.MINUTE, start=minute).first()
    used = row.units if row else 0
    return (f"This needs {units:,} road lookups and you have already used {used:,} of the "
            f"{cap:,} allowed in the last minute. Wait a minute and try again: a request is let "
            f"through when your minute is clear.")


def request_ceiling(provider, per_request=True):
    """``(ceiling, why)``: the most one request may cost, and which limit sets it.

    The smallest of the per-request ceiling (a whole table request only), the
    login's whole day (when somebody is signed in) and the provider's whole day,
    ignoring any that is switched off. Above this a request can never succeed, so
    waiting would not help; 0 means no ceiling at all.
    """
    choices = []
    own = int(conf("USER_REQUEST_MAX_UNITS") or 0) if per_request else 0
    if own > 0:
        choices.append((own, "the most one request may use"))
    day_own = user_daily_limit(provider) if getattr(actor(), "pk", None) else 0
    if day_own > 0:
        choices.append((day_own, "your whole allowance for a day"))
    day_all = daily_limit(provider)
    if day_all > 0:
        choices.append((day_all, "the whole routing allowance for a day"))
    return min(choices) if choices else (0, "")


def check_size(provider, units, rows=None, cols=None, per_request=True):
    """Refuse, with the numbers, a request that no amount of waiting would let through."""
    ceiling, why = request_ceiling(provider, per_request)
    if ceiling <= 0 or units <= ceiling:
        return
    shape = ""
    advice = "Ask about fewer places."
    if rows and cols:
        shape = f" ({rows:,} pickup point{'s' if rows != 1 else ''} x {cols:,} farm{'s' if cols != 1 else ''})"
        fit = ceiling // rows
        advice = (f"Choose at most {fit:,} farm{'s' if fit != 1 else ''} for "
                  f"{rows:,} pickup point{'s' if rows != 1 else ''}, or fewer pickup points."
                  if fit >= 1 else "Choose fewer pickup points.")
    raise RoutingRequestTooLargeError(
        f"This needs {units:,} road lookups{shape}, but {why} is {ceiling:,}. {advice}")


@contextmanager
def admit_request(provider, rows, cols):
    """Let one whole table request through the login's minute window once.

    A table is asked of the provider in several calls. Charging the minute call by
    call would let the first through and refuse the rest, after paying for them.
    Here the whole request is taken from the minute at once (an empty minute
    admits any request within the ceiling), the calls inside it skip the minute,
    and the day's counters are still charged call by call. If the request fails,
    what it took from the minute is handed back.
    """
    from broiler.models import RoutingUserUsage

    units = max(1, int(rows) * int(cols))
    check_size(provider, units, rows, cols)
    user_id = getattr(actor(), "pk", None)
    if not user_id or int(conf("USER_MINUTE_UNITS") or 0) <= 0:
        yield
        return
    minute = minute_start()
    try:
        with transaction.atomic():
            _take(RoutingUserUsage,
                  {"user_id": user_id, "window": RoutingUserUsage.MINUTE, "start": minute},
                  "units", units, int(conf("USER_MINUTE_UNITS") or 0), "user_minute",
                  lambda: _minute_message(user_id, minute, units), first_free=True)
    except _Full as full:
        _note_denied(provider, user_id, timezone.localdate(), day_start(), minute, full.scope)
        raise RoutingLimitError(full.message) from None
    token = _prepaid.set({"left": units})
    try:
        yield
    except BaseException:
        RoutingUserUsage.objects.filter(
            user_id=user_id, window=RoutingUserUsage.MINUTE, start=minute,
            units__gte=units).update(units=F("units") - units)
        raise
    finally:
        _prepaid.reset(token)


def _note_denied(provider, user_id, today, day, minute, scope):
    """Count a refusal, outside the transaction that was rolled back."""
    from broiler.models import RoutingUsage, RoutingUserUsage

    try:
        if scope == "global_day":
            RoutingUsage.objects.filter(day=today, provider=provider).update(
                denied=F("denied") + 1)
        elif user_id:
            window, start = ((RoutingUserUsage.MINUTE, minute) if scope == "user_minute"
                             else (RoutingUserUsage.DAY, day))
            RoutingUserUsage.objects.filter(user_id=user_id, window=window, start=start).update(
                denied=F("denied") + 1)
    except Exception:
        logger.warning("routing: could not record a refusal", exc_info=True)


def throttle_request(user=None):
    """Count one routing request by this login and refuse it past the minute's limit.

    Counted whether or not it ends up asking a provider, so a script cannot
    hammer the endpoints even when every answer is already cached.
    """
    from broiler.models import RoutingUserUsage

    user = user if user is not None else actor()
    user_id = getattr(user, "pk", None)
    cap = int(conf("USER_REQUESTS_PER_MINUTE") or 0)
    if not user_id or cap <= 0:
        return
    minute = minute_start()
    try:
        _take(RoutingUserUsage,
              {"user_id": user_id, "window": RoutingUserUsage.MINUTE, "start": minute},
              "requests", 1, cap, "user_requests",
              "Too many requests in one minute. Wait a moment and try again.")
    except _Full as full:
        RoutingUserUsage.objects.filter(
            user_id=user_id, window=RoutingUserUsage.MINUTE, start=minute).update(
            denied=F("denied") + 1)
        raise RoutingLimitError(full.message) from None


def _emit(title, message, severity):
    from alerts.services import emit_event

    emit_event(event_type="routing_quota", title=title, message=message, severity=severity,
               metadata={"module": "routing"})


def _warn(provider, today, total, force=None):
    """Tell administrators once when a day's allowance nears and reaches its limit."""
    from broiler.models import RoutingUsage

    if total <= 0:
        return
    row = RoutingUsage.objects.filter(day=today, provider=provider).values(
        "units", "warned_percent").first()
    if not row:
        return
    used = force if force is not None else row["units"] * 100 // total
    level = 100 if used >= 100 else (int(conf("WARN_PERCENT")) if used >= int(conf("WARN_PERCENT"))
                                    else 0)
    if not level or row["warned_percent"] >= level:
        return
    # Whoever moves the marker first sends the warning; the others see it moved.
    if not RoutingUsage.objects.filter(day=today, provider=provider,
                                       warned_percent__lt=level).update(warned_percent=level):
        return
    reached = level >= 100
    title = (f"Routing allowance used up: {provider}" if reached
             else f"Routing allowance {level}% used: {provider}")
    message = (f"{row['units']} of {total} routing units for {provider} have been used today. "
               + ("Until it starts again, distances are shown as estimates."
                  if reached else "Raise ROUTING_DAILY_LIMIT only after checking the provider's bill."))
    try:
        _emit(title, message, "error" if reached else "warning")
    except Exception:
        logger.warning("routing: could not raise the allowance warning", exc_info=True)


def _tidy():
    """Now and then, forget counters and cache rows nobody will read again."""
    if random.random() > 0.01:
        return
    from broiler.models import RoutingCacheEntry, RoutingUserUsage

    try:
        now = timezone.now()
        RoutingUserUsage.objects.filter(window=RoutingUserUsage.MINUTE,
                                        start__lt=now - timedelta(days=1)).delete()
        RoutingUserUsage.objects.filter(window=RoutingUserUsage.DAY,
                                        start__lt=now - timedelta(days=62)).delete()
        RoutingCacheEntry.objects.filter(expires_at__lt=now).delete()
    except Exception:
        logger.debug("routing: housekeeping skipped", exc_info=True)


# --- shared cache -------------------------------------------------------------

def cache_key(*parts):
    """A short, fixed-length key. Holds no user: only what was asked and of whom."""
    return "k" + hashlib.sha256("|".join(str(p) for p in parts).encode()).hexdigest()[:40]


def cache_get(key):
    from broiler.models import RoutingCacheEntry

    return (RoutingCacheEntry.objects.filter(key=key, expires_at__gt=timezone.now())
            .values_list("payload", flat=True).first())


def cache_set(key, payload, seconds):
    from broiler.models import RoutingCacheEntry

    expires = timezone.now() + timedelta(seconds=max(1, int(seconds)))
    try:
        with transaction.atomic():
            updated = RoutingCacheEntry.objects.filter(key=key).update(
                payload=payload, expires_at=expires, created_at=timezone.now())
            if not updated:
                RoutingCacheEntry.objects.create(key=key, payload=payload, expires_at=expires)
    except IntegrityError:  # another worker wrote the same answer a moment ago
        pass


def cache_add(key, payload, seconds):
    """Store ``payload`` only if nobody holds ``key`` now; True when this call did.

    The unique key decides between workers, so exactly one of them wins.
    """
    from broiler.models import RoutingCacheEntry

    now = timezone.now()
    RoutingCacheEntry.objects.filter(key=key, expires_at__lte=now).delete()
    try:
        with transaction.atomic():
            RoutingCacheEntry.objects.create(key=key, payload=payload,
                                             expires_at=now + timedelta(seconds=seconds))
        return True
    except IntegrityError:
        return False


def cache_delete(key):
    from broiler.models import RoutingCacheEntry

    RoutingCacheEntry.objects.filter(key=key).delete()


def _lock_id(key):
    return int.from_bytes(hashlib.sha256(key.encode()).digest()[:8], "big", signed=True)


def remembered(key, seconds, compute, *, keep, dump=lambda v: v, load=lambda v: v, busy=None):
    """``(value, from_cache)``, asking ``compute`` once however many ask at once.

    A hit is returned as it is. On a miss one caller takes a PostgreSQL advisory
    lock and works the answer out; the others poll the cache until it is there,
    for at most SINGLE_FLIGHT_WAIT_SECONDS, then ask for themselves. ``keep``
    says whether the answer may be stored; an estimate must not be. When this
    worker has no routing place to spare, ``busy(error)`` gives the answer to use
    instead (a labelled estimate); without it the error is raised.
    """
    hit = cache_get(key)
    if hit is not None:
        return load(hit), True
    # Past this point the request may wait for another's answer or call the provider,
    # so it holds one of this worker's few routing places (or is told routing is busy).
    try:
        with slot():
            lock, held = _lock_id(key), False
            deadline = time.monotonic() + float(conf("SINGLE_FLIGHT_WAIT_SECONDS"))
            cursor = connection.cursor()
            try:
                while True:
                    cursor.execute("SELECT pg_try_advisory_lock(%s)", [lock])
                    if cursor.fetchone()[0]:
                        held = True
                        break
                    hit = cache_get(key)
                    if hit is not None:
                        return load(hit), True
                    if time.monotonic() >= deadline:
                        break
                    time.sleep(0.05)
                hit = cache_get(key)
                if hit is not None:
                    return load(hit), True
                value = compute()
                if keep(value):
                    cache_set(key, dump(value), seconds(value) if callable(seconds) else seconds)
                return value, False
            finally:
                if held:
                    cursor.execute("SELECT pg_advisory_unlock(%s)", [lock])
    except RoutingBusyError as exc:
        if busy is None:
            raise
        return busy(exc), False


# --- isolation ----------------------------------------------------------------

_gate_lock = threading.Lock()
_gate = {"size": None, "sem": None}


def _semaphore():
    size = max(1, int(conf("MAX_CONCURRENT")))
    with _gate_lock:
        if _gate["size"] != size:
            _gate["size"], _gate["sem"] = size, threading.BoundedSemaphore(size)
        return _gate["sem"]


_waiting = {"count": 0}
_waiting_lock = threading.Lock()


_held = threading.local()
_since = {}          # thread id -> when it took a place; lets a newcomer see how long the places have been held


@contextmanager
def slot():
    """Hold one of this worker's few routing places, or say routing is busy.

    A worker has only a couple of threads, and a slow provider would hold them
    all. Routing may use fewer than that, so one is always free for the rest of
    the ERP. Anything that may wait on routing (calling the provider, or waiting
    for the identical question another request is already asking) holds a place.

    A request that finds every place taken waits only if the places have been
    held for less than GATE_WAIT_SECONDS (a short queue behind quick calls) and
    only if fewer requests than there are places are already waiting. Otherwise
    it is told at once, so a slow provider cannot fill the worker with requests
    that are only waiting. A thread that already holds a place passes through.
    """
    if getattr(_held, "on", False):
        yield
        return
    sem = _semaphore()
    if not sem.acquire(blocking=False):
        limit = float(conf("GATE_WAIT_SECONDS"))
        with _waiting_lock:
            oldest = max((time.monotonic() - t for t in _since.values()), default=0.0)
            if _waiting["count"] >= max(1, _gate["size"]) or oldest >= limit:
                raise RoutingBusyError("Routing is busy right now. Try again in a moment.")
            _waiting["count"] += 1
        try:
            got = sem.acquire(timeout=max(0.0, limit - oldest))
        finally:
            with _waiting_lock:
                _waiting["count"] -= 1
        if not got:
            raise RoutingBusyError("Routing is busy right now. Try again in a moment.")
    _held.on = True
    me = threading.get_ident()
    with _waiting_lock:
        _since[me] = time.monotonic()
    try:
        yield
    finally:
        _held.on = False
        with _waiting_lock:
            _since.pop(me, None)
        sem.release()


def _request_started():
    """When this web request first asked for a road, to bound its total waiting."""
    try:
        from alerts.context import get_current_request

        request = get_current_request()
    except Exception:
        request = None
    if request is None:
        return None
    if not hasattr(request, "_routing_started"):
        request._routing_started = time.monotonic()
    return request._routing_started


def within_budget():
    """Refuse another provider call once this request has waited long enough."""
    started = _request_started()
    if started is not None and time.monotonic() - started > float(conf("REQUEST_BUDGET_SECONDS")):
        raise RoutingUnavailableError(
            "Routing is taking too long right now. Try again in a minute.")


def backoff(attempt):
    """Seconds to wait before retry number ``attempt`` (0 first): doubling, with jitter."""
    base = float(conf("BACKOFF_SECONDS")) * (2 ** attempt)
    return base * (0.5 + random.random() / 2)


# --- provider that keeps failing -------------------------------------------------

def _breaker_key(provider):
    return cache_key("breaker", provider)


def check_breaker(provider):
    """Skip a provider that has just failed several times in a row."""
    state = cache_get(_breaker_key(provider))
    if state and state.get("open"):
        raise RoutingUnavailableError(
            "The routing service is not answering at the moment. Try again in a minute.")


def record_failure(provider):
    """Count a failed call; after a few in a row, leave the provider alone for a while."""
    key = _breaker_key(provider)
    state = cache_get(key) or {"failures": 0}
    failures = int(state.get("failures", 0)) + 1
    opened = failures >= int(conf("BREAKER_FAILURES"))
    cache_set(key, {"failures": failures, "open": opened},
              int(conf("BREAKER_SECONDS")) if opened else 60)
    if opened:
        logger.warning("routing: %s failed %s times in a row; pausing calls to it", provider,
                       failures)


def record_success(provider):
    if cache_get(_breaker_key(provider)) is not None:
        cache_delete(_breaker_key(provider))
