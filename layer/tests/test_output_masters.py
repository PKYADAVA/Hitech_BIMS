"""Feed schedule, equipment master, PDF export and the live narration preview."""
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse

from layer.forms import LayerFeedScheduleForm
from layer.models import (LayerDailyRecord, LayerEquipment, LayerFarm, LayerFeedConsumption, LayerFeedSchedule,
                          LayerShed, WorkflowDocument)
from layer.services import feedplan
from layer.tests.factories import housed_world, plain_user, post, sales_world
from user.models import GroupTabPermission

D = date(2026, 3, 10)


class FeedScheduleTests(TestCase):
    def setUp(self):
        self.w = housed_world(feed_kg=3000)
        self.admin = self.w["admin"]
        self.flock = self.w["flock"]
        self.schedule = LayerFeedSchedule.objects.create(
            name="Starter", breed=self.w["breed"], from_week=0, to_week=3, item=self.w["feed"],
            grams_per_bird_day=Decimal("100"), protein_pct=Decimal("20"), energy_kcal=2900)

    def _feed(self, kg, day=D, item=None):
        return post(LayerFeedConsumption.objects.create(date=day, flock=self.flock, shed=self.w["shed_a"],
                                                        item=item or self.w["feed"], quantity_kg=kg), self.admin)

    def test_a_breed_schedule_beats_an_all_breeds_one_for_the_same_age(self):
        LayerFeedSchedule.objects.create(name="Any", breed=None, from_week=0, to_week=3, item=self.w["feed"],
                                         grams_per_bird_day=Decimal("80"))
        self.assertEqual(LayerFeedSchedule.for_age(self.w["breed"], 2), self.schedule)
        other = type(self.w["breed"]).objects.create(name="Other Breed")
        self.assertEqual(LayerFeedSchedule.for_age(other, 2).grams_per_bird_day, Decimal("80"))
        self.assertIsNone(LayerFeedSchedule.for_age(self.w["breed"], 9))

    def test_overlapping_weeks_for_the_same_breed_are_refused_but_adjacent_ones_are_fine(self):
        base = {"name": "Grower", "breed": self.w["breed"].pk, "item": self.w["feed"].pk,
                "grams_per_bird_day": "90", "is_active": "on"}
        clash = LayerFeedScheduleForm({**base, "from_week": 3, "to_week": 6})
        self.assertFalse(clash.is_valid())
        self.assertIn("already covers", str(clash.errors))
        adjacent = LayerFeedScheduleForm({**base, "from_week": 4, "to_week": 6})
        self.assertTrue(adjacent.is_valid(), adjacent.errors)

    def test_the_last_week_cannot_precede_the_first(self):
        form = LayerFeedScheduleForm({"name": "Bad", "from_week": 5, "to_week": 2, "item": self.w["feed"].pk,
                                      "grams_per_bird_day": "90", "is_active": "on"})
        self.assertFalse(form.is_valid())

    def test_plan_against_actual_by_week_of_age(self):
        self._feed(100)                                   # 100 kg for 6,000 birds = 16.7 g a bird
        (row,) = feedplan.plan_vs_actual(self.flock)
        self.assertEqual((row["planned_g"], row["actual_g"], row["kg"]), (Decimal("100.0"), Decimal("16.7"), Decimal("100")))
        self.assertEqual(row["variance_pct"], Decimal("-83.3"))
        self.assertFalse(row["item_differs"])

    def test_a_different_feed_from_the_plan_is_flagged_and_no_schedule_shows_no_plan(self):
        self._feed(10, item=self.w["vaccine"])            # not the planned feed
        self.assertTrue(feedplan.plan_vs_actual(self.flock)[0]["item_differs"])
        LayerFeedSchedule.objects.all().delete()
        row = feedplan.plan_vs_actual(self.flock)[0]
        self.assertEqual((row["planned_g"], row["variance_pct"]), (None, None))

    def test_a_cancelled_feed_document_is_not_counted(self):
        from layer import workflow
        f = self._feed(100)
        workflow.transition(f, "cancel", self.admin, reason="Entered twice")
        self.assertEqual(feedplan.plan_vs_actual(self.flock), [])

    def test_screens(self):
        self.client.force_login(self.admin)
        self._feed(100)
        for name in ("layer_feed_schedule_list", "layer_feed_schedule_add", "layer_feed_plan_report"):
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)
        resp = self.client.get(reverse("layer_feed_plan_report"), {"flock": self.flock.pk})
        self.assertEqual(resp.context["rows"][0][4], Decimal("16.7"))
        self.assertContains(self.client.get(reverse("layer_feed_schedule_list")), "Starter")


