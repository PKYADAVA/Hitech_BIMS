"""Failed sign-ins, signing out, password changes and accounts switched off."""
from django.contrib.auth.models import User
from django.contrib.auth.signals import user_logged_out, user_login_failed
from django.db.models.signals import post_save, pre_save
from django.dispatch import receiver

from . import services
from .client import app_client, web_client


@receiver(user_login_failed, dispatch_uid="security_login_failed")
def _failed(credentials, request=None, **_kwargs):
    username = str(credentials.get("username", ""))
    user = User.objects.filter(username=username).first()
    client = None
    if request is not None:
        app = request.path.startswith("/api/")
        client = app_client(request) if app else web_client(request, "")
    services.record_event(user, "failed", client, username=username)


@receiver(user_logged_out, dispatch_uid="security_logged_out")
def _signed_out(request, user, **_kwargs):
    """Signing out of the website. A page opened inside the app has no session of its own."""
    from .middleware import SESSION_KEY

    pk = getattr(request, "session", {}).get(SESSION_KEY) if request is not None else None
    if pk and user is not None:
        session = services.find_session(pk=pk, user=user)
        if session is not None and session.login_type == "web":
            services.logged_out(session, web_client(request, ""))


@receiver(pre_save, sender=User, dispatch_uid="security_password_mark")
def _mark_password(instance, **_kwargs):
    # set_password leaves the raw value on the object until it is saved. Django's own rehash at
    # sign-in clears it first, so this is true only for a real change.
    instance._security_password_changed = bool(instance.pk and instance._password is not None)


@receiver(post_save, sender=User, dispatch_uid="security_password_done")
def _after_save(instance, created, **_kwargs):
    if created:
        return
    if getattr(instance, "_security_password_changed", False):
        instance._security_password_changed = False
        services.password_changed(instance)
    if not instance.is_active:
        services.revoke_sessions(instance.security_sessions.all(), reason="Account switched off")
