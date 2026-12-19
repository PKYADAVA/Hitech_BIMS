"""The Security & Access API, at /api/security/ (the website) and /api/v1/security/ (the app).

Every address checks its permission here; what the screens show or hide is only a convenience.
"""
from __future__ import annotations

import csv

from django.contrib.auth.models import Group, Permission, User
from django.contrib.contenttypes.models import ContentType
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.http import HttpResponse
from django.utils import timezone
from rest_framework.exceptions import NotFound, PermissionDenied, ValidationError
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from api.viewsets import V1ViewMixin
from user.access import is_protected_account

from . import access, services
from . import policy as policies
from .auth import session_of
from .client import app_client, client_ip
from .models import (ApprovalRequest, Channel, Device, LoginHistory, SecurityLog, Session,
                     SignInRule)

OWN_REFUSAL = "Only an administrator can change your own access."


# ---------------------------------------------------------------- shared


class SecurityView(V1ViewMixin, APIView):
    """Signed in, and holding one of ``needs`` (by request method)."""

    permission_classes = [IsAuthenticated]
    needs: dict = {}

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        codes = self.needs.get(request.method)
        if codes and not any(access.has(request.user, code) for code in codes):
            raise PermissionDenied("You do not have permission for this.")

    @property
    def ip(self):
        return client_ip(self.request)

    def body(self):
        if not isinstance(self.request.data, dict):
            raise ValidationError({"non_field_errors": ["Send a JSON object."]})
        return self.request.data


def current_session_pk(request):
    """The session this very request came from, so it can be marked and left alone."""
    session = session_of(request.auth) if request.auth else None
    if session is not None:
        return session.pk
    from .middleware import SESSION_KEY

    return request.session.get(SESSION_KEY)


def _guard(request, target, *, own_allowed=False):
    """May this person act on ``target``'s devices or rules at all?"""
    users = access.visible_users(request.user)
    if users is not None and not users.filter(pk=target.pk).exists():
        raise NotFound("No such user.")
    if not request.user.is_superuser and is_protected_account(target):
        raise PermissionDenied("Only a superuser can change a superuser or Admin account.")
    if not own_allowed and target.pk == request.user.pk and not services.is_admin(request.user):
        raise PermissionDenied(OWN_REFUSAL)


def _page(request, queryset, render):
    try:
        size = min(max(int(request.query_params.get("page_size", 25)), 1), 200)
    except ValueError:
        size = 25
    pages = Paginator(queryset, size)
    page = pages.get_page(request.query_params.get("page", 1))
    return Response({"rows": render(list(page.object_list)), "total": pages.count,
                     "page": page.number, "pages": pages.num_pages, "page_size": size})


def _employees(users):
    from hr.models import Employee

    return {e.user_id: e for e in Employee.objects.filter(user_id__in=users)}


def _who(user, employees):
    employee = employees.get(user.pk)
    return {"user_id": user.pk, "username": user.get_username(),
            "employee": (employee.full_name if employee else "") or user.get_full_name()}


def _time(value):
    return timezone.localtime(value).strftime("%d-%m-%Y %H:%M") if value else ""


def _person_search(prefix, text):
    return (Q(**{f"{prefix}username__icontains": text})
            | Q(**{f"{prefix}first_name__icontains": text})
            | Q(**{f"{prefix}last_name__icontains": text})
            | Q(**{f"{prefix}employee__full_name__icontains": text}))


def _sorted(request, queryset, allowed, default):
    key = request.query_params.get("sort", "")
    return queryset.order_by(allowed.get(key, default), "-pk")


# ---------------------------------------------------------------- devices


