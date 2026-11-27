"""The Phase 2 screens, reports, permissions and scoping."""
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse

from layer.models import (LayerBranchAccess, LayerDailyRecord, LayerFeedConsumption, LayerHealthEvent,
                          LayerStockSettings, LayerVaccinationSchedule, LayerWeightRecord, WorkflowDocument)
from layer.tests.factories import (housed_world, make_branch, make_world, plain_user, post, superuser)
from user.models import GroupTabPermission

D = date(2026, 3, 10)

NEW_LISTS = ("layer_daily_record_list", "layer_feed_consumption_list", "layer_weight_record_list",
             "layer_health_event_list", "layer_vaccination_schedule_list", "layer_shed_sensor_list",
             "layer_mortality_report", "layer_feed_report", "layer_weight_report",
             "layer_vaccination_due_report")
NEW_FORMS = ("layer_daily_record_add", "layer_feed_consumption_add", "layer_weight_record_add",
             "layer_health_event_add", "layer_vaccination_schedule_add", "layer_shed_sensor_add")


class RearingPagesTests(TestCase):
    def setUp(self):
        self.w = housed_world(feed_kg=2000)
        self.admin = self.w["admin"]
        self.client.force_login(self.admin)
        flock = self.w["flock"]
        flock.hatch_date = date(2026, 3, 1)
        flock.save()
        sched = LayerVaccinationSchedule.objects.create(name="Newcastle", age_days=14, item=self.w["vaccine"],
                                                        withdrawal_days=0)
        self.rec = post(LayerDailyRecord.objects.create(date=D, flock=flock, shed=self.w["shed_a"],
                                                        mortality=8, culls=2), self.admin)
        self.feed = post(LayerFeedConsumption.objects.create(date=D, flock=flock, shed=self.w["shed_a"],
                                                             item=self.w["feed"], quantity_kg=330), self.admin)
        self.weight = post(LayerWeightRecord.objects.create(date=D, flock=flock, shed=self.w["shed_a"],
                                                            sample_size=100, avg_weight_g=140,
                                                            uniformity_pct=82), self.admin)
        self.event = post(LayerHealthEvent.objects.create(date=D, flock=flock, shed=self.w["shed_a"],
                                                          kind="vaccination", schedule=sched,
                                                          item=self.w["vaccine"], quantity=6,
                                                          birds_treated=5990), self.admin)

    def test_every_new_list_report_and_form_renders(self):
        for name in NEW_LISTS + NEW_FORMS:
            self.assertEqual(self.client.get(reverse(name)).status_code, 200, name)

    def test_detail_pages_render_with_their_own_rows(self):
        for name, obj, text in (("layer_daily_record_detail", self.rec, "Closing birds"),
                                ("layer_feed_consumption_detail", self.feed, "Grams per bird"),
                                ("layer_weight_record_detail", self.weight, "Average weight"),
                                ("layer_health_event_detail", self.event, "Birds treated")):
            resp = self.client.get(reverse(name, args=[obj.pk]))
            self.assertEqual(resp.status_code, 200, name)
            self.assertContains(resp, text)

    def test_feed_detail_shows_the_inventory_document_it_created(self):
        resp = self.client.get(reverse("layer_feed_consumption_detail", args=[self.feed.pk]))
        self.assertContains(resp, "Inventory documents generated")
        self.assertContains(resp, self.feed.issue_link.stock_document.trnum)

    def test_flock_page_carries_the_rearing_panel(self):
        html = self.client.get(reverse("layer_flock_detail", args=[self.w["flock"].pk])).content.decode()
        for text in ("Ready for a layer house?", "Vaccinations due", "Dead (cumulative)", "Feed, last 7 days"):
            self.assertIn(text, html)

    def test_flock_page_without_any_age_still_renders(self):
        from layer.models import LayerFlock
        empty = LayerFlock.objects.create(name="EMPTY", farm=self.w["farm"], breed=self.w["breed"])
        self.assertEqual(self.client.get(reverse("layer_flock_detail", args=[empty.pk])).status_code, 200)

    def test_dashboard_reports_todays_rearing_figures(self):
        today = date.today()
        post(LayerDailyRecord.objects.create(date=today, flock=self.w["flock"], shed=self.w["shed_a"],
                                             mortality=4, culls=1), self.admin)
        post(LayerFeedConsumption.objects.create(date=today, flock=self.w["flock"], shed=self.w["shed_a"],
                                                 item=self.w["feed"], quantity_kg=100), self.admin)
        cards = self.client.get(reverse("layer_dashboard")).context["rearing_cards"]
        self.assertEqual((cards["Dead today"], cards["Culled today"], cards["Feed today (kg)"]), (4, 1, Decimal("100")))

    def test_quick_post_saves_submits_and_posts_in_one_step(self):
        resp = self.client.post(reverse("layer_daily_record_add"), {
            "date": "2026-03-11", "flock": self.w["flock"].pk, "shed": self.w["shed_a"].pk,
            "mortality": 3, "culls": 1, "then": "post"})
        self.assertEqual(resp.status_code, 302)
        rec = LayerDailyRecord.objects.get(date=date(2026, 3, 11))
        self.assertEqual(rec.status, WorkflowDocument.POSTED)
        self.assertEqual(self.w["flock"].live_birds(), 6000 - 10 - 4)

    def test_a_plain_save_leaves_a_draft_that_moves_nothing(self):
        self.client.post(reverse("layer_daily_record_add"), {
            "date": "2026-03-11", "flock": self.w["flock"].pk, "shed": self.w["shed_a"].pk,
            "mortality": 3, "culls": 1})
        rec = LayerDailyRecord.objects.get(date=date(2026, 3, 11))
        self.assertEqual(rec.status, WorkflowDocument.DRAFT)
        self.assertEqual(self.w["flock"].live_birds(), 6000 - 10)

    def test_quick_post_that_fails_keeps_the_draft_and_says_why(self):
        resp = self.client.post(reverse("layer_feed_consumption_add"), {
            "date": "2026-03-11", "flock": self.w["flock"].pk, "shed": self.w["shed_a"].pk,
            "item": self.w["feed"].pk, "quantity_kg": "99999", "then": "post"}, follow=True)
        doc = LayerFeedConsumption.objects.get(date=date(2026, 3, 11))
        self.assertEqual(doc.status, WorkflowDocument.DRAFT)
        self.assertContains(resp, "Not enough stock")
        self.assertContains(resp, "has not been posted")

    def test_the_form_rejects_a_shed_the_flock_is_not_in(self):
        resp = self.client.post(reverse("layer_daily_record_add"), {
            "date": "2026-03-11", "flock": self.w["flock"].pk, "shed": self.w["shed_b"].pk,
            "mortality": 3, "culls": 0, "then": "post"})
        rec = LayerDailyRecord.objects.filter(date=date(2026, 3, 11)).first()
        self.assertTrue(rec is None or rec.status != WorkflowDocument.POSTED)

    def test_shed_options_can_be_limited_to_sheds_the_flock_occupies(self):
        url = reverse("layer_shed_options")
        every = self.client.get(url, {"flock": self.w["flock"].pk}).json()["sheds"]
        mine = self.client.get(url, {"flock": self.w["flock"].pk, "occupied": 1}).json()["sheds"]
        self.assertEqual(len(every), 2)
        self.assertEqual([s["label"] for s in mine], ["Shed A"])
        self.assertEqual(mine[0]["flock_birds"], 5990)

    def test_mortality_report_reconciles_and_exports(self):
        resp = self.client.get(reverse("layer_mortality_report"))
        rows = resp.context["rows"]
        self.assertEqual(rows[0][4:8], [6000, 8, 2, 5990])
        self.assertEqual(rows[-1][:1] + rows[-1][5:7], ["Total", 8, 2])
        x = self.client.get(reverse("layer_mortality_report") + "?export=excel")
        self.assertIn("spreadsheetml", x["Content-Type"])

    def test_feed_report_totals_kilograms_and_compares_with_the_standard(self):
        rows = self.client.get(reverse("layer_feed_report")).context["rows"]
        self.assertEqual(rows[0][4], Decimal("330.00"))
        self.assertEqual(rows[-1][4], Decimal("330.00"))

    def test_weight_report_flags_a_flock_under_tolerance(self):
        from layer.models import LayerProductionStandard, LayerProductionStandardLine
        std = LayerProductionStandard.objects.create(
            breed=self.w["breed"], effective_from=date(2026, 1, 1), status="active", weight_tolerance_pct=10)
        LayerProductionStandardLine.objects.create(standard=std, age_weeks=1, body_weight_g=200)
        rows = self.client.get(reverse("layer_weight_report")).context["rows"]
        self.assertEqual(rows[0][-1], "Below tolerance")                  # 140 g against 200 g
        self.assertEqual(rows[0][7], "-30.0%")

    def test_reports_filter_by_flock_and_dates(self):
        url = reverse("layer_mortality_report")
        self.assertEqual(self.client.get(url, {"from": "2026-04-01"}).context["total_rows"], 0)
        self.assertEqual(self.client.get(url, {"flock": self.w["flock"].pk}).context["total_rows"], 2)

    def test_vaccination_due_report_lists_what_is_outstanding(self):
        LayerVaccinationSchedule.objects.create(name="Pox", age_days=10)
        resp = self.client.get(reverse("layer_vaccination_due_report"))
        names = [r[3] for r in resp.context["rows"]]
        self.assertIn("Pox", names)
        self.assertNotIn("Newcastle", names)                              # given on D, so checked off

    def test_settings_page_saves_the_stock_accounts(self):
        from account.models import ChartOfAccount
        other = ChartOfAccount.objects.create(
            company=self.w["account"].company, code="599999", description="Other",
            account_type=self.w["account"].account_type)
        self.client.post(reverse("layer_workflow_settings_save"),
                         {"section": "accounts", "feed_account": other.pk, "medicine_account": self.w["account"].pk})
        s = LayerStockSettings.get_solo()
        self.assertEqual((s.feed_account, s.medicine_account), (other, self.w["account"]))
        self.client.post(reverse("layer_workflow_settings_save"), {"section": "accounts"})
        s.refresh_from_db()
        self.assertIsNone(s.feed_account)

    def test_shed_sensor_hint_when_a_sensor_is_mapped(self):
        from environmental_monitoring.models import Hub, Sensor
        from layer.models import LayerShedSensor
        hub = Hub.objects.create(name="H", ip_address="10.0.0.1", device_id="hub-1")
        sensor = Sensor.objects.create(hub=hub, device_id="s-1", alias="Brooder temp", temperature_c=32.5,
                                       humidity_pct=61)
        url = reverse("layer_shed_climate")
        self.assertFalse(self.client.get(url, {"shed": self.w["shed_a"].pk}).json()["found"])
        LayerShedSensor.objects.create(shed=self.w["shed_a"], sensor=sensor)
        data = self.client.get(url, {"shed": self.w["shed_a"].pk}).json()
        self.assertEqual((data["found"], data["sensor"], data["temperature"]), (True, "Brooder temp", "32.50"))

    def test_a_shed_sensor_page_lists_the_latest_reading(self):
        from environmental_monitoring.models import Hub, Sensor
        from layer.models import LayerShedSensor
        hub = Hub.objects.create(name="H2", ip_address="10.0.0.2", device_id="hub-2")
        sensor = Sensor.objects.create(hub=hub, device_id="s-2", alias="Grower temp", temperature_c=28,
                                       humidity_pct=70)
        LayerShedSensor.objects.create(shed=self.w["shed_a"], sensor=sensor)
        self.assertContains(self.client.get(reverse("layer_shed_sensor_list")), "28.00 C / 70.00%")


