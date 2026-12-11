"""The Farm GPS Restriction page: the company rule, each person's own, and the
record of what the rule saw and who changed it.

Superusers only. It changes who may record a farm's day and from where, so it
is not something a tab right in the matrix should be able to hand out.
"""
from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied
from django.core.paginator import Paginator
from django.db import transaction
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .services.entry_geofence import GPS_KINDS
from .models import (BroilerFarm, DailyEntryGeofenceSettings as Company,
                     DailyEntryGeofenceUserRule as Own, GpsConfigChange,
                     GpsValidationRecord)

MIN_M, MAX_M = 10, 50000
MIN_ACC, MAX_ACC = 5, 1000
PAGE = 50


def superuser_only(view):
    """Signed in, and not while viewing as someone else. Which people may open
    or change the page is the Users module's GPS Restriction tab in the access
    matrix (enforced by the middleware); superusers always may."""
    @wraps(view)
    @login_required
    def wrapper(request, *args, **kwargs):
        if request.session.get("impersonator_id"):
            raise PermissionDenied("Not while viewing as another user.")
        if not _holds_the_tab(request):
            raise PermissionDenied("You do not have access to GPS Restriction.")
        return view(request, *args, **kwargs)
    return never_cache(wrapper)


def _holds_the_tab(request):
    """Superusers, or someone whose own group grants the tab: View to open, and
    Edit to save. Asked of the groups directly rather than left to the
    middleware's fallback for people with no group, so a user nobody has
    configured gets nothing."""
    user = request.user
    if user.is_superuser:
        return True
    from user.models import GroupTabPermission

    right = "can_edit" if request.method == "POST" else "can_view"
    return GroupTabPermission.objects.filter(
        group__user=user, tab_code="daily_entry_geofence", **{right: True}).exists()


def _whole(text, label, low, high, errors, blank_ok=False):
    text = (text or "").strip()
    if not text:
        if not blank_ok:
            errors.append("%s: enter a number of metres." % label)
        return None
    try:
        value = int(text)
    except ValueError:
        errors.append("%s: %r is not a whole number of metres." % (label, text))
        return None
    if not low <= value <= high:
        errors.append("%s: use %d to %d metres." % (label, low, high))
        return None
    return value


def _show(value):
    if value is True:
        return "on"
    if value is False:
        return "off"
    return "" if value is None else str(value)


def _log(by, scope, field, old, new, version, target=None):
    if old == new:
        return False
    GpsConfigChange.objects.create(
        by=by, scope=scope, target_user=target, field=field,
        old_value=_show(old), new_value=_show(new), company_version=version)
    return True


