"""The Layer phone API: server-described screens, same rules as the web.

The point of the design is that the phone holds no copy of Layer's screens, so the first group
of tests pins down that the description is generated from the web forms and registry (a field or
document added there appears without anyone touching the app), and the rest check that saving,
workflow, scoping and permissions are the web's own.
"""
import json
from datetime import date

from django.contrib.auth.models import Group
from django.core.cache import cache
from django.test import TestCase

from layer import api as layer_api
from layer.models import (LayerBirdLedger, LayerBranchAccess, LayerDailyRecord, LayerDocumentLog,
                          LayerWorkflowPermission, WorkflowDocument)
from layer.tests.factories import housed_world, make_branch, phone_login, plain_user, post
from user.models import GroupMobileAccess, GroupMobileTabPermission, GroupTabPermission

BASE = "/api/v1/layer"
RECORD = {"date": "2026-03-10", "mortality": 5, "culls": 2}


def jpost(client, url, body, method="post"):
    return getattr(client, method)(url, data=json.dumps(body), content_type="application/json")


class ApiBase(TestCase):
    def setUp(self):
        cache.clear()
        self.w = housed_world(feed_kg=2000)
        self.admin = self.w["admin"]
        self.client.force_login(self.admin)

    def record_body(self, **over):
        body = {**RECORD, "flock": self.w["flock"].pk, "shed": self.w["shed_a"].pk}
        body.update(over)
        return body

    def make_record(self, **over):
        return LayerDailyRecord.objects.create(
            date=date(2026, 3, 10), flock=self.w["flock"], shed=self.w["shed_a"], mortality=8, culls=2, **over)

    def data(self, response):
        self.assertTrue(response.json()["success"], response.content)
        return response.json()["data"]


