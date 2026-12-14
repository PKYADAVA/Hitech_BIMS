"""The phone's tokens under the module: named at sign-in, checked at renewal and on every request.

A token carries ``sid``, a secret whose hash is the session's row. Renewing keeps it, so ending the
row ends every token that came from that sign-in.

A renewal token works once. If the answer carrying the new pair never reaches the phone, the app
still holds the used one: it is answered again, but only for as long as the new pair has not been
used (``seq`` on the tokens tells which pair is which).
"""
from django.contrib.auth.models import User
from django.db import transaction
from rest_framework.exceptions import AuthenticationFailed, PermissionDenied
from rest_framework_simplejwt.authentication import JWTAuthentication
from rest_framework_simplejwt.exceptions import TokenError
from rest_framework_simplejwt.settings import api_settings
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken
from rest_framework_simplejwt.tokens import RefreshToken

from . import services
from .client import app_client
from .models import Session

CLAIM = "sid"
SEQ = "seq"


class _Readable(RefreshToken):
    """A renewal token checked for signature and expiry, used before or not."""

    def check_blacklist(self):
        pass


def _sign(data, secret, seq=0):
    """Write the session into the tokens being handed out."""
    token = RefreshToken(data["refresh"])
    token[CLAIM] = secret
    token[SEQ] = seq
    data["refresh"] = str(token)
    data["access"] = str(token.access_token)


def on_login(request, user, data):
    """The password was right; may this phone have these tokens?"""
    try:
        _, secret = services.sign_in(user, app_client(request))
    except services.Refused as refusal:
        raise PermissionDenied(str(refusal))
    _sign(data, secret)


def on_refresh(request, raw_refresh, renew):
    """Check the session behind ``raw_refresh``, then ``renew()`` the tokens."""
    old = _Readable(raw_refresh)
    user = User.objects.filter(
        is_active=True, **{api_settings.USER_ID_FIELD: old.get(api_settings.USER_ID_CLAIM)}).first()
    if user is None:
        # Deleted or switched off. Refused here: the token library answers a deleted account with
        # a server error, and the app rightly stays signed in through those.
        raise AuthenticationFailed("No active account found for the given token.")
    client = app_client(request)
    jti = old[api_settings.JTI_CLAIM]
    if BlacklistedToken.objects.filter(token__jti=jti).exists():
        return _again(jti, user, client)
    secret = old.get(CLAIM)
    if secret:
        session = services.find_session(secret=secret, user=user)
        code = services.check(session, client) if session else "signed_out"
        if code:
            raise PermissionDenied(services.MESSAGES[code])
        data = renew()
        if "refresh" in data:
            seq = session.renewal_seq + 1
            _sign(data, secret, seq)
            Session.objects.filter(pk=session.pk).update(renewal_seq=seq, replaced_jti=jti)
        return data
    # Signed in before the module: the same rules, and a session from now on.
    try:
        session, secret = services.sign_in(user, client, adopted=True)
    except services.Refused as refusal:
        raise PermissionDenied(str(refusal))
    data = renew()
    if "refresh" in data:
        _sign(data, secret, 1)
        Session.objects.filter(pk=session.pk).update(renewal_seq=1, replaced_jti=jti)
    return data


def _again(jti, user, client):
    """Answer a used renewal token once more: the reply that replaced it was lost on the way.

    Only for the session that exchanged it, only from the same phone, and only until the pair it was
    exchanged for is used. The pair that went missing stops working.
    """
    used = TokenError("Token is blacklisted")
    with transaction.atomic():
        pk = (Session.objects.select_for_update().filter(user=user, replaced_jti=jti)
              .values_list("pk", flat=True).first())
        if pk is None:
            raise used
        session = services.find_session(pk=pk)
        if session.device and session.device.device_uuid != client.device_uuid:
            raise used
        code = services.check(session, client)
        if not code:
            seq = session.renewal_seq + 1
            token = RefreshToken.for_user(user)
            token[CLAIM] = services.replace_secret(session)
            token[SEQ] = seq
            Session.objects.filter(pk=pk).update(renewal_seq=seq)
            services.audit("renewal_repeated", user=user, device=session.device, ip=client.ip)
    # Raised after the block, so a session found to have expired stays ended.
    if code:
        raise PermissionDenied(services.MESSAGES[code])
    return {"access": str(token.access_token), "refresh": str(token)}


def session_of(token):
    """The session a validated token belongs to, or None."""
    secret = token.get(CLAIM) if token else None
    return services.find_session(secret=secret) if secret else None


class DeviceJWTAuthentication(JWTAuthentication):
    def authenticate(self, request):
        self._request = request
        return super().authenticate(request)

    def get_user(self, validated_token):
        user = super().get_user(validated_token)
        secret = validated_token.get(CLAIM)
        if not secret:
            # From before the module. It lasts minutes; the renewal is where it is checked.
            return user
        session = services.find_session(secret=secret, user=user)
        request = getattr(self, "_request", None)
        code = services.check(session, app_client(request) if request else None) \
            if session else "signed_out"
        if code:
            raise AuthenticationFailed(services.MESSAGES[code], code=code)
        if session.replaced_jti and validated_token.get(SEQ) == session.renewal_seq:
            # The new pair arrived, so the token it replaced is finished with.
            Session.objects.filter(pk=session.pk).update(replaced_jti="")
        services.current_session.set(session.pk)
        return user
