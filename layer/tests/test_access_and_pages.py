"""Navigation, permissions, data scoping, reports - and isolation from broiler."""
from datetime import date

from django.apps import apps
from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import get_resolver, reverse

from layer import registry
from layer.models import LayerBranch, LayerBranchAccess, WorkflowDocument
from layer.tests.factories import (make_branch, make_placement, make_receipt, make_world,
                                   plain_user, post, superuser)
from user.access import (ALL_TAB_CODES, URLNAME_TO_TAB, allowed_view_tabs, derive_tab,
                         resolve_action)
from user.models import GroupAccessProfile, GroupTabPermission

LAYER_URL_NAMES = sorted(n for n in get_resolver().reverse_dict.keys()
                         if isinstance(n, str) and n.startswith("layer_"))


class RegistryTests(TestCase):
    def test_every_layer_tab_is_registered_and_routable(self):
        codes = [t[0] for s in registry.MODULE["sections"] for t in s["tabs"]]
        self.assertTrue(codes)
        for code in codes:
            self.assertIn(code, ALL_TAB_CODES, code)
            reverse(code)

    def test_every_layer_url_maps_to_a_tab_so_none_is_left_unguarded(self):
        self.assertGreater(len(LAYER_URL_NAMES), 40)
        for name in LAYER_URL_NAMES:
            mapped = URLNAME_TO_TAB.get(name) or resolve_action(name) or derive_tab(name)
            self.assertIsNotNone(mapped, f"{name} is not governed by any tab")

    def test_mutating_urls_need_the_matching_right(self):
        self.assertEqual(resolve_action("layer_branch_add"), ("layer_branch_list", "add"))
        self.assertEqual(resolve_action("layer_farm_add"), ("layer_farm_list", "add"))
        self.assertEqual(resolve_action("layer_shed_edit"), ("layer_shed_list", "edit"))
        self.assertEqual(resolve_action("layer_flock_delete"), ("layer_flock_list", "delete"))
        self.assertEqual(derive_tab("layer_farm_toggle_active"), ("layer_farm_list", "edit"))
        self.assertEqual(resolve_action("layer_standard_activate"), ("layer_standard_list", "edit"))
        self.assertEqual(resolve_action("layer_workflow_settings_save"), ("layer_workflow_settings", "edit"))


class IsolationFromBroilerTests(TestCase):
    """The Layer module is a separate app: it must not lean on any broiler
    table, and using it must not create broiler rows."""

    def test_no_layer_model_points_at_any_broiler_model(self):
        for model in apps.get_app_config("layer").get_models():
            for field in model._meta.get_fields():
                target = getattr(field, "related_model", None)
                if target is not None:
                    self.assertNotEqual(target._meta.app_label, "broiler", f"{model.__name__}.{field.name}")

    def test_running_a_flock_creates_no_broiler_rows(self):
        from broiler.models import Branch, BroilerBatch, BroilerFarm, BroilerFarmShed, DailyEntry
        models = (Branch, BroilerBatch, BroilerFarm, BroilerFarmShed, DailyEntry)
        before = [m.objects.count() for m in models]
        w, admin = make_world(), superuser()
        r = post(make_receipt(w), admin)
        post(make_placement(w, r, w["shed_a"], 1000), admin)
        self.assertEqual(before, [m.objects.count() for m in models])

    def test_layer_stock_is_untouched_by_phase_one(self):
        """Phase 1 moves birds only; inventory documents are not written."""
        from inventory.models import StockIssue, StockReceive, StockTransfer
        counts = [m.objects.count() for m in (StockIssue, StockReceive, StockTransfer)]
        w, admin = make_world(), superuser()
        post(make_receipt(w), admin)
        self.assertEqual(counts, [m.objects.count() for m in (StockIssue, StockReceive, StockTransfer)])


