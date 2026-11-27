"""Entering several records in one go.

The promise being tested: each row is checked as a single entry is and becomes its own record, and a batch is
all or nothing - including the limits that only show when rows are taken together (shed space, birds in a
shed, feed in the store).
"""
from datetime import date
from decimal import Decimal

from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from inventory.models import StockIssue, warehouse_item_stock
from layer import workflow
from layer.models import (LayerBirdLedger, LayerBirdTransfer, LayerBranchAccess, LayerDailyRecord, LayerEggCollection,
                          LayerEggRate, LayerFeedConsumption, LayerPackUnit, LayerPlacement, LayerShed,
                          LayerVaccinationSchedule, LayerWorkflowPermission)
from layer.registry import MULTI
from layer.tests.factories import (egg_world, make_branch, make_receipt, make_world, plain_user, post)
from user.models import GroupTabPermission

DAY = "2026-03-10"


class Base(TestCase):
    def setUp(self):
        self.w = egg_world(feed_kg=1000)
        self.admin = self.w["admin"]
        self.client.force_login(self.admin)
        # a second occupied shed: 2,000 birds in Shed B
        receipt = post(make_receipt(self.w, qty=2000, free=0, dead=0, on=date(2026, 3, 3)), self.admin)
        post(LayerPlacement.objects.create(date=date(2026, 3, 4), flock=self.w["flock"], kind="receipt", receipt=receipt,
                                           shed=self.w["shed_b"], quantity=2000), self.admin)

    def url(self, key):
        return reverse(f"layer_{key}_multi")

    def send(self, key, rows, common=None, then=None, follow=False):
        body = {"row": [str(i) for i in range(len(rows))], **(common or {})}
        for i, row in enumerate(rows):
            body.update({f"r{i}-{name}": value for name, value in row.items()})
        if then:
            body["then"] = then
        return self.client.post(self.url(key), body, follow=follow)

    def dead(self, shed, n, culls=0):
        return {"flock": self.w["flock"].pk, "shed": shed.pk, "mortality": n, "culls": culls}

    @staticmethod
    def blank_daily():
        return {"flock": "", "shed": "", "mortality": "0", "culls": "0", "remarks": ""}


class PageTests(Base):
    def test_add_on_every_listed_register_opens_the_table(self):
        for key in MULTI:
            with self.subTest(tab=key):
                resp = self.client.get(self.url(key))
                self.assertEqual(resp.status_code, 200)
                html = resp.content.decode()
                for needle in ('id="row-template"', 'id="add-row"', 'name="row"', "r__i__-", "Single entry",
                               f'href="{reverse(f"layer_{key}_add")}"'):
                    self.assertIn(needle, html)
                register = self.client.get(reverse(f"layer_{key}_list"))
                self.assertContains(register, f'href="{self.url(key)}"><i class="fas fa-plus"></i> Add</a>')

    def test_shared_fields_are_asked_once_and_are_not_columns(self):
        resp = self.client.get(self.url("daily_record"))
        self.assertEqual([c["name"] for c in resp.context["common_cells"]], ["date", "supervisor"])
        columns = [c["name"] for c in resp.context["rows"][0]["cells"]]
        self.assertNotIn("date", columns)
        self.assertIn("shed", columns)
        self.assertEqual(len(resp.context["rows"]), 1)                       # one row, then Add row

    def test_a_shed_picker_knows_which_farm_each_shed_belongs_to(self):
        html = self.client.get(self.url("daily_record")).content.decode()
        self.assertIn('data-narrow-field="flock"', html)
        self.assertIn(f'data-farm="{self.w["farm"].pk}"', html)

    def test_a_tab_without_the_table_keeps_its_single_form(self):
        for key in ("egg_sale", "egg_grading", "chick_receipt", "flock_closure"):
            self.assertNotIn(key, MULTI)
            self.assertContains(self.client.get(reverse(f"layer_{key}_list")),
                                f'href="{reverse(f"layer_{key}_add")}"><i class="fas fa-plus"></i> Add</a>')