class ManifestTests(ApiBase):
    def manifest(self):
        return self.data(self.client.get(f"{BASE}/manifest"))

    def items(self):
        return {i["key"]: i for s in self.manifest()["sections"] for i in s["items"]}

    def test_every_document_in_the_web_registry_is_described(self):
        from layer.views import DOCS
        items = self.items()
        for key in DOCS:
            with self.subTest(doc=key):
                self.assertIn(key, items)
                self.assertEqual(items[key]["kind"], "doc")

    def test_a_form_field_added_on_the_web_appears_with_no_app_change(self):
        from layer.views import DOCS
        for key, cfg in DOCS.items():
            with self.subTest(doc=key):
                names = [f["name"] for f in self.items()[key]["fields"]]
                self.assertEqual(names, list(cfg["form"](user=self.admin).fields))

    def test_every_field_uses_a_type_the_app_can_draw(self):
        for key, item in self.items().items():
            for f in item.get("fields", []):
                with self.subTest(doc=key, field=f["name"]):
                    self.assertIn(f["type"], layer_api.FIELD_TYPES)

    def test_a_field_is_described_with_its_label_requirement_and_limits(self):
        fields = {f["name"]: f for f in self.items()["daily_record"]["fields"]}
        self.assertEqual(fields["mortality"]["type"], "number")
        self.assertTrue(fields["mortality"]["required"])
        self.assertEqual(fields["date"]["type"], "date")
        self.assertEqual(fields["remarks"]["type"], "textarea")
        self.assertEqual(fields["flock"]["type"], "select")
        self.assertEqual(fields["flock"]["options_url"], "layer/docs/daily_record/options/flock")

    def test_a_shed_is_narrowed_by_the_chosen_flock(self):
        fields = {f["name"]: f for f in self.items()["daily_record"]["fields"]}
        self.assertEqual(fields["shed"]["narrow"],
                         {"field": "flock", "match": "farm", "from": "refs", "list": "farms"})
        self.assertNotIn("narrow", fields["flock"])

    def test_choices_with_a_fixed_list_carry_them_inline(self):
        fields = {f["name"]: f for f in self.items()["placement"]["fields"]}
        self.assertTrue(fields["kind"]["options"])
        self.assertTrue(all({"value", "label"} <= set(o) for o in fields["kind"]["options"]))

    def test_the_hub_chrome_comes_from_the_server_too(self):
        m = self.manifest()
        self.assertTrue(m["tagline"])
        self.assertEqual(m["primary"], {"key": "daily_record", "label": "New Entry"})
        self.assertEqual(m["shortcut"]["key"], "daily_record")
        self.assertEqual(m["everyday"], ["daily_record", "egg_collection"])
        for key, item in self.items().items():
            with self.subTest(item=key):
                self.assertTrue(item["app_icon"])

    def test_the_header_button_is_hidden_from_someone_who_cannot_add(self):
        group = Group.objects.create(name="Viewers")
        user = plain_user("viewer", [group])
        GroupTabPermission.objects.create(group=group, tab_code="layer_daily_record_list", can_view=True)
        self.client.force_login(user)
        self.assertIsNone(self.manifest()["primary"])
        self.assertEqual(self.manifest()["shortcut"]["key"], "daily_record")
        self.assertEqual(self.manifest()["everyday"], [])

    def test_every_section_has_an_icon_for_the_side_list(self):
        for section in self.manifest()["sections"]:
            with self.subTest(section=section["label"]):
                self.assertTrue(section["app_icon"])

    def test_no_two_tiles_of_a_section_share_an_icon(self):
        for section in self.manifest()["sections"]:
            icons = [item["app_icon"] for item in section["items"]]
            with self.subTest(section=section["label"]):
                self.assertEqual(sorted(icons), sorted(set(icons)))

    def test_the_workflow_statuses_come_from_the_server(self):
        self.assertEqual(dict(self.manifest()["statuses"]), dict(WorkflowDocument.STATUSES))

    def test_reports_and_masters_are_listed_too(self):
        items = self.items()
        self.assertEqual(items["flock"]["kind"], "master")
        self.assertEqual(items["layer_egg_production_report"]["kind"], "report")

    def test_the_version_is_stable_and_an_app_that_has_it_is_told_nothing_changed(self):
        first = self.manifest()
        self.assertEqual(self.manifest()["version"], first["version"])
        again = self.data(self.client.get(f"{BASE}/manifest?have={first['version']}"))
        self.assertTrue(again["unchanged"])
        self.assertNotIn("sections", again)

    def test_the_version_changes_when_a_label_changes(self):
        from layer import forms
        before = self.manifest()["version"]
        original = forms.FIELD_LABELS.get("mortality")
        forms.FIELD_LABELS["mortality"] = "Birds found dead"
        try:
            self.assertNotEqual(self.manifest()["version"], before)
        finally:
            if original is None:
                forms.FIELD_LABELS.pop("mortality")
            else:
                forms.FIELD_LABELS["mortality"] = original

    def test_login_is_required(self):
        self.client.logout()
        self.assertIn(self.client.get(f"{BASE}/manifest").status_code, (401, 403))