class PageTests(TestCase):
    def setUp(self):
        self.admin = superuser()
        self.client.force_login(self.admin)
        self.w = make_world()
        self.r = post(make_receipt(self.w), self.admin)
        self.p = post(make_placement(self.w, self.r, self.w["shed_a"], 4000), self.admin)

    def test_every_list_and_report_page_renders(self):
        for name in ("layer_dashboard", "layer_branch_list", "layer_branch_add", "layer_farm_list",
                     "layer_shed_list", "layer_breed_list",
                     "layer_standard_list", "layer_flock_list", "layer_chick_receipt_list",
                     "layer_placement_list", "layer_flock_register_report", "layer_placement_report",
                     "layer_population_report", "layer_workflow_settings", "layer_farm_add",
                     "layer_shed_add", "layer_breed_add", "layer_standard_add", "layer_flock_add",
                     "layer_chick_receipt_add", "layer_placement_add"):
            resp = self.client.get(reverse(name))
            self.assertEqual(resp.status_code, 200, name)

    def test_detail_pages_render(self):
        for name, pk in (("layer_flock_detail", self.w["flock"].pk),
                         ("layer_chick_receipt_detail", self.r.pk),
                         ("layer_placement_detail", self.p.pk),
                         ("layer_branch_edit", self.w["branch"].pk),
                         ("layer_farm_edit", self.w["farm"].pk), ("layer_shed_edit", self.w["shed_a"].pk),
                         ("layer_breed_edit", self.w["breed"].pk)):
            self.assertEqual(self.client.get(reverse(name, args=[pk])).status_code, 200, name)

    def test_layer_menu_is_in_the_top_navbar(self):
        html = self.client.get(reverse("layer_dashboard")).content.decode()
        self.assertIn('id="layerDd"', html)
        self.assertIn(reverse("layer_flock_list"), html)

    def test_dashboard_numbers_reconcile_with_the_ledger(self):
        ctx = self.client.get(reverse("layer_dashboard")).context
        self.assertEqual(ctx["live_birds"], 4000)
        self.assertEqual(ctx["active_flocks"], 1)
        self.assertEqual(sum(r["birds"] for r in ctx["shed_rows"]), 4000)

    def test_population_report_reconciles_and_exports(self):
        resp = self.client.get(reverse("layer_population_report"))
        total = [r for r in resp.context["rows"] if r[3] == "Total"][0]
        self.assertEqual(total[4], 4000)
        x = self.client.get(reverse("layer_population_report") + "?export=excel")
        self.assertIn("spreadsheetml", x["Content-Type"])

    def test_population_report_as_of_date_excludes_later_placements(self):
        url = reverse("layer_population_report") + "?as_of=2026-03-01"      # before the 2-Mar placement
        self.assertEqual(self.client.get(url).context["total_rows"], 0)

    def test_placement_report_lists_only_posted_with_total(self):
        make_placement(self.w, self.r, self.w["shed_b"], 50)               # a draft
        rows = self.client.get(reverse("layer_placement_report")).context["rows"]
        self.assertEqual([r[-1] for r in rows], [4000, 4000])              # one row + total

    def test_flock_register_filters(self):
        url = reverse("layer_flock_register_report")
        self.assertEqual(self.client.get(url + "?status=closed").context["total_rows"], 0)
        self.assertEqual(self.client.get(url + "?status=active").context["total_rows"], 1)

    def test_workflow_action_view_posts_a_draft(self):
        draft = make_receipt(self.w, on=date(2026, 3, 8))
        self.client.post(reverse("layer_chick_receipt_action", args=[draft.pk]), {"action": "submit"})
        self.client.post(reverse("layer_chick_receipt_action", args=[draft.pk]), {"action": "post"})
        draft.refresh_from_db()
        self.assertEqual(draft.status, WorkflowDocument.POSTED)

    def test_action_view_requires_post(self):
        resp = self.client.get(reverse("layer_chick_receipt_action", args=[self.r.pk]))
        self.assertEqual(resp.status_code, 405)

    def test_receipt_form_creates_a_draft_with_narration(self):
        resp = self.client.post(reverse("layer_chick_receipt_add"), {
            "date": "2026-04-01", "flock": self.w["flock"].pk, "supplier": self.w["supplier"].pk,
            "qty_received": 5000, "free_qty": 50, "initial_mortality": 10, "rate": "40",
            "narration": "", "remarks": ""})
        self.assertEqual(resp.status_code, 302, getattr(resp, "context", None) and resp.context["form"].errors)
        rec = type(self.r).objects.get(date=date(2026, 4, 1))
        self.assertEqual(rec.status, WorkflowDocument.DRAFT)
        self.assertEqual(rec.created_by, self.admin)
        self.assertIn("Received 5,000 day-old chicks (+50 free)", rec.narration)
        self.assertIn("Venkateswara Hatcheries", rec.narration)

    def test_shed_option_endpoint_reports_room_left(self):
        data = self.client.get(reverse("layer_shed_options"), {"flock": self.w["flock"].pk}).json()
        a = [s for s in data["sheds"] if s["label"] == "Shed A"][0]
        self.assertEqual((a["held"], a["free"]), (4000, 1000))

    def test_receipt_option_endpoint_lists_only_birds_left(self):
        data = self.client.get(reverse("layer_receipt_options"), {"flock": self.w["flock"].pk}).json()
        self.assertEqual(data["receipts"][0]["left"], self.r.net_birds - 4000)

    def test_anonymous_is_sent_to_login(self):
        self.client.logout()
        resp = self.client.get(reverse("layer_flock_list"))
        self.assertEqual(resp.status_code, 302)
        self.assertIn("login", resp["Location"])


