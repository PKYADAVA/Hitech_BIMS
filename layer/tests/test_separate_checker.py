"""A type can require that whoever created or submitted an entry is not the one who verifies or approves it."""
from django.contrib.auth.models import Group
from django.core.cache import cache
from django.core.exceptions import PermissionDenied
from django.test import TestCase
from django.urls import reverse

from layer import workflow
from layer.models import LayerWorkflowConfig, LayerWorkflowPermission, WorkflowDocument
from layer.tests.factories import make_receipt, make_world, plain_user, superuser
from user.models import GroupTabPermission

TYPE = "chick_receipt"


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.w = make_world()
        self.admin = superuser()
        group = Group.objects.create(name="Supervisors")
        GroupTabPermission.objects.create(group=group, tab_code="layer_chick_receipt_list", can_view=True,
                                          can_add=True, can_edit=True)
        LayerWorkflowPermission.objects.create(group=group, doc_type=TYPE, can_submit=True, can_verify=True,
                                               can_approve=True, can_post=True, can_cancel=True)
        self.maker, self.sender, self.other = (plain_user(n, [group]) for n in ("maker", "sender", "other"))

    def steps(self, verify=True, approve=False, separate=True):
        LayerWorkflowConfig.objects.update_or_create(
            doc_type=TYPE, defaults={"require_verify": verify, "require_approve": approve,
                                     "separate_checker": separate})

    def submitted(self, by=None, made_by=None):
        doc = make_receipt(self.w)
        doc.created_by = made_by or self.maker
        doc.save()
        return workflow.transition(doc, "submit", by or self.maker)


class Checking(Base):
    def test_it_starts_off_and_one_person_can_do_every_step(self):
        self.assertFalse(LayerWorkflowConfig.for_doc(TYPE).separate_checker)
        self.steps(approve=True, separate=False)
        doc = self.submitted()
        for step in ("verify", "approve", "post"):
            self.assertIn(step, workflow.available_actions(doc, self.maker))
            doc = workflow.transition(doc, step, self.maker)
        self.assertEqual(doc.status, WorkflowDocument.POSTED)

    def test_neither_the_creator_nor_the_submitter_may_verify(self):
        self.steps()
        doc = self.submitted(by=self.sender, made_by=self.maker)
        for user in (self.maker, self.sender):
            self.assertNotIn("verify", workflow.available_actions(doc, user), user)
            with self.assertRaisesMessage(PermissionDenied, "Another user must verify"):
                workflow.transition(doc, "verify", user)
        self.assertIn("verify", workflow.available_actions(doc, self.other))
        self.assertEqual(workflow.transition(doc, "verify", self.other).verified_by, self.other)

    def test_an_administrator_is_not_excused(self):
        self.steps()
        doc = self.submitted(by=self.admin, made_by=self.admin)
        self.assertNotIn("verify", workflow.available_actions(doc, self.admin))
        with self.assertRaises(PermissionDenied):
            workflow.transition(doc, "verify", self.admin)

    def test_approving_is_a_check_too_and_posting_is_not(self):
        self.steps(verify=False, approve=True)
        doc = self.submitted()
        with self.assertRaisesMessage(PermissionDenied, "Another user must approve"):
            workflow.transition(doc, "approve", self.maker)
        doc = workflow.transition(doc, "approve", self.other)
        self.assertIn("post", workflow.available_actions(doc, self.maker))
        self.assertEqual(workflow.transition(doc, "post", self.maker).status, WorkflowDocument.POSTED)

    def test_the_maker_cannot_skip_the_check_by_posting(self):
        self.steps()
        doc = self.submitted()
        self.assertNotIn("post", workflow.available_actions(doc, self.maker))
        from django.core.exceptions import ValidationError
        with self.assertRaises(ValidationError):
            workflow.transition(doc, "post", self.maker)

    def test_the_maker_can_still_take_it_back(self):
        self.steps()
        doc = self.submitted()
        self.assertIn("reject", workflow.available_actions(doc, self.maker))
        doc = workflow.transition(doc, "reject", self.maker, reason="wrong rate")
        self.assertEqual(doc.status, WorkflowDocument.DRAFT)
        again = workflow.transition(doc, "submit", self.other)          # now both of them have had it
        for user in (self.maker, self.other):
            self.assertNotIn("verify", workflow.available_actions(again, user), user)
        self.assertIn("verify", workflow.available_actions(again, self.sender))

    def test_the_note_is_for_the_one_who_would_otherwise_have_had_the_button(self):
        self.steps()
        doc = self.submitted()
        self.assertIn("Another user must verify this", workflow.checker_note(doc, self.maker))
        self.assertEqual(workflow.checker_note(doc, self.other), "")
        self.assertEqual(workflow.checker_note(doc, plain_user("nobody")), "")
        self.assertEqual(workflow.checker_note(workflow.transition(doc, "verify", self.other), self.maker), "")
        self.steps(separate=False)
        self.assertEqual(workflow.checker_note(self.submitted(), self.maker), "")


class Screens(Base):
    def test_the_web_page_says_why_and_refuses_a_forged_step(self):
        self.steps()
        doc = self.submitted()
        self.client.force_login(self.maker)
        page = self.client.get(reverse("layer_chick_receipt_detail", args=[doc.pk]))
        self.assertContains(page, "Another user must verify this: you created")
        self.assertNotContains(page, 'name="action" value="verify"')
        self.client.post(reverse("layer_chick_receipt_action", args=[doc.pk]), {"action": "verify"})
        self.assertEqual(type(doc).objects.get(pk=doc.pk).status, WorkflowDocument.SUBMITTED)
        self.client.force_login(self.other)
        page = self.client.get(reverse("layer_chick_receipt_detail", args=[doc.pk]))
        self.assertContains(page, 'name="action" value="verify"')
        self.assertNotContains(page, "this: you created or submitted it")

    def test_the_phone_says_why_in_the_record_and_refuses_the_step(self):
        self.steps()
        doc = self.submitted(by=self.admin, made_by=self.admin)
        self.client.force_login(self.admin)
        body = self.client.get(f"/api/v1/layer/docs/chick_receipt/{doc.pk}/").json()["data"]
        self.assertNotIn("verify", body["actions"])
        self.assertIn("Another user must verify this", dict(body["rows"])["Checking"])
        response = self.client.post(f"/api/v1/layer/docs/chick_receipt/{doc.pk}/action",
                                    data={"action": "verify"}, content_type="application/json")
        self.assertEqual(response.status_code, 403, response.content)

    def test_the_setting_needs_a_checking_step(self):
        self.client.force_login(self.admin)
        save = reverse("layer_workflow_settings_save")
        response = self.client.post(save, {"section": "steps", f"separate_{TYPE}": "on",
                                           "separate_daily_record": "on", "verify_daily_record": "on"}, follow=True)
        self.assertContains(response, "it was left off for")
        self.assertFalse(LayerWorkflowConfig.for_doc(TYPE).separate_checker)
        self.assertTrue(LayerWorkflowConfig.for_doc("daily_record").separate_checker)
        self.client.post(save, {"section": "steps", f"approve_{TYPE}": "on", f"separate_{TYPE}": "on"})
        self.assertTrue(LayerWorkflowConfig.for_doc(TYPE).separate_checker)
        page = self.client.get(reverse("layer_workflow_settings") + "?tab=steps")
        self.assertRegex(page.content.decode(), rf'name="separate_{TYPE}" id="s_{TYPE}"[^>]*? checked')
