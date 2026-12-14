"""The website's pages. They are shells: what they show comes from /api/security/."""
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied
from django.shortcuts import render

from . import access, services


def _page(request, tab):
    if tab not in access.open_tabs(request.user):
        raise PermissionDenied
    return render(request, "security/center.html", {
        "tab": tab,
        "tabs": access.open_tabs(request.user),
        "security": {"tab": tab, "permissions": access.held(request.user),
                     "isAdmin": services.is_admin(request.user), "me": request.user.pk},
    })


@login_required
def signed_in_devices(request):
    return _page(request, "signed_in_devices")


@login_required
def sign_in_rules(request):
    return _page(request, "sign_in_rules")


@login_required
def device_policy(request):
    return _page(request, "device_policy")


@login_required
def my_devices(request):
    """Anybody's own devices and sessions."""
    return render(request, "security/my_devices.html", {
        "security": {"me": request.user.pk, "permissions": [], "isAdmin": False, "tab": "mine"}})
