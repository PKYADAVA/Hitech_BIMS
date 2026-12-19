"""The rules: who may sign in, whether a session is still good, and what administrators can do.

Everything that decides access is here, so the website, the app, the JSON API and the token checks
cannot disagree.
"""
from __future__ import annotations

import contextvars
import hashlib
import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib.auth.models import User
from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from notification.models import DeviceToken

from . import policy as policies
from .client import Client
from .models import (ApprovalRequest, Channel, Device, LoginHistory, SecurityLog, Session,
                     SignInRule)

#: The session the current request belongs to, so "everyone else" can leave it alone.
current_session = contextvars.ContextVar("security_session", default=None)

#: "Last used" is for people to read and for the idle limit, so it is not written every request.
_SEEN_EVERY = timedelta(minutes=1)

PHONES = (Channel.ANDROID, Channel.IOS)

MESSAGES = {
    "web_off": "Signing in from a browser is switched off. Use the app.",
    "app_off": "Signing in from the app is switched off. Use the website.",
    "app_only": "This account can only be used in the app.",
    "web_only": "This account can only be used on the website.",
    "update_app": "Update the app, then sign in.",
    "locked": "This account is locked to another phone. Ask your administrator.",
    "pending": "This device is waiting for an administrator to approve it.",
    "blocked": "This device is blocked. Ask your administrator.",
    "revoked": "Access from this device was removed. Ask your administrator.",
    "revoked_retry": "Access from this device was removed. Sign in again to ask for approval.",
    "untrusted": "Only trusted devices may sign in. Ask your administrator to trust this one.",
    "limit": "You are already signed up on the most phones allowed. Ask your administrator.",
    "signed_out": "You were signed out by the administrator.",
    "expired": "Your session expired. Sign in again.",
}


class Refused(Exception):
    """Access is refused. ``str()`` is what the person is told."""

    def __init__(self, code: str):
        super().__init__(MESSAGES[code])
        self.code = code


def _hash(secret: str) -> str:
    return hashlib.sha256(secret.encode()).hexdigest()


def is_admin(user) -> bool:
    from user.access import _user_is_unrestricted

    return _user_is_unrestricted(user)


def _exempt(user, rules) -> bool:
    return bool(rules.allow_admin_override and is_admin(user))


def rule_for(user):
    """The user's own rule when one is switched on, else None."""
    return SignInRule.objects.filter(user=user, is_enabled=True).first()


# ---------------------------------------------------------------- the records


def record_event(user, event, client=None, *, username="", device=None, session=None, details="",
                 channel=None):
    LoginHistory.objects.create(
        user=user, username=(username or (user.get_username() if user else ""))[:150],
        device=device, session=session,
        login_type=channel or (client.channel if client else Channel.WEB),
        event_type=event, ip_address=client.ip if client else None,
        event_time=timezone.now(), event_details=details[:255])


def audit(action, by=None, user=None, device=None, old="", new="", ip=None):
    SecurityLog.objects.create(
        performed_by=by, affected_user=user, device=device, action=action,
        old_value=str(old)[:255], new_value=str(new)[:255], ip_address=ip,
        created_at=timezone.now())


# ---------------------------------------------------------------- devices


def _employee_of(user):
    from hr.models import Employee

    return Employee.objects.filter(user=user).first()


def _details(client: Client) -> dict:
    values = {"device_name": client.name, "device_model": client.model,
              "os_version": client.os_version, "app_version": client.app_version}
    return {key: value for key, value in values.items() if value}


def _ask_approval(device):
    ApprovalRequest.objects.get_or_create(
        device=device, request_status=ApprovalRequest.Status.PENDING,
        defaults={"user": device.user, "requested_at": timezone.now()})


def approved_phones(user):
    return Device.objects.filter(user=user, platform__in=PHONES,
                                 device_status=Device.Status.APPROVED)


def max_phones(user, rule=None, rules=None) -> int:
    """How many phones the user may have; 0 is no limit."""
    rules = rules or policies.load()
    rule = rule if rule is not None else rule_for(user)
    if rule is not None and rule.max_devices is not None:
        return rule.max_devices
    return rules.default_max_devices