class PermissionTests(ApiBase):
    def setUp(self):
        super().setUp()
        self.group = Group.objects.create(name="Layer Clerks")
        self.clerk = plain_user("api_clerk", [self.group])
        GroupTabPermission.objects.create(group=self.group, tab_code="layer_daily_record_list", can_view=True)
        phone_login(self.client, self.clerk)

    def items(self):
        body = self.data(self.client.get(f"{BASE}/manifest"))
        return {i["key"]: i for s in body["sections"] for i in s["items"]}

    def test_the_menu_follows_the_web_matrix(self):
        self.assertEqual(set(self.items()), {"daily_record"})

    def test_a_view_only_group_gets_no_add_edit_delete(self):
        self.assertEqual(self.items()["daily_record"]["actions"], {"add": False, "edit": False, "delete": False})

    def test_a_screen_without_rights_is_closed_not_just_hidden(self):
        self.assertEqual(self.client.get(f"{BASE}/docs/feed_consumption/").status_code, 403)
        self.assertEqual(self.client.get(f"{BASE}/reports/layer_flock_register_report/").status_code, 403)
        self.assertEqual(self.client.get(f"{BASE}/masters/flock/").status_code, 403)

    def test_view_rights_do_not_allow_creating(self):
        resp = jpost(self.client, f"{BASE}/docs/daily_record/", self.record_body())
        self.assertEqual(resp.status_code, 403)
        self.assertFalse(LayerDailyRecord.objects.exists())

    def test_add_right_allows_creating_a_draft(self):
        GroupTabPermission.objects.filter(group=self.group).update(can_add=True)
        resp = jpost(self.client, f"{BASE}/docs/daily_record/", self.record_body())
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(self.data(resp)["status"], "draft")

    def test_the_mobile_access_switch_closes_layer_on_the_phone(self):
        GroupTabPermission.objects.filter(group=self.group).update(can_add=True)
        # The group is configured for the phone, with Broiler only: Layer is off.
        GroupMobileAccess.objects.create(group=self.group, module_key="broiler", enabled=True, position=0)
        cache.clear()
        self.assertEqual(self.client.get(f"{BASE}/docs/daily_record/").status_code, 403)
        self.assertEqual(self.items(), {})
        # Switching Layer on gives it back; the web matrix still decides what is inside.
        GroupMobileAccess.objects.create(group=self.group, module_key="layer", enabled=True, position=1)
        cache.clear()
        self.assertEqual(self.client.get(f"{BASE}/docs/daily_record/").status_code, 200)

    def test_a_screen_row_on_the_mobile_access_page_narrows_that_layer_screen(self):
        GroupTabPermission.objects.filter(group=self.group).update(can_add=True, can_edit=True)
        GroupMobileTabPermission.objects.create(group=self.group, tab_code="layer_daily_record_list",
                                                can_view=True, can_add=False, can_edit=True, can_delete=False)
        cache.clear()
        self.assertEqual(self.items()["daily_record"]["actions"], {"add": False, "edit": True, "delete": False})
        self.assertEqual(self.client.get(f"{BASE}/docs/daily_record/").status_code, 200)
        self.assertEqual(jpost(self.client, f"{BASE}/docs/daily_record/", self.record_body()).status_code, 403)
        self.assertFalse(LayerDailyRecord.objects.exists())
        # Untick View and the screen is gone from the menu and closed on the server.
        GroupMobileTabPermission.objects.filter(group=self.group).update(can_view=False)
        cache.clear()
        self.assertEqual(self.items(), {})
        self.assertEqual(self.client.get(f"{BASE}/docs/daily_record/").status_code, 403)

    def test_a_group_saved_before_layer_had_rows_keeps_its_layer_screens(self):
        GroupTabPermission.objects.filter(group=self.group).update(can_add=True)
        # Configured for the phone, but only a Broiler screen has a row: Layer was never offered to it.
        GroupMobileTabPermission.objects.create(group=self.group, tab_code="daily_entry_list", can_view=True)
        cache.clear()
        self.assertEqual(self.items()["daily_record"]["actions"]["add"], True)
        self.assertEqual(self.client.get(f"{BASE}/docs/daily_record/").status_code, 200)

    def test_branch_scope_hides_documents_of_other_units(self):
        GroupTabPermission.objects.filter(group=self.group).update(can_add=True, can_edit=True)
        rec = self.make_record()
        other = make_branch()
        access = LayerBranchAccess.objects.create(group=self.group)
        access.branches.add(other)
        self.assertEqual(self.client.get(f"{BASE}/docs/daily_record/{rec.pk}/").status_code, 404)
        self.assertEqual(self.client.get(f"{BASE}/docs/daily_record/").json()["data"], [])


