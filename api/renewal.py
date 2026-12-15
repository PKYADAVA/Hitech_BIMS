"""Sign-in renewal that survives a lost reply.

Renewing hands the phone a new refresh token and cancels the old one at once. When
that reply is lost on the way (weak signal), the phone still holds the cancelled
token, and its next try was refused: the person was signed out.

So a replaced token is accepted again for as long as the token that replaced it
has never been used. Using it, signing out and an administrator cancelling it all
put it on the blacklist, and from then on the old one is refused. Accepting the old
one again cancels the unused replacement, so only one is ever good.

Each replacement carries ``prev``, the id of the token it was issued for.
"""
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone
from rest_framework_simplejwt.exceptions import AuthenticationFailed, TokenError
from rest_framework_simplejwt.serializers import TokenRefreshSerializer
from rest_framework_simplejwt.settings import api_settings
from rest_framework_simplejwt.state import token_backend
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken
from rest_framework_simplejwt.tokens import RefreshToken

PREVIOUS = "prev"


def _unused_replacements(row):
    """Tokens issued in place of ``row``, a cancelled one, and never used."""
    cancelled = BlacklistedToken.objects.filter(token=row).first()
    if cancelled is None:
        return []
    later = OutstandingToken.objects.filter(
        user=row.user_id,
        blacklistedtoken__isnull=True,
        expires_at__gt=timezone.now(),
        # A replacement is never older than the cancelling, give or take the request.
        created_at__gte=cancelled.blacklisted_at - timedelta(minutes=1),
    )
    return [other for other in later
            if token_backend.decode(other.token, verify=False).get(PREVIOUS) == row.jti]


def _cancel(rows):
    for row in rows:
        BlacklistedToken.objects.get_or_create(token=row)


def _row(token):
    """The stored entry for a token, locked: two tries with one token take turns."""
    return (OutstandingToken.objects.select_for_update()
            .filter(jti=token[api_settings.JTI_CLAIM]).order_by("pk").first())


class RenewableToken(RefreshToken):
    def check_blacklist(self):
        row = _row(self)
        replacements = _unused_replacements(row) if row else []
        if not replacements:
            super().check_blacklist()  # refuses it if it is cancelled
            return
        _cancel(replacements)  # the reply carrying these never arrived

    def set_jti(self):
        previous = self.payload.get(api_settings.JTI_CLAIM)
        super().set_jti()
        if previous:
            self.payload[PREVIOUS] = previous


class RenewalSerializer(TokenRefreshSerializer):
    token_class = RenewableToken

    @transaction.atomic
    def validate(self, attrs):
        try:
            return super().validate(attrs)
        except get_user_model().DoesNotExist:
            # A deleted account is a refusal, not a server fault the phone waits out.
            raise AuthenticationFailed(self.error_messages["no_active_account"], "no_active_account")


class _AnyToken(RefreshToken):
    """A genuine, unexpired token, cancelled or not."""

    def check_blacklist(self):
        pass


@transaction.atomic
def sign_out(raw):
    """Cancel this sign-in: the token given, and anything issued in its place.

    The phone may hand over a token it has already had replaced.
    """
    try:
        token = _AnyToken(raw)
    except TokenError:
        return  # expired or not ours: nothing to cancel
    _row(token)
    token.blacklist()
    _cancel(_unused_replacements(_row(token)))