class MatrixEnforcementTests(TestCase):
    """The ordinary Web-Access matrix gates Layer screens like any other."""

    def setUp(self):
        self.group = Group.objects.create(name="Layer viewers")
        GroupAccessProfile.objects.create(group=self.group, access_type="sub_admin")
        self.user = plain_user("viewer", [self.group])
        self.client.force_login(self.user)

    def _grant(self, tab, **actions):
        GroupTabPermission.objects.create(group=self.group, tab_code=tab, **actions)

    def test_user_without_the_tab_is_refused(self):
        self.assertEqual(self.client.get(reverse("layer_farm_list")).status_code, 302)

    def test_view_right_allows_the_list_but_not_the_add_page(self):
        self._grant("layer_farm_list", can_view=True)
        self.assertEqual(self.client.get(reverse("layer_farm_list")).status_code, 200)
        self.assertEqual(self.client.get(reverse("layer_farm_add")).status_code, 302)

    def test_add_right_opens_the_add_page_and_hides_nothing_else(self):
        self._grant("layer_farm_list", can_view=True, can_add=True)
        self.assertEqual(self.client.get(reverse("layer_farm_add")).status_code, 200)
        self.assertEqual(self.client.get(reverse("layer_shed_list")).status_code, 302)

    def test_nav_shows_only_the_tabs_the_user_has(self):
        self._grant("layer_farm_list", can_view=True)
        tabs = allowed_view_tabs(self.user)
        self.assertIn("layer_farm_list", tabs)
        self.assertNotIn("layer_shed_list", tabs)

    def test_workflow_settings_save_needs_edit_not_just_view(self):
        self._grant("layer_workflow_settings", can_view=True)
        resp = self.client.post(reverse("layer_workflow_settings_save"),
                                {"section": "steps", "verify_chick_receipt": "on"})
        self.assertIn(resp.status_code, (302, 403))
        from layer.models import LayerWorkflowConfig
        self.assertFalse(LayerWorkflowConfig.for_doc("chick_receipt").require_verify)

    def test_view_right_alone_cannot_post_a_document(self):
        self._grant("layer_chick_receipt_list", can_view=True, can_edit=True)
        w = make_world()
        draft = make_receipt(w)
        self.client.post(reverse("layer_chick_receipt_action", args=[draft.pk]), {"action": "submit"})
        draft.refresh_from_db()
        self.assertEqual(draft.status, WorkflowDocument.DRAFT)           # closed by default