class DocumentTests(ApiBase):
    def test_the_register_lists_documents_with_cells_and_paging_meta(self):
        rec = self.make_record()
        resp = self.client.get(f"{BASE}/docs/daily_record/")
        body = resp.json()
        self.assertTrue(body["success"])
        row = body["data"][0]
        self.assertEqual((row["id"], row["number"], row["status"]), (rec.pk, rec.record_no, "draft"))
        self.assertEqual(len(row["cells"]), 7)
        self.assertEqual(body["meta"]["pagination"]["total"], 1)

    def test_the_register_filters_like_the_web(self):
        draft = self.make_record()
        posted = post(LayerDailyRecord.objects.create(
            date=date(2026, 3, 11), flock=self.w["flock"], shed=self.w["shed_a"], mortality=1, culls=0), self.admin)
        ids = lambda q: {r["id"] for r in self.client.get(f"{BASE}/docs/daily_record/{q}").json()["data"]}
        self.assertEqual(ids(""), {draft.pk, posted.pk})
        self.assertEqual(ids("?status=posted"), {posted.pk})
        self.assertEqual(ids("?from=2026-03-11"), {posted.pk})
        self.assertEqual(ids(f"?q={draft.record_no}"), {draft.pk})

    def test_the_detail_carries_values_actions_and_what_may_be_done(self):
        rec = self.make_record()
        d = self.data(self.client.get(f"{BASE}/docs/daily_record/{rec.pk}/"))
        self.assertEqual(d["values"]["mortality"], 8)
        self.assertEqual(d["values"]["flock"], self.w["flock"].pk)
        self.assertIn(self.w["flock"].name, dict(d["rows"])["Flock"])    # in the summary, and only there
        self.assertEqual(d["display"], {})
        self.assertIn("submit", d["actions"])
        self.assertTrue(d["can_edit"])
        self.assertFalse(d["can_amend"])

    def test_create_as_draft_then_post_by_action(self):
        d = self.data(jpost(self.client, f"{BASE}/docs/daily_record/", self.record_body()))
        self.assertEqual(d["status"], "draft")
        self.assertEqual(self.w["flock"].live_birds(), 6000)
        pk = d["id"]
        self.assertEqual(self.data(jpost(self.client, f"{BASE}/docs/daily_record/{pk}/action", {"action": "submit"}))["status"], "submitted")
        done = self.data(jpost(self.client, f"{BASE}/docs/daily_record/{pk}/action", {"action": "post"}))
        self.assertEqual(done["status"], "posted")
        self.assertEqual(self.w["flock"].live_birds(), 6000 - 7)

    def test_create_and_post_in_one_step(self):
        resp = jpost(self.client, f"{BASE}/docs/daily_record/", {**self.record_body(), "then": "post"})
        self.assertEqual(resp.status_code, 201, resp.content)
        d = self.data(resp)
        self.assertEqual((d["status"], d["warnings"]), ("posted", []))
        self.assertEqual(self.w["flock"].live_birds(), 6000 - 7)

    def test_a_document_that_will_not_post_is_returned_to_draft_with_the_reason(self):
        resp = jpost(self.client, f"{BASE}/docs/daily_record/",
                     {**self.record_body(mortality=9000), "then": "post"})
        d = self.data(resp) if resp.status_code < 400 else None
        if d is not None:
            self.assertEqual(d["status"], "draft")
            self.assertTrue(d["warnings"])
        self.assertEqual(self.w["flock"].live_birds(), 6000)

    def test_invalid_input_is_refused_field_by_field_and_saves_nothing(self):
        resp = jpost(self.client, f"{BASE}/docs/daily_record/", {"date": "2026-03-10"})
        self.assertEqual(resp.status_code, 400)
        err = resp.json()["error"]
        self.assertEqual(err["code"], "validation_error")
        self.assertIn("flock", err["fields"])
        self.assertIn("mortality", err["fields"])
        self.assertFalse(LayerDailyRecord.objects.exists())

    def test_a_draft_can_be_changed(self):
        rec = self.make_record()
        resp = jpost(self.client, f"{BASE}/docs/daily_record/{rec.pk}/", self.record_body(mortality=3), "put")
        self.assertEqual(resp.status_code, 200, resp.content)
        rec.refresh_from_db()
        self.assertEqual(rec.mortality, 3)

    def test_a_posted_document_is_corrected_with_a_reason_and_logged(self):
        rec = post(self.make_record(), self.admin)
        self.assertEqual(self.w["flock"].live_birds(), 6000 - 10)
        # No reason: refused and nothing changes.
        resp = jpost(self.client, f"{BASE}/docs/daily_record/{rec.pk}/", self.record_body(mortality=3), "put")
        self.assertEqual(resp.status_code, 400)
        rec.refresh_from_db()
        self.assertEqual(rec.mortality, 8)
        resp = jpost(self.client, f"{BASE}/docs/daily_record/{rec.pk}/",
                     {**self.record_body(mortality=3), "amend_reason": "Miscounted"}, "put")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertTrue(self.data(resp)["changed"])
        rec.refresh_from_db()
        self.assertEqual((rec.status, rec.mortality), (WorkflowDocument.POSTED, 3))
        self.assertEqual(self.w["flock"].live_birds(), 6000 - 5)
        self.assertEqual(LayerDocumentLog.objects.get().reason, "Miscounted")

    def test_correcting_without_the_workflow_right_is_refused(self):
        rec = post(self.make_record(), self.admin)
        group = Group.objects.create(name="Editors")
        user = plain_user("editor", [group])
        GroupTabPermission.objects.create(group=group, tab_code="layer_daily_record_list", can_view=True, can_edit=True)
        self.client.force_login(user)
        resp = jpost(self.client, f"{BASE}/docs/daily_record/{rec.pk}/",
                     {**self.record_body(mortality=3), "amend_reason": "x"}, "put")
        self.assertEqual(resp.status_code, 403)
        rec.refresh_from_db()
        self.assertEqual(rec.mortality, 8)
        # Granting the workflow right (closed by default) opens it.
        LayerWorkflowPermission.objects.create(group=group, doc_type="daily_record", can_edit=True)
        resp = jpost(self.client, f"{BASE}/docs/daily_record/{rec.pk}/",
                     {**self.record_body(mortality=3), "amend_reason": "Miscounted"}, "put")
        self.assertEqual(resp.status_code, 200, resp.content)

    def test_deleting_a_draft(self):
        rec = self.make_record()
        resp = self.client.delete(f"{BASE}/docs/daily_record/{rec.pk}/")
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(LayerDailyRecord.objects.filter(pk=rec.pk).exists())

    def test_deleting_a_posted_document_needs_a_reason_and_reverses_it(self):
        rec = post(self.make_record(), self.admin)
        resp = self.client.delete(f"{BASE}/docs/daily_record/{rec.pk}/")
        self.assertEqual(resp.status_code, 400)
        self.assertTrue(LayerDailyRecord.objects.filter(pk=rec.pk).exists())
        resp = self.client.delete(f"{BASE}/docs/daily_record/{rec.pk}/?reason=Entered twice")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertFalse(LayerDailyRecord.objects.filter(pk=rec.pk).exists())
        self.assertEqual(self.w["flock"].live_birds(), 6000)
        self.assertTrue(LayerBirdLedger.objects.filter(flock=self.w["flock"], is_reversal=True).exists())

    def test_an_unknown_action_or_document_is_refused(self):
        rec = self.make_record()
        self.assertEqual(jpost(self.client, f"{BASE}/docs/daily_record/{rec.pk}/action", {"action": "fly"}).status_code, 400)
        self.assertEqual(self.client.get(f"{BASE}/docs/no_such_doc/").status_code, 404)
        self.assertEqual(self.client.get(f"{BASE}/docs/daily_record/999999/").status_code, 404)


