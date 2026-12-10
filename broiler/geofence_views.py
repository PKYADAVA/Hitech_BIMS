"""The Daily Entry geofence page: the company rule and each person's own.

Superusers only. It changes who may record a farm's day and from where, so it
is not something a tab right in the matrix should be able to hand out.
"""
from functools import wraps

from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.contrib.auth.models import User
from django.core.exceptions import PermissionDenied
from django.shortcuts import redirect, render
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_http_methods

from .models import DailyEntryGeofenceSettings as Company, DailyEntryGeofenceUserRule as Own

MIN_M, MAX_M = 10, 50000


def superuser_only(view):
    @wraps(view)
    @login_required
    def wrapper(request, *args, **kwargs):
        if not request.user.is_superuser or request.session.get("impersonator_id"):
            raise PermissionDenied("Only a superuser can change the Daily Entry geofence.")
        return view(request, *args, **kwargs)
    return never_cache(wrapper)


def _metres(text, label, errors, blank_ok=False):
    text = (text or "").strip()
    if not text:
        if not blank_ok:
            errors.append("%s: enter a distance in metres." % label)
        return None
    try:
        value = int(text)
    except ValueError:
        errors.append("%s: %r is not a whole number of metres." % (label, text))
        return None
    if not MIN_M <= value <= MAX_M:
        errors.append("%s: use %d to %d metres." % (label, MIN_M, MAX_M))
        return None
    return value


@superuser_only
@require_http_methods(["GET", "POST"])
def geofence_page(request):
    company = Company.get_solo()
    people = list(User.objects.filter(is_active=True).order_by("username"))
    own = {r.user_id: r for r in Own.objects.all()}

    if request.method == "POST":
        errors = []
        radius = _metres(request.POST.get("radius_m"), "Distance", errors)
        mode = request.POST.get("mode")
        if mode not in dict(Company.MODE_CHOICES):
            errors.append("Choose what happens when an entry is too far.")
        picked = {}
        for user in people:
            rule = request.POST.get("rule_%d" % user.pk, Own.RULE_FOLLOW)
            if rule not in dict(Own.RULE_CHOICES):
                rule = Own.RULE_FOLLOW
            their_mode = request.POST.get("mode_%d" % user.pk, "")
            if their_mode not in ("", *dict(Company.MODE_CHOICES)):
                their_mode = ""
            their_radius = _metres(request.POST.get("radius_%d" % user.pk),
                                   user.username, errors, blank_ok=True)
            picked[user.pk] = (rule, their_radius, their_mode)
        if errors:
            for text in errors:
                messages.error(request, text)
        else:
            company.enabled = request.POST.get("enabled") == "on"
            company.radius_m, company.mode = radius, mode
            company.save()
            for user in people:
                rule, their_radius, their_mode = picked[user.pk]
                if rule == Own.RULE_FOLLOW:
                    Own.objects.filter(user=user).delete()
                else:
                    Own.objects.update_or_create(user=user, defaults={
                        "rule": rule, "radius_m": their_radius, "mode": their_mode})
            messages.success(request, "Daily Entry geofence saved.")
            return redirect("daily_entry_geofence")

    rows = []
    for user in people:
        mine = own.get(user.pk)
        rows.append({
            "user": user,
            "rule": mine.rule if mine else Own.RULE_FOLLOW,
            "radius": mine.radius_m if mine and mine.radius_m else "",
            "mode": mine.mode if mine else "",
        })
    return render(request, "broiler/daily_entry_geofence.html", {
        "company": company, "rows": rows,
        "rule_choices": Own.RULE_CHOICES, "mode_choices": Company.MODE_CHOICES,
    })