def _channel_refusal(rules, rule, client) -> str:
    if client.is_app and not rules.enable_android_login:
        return "app_off"
    if not client.is_app and not rules.enable_web_login:
        return "web_off"
    if rule and rule.app_only and not client.is_app:
        return "app_only"
    if rule and rule.web_only and client.is_app:
        return "web_only"
    if client.is_app and rules.min_app_version and (
            policies.version_tuple(client.app_version) < policies.version_tuple(rules.min_app_version)):
        return "update_app"
    return ""


def _admit(user, client: Client, rules, exempt, keep=None):
    """(device, refusal code). Registers a new device when it may be registered.

    ``keep`` is a session already open on this device, which taking the lock must not end.
    """
    rule = rule_for(user)
    if not exempt:
        code = _channel_refusal(rules, rule, client)
        if code:
            return None, code

    needs_approval = not exempt and (rules.require_admin_approval or bool(rule and rule.require_approval))
    locked = not exempt and client.is_app and bool(rule and rule.lock_to_one_phone)
    limit = 0 if exempt or not client.is_app else max_phones(user, rule, rules)

    if not client.device_uuid:
        if not exempt and client.is_app and (
                rules.require_device_registration or rules.require_trusted_device
                or needs_approval or locked or limit):
            return None, "update_app"
        return None, ""

    now = timezone.now()
    device = Device.objects.filter(user=user, device_uuid=client.device_uuid).first()
    if device and device.device_status == Device.Status.BLOCKED:
        return device, "blocked"
    if device and device.device_status in (Device.Status.REVOKED, Device.Status.REJECTED):
        if exempt:
            device.device_status = Device.Status.APPROVED
        elif not rules.allow_device_reregistration:
            return device, "revoked"
        else:
            # Asking again never lets it straight back in.
            device.device_status = Device.Status.PENDING
            device.save(update_fields=["device_status", "updated_at"])
            _ask_approval(device)
            return device, "pending"

    if locked and rule.locked_device_id and (device is None or rule.locked_device_id != device.pk):
        return device, "locked"

    if device is None:
        if limit and approved_phones(user).count() >= limit:
            return None, "limit"
        device = Device.objects.create(
            user=user, employee=_employee_of(user), device_uuid=client.device_uuid,
            platform=client.channel, registered_at=now, last_seen_at=now,
            device_status=Device.Status.PENDING if needs_approval else Device.Status.APPROVED,
            **_details(client))
        record_event(user, "registered", client, device=device)
        audit("device_registered", user=user, device=device, new=device.device_status, ip=client.ip)
        if needs_approval:
            _ask_approval(device)
    else:
        for field, value in _details(client).items():
            setattr(device, field, value)
        device.last_seen_at = now
        device.save()

    if exempt:
        return device, ""
    if device.device_status == Device.Status.PENDING:
        _ask_approval(device)
        return device, "pending"
    if rules.require_trusted_device and not device.is_trusted:
        return device, "untrusted"
    if locked and not rule.locked_device_id:
        lock_to(rule, device, keep=keep)
    return device, ""


def sign_in(user, client: Client, *, adopted=False, expires_at=None):
    """(session, secret) for a sign-in that is allowed; raises Refused otherwise.

    ``adopted`` marks a sign-in made before the module was there, met on its next request.
    """
    rules = policies.load()
    exempt = _exempt(user, rules)
    with transaction.atomic():
        # One sign-in of a user at a time, so two phones arriving together cannot both take the
        # last free place or the lock.
        User.objects.select_for_update().filter(pk=user.pk).first()
        device, code = _admit(user, client, rules, exempt)
        if code:
            record_event(user, "refused", client, device=device, details=MESSAGES[code])
        else:
            now = timezone.now()
            if expires_at is None and rules.session_expiry_hours:
                expires_at = now + timedelta(hours=rules.session_expiry_hours)
            secret = secrets.token_hex(24)
            session = Session.objects.create(
                user=user, device=device, session_token_hash=_hash(secret), login_type=client.channel,
                ip_address=client.ip, user_agent=client.user_agent, app_version=client.app_version,
                login_at=now, last_activity_at=now, expires_at=expires_at)
            record_event(user, "login", client, device=device, session=session,
                         details="Already signed in" if adopted else "")
    # Raised after the block, so the refusal, a new pending device and its request are kept.
    if code:
        raise Refused(code)
    return session, secret


