"""Birds moved between farms: the move itself, a flock split between two farms and one moved whole, what each
farm's staff may then see and change, and what the phone is told.

The fixture is the sales world (6,000 birds in Shed A of the first farm from 2 March, eggs collected and graded
there on the 10th) plus a second farm with its own stores. Moves are dated 15 March."""
import json
from datetime import date
from decimal import Decimal
from unittest import mock

from django.contrib.auth.models import Group
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse
from inventory.models import StockReceive, StockReceiveItem, Warehouse, warehouse_item_stock

from alerthub.catalog import BY_KEY
from alerthub.models import AlertRule, Notification
from alerthub.services import scan
from layer import forms as layer_forms
from layer import views, workflow
from layer.models import (LayerBirdLedger, LayerBirdTransfer, LayerDailyRecord, LayerEggCollection, LayerEggSale,
                          LayerEggSaleLine, LayerFarm, LayerFarmAccess, LayerFeedConsumption, LayerFlock,
                          LayerFlockBudget, LayerFlockClosure, LayerHealthEvent, LayerPlacement, LayerShed,
                          LayerShedAccess)
from layer.scoping import scope
from layer.services import costing, eggs, flock as flock_svc, overview, rearing, summary
from layer.tests.factories import make_receipt, plain_user, post, sales_world

BEFORE, MOVE, AFTER = date(2026, 3, 12), date(2026, 3, 15), date(2026, 3, 17)
BASE = "/api/v1/layer"


class CrossBase(TestCase):
    def setUp(self):
        cache.clear()
        w = self.w = sales_world()
        self.admin, self.a, self.flock, self.shed_a, self.shed_a2 = (w["admin"], w["farm"], w["flock"],
                                                                     w["shed_a"], w["shed_b"])
        self.b = LayerFarm.objects.create(
            name="Second Farm", branch=w["branch"], feed_store=Warehouse.objects.create(name="Second Feed Store"),
            egg_store=Warehouse.objects.create(name="Second Egg Store"))
        self.house = LayerShed.objects.create(farm=self.b, name="Second House", capacity=7000, shed_type="layer")
        stock = StockReceive.objects.create(date=date(2026, 1, 1), chart_of_account=w["account"])
        for item, quantity, rate in ((w["feed"], "500", "40"), (w["medicine"], "10", "240")):
            StockReceiveItem.objects.create(receive=stock, item=item, quantity=Decimal(quantity), rate=Decimal(rate),
                                            location_type="warehouse", warehouse=self.b.feed_store)
        self.client.force_login(self.admin)

    def transfer(self, qty, dead=0, source=None, target=None, day=MOVE, **extra):
        return LayerBirdTransfer(date=day, flock=self.flock, from_shed=source or self.shed_a,
                                 to_shed=target or self.house, quantity=qty, dead_in_transit=dead, **extra)

    def move(self, qty, dead=0, **extra):
        row = self.transfer(qty, dead, **extra)
        row.full_clean()
        row.save()
        return post(row, self.admin)

    def live(self, shed):
        return flock_svc.shed_birds(shed.pk)

    def entry(self, model, shed, day=AFTER, **values):
        return model(date=day, flock=self.flock, shed=shed, **values)

    def file(self, row):
        row.full_clean()
        row.save()
        return post(row, self.admin)

    def limited(self, name, farms=None, sheds=None):
        group = Group.objects.create(name=f"{name} group")
        if farms is not None:
            LayerFarmAccess.objects.create(group=group).farms.set(farms)
        if sheds is not None:
            LayerShedAccess.objects.create(group=group).sheds.set(sheds)
        return plain_user(name, [group])