class LookupTests(ApiBase):
    def test_options_list_the_users_choices_with_the_links_the_app_narrows_by(self):
        opts = self.data(self.client.get(f"{BASE}/docs/daily_record/options/shed"))
        by_id = {o["value"]: o for o in opts}
        self.assertEqual(by_id[self.w["shed_a"].pk]["refs"]["farm"], self.w["farm"].pk)

    def test_options_can_be_searched_and_resolved_by_id(self):
        other = housed_world()
        opts = self.data(self.client.get(f"{BASE}/docs/daily_record/options/flock?ids={self.w['flock'].pk}"))
        self.assertEqual([o["value"] for o in opts], [self.w["flock"].pk])
        found = self.data(self.client.get(f"{BASE}/docs/daily_record/options/flock?q={other['flock'].name}"))
        self.assertEqual([o["value"] for o in found], [other["flock"].pk])

    def test_options_for_a_field_that_is_not_a_picker_are_refused(self):
        self.assertEqual(self.client.get(f"{BASE}/docs/daily_record/options/mortality").status_code, 404)
        self.assertEqual(self.client.get(f"{BASE}/nonsense/daily_record/options/flock").status_code, 404)

    def test_options_are_limited_to_the_users_units(self):
        other = housed_world()
        group = Group.objects.create(name="Scoped")
        user = plain_user("scoped", [group])
        GroupTabPermission.objects.create(group=group, tab_code="layer_daily_record_list", can_view=True)
        LayerBranchAccess.objects.create(group=group).branches.add(other["branch"])
        self.client.force_login(user)
        opts = self.data(self.client.get(f"{BASE}/docs/daily_record/options/flock"))
        self.assertEqual([o["value"] for o in opts], [other["flock"].pk])


