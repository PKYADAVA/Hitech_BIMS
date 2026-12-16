"""Lets the admin theme read permission codes that contain a dot.

django-jazzmin 3.0.1 splits "app.codename" on every dot, so this app's codes
("security.devices.view") raised "too many values to unpack" on every admin page
for anyone holding one, superusers included.
"""
from jazzmin import utils


def get_view_permissions(user):
    """utils.get_view_permissions, splitting at the first dot only."""
    perms = set()
    for perm in user.get_all_permissions():
        app, codename = perm.split(".", 1)
        perms.add(f"{app}.{codename.lower()}")
    return {perm.replace("view_", "") for perm in perms if "view" in perm or "change" in perm}


def apply():
    utils.get_view_permissions = get_view_permissions