class HelperTests(Base):
    """What the single forms do for the user must not be lost now that Add opens the table."""

    def cell(self, key, name):
        resp = self.client.get(self.url(key))
        return next(c for c in resp.context["rows"][0]["cells"] if c["name"] == name)

    def test_a_scheduled_vaccination_carries_its_withdrawal_days_into_the_row(self):
        item = self.w["vaccine"]
        sched = LayerVaccinationSchedule.objects.create(name="ND booster", age_days=60, route="water", item=item,
                                                        withdrawal_days=7)
        resp = self.client.get(self.url("health_event"))
        self.assertEqual(resp.context["fills"]["schedule"][str(sched.pk)],
                         {"kind": "vaccination", "item": item.pk, "route": "water", "withdrawal_days": 7})
        self.assertContains(resp, 'id="row-fills"')
        self.assertEqual(self.client.get(self.url("daily_record")).context["fills"], {})

    def test_sheds_are_limited_to_those_the_chosen_flock_occupies(self):
        empty = LayerShed.objects.create(farm=self.w["farm"], name="Empty", capacity=100)
        cell = self.cell("daily_record", "shed")
        self.assertEqual(cell["narrow"], {"field": "flock", "from": "occupied"})
        flocks = {o["value"]: o["flocks"] for o in cell["options"]}
        self.assertEqual(flocks[self.w["shed_a"].pk], str(self.w["flock"].pk))
        self.assertEqual(flocks[empty.pk], "")

    def test_a_transfer_may_go_to_any_shed_on_any_farm_but_comes_from_an_occupied_one(self):
        self.assertEqual(self.cell("bird_transfer", "from_shed")["narrow"]["from"], "occupied")
        self.assertIsNone(self.cell("bird_transfer", "to_shed")["narrow"])

    def test_a_placement_shows_room_in_each_shed_and_birds_left_on_each_receipt(self):
        receipt = post(make_receipt(self.w, qty=500, free=0, dead=0, on=date(2026, 3, 5)), self.admin)
        sheds = " ".join(o["label"] for o in self.cell("placement", "shed")["options"])
        self.assertIn("free", sheds)
        cell = self.cell("placement", "receipt")
        self.assertEqual(cell["narrow"], {"field": "flock", "from": "flock"})
        label = next(o["label"] for o in cell["options"] if o["value"] == receipt.pk)
        self.assertIn("500 left", label)


