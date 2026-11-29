"""Authorised users may edit or delete a production standard that is in use (Active or Retired).

Two keys, as for posted entries: the Production Standard tab's Edit/Delete right AND the "standard in use"
right on the Layer Settings page, which no group has until it is granted. Every change needs a reason, is all
or nothing, and keeps what the version said before. Drafts work as they always did.
"""
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from layer.models import (STANDARD_DOC, LayerBreed, LayerDocumentLog, LayerProductionStandard,
                          LayerProductionStandardLine, LayerWorkflowPermission)
from layer.services.standards import in_use_warnings, standard_for
from layer.tests.factories import plain_user, superuser
from user.models import GroupTabPermission

ROWS = "20,50,60,52,1500,100,1,16\n21,70,70,54,1550,105,1.2,16"
NEW_ROWS = "20,55,61,52,1500,101,1,16\n21,75,71,54,1550,106,1.2,16"


class Base(TestCase):
    def setUp(self):
        self.admin = superuser("boss_std")
        self.breed = LayerBreed.objects.create(name="Hy-Line Test")
        self.std = self.make(status="active")

    def make(self, status="draft", breed=None, hen_day="50"):
        std = LayerProductionStandard.objects.create(
            breed=breed or self.breed, name="Guide", status=status, effective_from=date(2026, 1, 1),
            activated_at=timezone.now() if status != "draft" else None)
        for week, hd in ((20, hen_day), (21, "70")):
            LayerProductionStandardLine.objects.create(standard=std, age_weeks=week, hen_day_pct=Decimal(hd))
        return std

    def person(self, name, *, tab=("view", "edit", "delete"), in_use=()):
        group = Group.objects.create(name=f"{name} group")
        GroupTabPermission.objects.create(group=group, tab_code="layer_standard_list",
                                          **{f"can_{a}": True for a in tab})
        if in_use:
            LayerWorkflowPermission.objects.create(group=group, doc_type=STANDARD_DOC,
                                                   **{f"can_{a}": True for a in in_use})
        user = plain_user(name, [group])
        self.client.force_login(user)
        return user

    def lines(self, std=None):
        return [(l.age_weeks, l.hen_day_pct) for l in (std or self.std).lines.all()]

    def save_rows(self, rows=NEW_ROWS, reason="Breeder revised the guide", std=None):
        body = {"rows": rows}
        if reason is not None:
            body["amend_reason"] = reason
        return self.client.post(reverse("layer_standard_lines", args=[(std or self.std).pk]), body, follow=True)

    def header(self, reason="Source corrected", **over):
        body = {"name": "Guide 2026 revised", "effective_from": "2026-01-01", "brooding_weeks": 6,
                "laying_start_week": 18, "transfer_age_weeks": 16, "min_uniformity_pct": "80",
                "weight_tolerance_pct": "10", "remarks": "", "amend_reason": reason}
        body.update(over)
        return self.client.post(reverse("layer_standard_edit", args=[self.std.pk]), body, follow=True)

    def delete(self, reason="Entered for the wrong breed", std=None):
        return self.client.post(reverse("layer_standard_delete", args=[(std or self.std).pk]), {"reason": reason}, follow=True)