class RearingAccessTests(TestCase):
    def setUp(self):
        self.group = Group.objects.create(name="Mine only")
        self.mine, self.theirs = make_branch("Mine"), make_branch("Theirs")
        LayerBranchAccess.objects.create(group=self.group).branches.add(self.mine)
        for tab in ("layer_daily_record_list", "layer_feed_consumption_list", "layer_mortality_report",
                    "layer_vaccination_due_report"):
            GroupTabPermission.objects.create(group=self.group, tab_code=tab, can_view=True, can_add=True,
                                              can_edit=True, can_print=True)
        self.user = plain_user("scoped", [self.group])
        self.client.force_login(self.user)
        self.mine_w = housed_world()
        self.theirs_w = housed_world()
        self.mine_w["farm"].branch = self.mine
        self.mine_w["farm"].save()
        self.theirs_w["farm"].branch = self.theirs
        self.theirs_w["farm"].save()

    def _rec(self, w):
        return post(LayerDailyRecord.objects.create(date=D, flock=w["flock"], shed=w["shed_a"],
                                                    mortality=5, culls=0), w["admin"])

    def test_records_and_reports_of_other_branches_are_hidden(self):
        mine, theirs = self._rec(self.mine_w), self._rec(self.theirs_w)
        self.assertEqual(self.client.get(reverse("layer_daily_record_detail", args=[mine.pk])).status_code, 200)
        self.assertEqual(self.client.get(reverse("layer_daily_record_detail", args=[theirs.pk])).status_code, 404)
        listed = {r["obj"].pk for r in self.client.get(reverse("layer_daily_record_list")).context["rows"]}
        self.assertEqual(listed, {mine.pk})
        rows = self.client.get(reverse("layer_mortality_report")).context["rows"]
        self.assertEqual([r[5] for r in rows if r[0] == "Total"], [5])

    def test_the_form_offers_only_flocks_in_scope(self):
        form = self.client.get(reverse("layer_daily_record_add")).context["form"]
        self.assertEqual(list(form.fields["flock"].queryset), [self.mine_w["flock"]])

    def test_a_user_with_view_only_cannot_use_the_add_page_or_post_to_it(self):
        GroupTabPermission.objects.filter(group=self.group, tab_code="layer_daily_record_list").update(
            can_add=False)
        self.assertEqual(self.client.get(reverse("layer_daily_record_add")).status_code, 302)
        resp = self.client.post(reverse("layer_daily_record_add"), {
            "date": "2026-03-11", "flock": self.mine_w["flock"].pk, "shed": self.mine_w["shed_a"].pk,
            "mortality": 1, "culls": 0})
        self.assertIn(resp.status_code, (302, 403))
        self.assertFalse(LayerDailyRecord.objects.filter(date=date(2026, 3, 11)).exists())

    def test_without_the_workflow_grant_quick_post_is_not_offered_and_does_not_post(self):
        resp = self.client.get(reverse("layer_daily_record_add"))
        self.assertFalse(resp.context["can_quick_post"])
        self.assertNotContains(resp, "Save &amp; post")
        self.client.post(reverse("layer_daily_record_add"), {
            "date": "2026-03-11", "flock": self.mine_w["flock"].pk, "shed": self.mine_w["shed_a"].pk,
            "mortality": 2, "culls": 0, "then": "post"})
        rec = LayerDailyRecord.objects.get(date=date(2026, 3, 11))
        self.assertEqual(rec.status, WorkflowDocument.DRAFT)
