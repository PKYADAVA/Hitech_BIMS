"""The phone asks for an entry form's figures as the form is filled in, from the same code the website's page uses."""
from layer.tests.test_api import BASE, ApiBase, jpost
from layer.views import CONTEXT_BUILDERS


class PhoneContextTests(ApiBase):
    def ask(self, key="daily_record", body=None, client=None):
        body = {"date": "2026-03-10", "flock": self.w["flock"].pk, "shed": self.w["shed_a"].pk,
                "mortality": 3, "culls": 1} if body is None else body
        return jpost(client or self.client, f"{BASE}/docs/{key}/context", body)

    def test_a_form_with_figures_gets_them_as_title_items_and_notes(self):
        context = self.data(self.ask())["context"]
        self.assertTrue(context["title"])
        self.assertTrue(context["items"])
        self.assertTrue(all(len(item) == 3 for item in context["items"]))        # label, value, is a problem
        self.assertIsInstance(context["notes"], list)

    def test_it_is_the_same_answer_the_website_gives(self):
        from django.urls import reverse
        body = {"date": "2026-03-10", "flock": self.w["flock"].pk, "shed": self.w["shed_a"].pk, "mortality": 3,
                "culls": 1}
        web = self.client.post(reverse("layer_narration_preview", args=["daily_record"]), body).json()["context"]
        self.assertEqual(self.data(self.ask(body=body))["context"], web)

    def test_a_half_filled_form_answers_nothing_rather_than_failing(self):
        self.assertIsNone(self.data(self.ask(body={"date": "2026-03-10"}))["context"])

    def test_the_manifest_says_which_forms_can_show_figures(self):
        items = {i["key"]: i for s in self.data(self.client.get(f"{BASE}/manifest"))["sections"] for i in s["items"]}
        for key in CONTEXT_BUILDERS:
            with self.subTest(form=key):
                self.assertTrue(items[key]["context"])
        self.assertFalse(items["egg_sale"]["context"])

    def test_a_form_with_no_figures_is_not_found_for_someone_with_rights(self):
        self.assertEqual(self.ask("egg_sale").status_code, 404)

    def test_someone_without_the_screen_is_refused(self):
        from django.contrib.auth import get_user_model
        from django.contrib.auth.models import Group
        from rest_framework.test import APIClient
        from user.models import GroupAccessProfile
        group = Group.objects.create(name="Nobody")
        GroupAccessProfile.objects.create(group=group)
        user = get_user_model().objects.create_user("stranger", password="pw")
        user.groups.add(group)
        client = APIClient()
        client.force_authenticate(user)
        for key in ("daily_record", "egg_sale", "nothing"):
            with self.subTest(key=key):
                self.assertEqual(self.ask(key, client=client).status_code, 403)

    def test_a_correction_asks_about_its_own_record(self):
        record = self.make_record()
        body = {"date": "2026-03-10", "flock": self.w["flock"].pk, "shed": self.w["shed_a"].pk, "mortality": 4,
                "culls": 2}
        reply = jpost(self.client, f"{BASE}/docs/daily_record/context?pk={record.pk}", body)
        self.assertEqual(reply.status_code, 200)
        self.assertTrue(self.data(reply)["context"]["items"])