@superuser_only
@require_http_methods(["GET", "POST"])
def geofence_page(request):
    company = Company.get_solo()
    people = list(User.objects.filter(is_active=True).order_by("username"))
    own = {r.user_id: r for r in Own.objects.all()}

    if request.method == "POST":
        errors = []
        radius = _whole(request.POST.get("radius_m"), "Allowed distance", MIN_M, MAX_M, errors)
        accuracy = _whole(request.POST.get("min_accuracy_m"), "Minimum GPS accuracy",
                          MIN_ACC, MAX_ACC, errors)
        mode = request.POST.get("mode")
        if mode not in dict(Company.MODE_CHOICES):
            errors.append("Choose what happens when an entry is outside the allowed distance.")
        picked = {}
        for user in people:
            if user.pk == request.user.pk and not request.user.is_superuser:
                continue        # nobody changes their own restriction
            rule = request.POST.get("rule_%d" % user.pk, Own.RULE_FOLLOW)
            if rule not in dict(Own.RULE_CHOICES):
                rule = Own.RULE_FOLLOW
            their_mode = request.POST.get("mode_%d" % user.pk, "")
            if their_mode not in ("", *dict(Company.MODE_CHOICES)):
                their_mode = ""
            their_radius = _whole(request.POST.get("radius_%d" % user.pk),
                                  user.username, MIN_M, MAX_M, errors, blank_ok=True)
            their_farm = request.POST.get("nofarm_%d" % user.pk, "")
            if their_farm not in ("", "yes", "no"):
                their_farm = ""
            # Each door has its own rule.
            app = request.POST.get("apprule_%d" % user.pk, Own.RULE_FOLLOW)
            if app not in dict(Own.RULE_CHOICES):
                app = Own.RULE_FOLLOW
            their_dist = request.POST.get("dist_%d" % user.pk, "")
            if their_dist not in ("", "yes", "no"):
                their_dist = ""
            picked[user.pk] = (rule, their_radius, their_mode, their_farm, app, their_dist)
        if errors:
            for text in errors:
                messages.error(request, text)
        else:
            with transaction.atomic():
                scopes = [k for k in GPS_KINDS if k in request.POST.getlist("applies_to")]
                new = {"enabled": request.POST.get("enabled") == "on",
                       "enabled_web": request.POST.get("enabled_web") == "on",
                       "enabled_app": request.POST.get("enabled_app") == "on",
                       "radius_m": radius,
                       "mode": mode, "min_accuracy_m": accuracy,
                       "require_gps": request.POST.get("require_gps") == "on",
                       "check_distance": request.POST.get("check_distance") == "on",
                       "allow_without_farm_location":
                           request.POST.get("allow_without_farm_location") == "on",
                       "applies_to": scopes}
                changed = False
                for field, value in new.items():
                    old = getattr(company, field)
                    if field == "applies_to":
                        old, shown = ",".join(old or []), ",".join(value)
                    else:
                        shown = value
                    changed |= _log(request.user, "company", field, old, shown, company.version + 1)
                    setattr(company, field, value)
                if changed:
                    company.version += 1
                company.save()
                for user in people:
                    if user.pk not in picked:
                        continue
                    rule, their_radius, their_mode, their_farm, app_rule, their_dist = picked[user.pk]
                    mine = own.get(user.pk)
                    before = ((mine.rule, mine.app_rule, mine.radius_m, mine.mode,
                               mine.allow_without_farm, mine.check_distance)
                              if mine else (Own.RULE_FOLLOW, Own.RULE_FOLLOW, None, "", "", ""))
                    after = (rule, app_rule, their_radius, their_mode, their_farm, their_dist)
                    if rule == Own.RULE_FOLLOW and app_rule == Own.RULE_FOLLOW:
                        after = (Own.RULE_FOLLOW, Own.RULE_FOLLOW, None, "", "", "")
                    if before != after:
                        for name, old, value in zip(
                                ("rule", "app_rule", "radius_m", "mode", "allow_without_farm",
                                 "check_distance"),
                                before, after):
                            _log(request.user, "user", name, old, value, company.version, user)
                    if after[0] == Own.RULE_FOLLOW and after[1] == Own.RULE_FOLLOW:
                        Own.objects.filter(user=user).delete()
                    else:
                        Own.objects.update_or_create(user=user, defaults={
                            "rule": rule, "app_rule": app_rule, "radius_m": their_radius,
                            "mode": their_mode, "allow_without_farm": their_farm,
                            "check_distance": their_dist})
            messages.success(request, "GPS restriction settings saved.")
            return redirect("daily_entry_geofence")

    rows = []
    for user in people:
        mine = own.get(user.pk)
        rows.append({
            "user": user,
            "rule": mine.rule if mine else Own.RULE_FOLLOW,
            "app_rule": mine.app_rule if mine else Own.RULE_FOLLOW,
            "radius": mine.radius_m if mine and mine.radius_m else "",
            "mode": mine.mode if mine else "",
            "farm": mine.allow_without_farm if mine else "",
            "dist": mine.check_distance if mine else "",
        })
    return render(request, "broiler/daily_entry_geofence.html", {
        "company": company, "rows": rows,
        "kinds": [(code, label, code in (company.applies_to or []))
                  for code, label in GPS_KINDS.items()],
        "rule_choices": Own.RULE_CHOICES, "mode_choices": Company.MODE_CHOICES,
    })


@superuser_only
@require_http_methods(["GET"])
def geofence_audit(request):
    """What the rule saw (every saved or refused entry it judged) and who changed it."""
    records = GpsValidationRecord.objects.select_related("user", "farm", "entry")
    result = request.GET.get("result", "")
    if result in dict(GpsValidationRecord.RESULT_CHOICES):
        records = records.filter(result=result)
    if request.GET.get("user", "").isdigit():
        records = records.filter(user_id=int(request.GET["user"]))
    if request.GET.get("farm", "").isdigit():
        records = records.filter(farm_id=int(request.GET["farm"]))
    if request.GET.get("anomalies") == "1":
        records = records.exclude(anomalies=[])
    page = Paginator(records, PAGE).get_page(request.GET.get("page"))
    return render(request, "broiler/daily_entry_geofence_audit.html", {
        "page": page, "changes": GpsConfigChange.objects.select_related("by", "target_user")[:200],
        "result": result, "users": User.objects.filter(is_active=True).order_by("username"),
        "farms": BroilerFarm.objects.order_by("farm_name"),
        "picked_user": request.GET.get("user", ""), "picked_farm": request.GET.get("farm", ""),
        "only_anomalies": request.GET.get("anomalies") == "1",
        "result_choices": GpsValidationRecord.RESULT_CHOICES,
    })
