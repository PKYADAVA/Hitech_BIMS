"""Moving birds from one flock into another: any two flocks with a reason; cost and any medication hold go with
the birds; the receiving flock counts them as birds it has taken in."""
import json
from datetime import date
from decimal import Decimal

from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from layer import workflow
from layer.models import (LayerBirdLedger, LayerBirdTransfer, LayerBreed, LayerDailyRecord, LayerExpenseCategory,
                          LayerFeedConsumption, LayerFlock, LayerFlockClosure, LayerFlockExpense, LayerHealthEvent)
from layer.services import costing, eggs, rearing
from layer.services import flock as flock_svc
from layer.tests.factories import housed_world, make_placement, make_receipt, post

DAY = date(2026, 3, 10)


class Base(TestCase):
    """Flock A: 6,000 birds in Shed A, chicks 385,000. Flock B: 2,000 birds in Shed B, chicks 80,000."""

    def setUp(self):
        cache.clear()
        self.w = housed_world(feed_kg=2000, capacity=12000)
        self.admin = self.w["admin"]
        self.client.force_login(self.admin)
        self.a = self.w["flock"]
        self.b = self.new_flock("Flock B")
        self.house(self.b, self.w["shed_b"], 2000, rate="40")

    def new_flock(self, name, breed=None):
        return LayerFlock.objects.create(name=name, farm=self.w["farm"], breed=breed or self.w["breed"])

    def house(self, flock, shed, birds, rate="40"):
        world = dict(self.w, flock=flock)
        receipt = post(make_receipt(world, qty=birds, free=0, dead=0, rate=rate), self.admin)
        post(make_placement(world, receipt, shed, birds), self.admin)

    def move(self, birds=1500, source=None, into=None, from_shed=None, to_shed=None, day=DAY, posted=True, **kw):
        doc = LayerBirdTransfer.objects.create(
            date=day, flock=source or self.a, to_flock=into if into is not None else self.b,
            from_shed=from_shed or self.w["shed_a"], to_shed=to_shed or self.w["shed_b"], quantity=birds,
            reason=kw.pop("reason", "levelling the sheds"), **kw)
        return post(doc, self.admin) if posted else doc

    def feed(self, flock, shed, kg="100", day=date(2026, 3, 9)):
        return post(LayerFeedConsumption.objects.create(date=day, flock=flock, shed=shed, item=self.w["feed"],
                                                        quantity_kg=Decimal(kg)), self.admin)

    def cost(self, flock):
        return {k: v for k, v in costing.summary(LayerFlock.objects.get(pk=flock.pk))["by_kind"].items() if v}

    def counts(self, flock):
        f = LayerFlock.objects.get(pk=flock.pk)
        return f.live_birds(), f.birds_housed(), f.birds_given()