class BatchTests(Base):
    def test_each_row_becomes_its_own_draft_with_its_own_number(self):
        resp = self.send("daily_record", [self.dead(self.w["shed_a"], 5), self.dead(self.w["shed_b"], 2, 1)], {"date": DAY})
        self.assertRedirects(resp, reverse("layer_daily_record_list"))
        docs = list(LayerDailyRecord.objects.order_by("pk"))
        self.assertEqual([(d.shed, d.mortality, d.culls, d.status, d.date) for d in docs],
                         [(self.w["shed_a"], 5, 0, "draft", date(2026, 3, 10)), (self.w["shed_b"], 2, 1, "draft", date(2026, 3, 10))])
        self.assertEqual(len({d.record_no for d in docs}), 2)
        self.assertTrue(all(d.created_by == self.admin for d in docs))
        self.assertEqual(self.w["flock"].live_birds(), 8000)               # drafts move nothing

    def test_empty_rows_are_ignored(self):
        self.send("daily_record", [self.blank_daily(), self.dead(self.w["shed_a"], 4), self.blank_daily()], {"date": DAY})
        self.assertEqual(LayerDailyRecord.objects.count(), 1)

    def test_a_row_recording_no_deaths_is_a_real_row(self):
        self.send("daily_record", [self.dead(self.w["shed_a"], 0)], {"date": DAY})
        self.assertEqual(LayerDailyRecord.objects.count(), 1)

    def test_nothing_filled_in_saves_nothing_and_says_so(self):
        resp = self.send("daily_record", [self.blank_daily()], {"date": DAY})
        self.assertContains(resp, "Fill in at least one row")
        self.assertFalse(LayerDailyRecord.objects.exists())

    def test_save_and_post_posts_every_row_and_the_bird_ledger_adds_up(self):
        resp = self.send("daily_record", [self.dead(self.w["shed_a"], 5), self.dead(self.w["shed_b"], 2, 1)], {"date": DAY},
                         then="post")
        self.assertEqual(resp.status_code, 302)
        self.assertEqual(set(LayerDailyRecord.objects.values_list("status", flat=True)), {"posted"})
        self.assertEqual(self.w["flock"].live_birds(), 8000 - 8)
        self.assertEqual(sum(LayerBirdLedger.objects.filter(flock=self.w["flock"]).values_list("quantity", flat=True)), 7992)

    def test_one_bad_row_means_nothing_is_saved_and_the_row_is_marked(self):
        resp = self.send("daily_record", [self.dead(self.w["shed_a"], 5), {"flock": self.w["flock"].pk, "shed": "",
                                                                           "mortality": 2, "culls": 0}], {"date": DAY})
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Nothing was saved")
        self.assertFalse(LayerDailyRecord.objects.exists())
        bad = resp.context["rows"][1]
        self.assertTrue(any(c["errors"] for c in bad["cells"] if c["name"] == "shed"))
        # what was typed is still there
        mortality = next(c for c in resp.context["rows"][0]["cells"] if c["name"] == "mortality")
        self.assertEqual(str(mortality["bf"].value()), "5")

    def test_two_rows_for_the_same_shed_and_day_are_refused_together(self):
        resp = self.send("daily_record", [self.dead(self.w["shed_a"], 5), self.dead(self.w["shed_a"], 6)], {"date": DAY})
        self.assertContains(resp, "Nothing was saved")
        self.assertFalse(LayerDailyRecord.objects.exists())
        self.assertTrue(resp.context["rows"][1]["errors"])

    def test_a_missing_shared_field_saves_nothing(self):
        resp = self.send("daily_record", [self.dead(self.w["shed_a"], 5)], {"date": ""})
        self.assertContains(resp, "Nothing was saved")
        self.assertFalse(LayerDailyRecord.objects.exists())

    def test_each_saved_entry_can_be_corrected_on_its_own(self):
        self.send("daily_record", [self.dead(self.w["shed_a"], 5), self.dead(self.w["shed_b"], 2)], {"date": DAY}, then="post")
        first = LayerDailyRecord.objects.get(shed=self.w["shed_a"])
        self.client.post(reverse("layer_daily_record_edit", args=[first.pk]), {
            "date": DAY, "flock": self.w["flock"].pk, "shed": self.w["shed_a"].pk, "mortality": 1, "culls": 0,
            "amend_reason": "Miscounted"})
        self.assertEqual(self.w["flock"].live_birds(), 8000 - 3)
        self.assertEqual(LayerDailyRecord.objects.get(shed=self.w["shed_b"]).mortality, 2)