class EquipmentTests(TestCase):
    def setUp(self):
        self.w = housed_world()
        self.client.force_login(self.w["admin"])

    def test_a_shed_must_belong_to_the_equipments_farm(self):
        other = LayerFarm.objects.create(name="Other Farm", branch=self.w["branch"])
        far_shed = LayerShed.objects.create(farm=other, name="Far Shed", capacity=100)
        from layer.forms import LayerEquipmentForm
        form = LayerEquipmentForm({"name": "Fan 1", "equipment_type": "fan", "farm": self.w["farm"].pk,
                                   "shed": far_shed.pk, "status": "working", "is_active": "on"})
        self.assertFalse(form.is_valid())

    def test_the_register_screens(self):
        resp = self.client.post(reverse("layer_equipment_add"), {
            "name": "Tunnel fan 1", "equipment_type": "fan", "farm": self.w["farm"].pk, "shed": self.w["shed_a"].pk,
            "serial_no": "TF-100", "installed_on": "2026-01-15", "status": "needs_repair", "is_active": "on"})
        self.assertEqual(resp.status_code, 302)
        item = LayerEquipment.objects.get()
        self.assertEqual((item.status, str(item)), ("needs_repair", "Tunnel fan 1 (" + self.w["farm"].name + " / Shed A)"))
        html = self.client.get(reverse("layer_equipment_list")).content.decode()
        self.assertIn("Needs repair", html)
        self.assertIn("TF-100", html)

    def test_other_units_do_not_see_equipment(self):
        from layer.models import LayerBranchAccess
        from layer.tests.factories import make_branch
        LayerEquipment.objects.create(name="Fan", farm=self.w["farm"])
        group = Group.objects.create(name="Elsewhere")
        LayerBranchAccess.objects.create(group=group).branches.add(make_branch("Other Unit"))
        GroupTabPermission.objects.create(group=group, tab_code="layer_equipment_list", can_view=True)
        self.client.force_login(plain_user("outsider", [group]))
        self.assertEqual(list(self.client.get(reverse("layer_equipment_list")).context["page_obj"]), [])


class PdfTests(TestCase):
    def setUp(self):
        self.w = sales_world()
        self.admin = self.w["admin"]
        self.client.force_login(self.admin)
        self.rec = post(LayerDailyRecord.objects.create(date=date(2026, 3, 11), flock=self.w["flock"],
                                                        shed=self.w["shed_a"], mortality=4, culls=1), self.admin)

    def test_a_report_downloads_as_a_pdf(self):
        resp = self.client.get(reverse("layer_flock_register_report"), {"export": "pdf"})
        self.assertEqual((resp.status_code, resp["Content-Type"]), (200, "application/pdf"))
        self.assertTrue(resp.content.startswith(b"%PDF"))
        self.assertIn("attachment", resp["Content-Disposition"])

    def test_a_wide_report_and_an_empty_one_still_produce_a_pdf(self):
        self.assertTrue(self.client.get(reverse("layer_flock_profit_report"), {"export": "pdf"})
                        .content.startswith(b"%PDF"))
        self.assertTrue(self.client.get(reverse("layer_flock_cost_ledger_report"), {"export": "pdf"})
                        .content.startswith(b"%PDF"))                 # no flock chosen: no rows

    def test_a_document_downloads_as_a_pdf_with_its_details(self):
        resp = self.client.get(reverse("layer_daily_record_detail", args=[self.rec.pk]), {"export": "pdf"})
        self.assertEqual((resp.status_code, resp["Content-Type"]), (200, "application/pdf"))
        self.assertTrue(resp.content.startswith(b"%PDF"))
        self.assertIn(self.rec.record_no, resp["Content-Disposition"])

    def test_a_stock_document_pdf_lists_the_inventory_documents(self):
        feed = post(LayerFeedConsumption.objects.create(date=D, flock=self.w["flock"], shed=self.w["shed_a"],
                                                        item=self.w["feed"], quantity_kg=50), self.admin)
        resp = self.client.get(reverse("layer_feed_consumption_detail", args=[feed.pk]), {"export": "pdf"})
        self.assertTrue(resp.content.startswith(b"%PDF"))

    def test_pdf_follows_the_print_right_like_excel(self):
        group = Group.objects.create(name="Viewers")
        GroupTabPermission.objects.create(group=group, tab_code="layer_daily_record_list", can_view=True)
        self.client.force_login(plain_user("viewer", [group]))
        url = reverse("layer_daily_record_detail", args=[self.rec.pk])
        self.assertEqual(self.client.get(url).status_code, 200)
        self.assertNotContains(self.client.get(url), "export=pdf")
        denied = self.client.get(url, {"export": "pdf"})
        self.assertNotEqual(denied.status_code, 200)
        GroupTabPermission.objects.filter(group=group).update(can_print=True)
        self.assertEqual(self.client.get(url, {"export": "pdf"}).status_code, 200)

    def test_the_buttons_show_to_those_who_may_print(self):
        self.assertContains(self.client.get(reverse("layer_daily_record_detail", args=[self.rec.pk])), "export=pdf")
        self.assertContains(self.client.get(reverse("layer_flock_register_report")), "export=pdf")