class SummaryTests(ApiBase):
    def test_the_headline_figures(self):
        post(self.make_record(), self.admin)
        figures = {f["label"]: f["value"] for f in self.data(self.client.get(f"{BASE}/summary"))}
        self.assertEqual(figures["Eggs Today"], 0)
        self.assertIn("Live Birds", figures)
        self.assertIn("Active Flocks", figures)

    def test_a_figure_is_withheld_when_its_screen_is_not_open_to_the_user(self):
        group = Group.objects.create(name="Eggs only")
        user = plain_user("eggs_only", [group])
        GroupTabPermission.objects.create(group=group, tab_code="layer_egg_collection_list", can_view=True)
        self.client.force_login(user)
        labels = [f["label"] for f in self.data(self.client.get(f"{BASE}/summary"))]
        self.assertEqual(labels, ["Eggs Today"])


class StandardTests(ApiBase):
    ROWS = "age,hen_day\n20,50,60,52,1500,100,1,16\n21,70,70,54,1550,105,1.2,16\n"

    def create(self, **over):
        body = {"breed": self.w["breed"].pk, "name": "Guide 2026", "brooding_weeks": 6, "laying_start_week": 18,
                "transfer_age_weeks": 16, "min_uniformity_pct": "80", "weight_tolerance_pct": "10", "rows": self.ROWS}
        body.update(over)
        return jpost(self.client, f"{BASE}/masters/standard/", body)

    def test_a_standard_with_its_weekly_rows_is_created_from_the_phone(self):
        from layer.models import LayerProductionStandard
        resp = self.create()
        self.assertEqual(resp.status_code, 201, resp.content)
        std = LayerProductionStandard.objects.get(pk=self.data(resp)["id"])
        self.assertEqual((std.status, std.lines.count(), std.version), ("draft", 2, 1))
        self.assertIn("20,50", self.data(self.client.get(f"{BASE}/masters/standard/{std.pk}/"))["values"]["rows"])

    def test_bad_rows_are_refused_with_the_row_message(self):
        resp = self.create(rows="20,50\n20,60\n")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("twice", " ".join(resp.json()["error"]["fields"]["rows"]))

    def test_activating_retires_the_previous_version_and_locks_the_standard(self):
        from layer.models import LayerProductionStandard
        first = self.data(self.create())
        self.assertEqual([a["name"] for a in first["actions"]], ["activate", "new_version"])
        done = self.data(jpost(self.client, f"{BASE}/masters/standard/{first['id']}/action", {"action": "activate"}))
        # An administrator may still change it, but is told it is in use and must give a reason.
        self.assertTrue(done["needs_reason"])
        self.assertTrue(done["note"])
        self.assertTrue(done["delete_note"])
        second = self.data(jpost(self.client, f"{BASE}/masters/standard/{first['id']}/action", {"action": "new_version"}))
        self.assertNotEqual(second["id"], first["id"])
        self.assertEqual(LayerProductionStandard.objects.get(pk=second["id"]).lines.count(), 2)
        jpost(self.client, f"{BASE}/masters/standard/{second['id']}/action", {"action": "activate"})
        self.assertEqual(LayerProductionStandard.objects.get(pk=first["id"]).status, "retired")
        self.assertEqual(LayerProductionStandard.objects.get(pk=second["id"]).status, "active")

    def test_an_active_standard_needs_the_in_use_right(self):
        std = self.data(self.create())
        jpost(self.client, f"{BASE}/masters/standard/{std['id']}/action", {"action": "activate"})
        group = Group.objects.create(name="Std editors")
        user = plain_user("stdedit", [group])
        GroupTabPermission.objects.create(group=group, tab_code="layer_standard_list", can_view=True, can_edit=True,
                                          can_delete=True)
        self.client.force_login(user)
        body = {"breed": self.w["breed"].pk, "name": "Changed", "brooding_weeks": 6, "laying_start_week": 18,
                "transfer_age_weeks": 16, "min_uniformity_pct": "80", "weight_tolerance_pct": "10",
                "amend_reason": "x"}
        self.assertEqual(jpost(self.client, f"{BASE}/masters/standard/{std['id']}/", body, "put").status_code, 403)
        self.assertEqual(self.client.delete(f"{BASE}/masters/standard/{std['id']}/?reason=x").status_code, 403)
        detail = self.data(self.client.get(f"{BASE}/masters/standard/{std['id']}/"))
        self.assertFalse(detail["can_edit"])
        self.assertFalse(detail["can_remove"])

    def test_a_draft_standard_can_be_changed_and_deleted(self):
        from layer.models import LayerProductionStandard
        std = self.data(self.create())
        body = {"breed": self.w["breed"].pk, "name": "Revised", "brooding_weeks": 6, "laying_start_week": 18,
                "transfer_age_weeks": 16, "min_uniformity_pct": "80", "weight_tolerance_pct": "10", "rows": "22,80,80,55,1600,106,1.3,16"}
        self.assertEqual(jpost(self.client, f"{BASE}/masters/standard/{std['id']}/", body, "put").status_code, 200)
        obj = LayerProductionStandard.objects.get(pk=std["id"])
        self.assertEqual((obj.name, [l.age_weeks for l in obj.lines.all()]), ("Revised", [22]))
        self.assertEqual(self.client.delete(f"{BASE}/masters/standard/{std['id']}/").status_code, 200)

    def test_the_actions_need_the_matching_rights(self):
        std = self.data(self.create())
        group = Group.objects.create(name="Std viewers")
        user = plain_user("stdview", [group])
        GroupTabPermission.objects.create(group=group, tab_code="layer_standard_list", can_view=True)
        self.client.force_login(user)
        resp = jpost(self.client, f"{BASE}/masters/standard/{std['id']}/action", {"action": "activate"})
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(self.data(self.client.get(f"{BASE}/masters/standard/{std['id']}/"))["actions"], [])

    def test_the_standard_appears_in_the_manifest_with_its_rows_box(self):
        items = {i["key"]: i for s in self.data(self.client.get(f"{BASE}/manifest"))["sections"] for i in s["items"]}
        fields = {f["name"]: f for f in items["standard"]["fields"]}
        self.assertEqual(fields["rows"]["type"], "textarea")
        self.assertIn("breed", fields)


