"""A phone user with no Layer rights is refused on every Layer write address, even one that names something that
does not exist: the answer must not tell them which documents, masters or ids exist. Someone who does have Layer
rights still gets a plain 404 for a name that is not there."""
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from rest_framework.test import APIClient

from layer.tests.test_api import BASE, ApiBase
from user.models import GroupAccessProfile


class NoRightsTests(ApiBase):
    def stranger(self):
        group = Group.objects.create(name="Nobody")
        GroupAccessProfile.objects.create(group=group)                    # set up, nothing ticked
        user = get_user_model().objects.create_user("stranger", password="pw")
        user.groups.add(group)
        client = APIClient()
        client.force_authenticate(user)
        return client

    def test_unknown_names_are_refused_not_reported_missing(self):
        client = self.stranger()
        for method, path in (("post", "docs/nothing/"), ("put", "docs/nothing/1/"), ("delete", "docs/nothing/1/"),
                             ("post", "docs/nothing/1/action"), ("post", "masters/nothing/"),
                             ("put", "masters/nothing/1/"), ("post", "masters/nothing/1/action"),
                             ("post", "nothing/nothing/batch"), ("post", "nothing/nothing/1/attachments"),
                             ("delete", "nothing/nothing/1/attachments")):
            with self.subTest(method=method, path=path):
                reply = getattr(client, method)(f"{BASE}/{path}", {}, format="json")
                self.assertEqual(reply.status_code, 403, reply.content[:200])

    def test_someone_with_rights_still_gets_a_plain_not_found(self):
        self.assertEqual(self.client.post(f"{BASE}/docs/nothing/", {}, format="json").status_code, 404)
        self.assertEqual(self.client.put(f"{BASE}/masters/nothing/1/", {}, format="json").status_code, 404)
