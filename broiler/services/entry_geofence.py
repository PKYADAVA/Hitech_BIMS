"""Where a Daily Entry may be made from — the GPS restriction.

One company setting (``DailyEntryGeofenceSettings``) with a per-person override
(``DailyEntryGeofenceUserRule``). For a person it applies to, a farm's Daily
Entry needs, in this order

1. the farm's own position on file — otherwise there is nothing to measure
   against, so the entry is refused whatever the mode;
2. a position from the device (unless the company has switched "Require GPS"
   off, when an entry with none is accepted unchecked);
3. a position that is accurate enough — a poor fix is asked to be taken again
   (Block) or flagged (Flag), and is never judged as a distance violation;
4. the entry made within the radius of the farm — beyond it the mode decides:
   refuse, or save flagged.

Every judgement leaves a ``GpsValidationRecord`` with the device's own position
and the exact rule that applied. Offline entries are judged when they arrive,
on the *original* position and time the phone captured, under the settings in
force at that moment; the record holds both times and the rule, and notes when
the rule changed after the position was taken.

GPS is evidence of where the device said it was. It is not proof against
deliberate spoofing, so odd readings (mock location, an impossibly fast
journey, a stale or future-dated fix) are recorded as anomalies for a person to
look at; they never refuse an entry on their own.
"""
from collections import namedtuple
from datetime import timedelta
from math import asin, cos, radians, sin, sqrt

from django.core.exceptions import ValidationError
from django.utils import timezone

#: What applies to one person right now.
Rule = namedtuple(
    "Rule", "active radius_m mode min_accuracy_m require_gps company_version own "
            "allow_no_farm_position check_distance")
#: ``checked`` False means the rule did not look at this entry. ``away`` marks
#: an entry to save flagged. ``refusal`` is the sentence to show when it has to
#: be refused. ``ctx`` is what the audit record is written from.
Verdict = namedtuple("Verdict", "checked distance_m away refusal reason anomalies ctx")

_EARTH_M = 6371008.8
#: A fix older than this, on an entry saved on the spot, is stale.
STALE_AFTER = timedelta(minutes=10)
#: A fix this much older than the save is an offline entry arriving late.
LATE_AFTER = timedelta(minutes=15)
FUTURE_SLACK = timedelta(minutes=5)
#: Faster than this between two entries by one person is not a journey.
IMPOSSIBLE_KMH = 200


#: The transactions the rule can cover. The company chooses which are on; each
#: one is wired where it is saved (web and phone) by calling ``check_transaction``
#: before the save and ``write_audit`` after it. Add a line here and wire the
#: save to offer another.
GPS_KINDS = {
    "daily_entry": "Daily Entry (and Single Batch Daily Entry)",
    "medicine_entry": "Medicine & Vaccine Consumption",
}


class GeofenceRefused(ValidationError):
    """A refusal that carries the verdict it came from, so the attempt can be logged."""

    def __init__(self, message, verdict):
        super().__init__(message)
        self.verdict = verdict


def distance_m(lat1, lon1, lat2, lon2):
    """Great-circle distance in metres."""
    p1, p2 = radians(lat1), radians(lat2)
    dp, dl = p2 - p1, radians(lon2 - lon1)
    h = sin(dp / 2) ** 2 + cos(p1) * cos(p2) * sin(dl / 2) ** 2
    return 2 * _EARTH_M * asin(sqrt(h))


def channel_of(source):
    """The door an entry came through: the phone app, or the website."""
    return "phone" if source == "phone" else "web"