class WhoMayTests(Base):
    def test_the_tab_rights_alone_are_not_enough(self):
        self.person("tab_only")
        before = self.lines()
        self.save_rows()
        self.header()
        self.delete()
        self.std.refresh_from_db()
        self.assertEqual((self.lines(), self.std.name), (before, "Guide"))
        self.assertFalse(LayerDocumentLog.objects.exists())
        html = self.client.get(reverse("layer_standard_list")).content.decode()
        for hidden in ('title="Edit details"', 'title="Delete"', 'title="Edit values"'):
            self.assertNotIn(hidden, html)

    def test_the_in_use_right_alone_is_not_enough_either(self):
        self.person("right_only", tab=("view",), in_use=("edit", "delete"))
        self.assertEqual(self.save_rows().status_code, 403)
        self.client.post(reverse("layer_standard_delete", args=[self.std.pk]), {"reason": "x"})
        self.assertTrue(LayerProductionStandard.objects.filter(pk=self.std.pk).exists())
        self.assertEqual(self.lines(), [(20, Decimal("50.00")), (21, Decimal("70.00"))])

    def test_with_both_keys_the_buttons_appear_for_a_version_in_use(self):
        self.person("both", in_use=("edit", "delete"))
        html = self.client.get(reverse("layer_standard_list")).content.decode()
        for shown in ('title="Edit details"', 'title="Delete"', 'title="Edit values"'):
            self.assertIn(shown, html)

    def test_edit_and_delete_are_granted_separately(self):
        self.person("editor_only", in_use=("edit",))
        self.save_rows()
        self.assertEqual(self.lines()[0][1], Decimal("55.00"))
        self.delete()
        self.assertTrue(LayerProductionStandard.objects.filter(pk=self.std.pk).exists())

    def test_an_administrator_always_may(self):
        self.client.force_login(self.admin)
        self.save_rows()
        self.assertEqual(self.lines()[0][1], Decimal("55.00"))

    def test_retired_versions_follow_the_same_rule(self):
        retired = self.make(status="retired")
        self.person("tab_only")
        self.save_rows(std=retired)
        self.assertEqual(self.lines(retired)[0][1], Decimal("50.00"))
        self.person("both", in_use=("edit", "delete"))
        self.save_rows(std=retired)
        self.assertEqual(self.lines(retired)[0][1], Decimal("55.00"))


class EditingTests(Base):
    def setUp(self):
        super().setUp()
        self.user = self.person("editor", in_use=("edit", "delete"))

    def test_the_pages_warn_before_anything_is_changed(self):
        for url in ("layer_standard_lines", "layer_standard_edit"):
            with self.subTest(page=url):
                html = self.client.get(reverse(url, args=[self.std.pk])).content.decode()
                self.assertIn("is in use", html)
                self.assertIn("past dates", html)
                self.assertIn('name="amend_reason"', html)
                self.assertIn("return confirm(", html)

    def test_rows_are_changed_the_version_stays_in_force_and_the_old_figures_are_kept(self):
        self.save_rows()
        self.std.refresh_from_db()
        self.assertEqual(self.std.status, "active")
        self.assertEqual(self.lines(), [(20, Decimal("55.00")), (21, Decimal("75.00"))])
        log = LayerDocumentLog.objects.get()
        self.assertEqual((log.doc_type, log.doc_id, log.action, log.user, log.reason, log.status_before),
                         (STANDARD_DOC, self.std.pk, "edited", self.user, "Breeder revised the guide", "active"))
        before, after = log.detail.split("AFTER")
        self.assertIn("20,50", before)
        self.assertIn("20,55", after)

    def test_reports_read_the_new_figures_for_the_dates_the_version_covers(self):
        self.save_rows()
        line = standard_for(self.breed, date(2026, 3, 1)).lines.get(age_weeks=20)
        self.assertEqual(line.hen_day_pct, Decimal("55.00"))

    def test_the_header_can_be_changed_too_and_is_logged(self):
        self.header()
        self.std.refresh_from_db()
        self.assertEqual((self.std.name, self.std.status), ("Guide 2026 revised", "active"))
        self.assertIn("Guide 2026 revised", LayerDocumentLog.objects.get().detail)

    def test_a_reason_is_required_and_nothing_changes_without_one(self):
        for reason in ("", "   ", None):
            with self.subTest(reason=reason):
                resp = self.save_rows(reason=reason)
                self.assertContains(resp, "reason")
        self.header(reason="")
        self.std.refresh_from_db()
        self.assertEqual((self.lines()[0][1], self.std.name), (Decimal("50.00"), "Guide"))
        self.assertFalse(LayerDocumentLog.objects.exists())

    def test_one_bad_row_changes_nothing(self):
        self.save_rows(rows="20,55\n21,500")
        self.assertEqual(self.lines(), [(20, Decimal("50.00")), (21, Decimal("70.00"))])
        self.assertFalse(LayerDocumentLog.objects.exists())

    def test_saving_with_no_change_logs_nothing(self):
        resp = self.save_rows(rows="20,50\n21,70")
        self.assertContains(resp, "Nothing was changed")
        self.assertFalse(LayerDocumentLog.objects.exists())

    def test_the_history_is_shown(self):
        self.save_rows()
        for url, args in (("layer_standard_list", []), ("layer_standard_lines", [self.std.pk])):
            self.assertContains(self.client.get(reverse(url, args=args)), "Breeder revised the guide")