def device_rows(devices, viewer, current_session=None):
    employees = _employees([d.user_id for d in devices])
    locked = set(SignInRule.objects.filter(locked_device__in=devices)
                 .values_list("locked_device_id", flat=True))
    active = dict(Session.objects.filter(device__in=devices, session_status=Session.Status.ACTIVE)
                  .values_list("device_id").annotate(n=Count("pk")))
    pushes = set(Device.objects.filter(pk__in=[d.pk for d in devices]).exclude(push_token="")
                 .values_list("pk", flat=True))
    own = (Session.objects.filter(pk=current_session).values_list("device_id", flat=True).first()
           if current_session else None)
    return [{
        "id": d.pk, "current": d.pk == own, **_who(d.user, employees),
        "device_name": d.device_name, "device_model": d.device_model, "platform": d.platform,
        "device_uuid": d.device_uuid, "os_version": d.os_version, "app_version": d.app_version,
        "status": d.device_status, "status_label": d.status_label, "is_trusted": d.is_trusted,
        "locked": d.pk in locked, "active_sessions": active.get(d.pk, 0),
        "push": d.pk in pushes,
        "registered_at": _time(d.registered_at), "last_seen_at": _time(d.last_seen_at),
    } for d in devices]


def _device_query(request):
    query = access.narrow(request.user, Device.objects.select_related("user"))
    params = request.query_params
    text = params.get("search", "").strip()
    if text:
        query = query.filter(
            _person_search("user__", text) | Q(device_name__icontains=text)
            | Q(device_model__icontains=text) | Q(device_uuid__icontains=text)
            | Q(pk__in=Session.objects.filter(ip_address__icontains=text).values("device_id")))
    platform = params.get("platform", "")
    if platform in Channel.values:
        query = query.filter(platform=platform)
    status = params.get("status", "")
    if status in Device.Status.values:
        query = query.filter(device_status=status)
    elif status == "trusted":
        query = query.filter(is_trusted=True)
    elif status == "untrusted":
        query = query.filter(is_trusted=False,
                             device_status__in=[Device.Status.APPROVED, Device.Status.PENDING])
    return _sorted(request, query, {
        "last_seen": "-last_seen_at", "registered": "-registered_at", "user": "user__username",
    }, "-last_seen_at")


class DeviceListView(SecurityView):
    needs = {"GET": ["devices.view", "devices.approve"]}

    def get(self, request):
        services.expire_stale()
        current = current_session_pk(request)
        return _page(request, _device_query(request),
                     lambda rows: device_rows(rows, request.user, current))


class DeviceDetailView(SecurityView):
    needs = {"GET": ["devices.view", "sessions.view"]}

    def get(self, request, pk):
        device = access.narrow(request.user, Device.objects.select_related("user")).filter(pk=pk).first()
        if device is None:
            raise NotFound("No such device.")
        data = device_rows([device], request.user, current_session_pk(request))[0]
        data["sessions"] = session_rows(list(device.sessions.select_related("user", "device")[:10]),
                                        current_session_pk(request))
        if access.has(request.user, "audit.view"):
            data["history"] = history_rows(list(device.history.select_related("user")[:20]))
        return Response(data)


class OwnDeviceReportView(SecurityView):
    """The app reporting what it is running on. The device itself is registered at sign-in."""

    def post(self, request):
        session = session_of(request.auth) if request.auth else None
        device = session.device if session else None
        if device is None:
            return Response({"registered": False})
        sent = app_client(request)
        body = self.body()
        for field, value, limit in (
                ("device_name", body.get("device_name") or sent.name, 120),
                ("device_model", body.get("device_model") or sent.model, 120),
                ("os_version", body.get("os_version") or sent.os_version, 40),
                ("app_version", body.get("app_version") or sent.app_version, 20)):
            if value:
                setattr(device, field, str(value)[:limit])
        device.last_seen_at = timezone.now()
        device.save()
        return Response({"registered": True, "device_id": device.pk, "status": device.device_status,
                         "trusted": device.is_trusted})


class DeviceActionView(SecurityView):
    """approve, reject, block, trust, revoke: one device, one decision."""

    action = ""
    permission = ""

    @property
    def needs(self):
        return {"POST": [self.permission]}

    def post(self, request):
        body = self.body()
        device = Device.objects.select_related("user").filter(pk=_int(body.get("device_id"))).first()
        if device is None:
            raise NotFound("No such device.")
        # Shutting out one's own phone is not a way to gain anything; letting one in is.
        _guard(request, device.user, own_allowed=self.action in ("block", "revoke", "reject"))
        common = {"by": request.user, "ip": self.ip}
        try:
            if self.action == "approve":
                device = services.approve(device, **common)
            elif self.action == "reject":
                device = services.reject(device, reason=str(body.get("reason", ""))[:255], **common)
            elif self.action == "block":
                device = services.block(device, **common)
            elif self.action == "revoke":
                device = services.revoke_device(device, **common)
            else:
                device = services.set_trust(device, bool(body.get("trusted", True)), **common)
        except services.Refused as refusal:
            raise ValidationError({"non_field_errors": [str(refusal)]})
        return Response(device_rows([device], request.user)[0])