# ---------------------------------------------------------------- a session, on every request


def replace_secret(session) -> str:
    """A new secret for the session. Tokens carrying the old one stop working."""
    secret = secrets.token_hex(24)
    Session.objects.filter(pk=session.pk).update(session_token_hash=_hash(secret))
    return secret


def find_session(*, secret=None, pk=None, user=None):
    query = Session.objects.select_related("device", "user__security_rule")
    if user is not None:
        query = query.filter(user=user)
    if secret:
        return query.filter(session_token_hash=_hash(secret)).first()
    return query.filter(pk=pk).first() if pk else None


def _end(session, status, reason):
    now = timezone.now()
    changed = Session.objects.filter(pk=session.pk, session_status=Session.Status.ACTIVE).update(
        session_status=status, revoked_at=now, revoked_reason=reason[:60])
    session.session_status, session.revoked_at = status, now
    if changed and status == Session.Status.EXPIRED:
        record_event(session.user, "expired", device=session.device, session=session,
                     details=reason, channel=session.login_type)


def _natural_life(session) -> timedelta:
    """How long the tokens or the cookie last unused, whatever the policy says."""
    if session.login_type == Channel.WEB:
        return timedelta(seconds=settings.SESSION_COOKIE_AGE)
    return settings.SIMPLE_JWT["REFRESH_TOKEN_LIFETIME"]


def _attach(session, client: Client, rules) -> str:
    """Give a session that began on an app with no ID its phone, now that the app sends one."""
    user = session.user
    with transaction.atomic():
        User.objects.select_for_update().filter(pk=user.pk).first()
        device, code = _admit(user, client, rules, _exempt(user, rules), keep=session.pk)
        if code:
            record_event(user, "refused", client, device=device, details=MESSAGES[code])
        elif device is not None:
            Session.objects.filter(pk=session.pk).update(device=device, login_type=client.channel,
                                                         app_version=client.app_version)
            session.device, session.login_type = device, client.channel
            session.app_version = client.app_version
    if code:
        _end(session, Session.Status.REVOKED, f"Refused: {code}")
    return code


def _removed(rules) -> str:
    """What a phone is told when its registration was taken away while it was signed in: to ask again
    when policy lets it, otherwise to ask the administrator."""
    return "revoked_retry" if rules.allow_device_reregistration else "revoked"


def check(session, client: Client | None = None) -> str:
    """"" while the session is good, else the code for why not. Also notes that it was used."""
    if session.session_status == Session.Status.EXPIRED:
        return "expired"
    if session.session_status != Session.Status.ACTIVE:
        # Say why when it was the device that was shut out, not only that it was signed out.
        shut = session.device.device_status if session.device else ""
        if session.session_status == Session.Status.REVOKED:
            return {"blocked": "blocked", "revoked": _removed(policies.load())}.get(shut, "signed_out")
        return "signed_out"

    rules = policies.load()
    now = timezone.now()
    if session.expires_at and now >= session.expires_at:
        _end(session, Session.Status.EXPIRED, "Reached the session expiry")
        return "expired"
    idle = rules.idle_timeout_minutes
    if idle and now - session.last_activity_at > timedelta(minutes=idle):
        _end(session, Session.Status.EXPIRED, "Idle too long")
        return "expired"

    if session.device_id is None and client is not None and client.is_app and client.device_uuid \
            and session.login_type != Channel.WEB:
        code = _attach(session, client, rules)
        if code:
            return code

    device = session.device
    if device is not None and device.device_status != Device.Status.APPROVED:
        status = device.device_status
        if not (status == Device.Status.PENDING and _exempt(session.user, rules)):
            return {"pending": "pending", "blocked": "blocked"}.get(status, _removed(rules))

    rule = getattr(session.user, "security_rule", None)
    if rule is not None and not rule.is_enabled:
        rule = None
    seen = client or Client(channel=session.login_type, app_version=session.app_version)
    if not seen.app_version:
        seen.app_version = session.app_version
    code = _channel_refusal(rules, rule, seen)
    if not code and rule and rule.lock_to_one_phone and seen.is_app and rule.locked_device_id \
            and (device is None or device.pk != rule.locked_device_id):
        code = "locked"
    if not code and rules.require_trusted_device and (device is None or not device.is_trusted):
        code = "untrusted"
    # Administrators are asked about only when something would be refused.
    if code and not _exempt(session.user, rules):
        return code

    if now - session.last_activity_at >= _SEEN_EVERY:
        session.last_activity_at = now
        extra = {}
        if client is not None:
            extra["ip_address"] = client.ip
            if client.app_version:
                extra["app_version"] = client.app_version
        Session.objects.filter(pk=session.pk).update(last_activity_at=now, **extra)
        if device is not None:
            Device.objects.filter(pk=device.pk).update(last_seen_at=now)
    return ""