class Birds(Base):
    def test_the_birds_change_flock_and_the_housed_figures_follow(self):
        doc = self.move(1500)
        self.assertEqual(self.counts(self.a), (4500, 6000, 1500))
        self.assertEqual(self.counts(self.b), (3500, 3500, 0))
        self.assertEqual(set(doc.stock_links() if hasattr(doc, "stock_links") else []), set())
        self.assertEqual(set(LayerBirdLedger.objects.filter(movement_type="flock_move")
                             .values_list("flock_id", "quantity")), {(self.a.pk, -1500), (self.b.pk, 1500)})
        self.assertIn("into flock Flock B", doc.narration)

    def test_the_giving_flocks_mortality_is_not_raised_by_birds_that_left_alive(self):
        post(LayerDailyRecord.objects.create(date=date(2026, 3, 8), flock=self.a, shed=self.w["shed_a"],
                                             mortality=60, culls=0), self.admin)
        self.move(3000)
        self.assertEqual(rearing.mortality_totals(self.a)["mortality_pct"], Decimal("1.00"))

    def test_cancelling_puts_everything_back(self):
        doc = self.move(1500, dead_in_transit=0)
        workflow.transition(doc, "cancel", self.admin, reason="wrong flock")
        self.assertEqual(self.counts(self.a), (6000, 6000, 0))
        self.assertEqual(self.counts(self.b), (2000, 2000, 0))
        self.assertEqual(self.cost(self.b), {"Chicks": Decimal("80000.00")})

    def test_it_cannot_be_cancelled_once_the_moved_birds_are_gone(self):
        doc = self.move(1500)
        post(LayerDailyRecord.objects.create(date=date(2026, 3, 11), flock=self.b, shed=self.w["shed_b"],
                                             mortality=2500, culls=0), self.admin)
        with self.assertRaisesMessage(ValidationError, "cannot be moved back"):
            workflow.transition(doc, "cancel", self.admin, reason="no")

    def test_flocks_can_be_mixed_where_they_stand_even_in_a_full_shed(self):
        shed = self.w["shed_a"]
        shed.capacity = 6000
        shed.save()
        self.move(1000, to_shed=shed)
        self.assertEqual({r["flock"].pk: r["live"] for r in flock_svc.shed_stats([shed.pk])[shed.pk]["flocks"]},
                         {self.a.pk: 5000, self.b.pk: 1000})
        self.assertEqual(flock_svc.shed_stats([shed.pk])[shed.pk]["housed"], 6000)
        doc = LayerBirdTransfer.objects.get()
        self.assertIn(f"into flock Flock B in {shed.name}", doc.narration)
        self.assertNotIn(f"from {shed.name} to {shed.name}", doc.narration)
        page = self.client.get(reverse("layer_bird_transfer_detail", args=[doc.pk]))
        rows = dict((str(k), str(v)) for k, v in page.context["detail_rows"])
        self.assertEqual(rows[f"Flock B now in {shed.name}"], "1,000")       # the receiving flock's birds

    def test_a_flock_with_no_birds_yet_becomes_active_and_goes_back_on_cancel(self):
        empty = self.new_flock("Flock C")
        doc = self.move(500, into=empty)
        self.assertEqual(LayerFlock.objects.get(pk=empty.pk).status, LayerFlock.ACTIVE)
        workflow.transition(doc, "cancel", self.admin, reason="no")
        self.assertEqual(LayerFlock.objects.get(pk=empty.pk).status, LayerFlock.PLANNED)

    def test_moving_every_bird_out_lets_the_flock_be_closed(self):
        self.move(6000)
        closure = post(LayerFlockClosure.objects.create(date=date(2026, 3, 11), flock=self.a), self.admin)
        self.assertEqual(closure.status, "posted")

    def test_the_daily_reconciliation_still_balances(self):
        self.move(1500)
        row = eggs.daily_reconciliation(self.b, DAY, DAY)[0]
        self.assertEqual((row["opening"], row["in"], row["closing"], row["check"]), (2000, 1500, 3500, "OK"))


class Rules(Base):
    def test_mixing_needs_a_reason(self):
        with self.assertRaisesMessage(ValidationError, "reason for mixing"):
            self.move(reason="", posted=False).full_clean()

    def test_choosing_its_own_flock_is_an_ordinary_move(self):
        doc = self.move(100, into=self.a, reason="")
        self.assertIsNone(doc.to_flock)
        self.assertFalse(doc.mixing)
        self.assertEqual(self.counts(self.a), (6000, 6000, 0))

    def test_without_a_change_of_flock_the_shed_must_change(self):
        doc = LayerBirdTransfer(date=DAY, flock=self.a, from_shed=self.w["shed_a"], to_shed=self.w["shed_a"],
                                quantity=5)
        with self.assertRaisesMessage(ValidationError, "different shed"):
            doc.full_clean()

    def test_a_closed_flock_cannot_receive_birds(self):
        LayerFlock.objects.filter(pk=self.b.pk).update(status=LayerFlock.CLOSED)
        self.b.refresh_from_db()
        with self.assertRaisesMessage(ValidationError, "closed"):
            self.move(posted=False).full_clean()

    def test_a_draft_cannot_be_posted_into_a_flock_closed_since_it_was_saved(self):
        draft = self.move(100, posted=False)
        LayerFlock.objects.filter(pk=self.b.pk).update(status=LayerFlock.CLOSED)      # closed behind its back
        with self.assertRaisesMessage(ValidationError, "closed"):
            post(LayerBirdTransfer.objects.get(pk=draft.pk), self.admin)
        self.assertEqual(self.counts(self.a), (6000, 6000, 0))
        self.assertFalse(LayerBirdLedger.objects.filter(movement_type="flock_move").exists())

    def test_even_a_stale_copy_cannot_write_birds_into_a_closed_flock(self):
        draft = self.move(100, posted=False)                       # still holds the flock as it was: open
        LayerFlock.objects.filter(pk=self.b.pk).update(status=LayerFlock.CLOSED)
        with self.assertRaises(ValidationError):
            post(draft, self.admin)
        self.assertFalse(LayerBirdLedger.objects.filter(movement_type="flock_move").exists())
        self.assertEqual(self.counts(self.a), (6000, 6000, 0))

    def test_any_two_flocks_with_what_differs_spelt_out(self):
        other = self.new_flock("Flock Z", breed=LayerBreed.objects.create(name="Another breed", strain="X"))
        self.house(other, self.w["shed_b"], 100)
        doc = self.move(50, into=other)
        text = " ".join(doc.mixing_warnings())
        self.assertIn("breeds differ", text)
        self.assertIn("costs so far move with the birds", text)

    def test_the_shed_still_has_to_have_room(self):
        shed = self.w["shed_b"]
        shed.capacity = 2500
        shed.save()
        with self.assertRaisesMessage(ValidationError, "exceed its capacity"):
            self.move(600)


