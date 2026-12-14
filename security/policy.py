"""The global settings on the Device Policy tab.

Every default leaves sign-in working as it did before the module: nothing is refused until somebody
changes a setting.
"""
from __future__ import annotations

import re

from .models import DevicePolicy

#: key -> (default, kind, label, help)
SETTINGS = {
    "enable_web_login": (True, bool, "Enable web login", "Users can sign in from a browser."),
    "enable_android_login": (True, bool, "Enable Android login", "Users can sign in from the app."),
    "require_device_registration": (False, bool, "Require device registration",
                                    "Refuse an app too old to say which phone it is."),
    "require_trusted_device": (False, bool, "Require trusted device",
                               "Only devices marked trusted can sign in."),
    "require_admin_approval": (False, bool, "Require administrator approval",
                               "A new phone or browser waits until it is approved."),
    "default_max_devices": (0, int, "Default maximum phones", "0 means no limit."),
    "session_expiry_hours": (0, int, "Session expiry (hours)",
                             "Sign in again after this long. 0 keeps the current behaviour."),
    "idle_timeout_minutes": (0, int, "Idle timeout (minutes)",
                             "Sign out after this long without use. 0 means off."),
    "min_app_version": ("", str, "Minimum app version", "For example 0.3.5. Empty means any."),
    "force_logout_after_password_change": (
        False, bool, "Sign out after a password change",
        "Ends the user's other sessions when their password changes."),
    "allow_admin_override": (True, bool, "Allow administrator override",
                             "Administrators are not held to these device limits."),
    "allow_device_reregistration": (True, bool, "Allow device re-registration",
                                    "A revoked or rejected device may ask to be approved again."),
}

def _read(kind, raw):
    if kind is bool:
        return raw == "1"
    if kind is int:
        return int(raw or 0)
    return raw


def _write(kind, value) -> str:
    if kind is bool:
        return "1" if value else "0"
    return str(value)


class Policy:
    def __init__(self, values):
        self.__dict__.update(values)

    def as_dict(self):
        return dict(self.__dict__)


def load() -> Policy:
    # Read each time, never cached: the cache is per server process, so a change would reach the
    # other processes late. It is one query of at most a dozen rows.
    values = defaults()
    for key, raw in DevicePolicy.objects.values_list("policy_key", "policy_value"):
        if key in SETTINGS:
            values[key] = _read(SETTINGS[key][1], raw)
    return Policy(values)


def version_tuple(text) -> tuple:
    return tuple(int(part) for part in re.findall(r"\d+", str(text or ""))[:4])


class PolicyError(ValueError):
    def __init__(self, fields):
        super().__init__("Check the policy values.")
        self.fields = fields


def clean(changes: dict) -> dict:
    """The new full set of values, or PolicyError naming what is wrong."""
    values, errors = load().as_dict(), {}
    for key, value in changes.items():
        if key not in SETTINGS:
            errors[key] = "Unknown setting."
            continue
        kind = SETTINGS[key][1]
        if kind is bool:
            if not isinstance(value, bool):
                errors[key] = "Choose on or off."
                continue
        elif kind is int:
            try:
                value = int(value)
            except (TypeError, ValueError):
                errors[key] = "Enter a whole number."
                continue
            limit = {"default_max_devices": 50, "session_expiry_hours": 24 * 365,
                     "idle_timeout_minutes": 60 * 24 * 30}[key]
            if not 0 <= value <= limit:
                errors[key] = f"Enter a number from 0 to {limit}."
                continue
        else:
            value = str(value or "").strip()
            if value and not re.fullmatch(r"\d+(\.\d+){0,3}", value):
                errors[key] = "Write the version as numbers and dots, like 0.3.5."
                continue
        values[key] = value
    if not values["enable_web_login"] and not values["enable_android_login"]:
        errors["enable_web_login"] = "Web and Android login cannot both be off."
    if not values["allow_admin_override"] and (
            not values["enable_web_login"] or values["require_trusted_device"]
            or values["require_admin_approval"]):
        # Otherwise the people who could undo the setting could be shut out by it.
        errors["allow_admin_override"] = (
            "Keep the override on while web login is off, or trusted devices or approval are required.")
    if errors:
        raise PolicyError(errors)
    return values


def save(values: dict, by=None) -> dict:
    """Store the values that differ. Returns {key: (old, new)} of what changed."""
    before = load().as_dict()
    changed = {}
    for key, value in values.items():
        if before[key] != value:
            default, kind, label, _ = SETTINGS[key]
            DevicePolicy.objects.update_or_create(
                policy_key=key, defaults={"policy_value": _write(kind, value),
                                          "description": label, "updated_by": by})
            changed[key] = (before[key], value)
    return changed


def defaults() -> dict:
    return {key: spec[0] for key, spec in SETTINGS.items()}