def logged_out(session, client=None):
    """The person signed out themselves."""
    if session.session_status != Session.Status.ACTIVE:
        return
    _end(session, Session.Status.LOGGED_OUT, "Signed out")
    record_event(session.user, "logout", client, device=session.device, session=session,
                 channel=session.login_type)
    _stop_alerts(session.device)


def _stop_alerts(device):
    """A phone with no session left must not receive the person's alerts."""
    if device is None or not device.push_token:
        return
    if not Session.objects.filter(device=device, session_status=Session.Status.ACTIVE).exists():
        DeviceToken.objects.filter(user=device.user_id, token=device.push_token).delete()


def expire_stale():
    """Mark sessions that can no longer be used, so that "active" means active."""
    now = timezone.now()
    rules = policies.load()
    stale = Q(expires_at__lte=now)
    stale |= Q(login_type=Channel.WEB,
               last_activity_at__lt=now - timedelta(seconds=settings.SESSION_COOKIE_AGE))
    stale |= Q(login_type__in=PHONES,
               last_activity_at__lt=now - settings.SIMPLE_JWT["REFRESH_TOKEN_LIFETIME"])
    if rules.idle_timeout_minutes:
        stale |= Q(last_activity_at__lt=now - timedelta(minutes=rules.idle_timeout_minutes))
    return Session.objects.filter(stale, session_status=Session.Status.ACTIVE).update(
        session_status=Session.Status.EXPIRED, revoked_at=now, revoked_reason="Not used")


def active_sessions():
    expire_stale()
    return Session.objects.filter(session_status=Session.Status.ACTIVE)


# ---------------------------------------------------------------- what administrators do


def revoke_sessions(queryset, *, by=None, reason="Signed out by an administrator", ip=None,
                    action="session_logout"):
    """End every active session in ``queryset``. Returns how many."""
    ended = 0
    for session in queryset.filter(session_status=Session.Status.ACTIVE).select_related("device", "user"):
        _end(session, Session.Status.REVOKED, reason)
        record_event(session.user, "forced_logout", device=session.device, session=session,
                     details=reason, channel=session.login_type)
        audit(action, by=by, user=session.user, device=session.device,
              old="active", new=reason, ip=ip)
        _stop_alerts(session.device)
        ended += 1
    return ended


def _close_requests(device, status, by, reason=""):
    ApprovalRequest.objects.filter(device=device, request_status=ApprovalRequest.Status.PENDING).update(
        request_status=status, reviewed_by=by, reviewed_at=timezone.now(),
        rejection_reason=reason[:255])


@transaction.atomic
def approve(device, *, by, ip=None):
    """Let a pending, rejected, revoked or blocked device in."""
    device = Device.objects.select_for_update().get(pk=device.pk)
    if device.device_status == Device.Status.APPROVED:
        return device
    if device.is_phone:
        limit = max_phones(device.user)
        if limit and approved_phones(device.user).count() >= limit:
            raise Refused("limit")
    old = device.status_label
    device.device_status = Device.Status.APPROVED
    device.blocked_at = None
    device.save()
    _close_requests(device, ApprovalRequest.Status.APPROVED, by)
    audit("device_approved", by=by, user=device.user, device=device, old=old,
          new=device.status_label, ip=ip)
    return device


def _shut_out(device, status, action, by, ip, reason=""):
    old = device.status_label
    device.device_status = status
    device.is_trusted = False
    device.blocked_at = timezone.now() if status == Device.Status.BLOCKED else None
    device.save()
    _close_requests(device, ApprovalRequest.Status.REJECTED, by, reason)
    audit(action, by=by, user=device.user, device=device, old=old, new=device.status_label, ip=ip)
    revoke_sessions(device.sessions.all(), by=by, ip=ip, reason=f"Device {status}")
    if device.push_token:
        DeviceToken.objects.filter(user=device.user_id, token=device.push_token).delete()
    return device