class Cost(Base):
    def test_a_share_of_every_head_of_cost_goes_with_the_birds(self):
        self.feed(self.a, self.w["shed_a"])                                  # 4,000 of feed before the move
        self.move(1500)                                                      # a quarter of A's 6,000 birds
        self.assertEqual(self.cost(self.a), {"Chicks": Decimal("288750.00"), "Feed": Decimal("3000.00")})
        self.assertEqual(self.cost(self.b), {"Chicks": Decimal("176250.00"), "Feed": Decimal("1000.00")})

    def test_nothing_is_created_or_lost(self):
        self.feed(self.a, self.w["shed_a"], "70")
        self.move(1700)
        total = sum(self.cost(self.a).values()) + sum(self.cost(self.b).values())
        self.assertEqual(total, Decimal("385000") + Decimal("80000") + Decimal("2800"))

    def test_what_is_spent_afterwards_stays_where_it_is_spent(self):
        self.move(1500)
        self.feed(self.a, self.w["shed_a"], day=date(2026, 3, 11))
        self.assertEqual(self.cost(self.a)["Feed"], Decimal("4000.00"))
        self.assertNotIn("Feed", self.cost(self.b))

    def test_a_late_bill_dated_before_the_move_is_shared_too(self):
        self.move(1500)
        category = LayerExpenseCategory.objects.create(name="Litter")
        post(LayerFlockExpense.objects.create(date=date(2026, 3, 5), flock=self.a, category=category,
                                              amount=Decimal("1000")), self.admin)
        self.assertEqual(self.cost(self.a)["Other"], Decimal("750.00"))
        self.assertEqual(self.cost(self.b)["Other"], Decimal("250.00"))

    def test_birds_that_died_leave_their_cost_with_the_living(self):
        post(LayerDailyRecord.objects.create(date=DAY, flock=self.a, shed=self.w["shed_a"], mortality=1000,
                                             culls=0), self.admin)
        self.move(2500)                                            # half of the 5,000 alive that day
        self.assertEqual(self.cost(self.a)["Chicks"], Decimal("192500.00"))

    def test_moving_all_the_birds_moves_all_the_cost(self):
        self.move(6000)
        self.assertEqual(self.cost(self.a), {})
        self.assertEqual(self.cost(self.b), {"Chicks": Decimal("465000.00")})
        self.assertIsNone(costing.summary(LayerFlock.objects.get(pk=self.a.pk))["cost_per_bird"])

    def test_cost_per_bird_leaves_out_the_birds_that_took_their_cost_away(self):
        self.move(1500)
        figures = costing.summary(LayerFlock.objects.get(pk=self.a.pk))
        self.assertEqual(figures["cost_per_bird"], Decimal("64.17"))           # 288,750 / 4,500

    def test_it_carries_through_a_second_move(self):
        c = self.new_flock("Flock C")
        self.move(1500)                                             # B now carries 176,250 over 3,500 birds
        self.move(700, source=self.b, into=c, from_shed=self.w["shed_b"], to_shed=self.w["shed_a"],
                  day=date(2026, 3, 12))
        self.assertEqual(self.cost(c), {"Chicks": Decimal("35250.00")})        # a fifth of B's
        self.assertEqual(self.cost(self.b), {"Chicks": Decimal("141000.00")})

    def test_moves_both_ways_on_one_day_do_not_go_round_in_circles(self):
        self.move(600)
        self.move(200, source=self.b, into=self.a, from_shed=self.w["shed_b"], to_shed=self.w["shed_a"])
        total = sum(self.cost(self.a).values()) + sum(self.cost(self.b).values())
        self.assertEqual(total, Decimal("465000.00"))

    def test_the_ledger_shows_the_share_and_the_weekly_figure_does_not_count_it_as_spending(self):
        self.feed(self.a, self.w["shed_a"])
        self.move(1500)
        entries = costing.cost_entries(self.b)
        self.assertTrue(any(e.get("moved") and "came from" in e["label"] for e in entries))
        self.assertEqual(sum(w["cost"] for w in costing.weekly(self.b)), Decimal("0"))
        response = self.client.get(reverse("layer_flock_cost_ledger_report") + f"?flock={self.b.pk}")
        self.assertContains(response, "their share of cost")