def _int(value):
    try:
        return int(value)
    except (TypeError, ValueError):
        return 0


# ---------------------------------------------------------------- sessions


def _on_duty(employees, sessions):
    """The user ids, among these sessions' people, who are punched in right now."""
    from hr.views import running_attendance

    return {s.user_id for s in sessions
            if s.session_status == Session.Status.ACTIVE and s.user_id in employees
            and running_attendance(employees[s.user_id]) is not None}


def session_rows(sessions, current=None):
    employees = _employees([s.user_id for s in sessions])
    on_duty = _on_duty(employees, sessions)
    rows = []
    for s in sessions:
        d = s.device
        rows.append({
            "id": s.pk, **_who(s.user, employees), "on_duty": s.user_id in on_duty,
            "device_id": s.device_id,
            "device_name": d.device_name if d else "", "device_model": d.device_model if d else "",
            "device_uuid": d.device_uuid if d else "",
            "os": d.os_version if d else "",
            "login_type": s.login_type,
            "client": ("App" if s.login_type != Channel.WEB else (d.device_model if d else "") or "Browser"),
            "app_version": s.app_version,
            "login_at": _time(s.login_at), "last_activity_at": _time(s.last_activity_at),
            "expires_at": _time(s.expires_at),
            "ip_address": s.ip_address or "", "location": s.location,
            "trust": (d.status_label if d and (d.device_status != Device.Status.APPROVED or d.is_trusted)
                      else "Untrusted") if d else "Unknown",
            "device_status": d.device_status if d else "",
            "is_trusted": bool(d and d.is_trusted),
            "status": s.session_status, "status_label": s.get_session_status_display(),
            "reason": s.revoked_reason, "current": s.pk == current,
        })
    return rows


def _session_query(request):
    services.expire_stale()
    query = access.narrow(request.user, Session.objects.select_related("user", "device"))
    params = request.query_params
    text = params.get("search", "").strip()
    if text:
        query = query.filter(
            _person_search("user__", text) | Q(device__device_name__icontains=text)
            | Q(device__device_model__icontains=text) | Q(device__device_uuid__icontains=text)
            | Q(ip_address__icontains=text))
    channel = params.get("channel", "")
    if channel in Channel.values:
        query = query.filter(login_type=channel)
    state = params.get("state", Session.Status.ACTIVE)
    if state in Session.Status.values:
        query = query.filter(session_status=state)
    trust = params.get("trust", "")
    if trust == "trusted":
        query = query.filter(device__is_trusted=True)
    elif trust == "untrusted":
        query = query.filter(Q(device__is_trusted=False) | Q(device__isnull=True))
    elif trust == "blocked":
        query = query.filter(device__device_status=Device.Status.BLOCKED)
    return _sorted(request, query, {
        "last_activity": "-last_activity_at", "login": "-login_at", "user": "user__username",
    }, "-last_activity_at")


class SessionListView(SecurityView):
    needs = {"GET": ["sessions.view"]}

    def get(self, request):
        current = current_session_pk(request)
        return _page(request, _session_query(request), lambda rows: session_rows(rows, current))


def _cell(value):
    """Keeps a name typed by a user from being run as a formula when the file is opened."""
    text = str(value)
    return f"'{text}" if text[:1] in ("=", "+", "-", "@", "\t", "\r") else text


#: The most rows one file holds; search and filters narrow a bigger list.
EXPORT_LIMIT = 5000


def _csv(name, columns, rows):
    """``rows`` (dicts) as a CSV download; ``columns`` is [(key, heading), ...]."""
    response = HttpResponse(content_type="text/csv; charset=utf-8")
    response["Content-Disposition"] = f'attachment; filename="{name}.csv"'
    response.write("\ufeff")
    writer = csv.writer(response)
    writer.writerow([title for _, title in columns])
    for row in rows:
        writer.writerow([_cell(row[key]) for key, _ in columns])
    return response


