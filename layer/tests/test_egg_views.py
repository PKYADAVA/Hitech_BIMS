"""The Phase 3 screens, forms, reports and access rules."""
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse

from layer.models import (LayerBranchAccess, LayerDailyRecord, LayerEggCollection, LayerEggGrading,
                          LayerEggPacking, LayerStockSettings, WorkflowDocument)
from layer.tests.factories import egg_world, make_branch, plain_user, post
from user.models import GroupTabPermission

D = date(2026, 3, 10)

EGG_LISTS = ("layer_collection_round_list", "layer_egg_grade_list", "layer_pack_unit_list",
             "layer_egg_collection_list", "layer_egg_grading_list", "layer_egg_inspection_list",
             "layer_egg_packing_list", "layer_egg_production_report", "layer_egg_grading_report",
             "layer_egg_stock_report", "layer_egg_wastage_report", "layer_reconciliation_report")
EGG_FORMS = ("layer_collection_round_add", "layer_egg_grade_add", "layer_pack_unit_add",
             "layer_egg_collection_add", "layer_egg_grading_add", "layer_egg_inspection_add",
             "layer_egg_packing_add")


class EggPagesTests(TestCase):
    def setUp(self):
        self.w = egg_world()
        self.admin = self.w["admin"]
        self.client.force_login(self.admin)
        flock, shed = self.w["flock"], self.w["shed_a"]
        post(LayerDailyRecord.objects.create(date=D, flock=flock, shed=shed, mortality=10, culls=5), self.admin)
        self.coll = post(LayerEggCollection.objects.create(
            date=D, flock=flock, shed=shed, round=self.w["morning"], good=3000, dirty=100, cracked=40, broken=10),
            self.admin)
        g = LayerEggGrading.objects.create(date=D, farm=self.w["farm"], ungraded_used=3100, wastage=100)
        from layer.models import LayerEggGradingLine
        for code, qty in (("S", 300), ("M", 1500), ("L", 1200)):
            LayerEggGradingLine.objects.create(grading=g, grade=self.w["grades"][code], quantity=qty)
        self.grading = post(g, self.admin)

    def test_every_new_list_report_and_form_renders(self):
        for name in EGG_LISTS + EGG_FORMS:
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)

    def test_detail_pages_render(self):
        for name, obj, text in (("layer_egg_collection_detail", self.coll, "For grading"),
                                ("layer_egg_grading_detail", self.grading, "Unaccounted")):
            resp = self.client.get(reverse(name, args=[obj.pk]))
            self.assertEqual(resp.status_code, 200, name)
            self.assertContains(resp, text)

    def test_grading_detail_shows_every_stock_document_it_created(self):
        html = self.client.get(reverse("layer_egg_grading_detail", args=[self.grading.pk])).content.decode()
        self.assertEqual(html.count("Stock issue"), 1)
        self.assertEqual(html.count("Stock receive"), 3)

    def test_the_grading_form_has_a_box_per_active_grade(self):
        form = self.client.get(reverse("layer_egg_grading_add")).context["form"]
        self.assertEqual([f for f in form.fields if f.startswith("grade_")],
                         [f"grade_{g.pk}" for g in self.w["grades"].values()])

    def test_the_grading_form_saves_lines_and_the_narration_that_names_them(self):
        post(LayerEggCollection.objects.create(date=date(2026, 3, 11), flock=self.w["flock"], shed=self.w["shed_a"],
                                               round=self.w["morning"], good=500), self.admin)
        s, m = self.w["grades"]["S"], self.w["grades"]["M"]
        resp = self.client.post(reverse("layer_egg_grading_add"), {
            "date": "2026-03-11", "farm": self.w["farm"].pk, "ungraded_used": 500, "wastage": 5,
            f"grade_{s.pk}": 95, f"grade_{m.pk}": 400})
        self.assertEqual(resp.status_code, 302)
        g = LayerEggGrading.objects.get(date=date(2026, 3, 11))
        self.assertEqual(sorted(l.quantity for l in g.lines.all()), [95, 400])
        self.assertEqual(g.status, WorkflowDocument.DRAFT)
        self.assertIn("95", g.narration)

    def test_an_unbalanced_grading_form_is_rejected_with_the_arithmetic(self):
        m = self.w["grades"]["M"]
        resp = self.client.post(reverse("layer_egg_grading_add"), {
            "date": "2026-03-11", "farm": self.w["farm"].pk, "ungraded_used": 500, "wastage": 5,
            f"grade_{m.pk}": 400})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Every egg must be accounted for")
        self.assertFalse(LayerEggGrading.objects.filter(date=date(2026, 3, 11)).exists())

    def test_editing_a_draft_grading_replaces_its_lines(self):
        m, l = self.w["grades"]["M"], self.w["grades"]["L"]
        g = LayerEggGrading.objects.create(date=date(2026, 3, 12), farm=self.w["farm"], ungraded_used=100)
        from layer.models import LayerEggGradingLine
        LayerEggGradingLine.objects.create(grading=g, grade=m, quantity=100)
        self.client.post(reverse("layer_egg_grading_edit", args=[g.pk]), {
            "date": "2026-03-12", "farm": self.w["farm"].pk, "ungraded_used": 100, "wastage": 0,
            f"grade_{l.pk}": 100})
        self.assertEqual([(x.grade_id, x.quantity) for x in g.lines.all()], [(l.pk, 100)])

    def test_quick_post_a_collection_stocks_eggs(self):
        resp = self.client.post(reverse("layer_egg_collection_add"), {
            "date": "2026-03-11", "flock": self.w["flock"].pk, "shed": self.w["shed_a"].pk,
            "round": self.w["evening"].pk, "good": 800, "dirty": 20, "floor": 0, "double_yolk": 0,
            "cracked": 5, "broken": 0, "soft_shell": 0, "abnormal": 0, "rejected": 0, "then": "post"})
        self.assertEqual(resp.status_code, 302)
        c = LayerEggCollection.objects.get(date=date(2026, 3, 11))
        self.assertEqual((c.status, c.gradeable, c.wastage), (WorkflowDocument.POSTED, 820, 5))

    def test_quick_post_that_the_inventory_refuses_returns_the_form_to_draft(self):
        LayerStockSettings.objects.update(egg_account=None)
        resp = self.client.post(reverse("layer_egg_collection_add"), {
            "date": "2026-03-11", "flock": self.w["flock"].pk, "shed": self.w["shed_a"].pk,
            "round": self.w["evening"].pk, "good": 800, "dirty": 0, "floor": 0, "double_yolk": 0, "cracked": 0,
            "broken": 0, "soft_shell": 0, "abnormal": 0, "rejected": 0, "then": "post"}, follow=True)
        c = LayerEggCollection.objects.get(date=date(2026, 3, 11))
        self.assertEqual(c.status, WorkflowDocument.DRAFT)                      # not stuck in Submitted
        self.assertContains(resp, "No account is set")
        self.assertContains(resp, "saved as draft")

    def test_packing_form_and_posting(self):
        resp = self.client.post(reverse("layer_egg_packing_add"), {
            "date": "2026-03-10", "farm": self.w["farm"].pk, "grade": self.w["grades"]["M"].pk,
            "pack_unit": self.w["tray"].pk, "packs": 20, "then": "post"})
        self.assertEqual(resp.status_code, 302)
        p = LayerEggPacking.objects.get()
        self.assertEqual((p.eggs, p.status), (600, WorkflowDocument.POSTED))

    def test_a_farm_level_list_filters_without_a_flock_filter(self):
        resp = self.client.get(reverse("layer_egg_grading_list"), {"flock": 999, "status": "posted"})
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(len(resp.context["rows"]), 1)
        self.assertNotContains(resp, 'name="flock"')

    def test_egg_production_report_shows_hen_day_and_reconciles(self):
        resp = self.client.get(reverse("layer_egg_production_report"))
        rows = resp.context["rows"]
        self.assertEqual(rows[0][4:7], [3150, 3100, 50])                         # laid, for grading, wasted
        self.assertEqual(rows[0][7], "52.6%")                                    # 3,150 / avg 5,992.5 birds
        self.assertEqual(rows[-1][0], "Total")
        self.assertEqual(rows[-1][4], 3150)
        x = self.client.get(reverse("layer_egg_production_report") + "?export=excel")
        self.assertIn("spreadsheetml", x["Content-Type"])

    def test_wastage_report_lists_each_class(self):
        resp = self.client.get(reverse("layer_egg_wastage_report"))
        self.assertEqual(resp.context["headers"][4:9], ["Cracked", "Broken", "Soft shell", "Abnormal", "Rejected"])
        self.assertEqual(resp.context["rows"][0][4:6], [40, 10])
        self.assertEqual(resp.context["rows"][0][-2], 50)

    def test_grading_report_totals_each_grade(self):
        resp = self.client.get(reverse("layer_egg_grading_report"))
        total = resp.context["rows"][-1]
        self.assertEqual(total[3], 3100)
        self.assertEqual(sum(total[4:7]), 3000)
        self.assertEqual(total[-1], 100)

    def test_egg_stock_report_is_read_from_inventory(self):
        resp = self.client.get(reverse("layer_egg_stock_report"))
        total = resp.context["rows"][-1]
        self.assertEqual(total[0], "Total")
        self.assertEqual(sum(total[1:]), Decimal("3000"))                       # 3,000 graded, 0 ungraded left

    def test_reconciliation_report_proves_the_day(self):
        resp = self.client.get(reverse("layer_reconciliation_report"),
                               {"flock": self.w["flock"].pk, "from": "2026-03-09", "to": "2026-03-11"})
        row = resp.context["rows"][0]
        self.assertEqual(row[2:7], [6000, 0, 10, 5, 5985])
        self.assertEqual((row[7], row[9], row[10]), (3150, "Yes", "OK"))

    def test_flock_page_and_dashboard_carry_the_laying_figures(self):
        html = self.client.get(reverse("layer_flock_detail", args=[self.w["flock"].pk])).content.decode()
        for text in ("Laying", "Hen-day", "Eggs per hen housed", "Hen-housed %"):
            self.assertIn(text, html)
        today = date.today()
        post(LayerDailyRecord.objects.create(date=today, flock=self.w["flock"], shed=self.w["shed_a"],
                                             mortality=1, culls=0), self.admin)
        post(LayerEggCollection.objects.create(date=today, flock=self.w["flock"], shed=self.w["shed_a"],
                                               round=self.w["morning"], good=400, cracked=6), self.admin)
        cards = self.client.get(reverse("layer_dashboard")).context["laying_cards"]
        self.assertEqual((cards["Eggs today"], cards["For grading"], cards["Wasted today"]), (406, 400, 6))
        self.assertEqual(cards["Graded eggs in stock"], Decimal("3000"))

    def test_settings_page_saves_the_egg_item_accounts_and_threshold(self):
        from inventory.models import Item
        other = Item.objects.exclude(pk=self.w["ungraded"].pk).first()
        self.client.post(reverse("layer_workflow_settings_save"), {
            "section": "accounts", "ungraded_egg_item": other.pk, "egg_account": self.w["account"].pk,
            "packing_account": self.w["account"].pk, "max_defect_pct": "3.5"})
        cfg = LayerStockSettings.get_solo()
        self.assertEqual((cfg.ungraded_egg_item, cfg.max_defect_pct), (other, Decimal("3.50")))
        self.client.post(reverse("layer_workflow_settings_save"),
                         {"section": "accounts", "max_defect_pct": "250"})
        self.assertEqual(LayerStockSettings.get_solo().max_defect_pct, Decimal("3.50"))      # out of range: ignored

    def test_master_forms_validate_overlapping_grades(self):
        resp = self.client.post(reverse("layer_egg_grade_add"), {
            "code": "XX", "name": "Clash", "min_weight_g": "50", "max_weight_g": "55",
            "item": self.w["ungraded"].pk, "sort_order": 9, "is_active": "on"})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "overlaps")