class TheMoveTests(CrossBase):
    def test_birds_leave_one_farm_arrive_less_those_that_died_and_the_flock_is_on_both(self):
        row = self.move(2000, dead=12, vehicle="UP45 T 1234")
        self.assertEqual((self.live(self.shed_a), self.live(self.house), self.flock.live_birds()),
                         (4000, 1988, 5988))
        self.assertEqual(self.flock.birds_housed(), 6000)
        self.assertEqual(flock_svc.farm_ids_on(self.flock), {self.a.pk, self.b.pk})
        self.assertEqual(self.flock.farm_label(), f"{self.a.name} + Second Farm")
        self.assertEqual(self.flock.farm, self.a)                       # where it started, unchanged
        moves = sorted(LayerBirdLedger.objects.filter(source_object_id=row.pk, date=MOVE)
                       .exclude(movement_type="placement").values_list("movement_type", "quantity"))
        self.assertEqual(moves, [("transfer", -2000), ("transfer", 2000), ("transit", -12)])
        self.assertIn("by vehicle UP45 T 1234", row.narration)
        self.assertIn("12 died on the way, 1,988 arrived", row.narration)
        self.assertIn(f"{self.a.name} / Shed A", row.narration)

    def test_deaths_on_the_way_count_as_flock_mortality_but_not_as_a_missing_daily_record(self):
        self.move(2000, dead=12)
        totals = rearing.mortality_totals(self.flock)
        self.assertEqual((totals["mortality"], totals["in_transit"], str(totals["mortality_pct"])), (12, 12, "0.20"))
        rows = [r for r in eggs.daily_reconciliation(self.flock, MOVE, MOVE)]
        self.assertEqual({r["shed"].name: (r["in"], r["dead"], r["check"]) for r in rows},
                         {"Shed A": (-2000, 0, "OK"), "Second House": (1988, 0, "OK")})
        held = flock_svc.shed_stats([self.house.pk])[self.house.pk]
        self.assertEqual((held["housed"], held["live"]), (2000, 1988))

    def test_capacity_is_checked_against_the_birds_that_arrive(self):
        LayerShed.objects.filter(pk=self.house.pk).update(capacity=1990)
        self.house.refresh_from_db()
        with self.assertRaisesMessage(ValidationError, "exceed its capacity"):
            self.move(2000, dead=5)
        self.move(2000, dead=12)

    def test_what_cannot_be_moved_or_recorded(self):
        with self.assertRaisesMessage(ValidationError, "move between farms"):
            self.transfer(100, dead=1, target=self.shed_a2).full_clean()
        with self.assertRaisesMessage(ValidationError, "More birds cannot die"):
            self.transfer(100, dead=101).full_clean()
        with self.assertRaisesMessage(ValidationError, "was not on this shed's farm"):
            self.transfer(100, source=self.house, target=self.shed_a).full_clean()
        with self.assertRaisesMessage(ValidationError, "cannot be moved"):
            self.move(6001)

    def test_cancelling_puts_every_bird_back_including_those_that_died(self):
        row = self.move(2000, dead=12)
        workflow.transition(row, "cancel", self.admin, reason="Wrong shed")
        self.assertEqual((self.live(self.shed_a), self.live(self.house), self.flock.live_birds()), (6000, 0, 6000))
        self.assertEqual(rearing.mortality_totals(self.flock)["mortality"], 0)

    def test_a_move_cannot_be_undone_once_the_arrivals_have_gone(self):
        row = self.move(2000, dead=12)
        self.file(self.entry(LayerDailyRecord, self.house, mortality=5, culls=0))
        with self.assertRaisesMessage(ValidationError, "cannot be moved back"):
            workflow.transition(row, "cancel", self.admin, reason="x")

    def test_a_posted_move_can_be_corrected(self):
        row = self.move(2000, dead=12)
        row = LayerBirdTransfer.objects.get(pk=row.pk)
        row.quantity, row.dead_in_transit = 1500, 3
        workflow.amend(row, self.admin, "Recounted", row.save)
        self.assertEqual((self.live(self.shed_a), self.live(self.house)), (4500, 1497))
        self.assertEqual(rearing.mortality_totals(self.flock)["mortality"], 3)