class SessionExportView(SecurityView):
    needs = {"GET": ["sessions.view"]}

    COLUMNS = [("username", "User"), ("employee", "Employee"), ("device_name", "Device Name"),
               ("device_model", "Device Model"), ("device_uuid", "Device ID"),
               ("os", "Operating System"), ("client", "Browser/App"),
               ("app_version", "App Version"), ("login_at", "Signed-in On"),
               ("last_activity_at", "Last Used"), ("ip_address", "IP Address"),
               ("location", "Location"), ("trust", "Device Trust"), ("status_label", "Session Status")]

    def get(self, request):
        rows = session_rows(list(_session_query(request)[:EXPORT_LIMIT]))
        return _csv("signed-in-devices", self.COLUMNS, rows)


class DeviceExportView(SecurityView):
    needs = {"GET": ["devices.view", "devices.approve"]}

    COLUMNS = [("username", "User"), ("employee", "Employee"), ("device_name", "Device Name"),
               ("device_model", "Device Model"), ("device_uuid", "Device ID"), ("platform", "Type"),
               ("os_version", "Operating System"),
               ("app_version", "App Version"), ("registered_at", "Registered On"),
               ("last_seen_at", "Last Seen"), ("status_label", "Status"),
               ("active_sessions", "Active Sessions")]

    def get(self, request):
        rows = device_rows(list(_device_query(request)[:EXPORT_LIMIT]), request.user)
        return _csv("registered-devices", self.COLUMNS, rows)


class SessionRevokeView(SecurityView):
    """End chosen sessions. Anybody may end their own."""

    def post(self, request):
        ids = self.body().get("session_ids")
        if not isinstance(ids, list) or not ids:
            raise ValidationError({"session_ids": ["Choose at least one session."]})
        sessions = Session.objects.filter(pk__in=[_int(i) for i in ids]).select_related("user")
        others = {s.user for s in sessions if s.user_id != request.user.pk}
        if others and not access.has(request.user, "sessions.logout"):
            raise PermissionDenied("You do not have permission to sign other people out.")
        for user in others:
            _guard(request, user)
        ended = services.revoke_sessions(
            sessions, by=request.user, ip=self.ip,
            reason="Signed out by an administrator" if others else "Signed out from another device")
        return Response({"revoked": ended})


class SessionPunchOutView(SecurityView):
    """Punch a person out from Signed-in Devices, beside signing them out.

    For the person who left a session open and went home without the Punch Out
    button. Held to the same right as signing a session out. The attendance day
    carries no note; the security audit log records who did it."""

    needs = {"POST": ["sessions.logout"]}

    def post(self, request):
        from hr.views import running_attendance
        from tracking.dtos import AttendanceEvent
        from tracking.services.attendance_service import AttendanceIntegrationService

        target = User.objects.filter(pk=_int(self.body().get("user_id"))).first()
        if target is None:
            raise NotFound("No such user.")
        _guard(request, target)
        employee = getattr(target, "employee", None)
        if employee is None:
            raise ValidationError({"user_id": ["This account has no Employee record."]})
        running = running_attendance(employee)
        if running is None:
            raise ValidationError({"user_id": ["This person is not punched in."]})
        AttendanceIntegrationService().apply_event(
            employee, None,
            AttendanceEvent(external_employee_id=str(employee.pk), event="check_out",
                            occurred_at=timezone.now()),
            own_punch=True, day=running.date)
        services.audit("punch_out", by=request.user, user=target, old=f"Punched in {running.date:%d-%m-%Y}",
                       new="Punched out", ip=self.ip)
        return Response({"punched_out": True})