class MasterAndReportTests(ApiBase):
    def test_a_master_lists_rows(self):
        d = self.client.get(f"{BASE}/masters/flock/").json()
        self.assertTrue(d["success"])
        self.assertEqual(d["data"][0]["title"], str(self.w["flock"]))
        self.assertEqual(d["data"][0]["cells"][1], self.w["flock"].name)

    def test_a_master_can_be_added_changed_and_deleted_from_the_phone(self):
        from layer.models import LayerBreed
        items = [i for s in self.data(self.client.get(f"{BASE}/manifest"))["sections"] for i in s["items"]]
        fields = {f["name"] for f in next(i for i in items if i["key"] == "breed")["fields"]}
        self.assertIn("name", fields)
        resp = jpost(self.client, f"{BASE}/masters/breed/", {"name": "Lohmann Brown", "strain": "LB", "egg_colour": "brown"})
        self.assertEqual(resp.status_code, 201, resp.content)
        pk = self.data(resp)["id"]
        self.assertTrue(LayerBreed.objects.filter(pk=pk, name="Lohmann Brown").exists())
        self.assertEqual(self.data(self.client.get(f"{BASE}/masters/breed/{pk}/"))["values"]["strain"], "LB")
        resp = jpost(self.client, f"{BASE}/masters/breed/{pk}/",
                     {"name": "Lohmann Brown", "strain": "LB-2", "egg_colour": "brown"}, "put")
        self.assertEqual(resp.status_code, 200, resp.content)
        self.assertEqual(LayerBreed.objects.get(pk=pk).strain, "LB-2")
        self.assertEqual(self.client.delete(f"{BASE}/masters/breed/{pk}/").status_code, 200)
        self.assertFalse(LayerBreed.objects.filter(pk=pk).exists())

    def test_a_master_in_use_cannot_be_deleted(self):
        resp = self.client.delete(f"{BASE}/masters/breed/{self.w['breed'].pk}/")
        self.assertEqual(resp.status_code, 400)
        self.assertIn("in use", resp.json()["error"]["fields"]["non_field_errors"][0])

    def test_a_master_needs_the_add_right_and_validates_like_the_web(self):
        group = Group.objects.create(name="Master viewers")
        user = plain_user("mviewer", [group])
        GroupTabPermission.objects.create(group=group, tab_code="layer_breed_list", can_view=True)
        self.client.force_login(user)
        self.assertEqual(jpost(self.client, f"{BASE}/masters/breed/", {"name": "X"}).status_code, 403)
        self.client.force_login(self.admin)
        bad = jpost(self.client, f"{BASE}/masters/breed/", {"strain": "no name"})
        self.assertEqual(bad.status_code, 400)
        self.assertIn("name", bad.json()["error"]["fields"])

    def test_every_master_has_its_fields_and_rights_in_the_manifest(self):
        masters = [i for s in self.data(self.client.get(f"{BASE}/manifest"))["sections"]
                   for i in s["items"] if i["kind"] == "master"]
        self.assertTrue(masters)
        for m in masters:
            with self.subTest(master=m["key"]):
                self.assertTrue(m["fields"])
                self.assertTrue(m["actions"]["add"])

    def test_a_closed_flock_cannot_be_edited_from_the_phone(self):
        from layer.models import LayerFlock
        LayerFlock.objects.filter(pk=self.w["flock"].pk).update(status="closed")
        resp = jpost(self.client, f"{BASE}/masters/flock/{self.w['flock'].pk}/", {"name": "x"}, "put")
        self.assertEqual(resp.status_code, 403)

    def test_a_report_comes_back_as_data_with_its_filters(self):
        d = self.data(self.client.get(f"{BASE}/reports/layer_mortality_report/"))
        self.assertEqual(d["title"], "Mortality and Culling")
        self.assertTrue(d["headers"])
        self.assertEqual([f["name"] for f in d["filters"]], ["unit", "farm", "shed", "flock", "from", "to"])
        self.assertEqual({f["name"]: f.get("options_url") for f in d["filters"]}["farm"], "layer/lookups/farms")

    def test_a_report_takes_the_same_filters_as_the_web(self):
        rec = post(self.make_record(), self.admin)
        shown = lambda q: json.dumps(self.data(self.client.get(f"{BASE}/reports/layer_mortality_report/{q}"))["rows"])
        self.assertIn("10-Mar-2026", shown(""))
        self.assertNotIn("10-Mar-2026", shown("?from=2030-01-01"))

    def test_every_report_in_the_registry_renders(self):
        for tab, _title in layer_api._report_items():
            with self.subTest(report=tab):
                resp = self.client.get(f"{BASE}/reports/{tab}/")
                self.assertEqual(resp.status_code, 200, resp.content[:300])
                self.assertIn("rows", resp.json()["data"])

    def test_a_tab_that_is_not_a_report_is_not_served_as_one(self):
        self.assertEqual(self.client.get(f"{BASE}/reports/layer_daily_record_list/").status_code, 404)

    def test_the_web_report_page_is_unchanged(self):
        from django.urls import reverse
        resp = self.client.get(reverse("layer_mortality_report"))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Mortality and Culling")

    def test_filter_lookups(self):
        for name in ("farms", "flocks", "breeds", "customers", "statuses"):
            with self.subTest(lookup=name):
                self.assertEqual(self.client.get(f"{BASE}/lookups/{name}/").status_code, 200)
        self.assertEqual(self.client.get(f"{BASE}/lookups/zzz/").status_code, 404)
