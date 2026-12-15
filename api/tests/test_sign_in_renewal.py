"""A lost renewal reply must not sign anyone out; a real refusal still must."""
from django.contrib.auth.models import User
from django.core.cache import cache
from rest_framework.test import APITestCase
from rest_framework_simplejwt.token_blacklist.models import BlacklistedToken, OutstandingToken
from rest_framework_simplejwt.tokens import UntypedToken


class SignInRenewalTests(APITestCase):
    def setUp(self):
        self.user = User.objects.create_user(username="field", password="Str0ngPass!")
        tokens = self.post("login", {"username": "field", "password": "Str0ngPass!"}).json()["data"]
        self.access, self.first = tokens["access"], tokens["refresh"]

    def post(self, path, body):
        cache.clear()  # the sign-in rate limit is not what is being tested
        return self.client.post(f"/api/v1/auth/{path}", body)

    def renew(self, token):
        return self.post("refresh", {"refresh": token})

    def renewed(self, token):
        response = self.renew(token)
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()["data"]["refresh"]

    def refused(self, token):
        self.assertEqual(self.renew(token).status_code, 401)

    def logout(self, token):
        self.client.credentials(HTTP_AUTHORIZATION=f"Bearer {self.access}")
        self.assertEqual(self.post("logout", {"refresh": token}).status_code, 200)
        self.client.credentials()

    def test_a_lost_reply_can_be_asked_for_again(self):
        self.renewed(self.first)  # never reaches the phone
        second = self.renewed(self.first)
        self.renewed(second)

    def test_however_many_replies_are_lost(self):
        lost = [self.renewed(self.first) for _ in range(3)]
        got = self.renewed(self.first)
        for token in lost:
            self.refused(token)  # only the latest is ever good
        self.renewed(got)

    def test_a_lost_reply_later_in_the_chain(self):
        second = self.renewed(self.first)
        self.renewed(second)
        self.renewed(second)
        self.refused(self.first)

    def test_old_token_is_refused_once_its_replacement_is_used(self):
        second = self.renewed(self.first)
        self.renewed(second)
        self.refused(self.first)

    def test_nothing_is_accepted_after_logout(self):
        second = self.renewed(self.first)
        self.logout(second)
        self.refused(second)
        self.refused(self.first)

    def test_logout_without_any_renewal(self):
        self.logout(self.first)
        self.refused(self.first)

    def test_logout_with_the_replaced_token_cancels_the_replacement(self):
        second = self.renewed(self.first)
        self.logout(self.first)
        self.refused(second)
        self.refused(self.first)

    def test_cancelled_by_an_administrator(self):
        second = self.renewed(self.first)
        row = OutstandingToken.objects.get(jti=UntypedToken(second)["jti"])
        BlacklistedToken.objects.create(token=row)
        self.refused(second)
        self.refused(self.first)

    def test_a_switched_off_account_is_refused(self):
        second = self.renewed(self.first)
        User.objects.filter(pk=self.user.pk).update(is_active=False)
        self.refused(self.first)
        self.refused(second)

    def test_a_deleted_account_is_refused_not_a_server_fault(self):
        self.user.delete()
        self.refused(self.first)

    def test_a_made_up_token_is_refused(self):
        self.refused(self.first[:-3] + "abc")
        self.refused("not-a-token")

    def test_one_sign_in_is_not_affected_by_another(self):
        other = self.post("login", {"username": "field", "password": "Str0ngPass!"}).json()["data"]["refresh"]
        second = self.renewed(self.first)
        self.renewed(other)
        self.renewed(self.first)
        self.refused(second)