class SessionRevokeAllView(SecurityView):
    """One user's sessions, or everybody's except the one asking."""

    def post(self, request):
        user_id = _int(self.body().get("user_id"))
        own = user_id == request.user.pk
        if not own and not access.has(request.user, "sessions.logout_all"):
            raise PermissionDenied("You do not have permission to sign everyone out.")
        sessions = Session.objects.exclude(pk=current_session_pk(request) or 0)
        if user_id:
            target = User.objects.filter(pk=user_id).first()
            if target is None:
                raise NotFound("No such user.")
            _guard(request, target, own_allowed=True)
            sessions = sessions.filter(user=target)
        else:
            sessions = access.narrow(request.user, sessions)
            if not request.user.is_superuser:
                protected = [u.pk for u in User.objects.filter(
                    Q(is_superuser=True) | Q(groups__isnull=False)).distinct() if is_protected_account(u)]
                sessions = sessions.exclude(user_id__in=protected)
        ended = services.revoke_sessions(sessions, by=request.user, ip=self.ip,
                                         action="force_logout_all", reason="Signed out everywhere")
        return Response({"revoked": ended})


class MineView(SecurityView):
    """A person's own devices and sessions."""

    def get(self, request):
        services.expire_stale()
        current = current_session_pk(request)
        devices = list(Device.objects.filter(user=request.user).select_related("user"))
        sessions = list(Session.objects.filter(user=request.user,
                                               session_status=Session.Status.ACTIVE)
                        .select_related("user", "device"))
        return Response({"devices": device_rows(devices, request.user, current),
                         "sessions": session_rows(sessions, current)})


class SummaryView(SecurityView):
    needs = {"GET": ["sessions.view", "devices.view"]}

    def get(self, request):
        devices = access.narrow(request.user, Device.objects.all())
        live = [Device.Status.APPROVED, Device.Status.PENDING]
        return Response({
            "active_sessions": access.narrow(request.user, services.active_sessions()).count(),
            "registered_users": devices.values("user_id").distinct().count(),
            "registered_devices": devices.count(),
            "untrusted_devices": devices.filter(is_trusted=False, device_status__in=live).count(),
            "locked_users": access.narrow(request.user, SignInRule.objects.filter(
                lock_to_one_phone=True, is_enabled=True)).count(),
            "pending_approvals": access.narrow(request.user, ApprovalRequest.objects.filter(
                request_status=ApprovalRequest.Status.PENDING)).count(),
        })


class MeView(SecurityView):
    def get(self, request):
        return Response({"permissions": access.held(request.user),
                         "is_admin": services.is_admin(request.user)})


# ---------------------------------------------------------------- sign-in rules


def rule_rows(users):
    employees = _employees([u.pk for u in users])
    rules = {r.user_id: r for r in SignInRule.objects.filter(user__in=users)
             .select_related("locked_device")}
    phones = {}
    for device in Device.objects.filter(user__in=users, platform__in=services.PHONES,
                                        device_status=Device.Status.APPROVED):
        phones.setdefault(device.user_id, []).append(
            {"id": device.pk,
             "name": (device.device_name or "Phone") + f" ({device.device_uuid[-6:]})"})
    default_max = policies.load().default_max_devices
    rows = []
    for user in users:
        rule = rules.get(user.pk)
        locked = rule.locked_device if rule else None
        rows.append({
            **_who(user, employees),
            "has_rule": rule is not None,
            "lock_to_one_phone": bool(rule and rule.lock_to_one_phone),
            "locked_device_id": locked.pk if locked else None,
            "locked_device": (locked.device_name or "Phone") if locked else "",
            "locked_device_uuid": locked.device_uuid if locked else "",
            "app_only": bool(rule and rule.app_only),
            "web_only": bool(rule and rule.web_only),
            "max_devices": rule.max_devices if rule else None,
            "default_max_devices": default_max,
            "require_approval": bool(rule and rule.require_approval),
            "is_enabled": rule.is_enabled if rule else True,
            "phones": phones.get(user.pk, []),
            "protected": is_protected_account(user),
        })
    return rows


class RuleListView(SecurityView):
    needs = {"GET": ["rules.manage"]}

    def get(self, request):
        users = access.narrow(request.user, User.objects.filter(is_active=True), "pk")
        params = request.query_params
        text = params.get("search", "").strip()
        if text:
            users = users.filter(_person_search("", text))
        only = params.get("only", "")
        if only == "ruled":
            users = users.filter(security_rule__isnull=False)
        elif only == "locked":
            users = users.filter(security_rule__lock_to_one_phone=True)
        return _page(request, users.order_by("username").distinct(), rule_rows)