class DeletingTests(Base):
    def setUp(self):
        super().setUp()
        self.user = self.person("deleter", in_use=("edit", "delete"))

    def test_deleting_needs_a_reason_and_keeps_what_the_version_said(self):
        self.delete(reason="  ")
        self.assertTrue(LayerProductionStandard.objects.filter(pk=self.std.pk).exists())
        pk, label = self.std.pk, str(self.std)
        self.delete()
        self.assertFalse(LayerProductionStandard.objects.filter(pk=pk).exists())
        self.assertFalse(LayerProductionStandardLine.objects.filter(standard_id=pk).exists())
        log = LayerDocumentLog.objects.get()
        self.assertEqual((log.action, log.doc_id, log.doc_no, log.user), ("deleted", pk, label, self.user))
        self.assertIn("20,50", log.detail)
        self.assertContains(self.client.get(reverse("layer_standard_list")), label)    # still in the history

    def test_deleting_the_active_one_does_not_bring_a_retired_one_back(self):
        retired = self.make(status="retired")
        self.delete()
        retired.refresh_from_db()
        self.assertEqual(retired.status, "retired")

    def test_the_warning_says_what_will_happen(self):
        only = " ".join(in_use_warnings(self.std, "delete"))
        self.assertIn("No other version is switched back to Active", only)
        self.assertIn("no other version, so its comparisons", only)
        self.make(status="retired")
        self.assertIn("compared with another version", " ".join(in_use_warnings(self.std, "delete")))
        html = self.client.get(reverse("layer_standard_list")).content.decode()
        self.assertIn("WARNING: deleting a standard that is in use", html)

    def test_a_new_version_asks_for_confirmation(self):
        self.client.force_login(self.admin)
        self.assertContains(self.client.get(reverse("layer_standard_list")), "into a new draft?")


class RegisterPageTests(Base):
    def setUp(self):
        super().setUp()
        self.client.force_login(self.admin)

    def page(self, **query):
        return self.client.get(reverse("layer_standard_list"), query)

    def test_status_filters_the_rows_while_the_cards_count_everything(self):
        draft = self.make()
        shown = self.page(status="draft")
        self.assertEqual([s.pk for s in shown.context["page_obj"]], [draft.pk])
        kpis = shown.context["kpis"]
        self.assertEqual((kpis["active"], kpis["draft"], kpis["retired"]), (1, 1, 0))
        self.assertEqual(len(self.page(status="nonsense").context["page_obj"]), 2)

    def test_it_names_the_active_breeds_that_have_nothing_in_force(self):
        LayerBreed.objects.create(name="Only A Draft")
        self.make(breed=LayerBreed.objects.get(name="Only A Draft"))
        LayerBreed.objects.create(name="No Standard At All")
        LayerBreed.objects.create(name="Switched Off", is_active=False)
        page = self.page()
        self.assertEqual(sorted(page.context["kpis"]["uncovered"]), ["No Standard At All", "Only A Draft"])
        self.assertContains(page, "A flock of such a breed has nothing to be compared with.")

    def test_a_breed_with_an_active_standard_is_not_warned_about(self):
        self.assertEqual(self.page().context["kpis"]["uncovered"], [])
        self.assertNotContains(self.page(), "has nothing to be compared with")

    def test_the_ages_covered_are_shown(self):
        LayerProductionStandard.objects.create(breed=self.breed, name="Empty")
        page = self.page()
        self.assertContains(page, "20 to 21")
        self.assertContains(page, "(2 rows)")
        self.assertContains(page, "No values yet")