class NarrationPreviewTests(TestCase):
    def setUp(self):
        self.w = housed_world()
        self.client.force_login(self.w["admin"])

    def _post(self, **data):
        base = {"date": "2026-03-11", "flock": self.w["flock"].pk, "shed": self.w["shed_a"].pk,
                "mortality": 4, "culls": 1}
        base.update(data)
        return self.client.post(reverse("layer_narration_preview", args=["daily_record"]), base)

    def test_the_narration_follows_the_form_without_saving_anything(self):
        resp = self._post()
        text = resp.json()["narration"]
        self.assertIn(self.w["flock"].name, text)
        self.assertIn("mortality 4", text)
        self.assertIn("culling 1", text)
        self.assertFalse(LayerDailyRecord.objects.filter(date=date(2026, 3, 11)).exists())
        self.assertIn("mortality 9", self._post(mortality=9).json()["narration"])

    def test_a_half_filled_form_gives_a_blank_not_an_error(self):
        resp = self.client.post(reverse("layer_narration_preview", args=["daily_record"]), {"date": "2026-03-11"})
        self.assertEqual((resp.status_code, resp.json()["narration"]), (200, ""))

    def test_the_form_pages_show_the_narration_except_where_the_user_types_it(self):
        shown = '<div class="border rounded px-3 py-2 mt-3">'
        self.assertContains(self.client.get(reverse("layer_daily_record_add")), shown)
        for name in ("layer_chick_receipt_add", "layer_placement_add"):
            with self.subTest(name=name):
                reply = self.client.get(reverse(name))
                self.assertNotContains(reply, shown)              # the box is there only for the page script
                self.assertContains(reply, "px-3 py-2 mt-3 d-none")
                self.assertContains(reply, 'id="id_narration"')   # and the person types their own

    def test_a_document_the_user_narrates_gets_figures_only_and_get_is_refused(self):
        for key in ("chick_receipt", "placement"):
            with self.subTest(key=key):
                resp = self.client.post(reverse("layer_narration_preview", args=[key]), {})
                self.assertEqual((resp.status_code, resp.json()["narration"]), (200, ""))
        self.assertEqual(self.client.get(reverse("layer_narration_preview", args=["daily_record"])).status_code, 405)
        self.assertEqual(self.client.post(reverse("layer_narration_preview", args=["nothing"]), {}).status_code, 404)

    def test_editing_a_document_previews_with_its_own_instance(self):
        rec = post(LayerDailyRecord.objects.create(date=date(2026, 3, 12), flock=self.w["flock"],
                                                   shed=self.w["shed_a"], mortality=2, culls=0), self.w["admin"])
        url = reverse("layer_narration_preview", args=["daily_record"]) + f"?pk={rec.pk}"
        resp = self.client.post(url, {"date": "2026-03-12", "flock": self.w["flock"].pk,
                                      "shed": self.w["shed_a"].pk, "mortality": 7, "culls": 0})
        self.assertIn("mortality 7", resp.json()["narration"])
        rec.refresh_from_db()
        self.assertEqual(rec.mortality, 2)                      # nothing saved