class SplitFlockTests(CrossBase):
    def setUp(self):
        super().setUp()
        self.row = self.move(2000)

    def test_each_farms_entries_use_that_farms_stores(self):
        before = (warehouse_item_stock(self.w["feed"].pk, self.a.feed_store_id),
                  warehouse_item_stock(self.w["feed"].pk, self.b.feed_store_id))
        for shed, kg in ((self.shed_a, "30"), (self.house, "20")):
            self.file(self.entry(LayerFeedConsumption, shed, item=self.w["feed"], quantity_kg=Decimal(kg)))
        self.assertEqual((warehouse_item_stock(self.w["feed"].pk, self.a.feed_store_id),
                          warehouse_item_stock(self.w["feed"].pk, self.b.feed_store_id)),
                         (before[0] - 30, before[1] - 20))
        self.file(self.entry(LayerEggCollection, self.house, round=self.w["morning"], good=900))
        self.assertEqual(warehouse_item_stock(self.w["ungraded"].pk, self.b.egg_store_id), 900)

    def test_entries_are_refused_where_the_flock_was_not_on_that_day(self):
        with self.assertRaisesMessage(ValidationError, "different farm than the flock was on"):
            self.entry(LayerDailyRecord, self.house, day=BEFORE, mortality=1).full_clean()
        self.entry(LayerDailyRecord, self.shed_a, day=BEFORE, mortality=1).full_clean()       # before the move
        self.entry(LayerDailyRecord, self.shed_a, mortality=1).full_clean()                   # half still there

    def sale(self, farm, qty=100):
        sale = LayerEggSale.objects.create(date=AFTER, farm=farm, customer=self.w["customer"])
        LayerEggSaleLine.objects.create(sale=sale, grade=self.w["grades"]["M"], quantity=qty, rate=Decimal("5"))
        sale.recalculate()
        sale.save()
        return sale

    def test_a_withdrawal_holds_eggs_on_every_farm_the_flock_collected_on(self):
        self.file(self.entry(LayerEggCollection, self.house, day=MOVE, round=self.w["morning"], good=500))
        self.file(self.entry(LayerHealthEvent, self.house, day=MOVE, item=self.w["medicine"], kind="medicine",
                             quantity=Decimal("1"), birds_treated=100, withdrawal_days=7))
        for farm in (self.a, self.b):
            self.assertEqual([f for f, _ in self.sale(farm).held_flocks()], [self.flock], farm)

    def test_the_flock_shows_under_both_farms(self):
        for farm in (self.a, self.b):
            rows = self.client.get(reverse("layer_flock_list") + f"?farm={farm.pk}").context["rows"]
            self.assertEqual([r["obj"] for r in rows], [self.flock], farm)
            report = self.client.get(reverse("layer_flock_register_report") + f"?farm={farm.pk}&export=json").json()
            self.assertEqual([r[2] for r in report["rows"]], [self.flock.farm_label()])
        self.assertContains(self.client.get(reverse("layer_flock_detail", args=[self.flock.pk])), "Second Farm")

    def test_each_farm_page_counts_the_birds_that_are_there(self):
        from layer.views_farm import farm_queryset
        for farm, birds in ((self.a, 4000), (self.b, 2000)):
            row = farm_queryset(self.admin).get(pk=farm.pk)
            self.assertEqual((row.live_birds, row.active_flocks), (birds, 1), farm)
            context = self.client.get(reverse("layer_farm_detail", args=[farm.pk])).context
            self.assertEqual([(f["flock"], f["live"]) for f in context["flocks"]], [(self.flock, birds)])

    def test_the_shed_pickers_offer_both_farms(self):
        url = reverse("layer_shed_options") + f"?flock={self.flock.pk}"
        offered = {s["id"]: s["label"] for s in self.client.get(url + "&occupied=1").json()["sheds"]}
        self.assertEqual(set(offered), {self.shed_a.pk, self.house.pk})
        self.assertEqual(offered[self.house.pk], "Second Farm / Second House")
        placing = {s["id"] for s in self.client.get(url).json()["sheds"]}
        self.assertEqual(placing, {self.shed_a.pk, self.shed_a2.pk, self.house.pk})

    def test_more_chicks_go_only_where_the_flock_is(self):
        third = LayerShed.objects.create(
            farm=LayerFarm.objects.create(name="Third Farm", branch=self.w["branch"]), name="Far", capacity=500)
        receipt = post(make_receipt(self.w, qty=100, free=0, dead=0, on=BEFORE), self.admin)
        def placement(shed):
            return LayerPlacement(date=AFTER, flock=self.flock, kind="receipt", receipt=receipt, shed=shed,
                                  quantity=50)
        placement(self.house).full_clean()
        with self.assertRaisesMessage(ValidationError, "only on a farm where this flock has birds"):
            placement(third).full_clean()

    def test_it_closes_only_when_no_farm_holds_a_bird(self):
        closure = LayerFlockClosure.objects.create(date=AFTER, flock=self.flock)
        with self.assertRaisesMessage(ValidationError, "still has 6,000 birds"):
            post(closure, self.admin)