def rule_for(user, channel="web"):
    """The GPS rule for this person on this door ("web" or "phone"): their own,
    else the company's. The two doors are set separately, by company and by user."""
    from broiler.models import DailyEntryGeofenceSettings, DailyEntryGeofenceUserRule

    company = DailyEntryGeofenceSettings.get_solo()
    company_on = company.enabled and (
        company.enabled_app if channel == "phone" else company.enabled_web)
    own = None
    if user is not None and getattr(user, "pk", None):
        own = DailyEntryGeofenceUserRule.objects.filter(user_id=user.pk).first()
    common = (company.min_accuracy_m, company.require_gps, company.version)
    after = (company.allow_without_farm_location, company.check_distance)
    own_rule = None
    if own is not None:
        own_rule = own.app_rule if channel == "phone" else own.rule
    if own is None or own_rule == DailyEntryGeofenceUserRule.RULE_FOLLOW:
        return Rule(company_on, company.radius_m, company.mode, *common, "company", *after)
    # A person's own choice, when they have made one, overwrites the company's.
    if own.allow_without_farm:
        after = (own.allow_without_farm == "yes", after[1])
    if own.check_distance:
        after = (after[0], own.check_distance == "yes")
    return Rule(own_rule == DailyEntryGeofenceUserRule.RULE_ON,
                own.radius_m or company.radius_m, own.mode or company.mode,
                *common, "user:%s" % own_rule, *after)


def covers(kind):
    """Whether the company has this kind of transaction under the rule."""
    from broiler.models import DailyEntryGeofenceSettings

    return kind in (DailyEntryGeofenceSettings.get_solo().applies_to or [])


def needs_position(user, kind, channel="web"):
    """Whether this person's device is asked where it is for this transaction: the
    rule is on for them, covers it, and judges where they are (rather than only
    that the farm has a position on file)."""
    rule = rule_for(user, channel)
    return bool(rule.active and covers(kind) and rule.check_distance)


def farm_position_only(user, kind, channel="web"):
    """The rule is on for this person and asks only that the farm has a position."""
    rule = rule_for(user, channel)
    return bool(rule.active and covers(kind) and not rule.check_distance)


def snapshot(rule):
    """The rule as a plain dict, kept on the audit record."""
    return {"active": rule.active, "radius_m": rule.radius_m, "mode": rule.mode,
            "min_accuracy_m": rule.min_accuracy_m, "require_gps": rule.require_gps,
            "company_version": rule.company_version, "from": rule.own,
            "allow_without_farm_location": rule.allow_no_farm_position,
            "check_distance": rule.check_distance}


def _number(value):
    try:
        return None if value in (None, "") else float(value)
    except (TypeError, ValueError):
        return None


def _far(metres):
    return "%.1f km" % (metres / 1000) if metres >= 1000 else "%d m" % metres


def _anomalies(user, evidence, lat, lon, received):
    found = []
    if evidence.get("mocked"):
        found.append("mock_location")
    accuracy = _number(evidence.get("accuracy"))
    if accuracy is not None and accuracy <= 0:
        found.append("perfect_accuracy")
    taken = evidence.get("captured_at")
    if taken is not None:
        lag = received - taken
        if lag < -FUTURE_SLACK:
            found.append("clock_ahead")
        elif lag > LATE_AFTER:
            from broiler.models import GpsConfigChange
            if GpsConfigChange.objects.filter(at__gt=taken).exists():
                found.append("rule_changed_since_capture")
        elif lag > STALE_AFTER:
            found.append("stale_position")
    if lat is not None and user is not None and getattr(user, "pk", None):
        from broiler.models import GpsValidationRecord
        last = (GpsValidationRecord.objects
                .filter(user_id=user.pk, latitude__isnull=False)
                .exclude(result="rejected").order_by("-received_at").first())
        if last is not None:
            then = last.captured_at or last.received_at
            now = taken or received
            hours = (now - then).total_seconds() / 3600
            km = distance_m(lat, lon, last.latitude, last.longitude) / 1000
            if 0 < hours < 2 and km > 2 and km / hours > IMPOSSIBLE_KMH:
                found.append("impossible_travel")
    return found