class LimitsAcrossRowsTests(Base):
    """Each row fits on its own; together they do not."""

    def test_two_deaths_rows_cannot_take_more_birds_than_a_shed_holds(self):
        before = LayerBirdLedger.objects.count()
        resp = self.send("bird_transfer", [
            {"flock": self.w["flock"].pk, "from_shed": self.w["shed_b"].pk, "to_shed": self.w["shed_a"].pk, "quantity": 1500},
            {"flock": self.w["flock"].pk, "from_shed": self.w["shed_b"].pk, "to_shed": self.w["shed_a"].pk, "quantity": 1500}],
            {"date": DAY}, then="post")
        self.assertContains(resp, "Nothing was saved")
        self.assertEqual((LayerBirdLedger.objects.count(), LayerBirdTransfer.objects.count()), (before, 0))
        self.assertTrue(resp.context["rows"][1]["errors"])
        self.assertFalse(resp.context["rows"][0]["errors"])

    def test_placements_are_saved_as_drafts_and_capacity_still_holds_when_they_are_posted(self):
        tight = LayerShed.objects.create(farm=self.w["farm"], name="Tight", capacity=1000)
        receipt = post(make_receipt(self.w, qty=3000, free=0, dead=0, on=date(2026, 3, 5)), self.admin)
        row = {"flock": self.w["flock"].pk, "kind": "receipt", "receipt": receipt.pk, "shed": tight.pk, "quantity": 600}
        # As on the single form, a placement has no "Save & post": the table offers drafts only.
        self.assertNotContains(self.client.get(self.url("placement")), "post all")
        self.assertContains(self.send("placement", [row, dict(row)], {"date": "2026-03-06"}, then="post"),
                            "Save them as drafts")
        self.assertFalse(LayerPlacement.objects.filter(shed=tight).exists())
        self.assertEqual(self.send("placement", [row, dict(row)], {"date": "2026-03-06"}).status_code, 302)
        first, second = LayerPlacement.objects.filter(shed=tight).order_by("pk")
        post(first, self.admin)
        with self.assertRaisesMessage(ValidationError, "exceed its capacity"):
            post(second, self.admin)
        self.assertEqual(sum(LayerBirdLedger.objects.filter(shed=tight).values_list("quantity", flat=True)), 600)

    def test_two_feed_rows_cannot_issue_more_than_the_store_holds(self):
        have = warehouse_item_stock(self.w["feed"].pk, self.w["farm"].feed_store.pk)
        issues = StockIssue.objects.count()
        row = lambda shed: {"flock": self.w["flock"].pk, "shed": shed.pk, "item": self.w["feed"].pk,
                            "quantity_kg": str(have * Decimal("0.7"))}
        resp = self.send("feed_consumption", [row(self.w["shed_a"]), row(self.w["shed_b"])], {"date": DAY}, then="post")
        self.assertContains(resp, "Nothing was saved")
        self.assertEqual((StockIssue.objects.count(), LayerFeedConsumption.objects.count()), (issues, 0))
        self.assertEqual(warehouse_item_stock(self.w["feed"].pk, self.w["farm"].feed_store.pk), have)

    def test_two_feed_rows_that_fit_reduce_the_store_by_both(self):
        have = warehouse_item_stock(self.w["feed"].pk, self.w["farm"].feed_store.pk)
        row = lambda shed, kg: {"flock": self.w["flock"].pk, "shed": shed.pk, "item": self.w["feed"].pk, "quantity_kg": kg}
        resp = self.send("feed_consumption", [row(self.w["shed_a"], "300"), row(self.w["shed_b"], "100")], {"date": DAY},
                         then="post")
        self.assertEqual(resp.status_code, 302, resp.content[-3000:])
        self.assertEqual(warehouse_item_stock(self.w["feed"].pk, self.w["farm"].feed_store.pk), have - 400)

    def test_egg_collections_go_into_the_store_together(self):
        row = lambda shed, good: {"flock": self.w["flock"].pk, "shed": shed.pk, "good": good, "dirty": 0, "floor": 0,
                                  "double_yolk": 0, "cracked": 0, "broken": 0, "soft_shell": 0, "abnormal": 0, "rejected": 0}
        resp = self.send("egg_collection", [row(self.w["shed_a"], 1200), row(self.w["shed_b"], 300)],
                         {"date": DAY, "round": self.w["morning"].pk}, then="post")
        self.assertEqual(resp.status_code, 302, resp.content[-3000:])
        self.assertEqual(LayerEggCollection.objects.filter(status="posted").count(), 2)
        self.assertEqual(warehouse_item_stock(self.w["ungraded"].pk, self.w["egg_store"].pk), 1500)