class TheHoldTravels(Base):
    def treat(self, flock, shed, day, days=10):
        post(LayerHealthEvent.objects.create(date=day, flock=flock, shed=shed, item=self.w["vaccine"],
                                             quantity=Decimal("1"), birds_treated=10, kind="medicine",
                                             withdrawal_days=days), self.admin)

    def until(self, flock, day):
        return rearing.egg_sale_blocked_until(flock, as_of=day)

    def test_birds_treated_before_the_move_hold_the_receiving_flocks_eggs(self):
        self.treat(self.a, self.w["shed_a"], date(2026, 3, 9))
        self.assertIsNone(self.until(self.b, DAY))
        self.move(100)
        self.assertEqual(self.until(self.b, DAY), date(2026, 3, 19))
        self.assertIsNone(self.until(self.b, date(2026, 3, 20)))

    def test_medicine_given_after_the_birds_left_does_not_follow_them(self):
        self.move(100)
        self.treat(self.a, self.w["shed_a"], date(2026, 3, 11))
        self.assertIsNone(self.until(self.b, date(2026, 3, 12)))

    def test_it_travels_through_a_chain_of_moves(self):
        c = self.new_flock("Flock C")
        self.treat(self.a, self.w["shed_a"], date(2026, 3, 9), days=15)
        self.move(100)
        self.move(50, source=self.b, into=c, from_shed=self.w["shed_b"], to_shed=self.w["shed_a"],
                  day=date(2026, 3, 12))
        self.assertEqual(self.until(c, date(2026, 3, 13)), date(2026, 3, 24))

    def test_cancelling_the_move_lifts_it(self):
        self.treat(self.a, self.w["shed_a"], date(2026, 3, 9))
        doc = self.move(100)
        workflow.transition(doc, "cancel", self.admin, reason="no")
        self.assertIsNone(self.until(self.b, DAY))

    def test_looking_back_a_move_made_later_is_left_out(self):
        self.treat(self.a, self.w["shed_a"], date(2026, 3, 9))
        self.move(100, day=date(2026, 3, 12))
        self.assertIsNone(rearing.egg_sale_blocked_until(self.b, as_of=date(2026, 3, 11), given_by_then=True))


class Screens(Base):
    def test_the_web_form_warns_and_saves(self):
        page = self.client.get(reverse("layer_bird_transfer_add"))
        self.assertContains(page, "flock-facts")
        self.assertContains(page, "You are mixing two flocks")
        response = self.client.post(reverse("layer_bird_transfer_add"), {
            "date": "2026-03-10", "flock": self.a.pk, "from_shed": self.w["shed_a"].pk, "to_flock": self.b.pk,
            "to_shed": self.w["shed_b"].pk, "quantity": "100", "reason": "levelling", "then": "post"})
        self.assertEqual(response.status_code, 302)
        doc = LayerBirdTransfer.objects.get()
        self.assertEqual((doc.status, doc.to_flock), ("posted", self.b))
        self.assertContains(self.client.get(reverse("layer_bird_transfer_detail", args=[doc.pk])), "Into flock")
        self.assertContains(self.client.get(reverse("layer_bird_transfer_list")), f"{self.a.name} into Flock B")

    def test_the_phone_offers_every_flock_and_files_the_move(self):
        manifest = self.client.get("/api/v1/layer/manifest").json()["data"]
        item = next(i for s in manifest["sections"] for i in s["items"] if i["key"] == "bird_transfer")
        field = next(f for f in item["fields"] if f["name"] == "to_flock")
        self.assertNotIn("narrow", field)                       # any two flocks, wherever they started
        self.assertIn("to_flock", item["multi"]["rows"])
        asked = item["confirms"][0]                                   # put by the app before it saves
        self.assertEqual((asked["when"], asked["unless_same_as"]), ("to_flock", "flock"))
        self.assertEqual([d["field"] for d in asked["describe"]], ["flock", "to_flock"])
        about = asked["describe"][0]["values"]
        self.assertIn(f"{self.a.name}: {self.a.breed.name}, ", about[str(self.a.pk)])
        self.assertNotIn("None", " ".join(about.values()))
        self.assertEqual(next(i for s in manifest["sections"] for i in s["items"] if i["key"] == "egg_transfer")
                         ["confirms"], [])
        response = self.client.post("/api/v1/layer/docs/bird_transfer/", data=json.dumps({
            "date": "2026-03-10", "flock": self.a.pk, "from_shed": self.w["shed_a"].pk, "to_flock": self.b.pk,
            "to_shed": self.w["shed_b"].pk, "quantity": 10, "reason": "levelling", "then": "post"}),
            content_type="application/json")
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(self.counts(self.b)[0], 2010)