def assess(user, farm, latitude, longitude, kind="daily_entry", **evidence):
    """Judge one entry about to be saved. Never raises; read ``refusal``.

    ``evidence`` may carry accuracy, captured_at (aware datetime), device,
    mocked, source ("web"/"phone"), transaction_id and offline (True when the
    entry was queued on the phone and is arriving late).
    """
    channel = channel_of(evidence.get("source"))
    rule = rule_for(user, channel)
    if not covers(kind):
        rule = rule._replace(active=False)
    received = timezone.now()
    lat, lon = _number(latitude), _number(longitude)
    taken = evidence.get("captured_at")
    lag = (received - taken) if taken is not None else None
    offline = bool(evidence.get("offline")) or (lag is not None and lag > LATE_AFTER)
    ctx = {
        "kind": kind,
        "user": user if getattr(user, "pk", None) else None, "farm": farm,
        "transaction_id": str(evidence.get("transaction_id") or "")[:64],
        "source": evidence.get("source") or "web",
        "sync_status": "offline_synced" if offline else "online",
        "latitude": lat, "longitude": lon,
        "farm_latitude": _number(getattr(farm, "farm_latitude", None)),
        "farm_longitude": _number(getattr(farm, "farm_longitude", None)),
        "accuracy_m": _number(evidence.get("accuracy")), "captured_at": taken,
        "device": str(evidence.get("device") or "")[:120],
        "rule": dict(snapshot(rule), channel=channel), "distance_m": None,
        "result": "allowed", "reason": "", "message": "",
    }

    def done(checked, away, refusal="", reason="", distance=None, anomalies=()):
        ctx.update(distance_m=distance, reason=reason, message=refusal)
        ctx["anomalies"] = list(anomalies)
        ctx["result"] = ("rejected" if refusal else "flagged" if away else "allowed")
        return Verdict(checked, distance, away, refusal, reason, list(anomalies), ctx)

    if not rule.active:
        return done(False, False)

    name = getattr(farm, "farm_name", "") or "this farm"
    what = _KIND_WORDS.get(kind, "entry")
    farm_lat, farm_lon = ctx["farm_latitude"], ctx["farm_longitude"]
    if farm_lat is None or farm_lon is None:
        if rule.allow_no_farm_position:
            # The company has chosen to accept these; it is noted, not checked.
            return done(True, False, reason="farm_no_position")
        return done(True, False, (
            "The position of %s is not on file yet, so its %s cannot be "
            "made. Record the farm's Geo Positioning first: Farm Geo Positioning "
            "& Photos > Add, stand at the farm, tap Get Position and Save. Or ask "
            "your administrator to allow entries for farms without a location."
            % (name, what)), "farm_no_position")

    if not rule.check_distance:
        # Only the farm's own position was asked for, and it is on file. Where the
        # person was is not judged; a position the device happened to send is
        # kept as information.
        metres = None
        if lat is not None and lon is not None:
            metres = int(round(distance_m(lat, lon, farm_lat, farm_lon)))
        return done(True, False, reason="distance_not_checked", distance=metres)

    if lat is None or lon is None:
        if not rule.require_gps:
            return done(False, False)
        if rule.mode == "block":
            return done(True, False, (
                "Your position is needed for the %s of %s. Allow location "
                "access and try again." % (what, name)), "no_gps")
        return done(True, True, reason="no_gps")

    anomalies = _anomalies(user, evidence, lat, lon, received)
    accuracy = ctx["accuracy_m"]
    metres = int(round(distance_m(lat, lon, farm_lat, farm_lon)))
    if accuracy is not None and accuracy > rule.min_accuracy_m:
        # Too vague to say where the person was, so no distance verdict.
        if rule.mode == "block":
            return done(True, False, (
                "Your location is only accurate to %s, but %s or better is needed. "
                "Move to open sky and take the position again."
                % (_far(int(round(accuracy))), _far(rule.min_accuracy_m))),
                "poor_accuracy", metres, anomalies)
        return done(True, True, reason="poor_accuracy", distance=metres, anomalies=anomalies)
    if metres <= rule.radius_m:
        return done(True, False, distance=metres, anomalies=anomalies)
    if rule.mode == "block":
        return done(True, False, (
            "You are %s from %s. A %s has to be made within %s of the farm."
            % (_far(metres), name, what, _far(rule.radius_m))),
            "outside_radius", metres, anomalies)
    return done(True, True, reason="outside_radius", distance=metres, anomalies=anomalies)