class EggAccessTests(TestCase):
    def setUp(self):
        self.group = Group.objects.create(name="Mine only")
        self.mine, self.theirs = make_branch("Mine"), make_branch("Theirs")
        LayerBranchAccess.objects.create(group=self.group).branches.add(self.mine)
        for tab in ("layer_egg_grading_list", "layer_egg_packing_list", "layer_egg_stock_report",
                    "layer_egg_production_report"):
            GroupTabPermission.objects.create(group=self.group, tab_code=tab, can_view=True, can_add=True,
                                              can_edit=True, can_print=True)
        self.user = plain_user("scoped", [self.group])
        self.client.force_login(self.user)
        self.mine_w, self.theirs_w = egg_world(), egg_world()
        for w, b in ((self.mine_w, self.mine), (self.theirs_w, self.theirs)):
            w["farm"].branch = b
            w["farm"].save()

    def _graded(self, w):
        post(LayerEggCollection.objects.create(date=D, flock=w["flock"], shed=w["shed_a"], round=w["morning"],
                                               good=500), w["admin"])
        from layer.models import LayerEggGradingLine
        g = LayerEggGrading.objects.create(date=D, farm=w["farm"], ungraded_used=500)
        LayerEggGradingLine.objects.create(grading=g, grade=w["grades"]["M"], quantity=500)
        return post(g, w["admin"])

    def test_farm_level_documents_of_other_branches_are_hidden(self):
        mine, theirs = self._graded(self.mine_w), self._graded(self.theirs_w)
        self.assertEqual(self.client.get(reverse("layer_egg_grading_detail", args=[mine.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse("layer_egg_grading_detail", args=[theirs.pk])).status_code, 404)
        listed = {r["obj"].pk for r in self.client.get(reverse("layer_egg_grading_list")).context["rows"]}
        self.assertEqual(listed, {mine.pk})

    def test_the_farm_choice_on_a_grading_or_packing_form_is_limited(self):
        for name in ("layer_egg_grading_add", "layer_egg_packing_add"):
            form = self.client.get(reverse(name)).context["form"]
            self.assertEqual(list(form.fields["farm"].queryset), [self.mine_w["farm"]], name)

    def test_the_egg_stock_report_only_lists_stores_in_scope(self):
        self._graded(self.mine_w)
        self._graded(self.theirs_w)
        rows = self.client.get(reverse("layer_egg_stock_report")).context["rows"]
        stores = [r[0] for r in rows if r[0] != "Total"]
        self.assertEqual(stores, [self.mine_w["egg_store"].name])