class RightsTests(Base):
    def person(self, name, *, branch=None, workflow_rights=(), **tab):
        group = Group.objects.create(name=f"{name} group")
        GroupTabPermission.objects.create(group=group, tab_code="layer_daily_record_list", **tab)
        if workflow_rights:
            LayerWorkflowPermission.objects.create(group=group, doc_type="daily_record",
                                                   **{f"can_{a}": True for a in workflow_rights})
        if branch is not None:
            LayerBranchAccess.objects.create(group=group).branches.add(branch)
        user = plain_user(name, [group])
        self.client.force_login(user)
        return user

    def test_the_table_needs_the_add_right(self):
        self.person("viewer", can_view=True)
        # This ERP turns a page visit without the right away with a redirect, and a submission with "forbidden".
        self.assertIn(self.client.get(self.url("daily_record")).status_code, (302, 403))
        self.assertEqual(self.send("daily_record", [self.dead(self.w["shed_a"], 1)], {"date": DAY}).status_code, 403)
        self.assertNotContains(self.client.get(reverse("layer_daily_record_list")), self.url("daily_record"))
        self.assertFalse(LayerDailyRecord.objects.exists())

    def test_without_the_posting_rights_only_drafts_can_be_saved(self):
        self.person("clerk", can_view=True, can_add=True)
        self.assertNotContains(self.client.get(self.url("daily_record")), "post all")
        resp = self.send("daily_record", [self.dead(self.w["shed_a"], 1)], {"date": DAY}, then="post")
        self.assertContains(resp, "do not have the right to post")
        self.assertFalse(LayerDailyRecord.objects.exists())
        self.assertEqual(self.send("daily_record", [self.dead(self.w["shed_a"], 1)], {"date": DAY}).status_code, 302)
        self.assertEqual(LayerDailyRecord.objects.get().status, "draft")

    def test_with_them_the_post_button_is_there(self):
        self.person("poster", can_view=True, can_add=True, workflow_rights=("submit", "post"))
        self.assertContains(self.client.get(self.url("daily_record")), "post all")

    def test_a_row_cannot_use_a_flock_outside_the_users_units(self):
        other = make_world(branch=make_branch("Elsewhere"))
        self.person("scoped", can_view=True, can_add=True, branch=self.w["branch"])
        resp = self.send("daily_record", [{"flock": other["flock"].pk, "shed": other["shed_a"].pk, "mortality": 1, "culls": 0}],
                         {"date": DAY})
        self.assertContains(resp, "Nothing was saved")
        self.assertFalse(LayerDailyRecord.objects.exists())


class MasterBatchTests(Base):
    def test_several_sheds_for_one_farm(self):
        row = lambda name, cap: {"name": name, "shed_type": "layer", "housing": "cage", "capacity": cap, "is_active": "on"}
        resp = self.send("shed", [row("House 7", 5000), row("House 8", 6000)], {"farm": self.w["farm"].pk})
        self.assertRedirects(resp, reverse("layer_shed_list"))
        got = list(LayerShed.objects.filter(name__startswith="House").order_by("name").values_list("name", "capacity", "farm"))
        self.assertEqual(got, [("House 7", 5000, self.w["farm"].pk), ("House 8", 6000, self.w["farm"].pk)])
        self.assertEqual(len(set(LayerShed.objects.values_list("code", flat=True))), LayerShed.objects.count())

    def test_two_sheds_with_one_name_on_a_farm_are_refused_together(self):
        row = {"name": "Twin", "shed_type": "layer", "housing": "cage", "capacity": 100, "is_active": "on"}
        resp = self.send("shed", [row, dict(row)], {"farm": self.w["farm"].pk})
        self.assertContains(resp, "Nothing was saved")
        self.assertFalse(LayerShed.objects.filter(name="Twin").exists())

    def test_several_egg_rates_from_one_date(self):
        grades = list(self.w["grades"].values())[:2]
        resp = self.send("egg_rate", [{"grade": g.pk, "rate_per_egg": "5.25", "is_active": "on"} for g in grades],
                         {"effective_from": "2026-04-01", "customer": ""})
        self.assertEqual(resp.status_code, 302, resp.content[-3000:])
        self.assertEqual(LayerEggRate.objects.filter(effective_from=date(2026, 4, 1)).count(), 2)

    def test_a_new_row_left_as_it_was_offered_is_ignored(self):
        before = LayerPackUnit.objects.count()
        self.send("pack_unit", [{"name": "Box 6", "eggs_per_unit": 6, "is_active": "on"},
                                {"name": "", "eggs_per_unit": "", "is_active": "on"}])
        self.assertEqual(LayerPackUnit.objects.count(), before + 1)