class RuleDetailView(SecurityView):
    needs = {"PUT": ["rules.manage"], "DELETE": ["rules.manage"]}

    def _target(self, request, user_id):
        target = User.objects.filter(pk=user_id).first()
        if target is None:
            raise NotFound("No such user.")
        _guard(request, target)
        return target

    def put(self, request, user_id):
        target = self._target(request, user_id)
        body = self.body()
        values, errors = {}, {}
        for name in ("lock_to_one_phone", "app_only", "web_only", "require_approval", "is_enabled"):
            if name in body:
                if not isinstance(body[name], bool):
                    errors[name] = ["Choose on or off."]
                else:
                    values[name] = body[name]
        if "max_devices" in body:
            raw = body["max_devices"]
            if raw in (None, ""):
                values["max_devices"] = None
            elif not str(raw).isdigit() or int(raw) > 50:
                errors["max_devices"] = ["Enter a number from 0 to 50, or leave it empty."]
            else:
                values["max_devices"] = int(raw)

        rule = SignInRule.objects.filter(user=target).first()

        def chosen(name):
            return values.get(name, getattr(rule, name) if rule else False)

        if chosen("app_only") and chosen("web_only"):
            errors["web_only"] = ["Choose App only or Web only, not both: together they shut the user out."]
        if values.get("app_only") and (target.pk == request.user.pk or is_protected_account(target)):
            errors["app_only"] = ["Your own account, a superuser and an Admin cannot be made app only."]
        phone = None
        if body.get("locked_device_id"):
            phone = Device.objects.filter(
                pk=_int(body["locked_device_id"]), user=target, platform__in=services.PHONES,
                device_status=Device.Status.APPROVED).first()
            if phone is None:
                errors["locked_device_id"] = ["Choose one of this user's approved phones."]
        if errors:
            raise ValidationError(errors)

        common = {"by": request.user, "ip": self.ip}
        rule = services.save_rule(target, values, **common)
        if rule.lock_to_one_phone:
            if body.get("release"):
                services.release_lock(rule, **common)
            elif phone is not None and rule.locked_device_id != phone.pk:
                services.lock_to(rule, phone, **common)
        if values.get("app_only"):
            services.revoke_sessions(Session.objects.filter(user=target, login_type=Channel.WEB),
                                     reason="Account set to app only", **common)
        if values.get("web_only"):
            services.revoke_sessions(Session.objects.filter(user=target, login_type__in=services.PHONES),
                                     reason="Account set to web only", **common)
        return Response(rule_rows([target])[0])

    def delete(self, request, user_id):
        target = self._target(request, user_id)
        services.reset_rule(target, by=request.user, ip=self.ip)
        return Response(rule_rows([target])[0])


# ---------------------------------------------------------------- policy


def policy_payload():
    values = policies.load().as_dict()
    return {"values": values, "defaults": policies.defaults(), "settings": [
        {"key": key, "kind": kind.__name__, "label": label, "help": help_}
        for key, (_, kind, label, help_) in policies.SETTINGS.items()]}


class PolicyView(SecurityView):
    needs = {"GET": ["policies.manage"], "PUT": ["policies.manage"]}

    def get(self, request):
        return Response(policy_payload())

    def put(self, request):
        values = self.body().get("values")
        if not isinstance(values, dict):
            raise ValidationError({"values": ["Send the settings to change."]})
        try:
            services.save_policy(values, by=request.user, ip=self.ip)
        except policies.PolicyError as problem:
            raise ValidationError({key: [text] for key, text in problem.fields.items()})
        return Response(policy_payload())


class PolicyResetView(SecurityView):
    needs = {"POST": ["policies.manage"]}

    def post(self, request):
        services.save_policy(policies.defaults(), by=request.user, ip=self.ip)
        return Response(policy_payload())