class MovedWholeTests(CrossBase):
    """All 6,000 birds go to the second farm."""

    def setUp(self):
        super().setUp()
        self.old = self.file(self.entry(LayerDailyRecord, self.shed_a, day=BEFORE, mortality=0, culls=0))
        self.row = self.move(6000)
        self.old_staff = self.limited("old_hand", farms=[self.a])
        self.new_staff = self.limited("new_hand", farms=[self.b])

    def test_the_flock_is_on_the_new_farm(self):
        self.assertEqual(flock_svc.farm_ids_on(self.flock), {self.b.pk})
        self.assertEqual(self.flock.farm_label(), "Second Farm")
        rows = self.client.get(reverse("layer_flock_list") + f"?farm={self.a.pk}").context["rows"]
        self.assertEqual(rows, [])
        with self.assertRaisesMessage(ValidationError, "different farm than the flock was on"):
            self.entry(LayerFeedConsumption, self.shed_a, item=self.w["feed"], quantity_kg=Decimal("1")).full_clean()

    def test_the_old_farm_keeps_its_records_and_the_new_farm_does_not_get_them(self):
        for user, sees in ((self.old_staff, True), (self.new_staff, False)):
            self.assertEqual(self.old in scope(user, LayerDailyRecord.objects.all()), sees)
        self.assertIn(self.flock, scope(self.old_staff, LayerFlock.objects.all()))
        self.assertIn(self.flock, scope(self.new_staff, LayerFlock.objects.all()))

    def test_only_the_farm_it_is_on_may_change_what_concerns_the_whole_flock(self):
        for user, may in ((self.old_staff, False), (self.new_staff, True)):
            for form in (layer_forms.LayerFlockClosureForm, layer_forms.LayerFlockExpenseForm,
                         layer_forms.LayerFlockBudgetForm, layer_forms.LayerChickReceiptForm):
                self.assertEqual(self.flock in form(user=user).fields["flock"].queryset, may,
                                 (user.username, form.__name__))
        self.client.force_login(self.old_staff)
        page = self.client.get(reverse("layer_flock_detail", args=[self.flock.pk]))
        self.assertContains(page, "no longer on a farm you can open")
        self.assertNotContains(page, reverse("layer_flock_edit", args=[self.flock.pk]))
        self.assertEqual(self.client.get(reverse("layer_flock_edit", args=[self.flock.pk])).status_code, 404)
        self.client.force_login(self.new_staff)
        self.assertEqual(self.client.get(reverse("layer_flock_edit", args=[self.flock.pk])).status_code, 200)

    def test_the_new_farms_staff_can_edit_the_flock_though_it_started_elsewhere(self):
        flock = LayerFlock.objects.get(pk=self.flock.pk)
        form = layer_forms.LayerFlockForm(
            {"name": flock.name, "farm": self.a.pk, "breed": flock.breed_id, "remarks": "Moved",
             "opening_eggs_laid": 0},
            instance=flock, user=self.new_staff)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.cleaned_data["farm"], self.a)

    def test_a_budget_is_listed_for_both_but_changed_only_where_the_flock_is(self):
        budget = LayerFlockBudget.objects.create(flock=self.flock)
        self.client.force_login(self.old_staff)
        rows = self.client.get(reverse("layer_flock_budget_list")).context["rows"]
        self.assertEqual([(r["obj"], r["locked"]) for r in rows], [(budget, True)])
        self.assertEqual(self.client.get(reverse("layer_flock_budget_edit", args=[budget.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse("layer_flock_budget_delete", args=[budget.pk])).status_code, 404)
        self.assertTrue(LayerFlockBudget.objects.filter(pk=budget.pk).exists())


class MoveAccessTests(CrossBase):
    def setUp(self):
        super().setUp()
        self.row = self.move(2000)

    def test_either_farm_may_look_and_only_both_may_change(self):
        people = {"a": self.limited("a_only", farms=[self.a]), "b": self.limited("b_only", farms=[self.b]),
                  "both": self.limited("both", farms=[self.a, self.b]),
                  "elsewhere": self.limited("elsewhere", farms=[])}
        seen = {k: self.row in scope(u, LayerBirdTransfer.objects.all()) for k, u in people.items()}
        changed = {k: self.row in scope(u, LayerBirdTransfer.objects.all(), change=True) for k, u in people.items()}
        self.assertEqual(seen, {"a": True, "b": True, "both": True, "elsewhere": False})
        self.assertEqual(changed, {"a": False, "b": False, "both": True, "elsewhere": False})

    def test_a_shed_limit_works_the_same_way_from_either_end(self):
        mine = self.limited("shed_end", sheds=[self.house])
        self.assertIn(self.row, scope(mine, LayerBirdTransfer.objects.all()))
        self.assertNotIn(self.row, scope(mine, LayerBirdTransfer.objects.all(), change=True))

    def test_a_move_within_a_farm_still_needs_both_sheds_to_be_seen(self):
        within = self.move(100, target=self.shed_a2)
        self.assertNotIn(within, scope(self.limited("one_shed", sheds=[self.shed_a]), LayerBirdTransfer.objects.all()))

    def test_one_end_can_open_it_on_the_web_but_do_nothing_to_it(self):
        self.client.force_login(self.limited("b_only", farms=[self.b]))
        detail = self.client.get(reverse("layer_bird_transfer_detail", args=[self.row.pk]))
        self.assertEqual(detail.status_code, 200)
        self.assertTrue(detail.context["view_only"])
        self.assertEqual((detail.context["actions"], detail.context["can_amend"], detail.context["can_remove"],
                          detail.context["tp"]["add"]), ([], False, False, False))
        self.assertContains(self.client.get(reverse("layer_bird_transfer_list")), "View only")
        for name, method in (("edit", "get"), ("delete", "post"), ("action", "post"), ("attachments", "post")):
            url = reverse(f"layer_bird_transfer_{name}", args=[self.row.pk])
            self.assertEqual(getattr(self.client, method)(url, {"action": "cancel", "reason": "x"}).status_code,
                             404, name)
        self.assertEqual(self.client.get(reverse("layer_bird_transfer_attachments", args=[self.row.pk])).status_code,
                         200)
        self.assertEqual(LayerBirdTransfer.objects.get(pk=self.row.pk).status, "posted")

    def test_one_end_can_open_it_on_the_phone_but_do_nothing_to_it(self):
        self.client.force_login(self.limited("a_only", farms=[self.a]))
        url = f"{BASE}/docs/bird_transfer/{self.row.pk}/"
        data = self.client.get(url).json()["data"]
        self.assertEqual((data["actions"], data["can_edit"], data["can_amend"], data["can_remove"],
                          data["can_attach"]), ([], False, False, False, False))
        refused = [self.client.put(url, "{}", content_type="application/json"), self.client.delete(url),
                   self.client.post(url + "action", {"action": "cancel", "reason": "x"}),
                   self.client.post(url + "attachments", {})]
        self.assertEqual([r.status_code for r in refused], [403] * 4)
        self.assertIn("not change it", refused[0].content.decode())
        self.assertEqual(LayerBirdTransfer.objects.get(pk=self.row.pk).status, "posted")

    def test_someone_with_one_end_cannot_record_a_move_to_the_other(self):
        form = layer_forms.LayerBirdTransferForm(user=self.limited("a_only", farms=[self.a]))
        self.assertNotIn(self.house, form.fields["to_shed"].queryset)
        both = layer_forms.LayerBirdTransferForm(user=self.limited("both", farms=[self.a, self.b]))
        self.assertIn(self.house, both.fields["to_shed"].queryset)

    def test_alerts_reach_those_on_any_farm_the_flock_has_been_on(self):
        from alerthub.detectors.layer import _may_see
        self.assertTrue(_may_see(self.flock.pk)(self.limited("b_only", farms=[self.b])))


class PhoneAndTableTests(CrossBase):
    def manifest_fields(self, key):
        doc = [i for s in self.client.get(f"{BASE}/manifest").json()["data"]["sections"] for i in s["items"]
               if i["key"] == key][0]
        return {f["name"]: f for f in doc["fields"]}

    def test_the_phone_may_pick_any_receiving_shed_and_narrows_the_rest_by_the_flocks_farms(self):
        fields = self.manifest_fields("bird_transfer")
        self.assertNotIn("narrow", fields["to_shed"])
        self.assertEqual(fields["from_shed"]["narrow"],
                         {"field": "flock", "match": "farm", "from": "refs", "list": "farms"})
        self.assertIn("vehicle", fields)
        self.assertFalse(fields["dead_in_transit"]["required"])
        self.move(2000)
        options = self.client.get(f"{BASE}/docs/daily_record/options/flock").json()["data"]
        mine = [o for o in options if o["value"] == self.flock.pk][0]
        self.assertEqual(mine["refs"]["farms"], sorted([self.a.pk, self.b.pk]))

    def test_a_move_sent_from_the_phone_is_posted(self):
        body = {"date": MOVE.isoformat(), "flock": self.flock.pk, "from_shed": self.shed_a.pk,
                "to_shed": self.house.pk, "quantity": 500, "vehicle": "UP45 T 9", "dead_in_transit": 2, "then": "post"}
        response = self.client.post(f"{BASE}/docs/bird_transfer/", json.dumps(body), content_type="application/json")
        self.assertEqual(response.status_code, 201, response.content[:400])
        data = response.json()["data"]
        self.assertEqual((data["status"], data["warnings"]), ("posted", []))
        self.assertEqual(dict(data["rows"])["Arrived"], "498")
        self.assertEqual(self.live(self.house), 498)

    def test_an_older_phone_that_sends_no_new_fields_still_moves_birds(self):
        body = {"date": MOVE.isoformat(), "flock": self.flock.pk, "from_shed": self.shed_a.pk,
                "to_shed": self.shed_a2.pk, "quantity": 10, "then": "post"}
        response = self.client.post(f"{BASE}/docs/bird_transfer/", json.dumps(body), content_type="application/json")
        self.assertEqual(response.json()["data"]["status"], "posted")

    def test_the_entry_table_filters_by_every_farm_of_the_flock(self):
        self.move(2000)
        html = self.client.get(reverse("layer_placement_multi")).content.decode()
        self.assertIn(f'data-farms="{" ".join(str(i) for i in sorted([self.a.pk, self.b.pk]))}"', html)
        self.assertEqual(self.client.get(reverse("layer_bird_transfer_multi")).status_code, 200)

    def test_the_phone_flock_page_names_both_farms(self):
        self.move(2000)
        page = self.client.get(f"{BASE}/pages/flock/{self.flock.pk}").json()["data"]
        about = [b for b in page["blocks"] if b.get("title") == "About"][0]
        self.assertEqual(dict(about["rows"])["Farm"], f"{self.a.name} + Second Farm")

    def test_the_register_names_the_farms_only_for_a_move_between_them(self):
        crossing, within = self.move(100), self.move(50, target=self.shed_a2)
        cells = views.DOCS["bird_transfer"]["cells"]
        self.assertEqual(cells(crossing)[3:5], [f"{self.a.name} / Shed A", "Second Farm / Second House"])
        self.assertEqual(cells(within)[3:5], ["Shed A", "Shed B"])
        self.assertNotIn("Died on the way", dict((str(a), b) for a, b in views.DOCS["bird_transfer"]["detail_rows"](within)))
        self.assertEqual(costing.summary(self.flock)["housed"], 6000)


class DeathsOnTheWayInDailyFiguresTests(CrossBase):
    """A bird that died on the road is on no daily record, yet it died that day: the mortality report,
    "Dead today", the mortality alert and the WhatsApp summary all count it, at the receiving farm."""

    def report(self, query=""):
        data = self.client.get(reverse("layer_mortality_report") + f"?export=json{query}").json()
        return data["rows"]

    def road(self, rows):
        return [r for r in rows if "died on the way" in r[3]]

    def on_move_day(self):
        return mock.patch("django.utils.timezone.localdate", return_value=MOVE)

    def alert(self):
        spec = BY_KEY["layer.high_mortality"]
        AlertRule.objects.create(name=spec.label, rule_key=spec.key, priority=spec.priority, is_active=True,
                                 threshold=spec.threshold.default, operator=spec.threshold.operator)
        with self.on_move_day():
            self.assertEqual(scan(rule_key=spec.key).failed, [])
        return list(Notification.objects.filter(rule_key=spec.key))

    def test_the_mortality_report_lists_them_in_date_order_and_totals_them(self):
        self.file(self.entry(LayerDailyRecord, self.shed_a, day=BEFORE, mortality=4, culls=1))
        self.move(2000, dead=12)
        self.file(self.entry(LayerDailyRecord, self.house, mortality=3, culls=0))
        rows = self.report()
        self.assertEqual([(r[0], r[5], r[6]) for r in rows],
                         [("10-Mar-2026", "0", "0"), ("12-Mar-2026", "4", "1"), ("15-Mar-2026", "12", "0"),
                          ("17-Mar-2026", "3", "0"), ("Total", "19", "1")])
        self.assertEqual(rows[2], ["15-Mar-2026", self.flock.name, "Second Farm",
                                   f"Second House (died on the way from {self.a.name} / Shed A)",
                                   "-", "12", "0", "-", "-"])
        self.assertEqual(str(rearing.mortality_totals(self.flock)["mortality"]), rows[-1][5])
        for kind in ("excel", "pdf"):
            self.assertEqual(self.client.get(reverse("layer_mortality_report") + f"?export={kind}").status_code, 200)
        self.assertContains(self.client.get(reverse("layer_mortality_report")), "died on the way from")

    def test_each_filter_applies_to_them_and_they_count_for_the_receiving_farm_only(self):
        self.move(2000, dead=12)
        self.assertEqual(len(self.road(self.report(f"&farm={self.b.pk}"))), 1)
        self.assertEqual(self.road(self.report(f"&farm={self.a.pk}")), [])
        self.assertEqual(len(self.road(self.report(f"&flock={self.flock.pk}&from=2026-03-15&to=2026-03-15"))), 1)
        self.assertEqual(self.road(self.report("&from=2026-03-16")), [])
        self.assertEqual(self.road(self.report("&to=2026-03-14")), [])
        self.assertEqual(self.report(f"&flock={self.flock.pk + 999}"), [])

    def test_a_cancelled_move_or_one_with_no_deaths_adds_nothing(self):
        before = self.report()                                        # the fixture's own record: no deaths
        self.move(100)
        self.assertEqual(self.report(), before)
        row = self.move(2000, dead=12)
        self.assertNotEqual(self.report(), before)
        workflow.transition(row, "cancel", self.admin, reason="Wrong shed")
        self.assertEqual(self.report(), before)
        with self.on_move_day():
            self.assertEqual(overview.dashboard(self.admin)["rearing_cards"]["Dead today"], 0)

    def test_either_farms_staff_see_them_once_and_other_staff_do_not(self):
        third = LayerFarm.objects.create(name="Third Farm", branch=self.w["branch"])
        sending = self.limited("sending", farms=[self.a])
        receiving = self.limited("receiving", farms=[self.b])
        elsewhere = self.limited("elsewhere", farms=[third])
        self.move(2000, dead=12)
        for user, dead in ((sending, 12), (receiving, 12), (elsewhere, 0)):
            with self.subTest(user=user.username):
                with self.on_move_day():
                    self.assertEqual(overview.dashboard(user)["rearing_cards"]["Dead today"], dead)
                self.client.force_login(user)
                self.assertEqual(len(self.road(self.report())), 1 if dead else 0)

    def test_dead_today_and_the_whatsapp_summary_add_them_to_the_daily_records(self):
        self.file(self.entry(LayerDailyRecord, self.shed_a, day=MOVE, mortality=4, culls=0))
        self.move(2000, dead=12)
        with self.on_move_day():
            self.assertEqual(overview.dashboard(self.admin)["rearing_cards"]["Dead today"], 16)
        data = summary.build(MOVE)
        self.assertEqual((data["totals"]["deaths"], data["context"]["Deaths"]), (16, "16"))
        self.assertEqual(summary.build(AFTER)["totals"]["deaths"], 0)

    def test_deaths_on_the_way_alone_raise_the_mortality_alert(self):
        self.move(2000, dead=12)                                      # 12 of 6,000 = 0.200%
        [note] = self.alert()
        self.assertIn("12 bird(s) died", note.message)
        self.assertIn("12 of them on the way between farms", note.message)
        self.assertIn("0.200%", note.message)

    def test_the_alert_adds_them_to_the_same_days_record_in_one_alert(self):
        self.file(self.entry(LayerDailyRecord, self.shed_a, day=MOVE, mortality=4, culls=0))
        self.move(2000, dead=3)                                       # neither 4 nor 3 alone passes 0.10%
        [note] = self.alert()
        self.assertIn("7 bird(s) died", note.message)
        self.assertIn("3 of them on the way", note.message)