def check_transaction(kind, user, farm, latitude, longitude, **evidence):
    """Judge a transaction of ``kind``; raise GeofenceRefused to refuse it.

    Returns the verdict. Keep it and hand it to :func:`write_audit` once the
    record is saved."""
    verdict = assess(user, farm, latitude, longitude, kind=kind, **evidence)
    if verdict.refusal:
        raise GeofenceRefused(verdict.refusal, verdict)
    return verdict


def farm_notice(user, farm_id, kind="daily_entry", channel="web"):
    """What to tell a person the moment they pick this farm, or "" for nothing.

    Only said when the rule would refuse them because the farm has no position
    on file — the entry would otherwise fail at the very end, after the figures
    are typed in."""
    from broiler.models import BroilerFarm

    rule = rule_for(user, channel)
    if not (rule.active and covers(kind)) or rule.allow_no_farm_position:
        return ""
    farm = BroilerFarm.objects.filter(pk=farm_id).first() if farm_id else None
    if farm is None or (farm.farm_latitude is not None and farm.farm_longitude is not None):
        return ""
    return NO_FARM_POSITION_NOTICE % (farm.farm_name, _KIND_WORDS.get(kind, "entry"))


_KIND_WORDS = {"daily_entry": "Daily Entry", "medicine_entry": "Medicine & Vaccine entry"}

#: Said in the entry screens when the picked farm has no position on file.
NO_FARM_POSITION_NOTICE = (
    "%s has no position on file, so its %s cannot be saved. "
    "Someone at the farm must record it first: Farm Geo Positioning & Photos > "
    "Add, stand at the farm, tap Get Position and Save. Or ask your administrator "
    "to allow entries for farms without a location.")


def apply_to_entry(instance, user, farm, latitude, longitude, **evidence):
    """Check, then record the outcome on the entry. Raises GeofenceRefused.

    A refusal is also written to the audit trail here, which is why the caller
    must not let it be swallowed inside a transaction that is rolled back —
    callers pass it to :func:`log_refusal` from outside that transaction.
    """
    verdict = check_transaction("daily_entry", user, farm, latitude, longitude, **evidence)
    if verdict.checked:
        instance.distance_from_farm_m = verdict.distance_m
        instance.away_from_farm = verdict.away
        instance.gps_reason = (
            verdict.reason if verdict.away or verdict.reason == "farm_no_position" else "")
        instance._gps_verdict = verdict
    return verdict


def _write(ctx, saved):
    from broiler.models import DailyEntry, GpsValidationRecord

    fields = {k: ctx[k] for k in (
        "kind", "user", "farm", "transaction_id", "source", "sync_status", "latitude",
        "longitude", "farm_latitude", "farm_longitude", "distance_m", "accuracy_m",
        "captured_at", "result", "reason", "device", "rule")}
    fields["message"] = ctx["message"][:300]
    fields["anomalies"] = ctx.get("anomalies", [])
    entry = saved if isinstance(saved, DailyEntry) else None
    return GpsValidationRecord.objects.create(
        entry=entry, object_id=getattr(saved, "pk", None), **fields)


def write_audit(entry, verdict=None):
    """After the transaction is saved: keep what the rule saw, tied to it.

    The verdict is the one returned by :func:`check_transaction` (a Daily Entry
    carries its own on ``_gps_verdict``). Safe to call twice for the same
    transaction — the second is a no-op."""
    verdict = verdict or getattr(entry, "_gps_verdict", None)
    if verdict is None or not verdict.checked:
        return None
    from broiler.models import GpsValidationRecord

    tid = verdict.ctx["transaction_id"]
    if tid and GpsValidationRecord.objects.filter(
            transaction_id=tid, result__in=["allowed", "flagged"]).exists():
        return None
    if hasattr(entry, "_gps_verdict"):
        entry._gps_verdict = None
    return _write(verdict.ctx, entry)


def log_refusal(error):
    """Keep a refused attempt. Call from outside any transaction being rolled back."""
    verdict = getattr(error, "verdict", None)
    if verdict is None or not verdict.refusal:
        return None
    return _write(verdict.ctx, None)