class DraftsAreUnchangedTests(Base):
    def test_a_draft_needs_no_reason_and_no_second_right_and_leaves_no_log(self):
        draft = self.make(status="draft")
        self.person("tab_only")
        self.save_rows(std=draft, reason=None)
        self.assertEqual(self.lines(draft)[0][1], Decimal("55.00"))
        self.delete(reason="", std=draft)
        self.assertFalse(LayerProductionStandard.objects.filter(pk=draft.pk).exists())
        self.assertFalse(LayerDocumentLog.objects.exists())


class SettingsPageTests(Base):
    def test_the_right_is_offered_with_only_edit_and_delete_and_is_off_by_default(self):
        group = Group.objects.create(name="Layer supervisors")
        self.client.force_login(self.admin)
        html = self.client.get(reverse("layer_workflow_settings") + f"?group={group.pk}").content.decode()
        self.assertIn("Edit a standard in use", html)
        self.assertIn(f'name="wf_{STANDARD_DOC}_edit"', html)
        self.assertIn(f'name="wf_{STANDARD_DOC}_delete"', html)
        self.assertNotIn(f'name="wf_{STANDARD_DOC}_post"', html)
        self.assertFalse(LayerWorkflowPermission.objects.filter(group=group).exists())

    def test_ticking_it_grants_it(self):
        group = Group.objects.create(name="Layer supervisors")
        self.client.force_login(self.admin)
        self.client.post(reverse("layer_workflow_settings_save"),
                         {"section": "access", "group": group.pk, f"wf_{STANDARD_DOC}_edit": "on"})
        row = LayerWorkflowPermission.objects.get(group=group, doc_type=STANDARD_DOC)
        self.assertEqual((row.can_edit, row.can_delete), (True, False))


class PhoneTests(Base):
    BASE = "/api/v1/layer/masters/standard"

    def body(self, **over):
        body = {"breed": self.breed.pk, "name": "Guide", "effective_from": "2026-01-01", "brooding_weeks": 6,
                "laying_start_week": 18, "transfer_age_weeks": 16, "min_uniformity_pct": "80",
                "weight_tolerance_pct": "10", "rows": NEW_ROWS}
        body.update(over)
        return body

    def put(self, body):
        return self.client.put(f"{self.BASE}/{self.std.pk}/", body, content_type="application/json")

    def test_the_phone_is_told_to_warn_and_ask_for_a_reason(self):
        self.person("phone", in_use=("edit", "delete"))
        d = self.client.get(f"{self.BASE}/{self.std.pk}/").json()["data"]
        self.assertEqual((d["can_edit"], d["can_remove"], d["needs_reason"]), (True, True, True))
        self.assertIn("past dates", d["note"])
        self.assertIn("No other version", d["delete_note"])

    def test_the_phone_follows_the_same_rules_as_the_web(self):
        self.person("phone", in_use=("edit", "delete"))
        self.assertEqual(self.put(self.body()).status_code, 400)                      # no reason
        self.assertEqual(self.lines()[0][1], Decimal("50.00"))
        resp = self.put(self.body(amend_reason="From the phone"))
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(self.lines()[0][1], Decimal("55.00"))
        self.assertEqual(LayerDocumentLog.objects.get().reason, "From the phone")
        self.assertEqual(self.client.delete(f"{self.BASE}/{self.std.pk}/").status_code, 400)
        self.assertEqual(self.client.delete(f"{self.BASE}/{self.std.pk}/?reason=Wrong breed").status_code, 200)
        self.assertEqual(LayerDocumentLog.objects.filter(action="deleted").count(), 1)

    def test_the_phone_refuses_without_the_second_right(self):
        self.person("phone_tab_only")
        self.assertEqual(self.put(self.body(amend_reason="x")).status_code, 403)
        self.assertEqual(self.client.delete(f"{self.BASE}/{self.std.pk}/?reason=x").status_code, 403)
        self.assertTrue(LayerProductionStandard.objects.filter(pk=self.std.pk).exists())