@transaction.atomic
def reject(device, *, by, reason="", ip=None):
    return _shut_out(device, Device.Status.REJECTED, "device_rejected", by, ip, reason)


@transaction.atomic
def block(device, *, by, ip=None):
    return _shut_out(device, Device.Status.BLOCKED, "device_blocked", by, ip)


@transaction.atomic
def revoke_device(device, *, by, ip=None):
    """Take the device's registration away. It may ask again if the policy allows."""
    device = _shut_out(device, Device.Status.REVOKED, "device_revoked", by, ip)
    SignInRule.objects.filter(user=device.user_id, locked_device=device).update(locked_device=None)
    return device


def set_trust(device, trusted: bool, *, by, ip=None):
    if trusted and device.device_status != Device.Status.APPROVED:
        raise Refused("revoked" if device.device_status != Device.Status.PENDING else "pending")
    if device.is_trusted != trusted:
        old = device.status_label
        device.is_trusted = trusted
        device.save(update_fields=["is_trusted", "updated_at"])
        audit("device_trust", by=by, user=device.user, device=device, old=old,
              new=device.status_label, ip=ip)
    return device


def lock_to(rule, device, *, by=None, ip=None, keep=None):
    """Make ``device`` the user's one phone and end their other phones' sessions."""
    rule.lock_to_one_phone = True
    rule.locked_device = device
    rule.save()
    audit("phone_locked", by=by, user=device.user, device=device, new=device.device_name, ip=ip)
    revoke_sessions(
        Session.objects.filter(user=device.user_id, login_type__in=PHONES)
        .exclude(device=device).exclude(pk=keep or 0),
        by=by, ip=ip, reason="Account locked to another phone")


def release_lock(rule, *, by, ip=None):
    """Forget the locked phone; the next one to sign in takes its place."""
    old = rule.locked_device
    rule.locked_device = None
    rule.save()
    audit("phone_released", by=by, user=rule.user, device=old, old=old.device_name if old else "",
          ip=ip)
    # Ended, or the old phone would take the lock straight back.
    revoke_sessions(Session.objects.filter(user=rule.user_id, login_type__in=PHONES),
                    by=by, ip=ip, reason="Phone released")


RULE_FIELDS = ("lock_to_one_phone", "app_only", "web_only", "max_devices", "require_approval",
               "is_enabled")


def _rule_text(rule) -> str:
    return ", ".join(f"{name}={getattr(rule, name)}" for name in RULE_FIELDS)


@transaction.atomic
def save_rule(user, values: dict, *, by, ip=None):
    """Create or change a user's rule. ``values`` holds any of RULE_FIELDS."""
    rule = SignInRule.objects.select_for_update().filter(user=user).first()
    old = _rule_text(rule) if rule else ""
    rule = rule or SignInRule(user=user)
    for name in RULE_FIELDS:
        if name in values:
            setattr(rule, name, values[name])
    if not rule.lock_to_one_phone:
        rule.locked_device = None
    rule.updated_by = by
    rule.save()
    audit("rule_changed", by=by, user=user, old=old, new=_rule_text(rule), ip=ip)
    return rule


def reset_rule(user, *, by, ip=None):
    rule = SignInRule.objects.filter(user=user).first()
    if rule is None:
        return
    audit("rule_reset", by=by, user=user, old=_rule_text(rule), ip=ip)
    rule.delete()


def save_policy(changes: dict, *, by, ip=None) -> dict:
    changed = policies.save(policies.clean(changes), by)
    for key, (old, new) in changed.items():
        audit(f"policy_{key}"[:40], by=by, old=old, new=new, ip=ip)
    return changed


def password_changed(user):
    if not policies.load().force_logout_after_password_change:
        return
    sessions = Session.objects.filter(user=user)
    keep = current_session.get()
    if keep:
        sessions = sessions.exclude(pk=keep)
    revoke_sessions(sessions, reason="Password changed", action="password_change_logout")