class RolePermissionView(SecurityView):
    """Which roles hold which of the module's permissions. Administrators only."""

    def _admin(self, request):
        if not services.is_admin(request.user):
            raise PermissionDenied("Only an administrator can give these permissions.")

    def get(self, request):
        self._admin(request)
        return Response({"permissions": [{"code": c, "label": t} for c, t in access.PERMISSIONS],
                         "roles": access.role_grants()})

    def put(self, request):
        self._admin(request)
        body = self.body()
        group = Group.objects.filter(pk=_int(body.get("group_id"))).first()
        codes = body.get("codes")
        if group is None:
            raise NotFound("No such role.")
        if not isinstance(codes, list) or any(code not in access.CODES for code in codes):
            raise ValidationError({"codes": ["Unknown permission."]})
        kind = ContentType.objects.get_for_model(SecurityLog)
        ours = Permission.objects.filter(content_type=kind)
        old = sorted(group.permissions.filter(content_type=kind).values_list("codename", flat=True))
        group.permissions.remove(*ours)
        group.permissions.add(*ours.filter(codename__in=codes))
        services.audit("role_permissions", by=request.user, ip=self.ip,
                       old=f"{group.name}: {', '.join(old)}", new=f"{group.name}: {', '.join(sorted(codes))}")
        return Response({"roles": access.role_grants()})


# ---------------------------------------------------------------- history and audit


def history_rows(rows):
    return [{"id": r.pk, "time": _time(r.event_time), "username": r.username,
             "event": r.event_type, "login_type": r.login_type,
             "ip_address": r.ip_address or "", "details": r.event_details} for r in rows]


def _history_query(request):
    """Anybody may read their own; other people's needs audit.view."""
    params = request.query_params
    user_id = _int(params.get("user_id"))
    if user_id != request.user.pk and not access.has(request.user, "audit.view"):
        raise PermissionDenied("You do not have permission to see the login history.")
    query = access.narrow(request.user, LoginHistory.objects.all())
    if user_id:
        query = query.filter(user_id=user_id)
    if _int(params.get("device_id")):
        query = query.filter(device_id=_int(params.get("device_id")))
    if params.get("event"):
        query = query.filter(event_type=params["event"])
    text = params.get("search", "").strip()
    if text:
        query = query.filter(Q(username__icontains=text) | Q(ip_address__icontains=text))
    return query


class LoginHistoryView(SecurityView):
    def get(self, request):
        return _page(request, _history_query(request), history_rows)


class LoginHistoryExportView(SecurityView):
    COLUMNS = [("time", "Time"), ("username", "User"), ("event", "Event"), ("login_type", "From"),
               ("ip_address", "IP Address"), ("details", "Details")]

    def get(self, request):
        return _csv("login-history", self.COLUMNS,
                    history_rows(list(_history_query(request)[:EXPORT_LIMIT])))


def _audit_query(request):
    query = SecurityLog.objects.all()
    users = access.visible_users(request.user)
    if users is not None:
        query = query.filter(affected_user_id__in=users)
    text = request.query_params.get("search", "").strip()
    if text:
        ids = list(User.objects.filter(username__icontains=text).values_list("pk", flat=True))
        query = query.filter(Q(action__icontains=text) | Q(affected_user_id__in=ids)
                             | Q(performed_by_id__in=ids))
    return query


def audit_rows(rows):
    ids = {r.performed_by_id for r in rows} | {r.affected_user_id for r in rows}
    names = dict(User.objects.filter(pk__in=ids).values_list("pk", "username"))
    return [{"id": r.pk, "time": _time(r.created_at), "action": r.action,
             "by": names.get(r.performed_by_id, "System"),
             "user": names.get(r.affected_user_id, ""), "old": r.old_value,
             "new": r.new_value, "ip_address": r.ip_address or ""} for r in rows]


class AuditLogView(SecurityView):
    needs = {"GET": ["audit.view"]}

    def get(self, request):
        return _page(request, _audit_query(request), audit_rows)


class AuditExportView(SecurityView):
    needs = {"GET": ["audit.view"]}

    COLUMNS = [("time", "Time"), ("by", "Done By"), ("user", "User"), ("action", "Action"),
               ("old", "Before"), ("new", "After"), ("ip_address", "IP Address")]

    def get(self, request):
        return _csv("security-audit-log", self.COLUMNS,
                    audit_rows(list(_audit_query(request)[:EXPORT_LIMIT])))
