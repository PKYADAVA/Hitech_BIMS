"""Feed sent to a farm beyond what it still needs is flagged, never refused.

A margin over the need is allowed. Past it, the Stock Transfer page warns while
the load is typed and an alert is raised once the transfer is saved.
"""
from datetime import date, timedelta
from decimal import Decimal
from unittest import mock

from django.contrib.auth.models import Group, User
from django.test import TestCase

from alerthub.models import AlertRule, Notification
from broiler.models import (Branch, Breed, BroilerBatch, BroilerFarm, Farmer, FeedPhaseLine,
                            FeedPhaseMaster, Region, Supervisor)
from broiler.services import feed_over_need as fon
from inventory.models import Item, ItemCategory, ItemPriceList, StockTransfer, Warehouse
from inventory.views import StockTransferAPI


class FeedOverNeedTests(TestCase):
    def setUp(self):
        self.today = date(2026, 7, 23)
        region = Region.objects.create(description="East")
        branch = Branch.objects.create(branch_name="Akbarpur", region=region, prefix="AKB")
        sup = Supervisor.objects.create(branch=branch, name="R. Verma")
        farmer = Farmer.objects.create(farmer_name="S. Yadav")
        self.farm = BroilerFarm.objects.create(
            branch=branch, supervisor=sup, farmer=farmer, region=region,
            line="L1", farm_name="Green Valley Farm", farm_capacity=9000)
        self.warehouse = Warehouse.objects.create(name="Akbarpur Store")
        feed_cat = ItemCategory.objects.create(name="Broiler Feed")
        chick_cat = ItemCategory.objects.create(name="Day Old Chicks")
        self.starter = Item.objects.create(item_code="ITM-0002", description="Starter Feed",
                                           category=feed_cat, standard_cost_per_unit=0)
        self.chick = Item.objects.create(item_code="CHK-001", description="Day Old Chick",
                                         category=chick_cat, standard_cost_per_unit=0)
        breed = Breed.objects.create(description="Cobb 500")
        master = FeedPhaseMaster.objects.create(program="Standard", breed=breed, status="active")
        FeedPhaseLine.objects.create(master=master, seq_no=1, from_age=1, to_age=40,
                                     feed_item=self.starter, phase_code="ST",
                                     max_feed_qty=Decimal("2.000"), status="active")
        self.batch = BroilerBatch.objects.create(
            broiler_farm=self.farm, batch_name="B-1", breed=breed,
            start_date=self.today - timedelta(days=12))
        StockTransfer.objects.create(
            date=self.today - timedelta(days=12), item=self.chick, quantity=1000,
            from_location_type="warehouse", from_warehouse=self.warehouse,
            to_location_type="farm", to_farm=self.farm, to_batch=self.batch)

        ItemPriceList.objects.create(item=self.starter, price=Decimal("30"),
                                     effective_date=self.today - timedelta(days=30))
        self.user = User.objects.create_superuser("boss", "b@example.com", "x")
        group = Group.objects.create(name="Everyone")
        self.user.groups.add(group)
        self.rule = AlertRule.objects.create(
            name="Feed over need", rule_key=fon.RULE_KEY, priority="medium",
            threshold=Decimal("5"), operator="gte", is_active=True)
        self.rule.notify_groups.set([group])

    def need(self):
        found = fon.need_before(self.farm.id, self.starter.id, self.today, self.batch.id)
        self.assertIsNotNone(found)
        self.assertGreater(found["need"], 0)
        return found["need"]

    def send(self, kg):
        t = StockTransfer.objects.create(
            date=self.today, item=self.starter, quantity=kg,
            from_location_type="warehouse", from_warehouse=self.warehouse,
            to_location_type="farm", to_farm=self.farm, to_batch=self.batch)
        return t

    def alerts(self):
        return Notification.objects.filter(rule_key=fon.RULE_KEY)

    def test_the_margin_is_a_percentage_of_the_need(self):
        v = fon.judge(Decimal("1000"), Decimal("1040"), margin=Decimal("5"))
        self.assertTrue(v["above_need"])
        self.assertFalse(v["beyond_margin"])
        self.assertEqual(v["over"], Decimal("40"))
        self.assertTrue(fon.judge(Decimal("1000"), Decimal("1060"), margin=Decimal("5"))["beyond_margin"])
        self.assertFalse(fon.judge(Decimal("1000"), Decimal("900"), margin=Decimal("5"))["above_need"])

    def test_a_whole_bag_is_always_allowed(self):
        bag = Decimal("50")
        # 5% of 100 is 5 kg, but a load rounded up to the next bag is 40 kg over: fine.
        self.assertFalse(fon.judge(Decimal("100"), Decimal("140"), Decimal("5"), bag)["beyond_margin"])
        self.assertTrue(fon.judge(Decimal("100"), Decimal("151"), Decimal("5"), bag)["beyond_margin"])
        # Where 5% is the bigger room (need 2,000 -> 100 kg), the percentage rules.
        self.assertFalse(fon.judge(Decimal("2000"), Decimal("2090"), Decimal("5"), bag)["beyond_margin"])
        self.assertTrue(fon.judge(Decimal("2000"), Decimal("2101"), Decimal("5"), bag)["beyond_margin"])
        # A farm that needs nothing may still be sent one bag.
        self.assertFalse(fon.judge(Decimal("0"), Decimal("50"), Decimal("5"), bag)["beyond_margin"])
        self.assertTrue(fon.judge(Decimal("0"), Decimal("51"), Decimal("5"), bag)["beyond_margin"])
        self.assertEqual(fon.judge(Decimal("100"), Decimal("140"), Decimal("5"), bag)["room"], bag)

    def test_a_saved_load_inside_one_bag_raises_nothing_and_past_it_does(self):
        self.starter.kg_per_bag = Decimal("500")        # a bag bigger than 5% of the need
        self.starter.save()
        need = self.need()
        near = self.send(need + Decimal("400"))
        fon.raise_over_need_alerts([near.pk])
        self.assertEqual(self.alerts().count(), 0)
        near.delete()                                    # judge the next load on its own
        far = self.send(need + Decimal("600"))
        fon.raise_over_need_alerts([far.pk])
        self.assertEqual(self.alerts().count(), 1)

    def test_the_rules_number_is_the_margin(self):
        self.assertEqual(fon.margin_percent(), Decimal("5"))
        self.rule.is_active = False
        self.rule.save()
        self.assertEqual(fon.margin_percent(), fon.DEFAULT_MARGIN_PERCENT)

    def test_inside_the_margin_raises_nothing(self):
        t = self.send(self.need() * Decimal("1.03"))
        fon.raise_over_need_alerts([t.pk])
        self.assertEqual(self.alerts().count(), 0)

    def test_exactly_the_need_raises_nothing(self):
        t = self.send(self.need())
        fon.raise_over_need_alerts([t.pk])
        self.assertEqual(self.alerts().count(), 0)

    def test_past_the_margin_raises_one_alert_and_the_transfer_stays(self):
        need = self.need()
        t = self.send(need * Decimal("1.20"))
        fon.raise_over_need_alerts([t.pk])
        self.assertEqual(self.alerts().count(), 1)
        note = self.alerts().get()
        self.assertEqual(note.farm_id, self.farm.id)
        self.assertIn(t.trnum, note.message)
        # The figures behind the verdict are in the alert itself.
        for part in ("Required", "Consumed", "On the farm", "Still to feed", "Other batches still need"):
            self.assertIn(part, note.message)
        self.assertTrue(StockTransfer.objects.filter(pk=t.pk).exists())
        # Raised again for the same transfer, it is not a second alert.
        fon.raise_over_need_alerts([t.pk])
        self.assertEqual(self.alerts().count(), 1)

    def test_a_second_excess_after_a_first_one_alerts_again(self):
        need = self.need()
        first = self.send(need * Decimal("1.5"))             # well past the need
        fon.raise_over_need_alerts([first.pk])
        self.assertEqual(self.alerts().count(), 1)
        # The farm now holds more than it needs, so any further load is all excess.
        second = self.send(Decimal("300"))
        fon.raise_over_need_alerts([second.pk])
        self.assertEqual(self.alerts().count(), 2)
        self.assertEqual(set(self.alerts().values_list("voucher_no", flat=True)),
                         {first.trnum, second.trnum})
        found = fon.check_saved_transfer(StockTransfer.objects.get(pk=second.pk))
        self.assertEqual(found["need"], Decimal("0"))

    def test_rows_saved_together_are_judged_in_order(self):
        need = self.need()
        first = self.send(need * Decimal("0.6"))       # fits
        second = self.send(need * Decimal("1.8"))      # the whole excess is here
        fon.raise_over_need_alerts([first.pk, second.pk])
        self.assertEqual(list(self.alerts().values_list("voucher_no", flat=True)), [second.trnum])

    def test_a_rule_that_is_off_raises_nothing(self):
        self.rule.is_active = False
        self.rule.save()
        t = self.send(self.need() * Decimal("2"))
        fon.raise_over_need_alerts([t.pk])
        self.assertEqual(self.alerts().count(), 0)

    def test_a_transfer_that_is_not_feed_to_a_farm_is_not_judged(self):
        chick = StockTransfer.objects.create(
            date=self.today, item=self.chick, quantity=5000,
            from_location_type="warehouse", from_warehouse=self.warehouse,
            to_location_type="farm", to_farm=self.farm, to_batch=self.batch)
        self.assertIsNone(fon.check_saved_transfer(chick))
        back = StockTransfer.objects.create(
            date=self.today, item=self.starter, quantity=500,
            from_location_type="farm", from_farm=self.farm, from_batch=self.batch,
            to_location_type="warehouse", to_warehouse=self.warehouse)
        self.assertIsNone(fon.check_saved_transfer(back))

    def test_saving_through_the_page_api_raises_it_after_commit(self):
        self.client.force_login(self.user)
        # Stock in the store to send from (the page refuses what the store lacks),
        # brought in from another store so the farm's own figures are untouched.
        other = Warehouse.objects.create(name="Head Office Store")
        StockTransfer.objects.create(
            date=self.today - timedelta(days=1), item=self.starter, quantity=200000,
            from_location_type="warehouse", from_warehouse=other,
            to_location_type="warehouse", to_warehouse=self.warehouse)
        over = (self.need() * Decimal("1.5")).quantize(Decimal("0.01"))
        with self.captureOnCommitCallbacks(execute=True):
            resp = self.client.post(
                "/stock_transfer_api/", content_type="application/json",
                data={"rows": [{
                    "date": self.today.isoformat(), "item": self.starter.id, "quantity": str(over),
                    "rate": "30", "from_location_type": "warehouse",
                    "from_location_id": self.warehouse.id, "to_location_type": "farm",
                    "to_location_id": self.farm.id, "to_batch": self.batch.id}]})
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(self.alerts().count(), 1)

    def test_the_page_lookup_answers_once_for_every_feed_and_ignores_quantity(self):
        self.client.force_login(self.user)
        resp = self.client.get("/stock-transfer/farm-need/", {
            "farm": self.farm.id, "date": self.today.isoformat(), "batch": self.batch.id}).json()
        self.assertEqual(Decimal(resp["margin_percent"]), Decimal("5"))
        line = resp["items"][str(self.starter.id)]
        self.assertEqual(line["name"], "Starter Feed")
        # The page works the need out as farm_to_feed less the balance it holds.
        self.assertEqual(max(Decimal("0"), Decimal(line["farm_to_feed"]) - Decimal(line["balance"])),
                         self.need())
        for key in ("required", "consumed", "to_feed", "carry_in", "other_batches"):
            self.assertIn(key, line)                              # what the figures window shows
        self.assertEqual(resp["order"], [str(self.starter.id)])  # in programme order
        self.assertNotIn(str(self.chick.id), resp["items"])      # only feed is offered
        self.assertEqual(self.client.get("/stock-transfer/farm-need/", {"farm": "x"}).json(),
                         {"items": {}})

    def test_several_feeds_to_one_farm_cost_one_lookup(self):
        calls = []
        real = fon.feed_lines
        def counting(*a, **k):
            calls.append(a)
            return real(*a, **k)
        a, b = self.send(10), self.send(20)
        with mock.patch.object(fon, "feed_lines", counting):
            fon.raise_over_need_alerts([a.pk, b.pk])
        self.assertEqual(len(calls), 1)

    def test_the_pages_arithmetic_matches_the_servers(self):
        """The page works the judgement out itself; it must agree with judge()."""
        import json, re, shutil, subprocess
        node = shutil.which("node")
        if not node:
            self.skipTest("node is not installed")
        text = open("inventory/templates/stock_transfer_form.html", encoding="utf-8").read()
        body = re.search(r"OVER-NEED-JUDGE-BEGIN.*?\n(.*?)// OVER-NEED-JUDGE-END", text, re.S).group(1)
        cases = [(100, 140, 5, 50), (100, 151, 5, 50), (2000, 2090, 5, 50), (2000, 2101, 5, 50),
                 (0, 50, 5, 50), (0, 51, 5, 50), (1000, 1000, 5, 0), (1000, 1050, 5, 0),
                 (1000, 1051, 5, 0), (500, 400, 5, 50), (978.44, 990, 5, 50), (934.26, 1200, 5, 50)]
        script = body + "\nconsole.log(JSON.stringify(" + json.dumps(cases) + \
            ".map(c => judgeOverNeed(c[0], c[1], c[2], c[3]))));"
        out = subprocess.run([node, "-e", script], capture_output=True, text=True, check=True).stdout
        for case, js in zip(cases, json.loads(out)):
            need, qty, margin, bag = (Decimal(str(x)) for x in case)
            py = fon.judge(need, qty, margin, bag)
            self.assertEqual(js["beyondMargin"], py["beyond_margin"], case)
            self.assertEqual(js["aboveNeed"], py["above_need"], case)
            self.assertAlmostEqual(js["room"], float(py["room"]), places=6, msg=str(case))
            self.assertAlmostEqual(js["over"], float(py["over"]), places=6, msg=str(case))

    def test_the_shared_vectors_hold_for_the_server(self):
        """The phone and the page are held to the same figures (overNeedVectors.json)."""
        import json
        with open("mobile/src/domain/overNeedVectors.json", encoding="utf-8") as fh:
            cases = json.load(fh)["cases"]
        self.assertGreaterEqual(len(cases), 10)
        for c in cases:
            i, o = c["in"], c["out"]
            got = fon.judge(Decimal(str(i["need"])), Decimal(str(i["quantity"])),
                            Decimal(str(i["margin"])), Decimal(str(i["bag"])))
            self.assertEqual(got["above_need"], o["above_need"], c)
            self.assertEqual(got["beyond_margin"], o["beyond_margin"], c)
            self.assertAlmostEqual(float(got["room"]), o["room"], places=6, msg=str(c))
            self.assertAlmostEqual(float(got["over"]), o["over"], places=6, msg=str(c))

    def test_the_phone_lookup_answers_like_the_page(self):
        from rest_framework.test import APIClient
        client = APIClient()
        client.force_authenticate(self.user)
        resp = client.get("/api/v1/inventory/stock-transfer-farm-need", {
            "farm": self.farm.id, "date": self.today.isoformat(), "batch": self.batch.id})
        self.assertEqual(resp.status_code, 200, resp.content)
        data = resp.json()["data"]
        line = data["items"][str(self.starter.id)]
        self.assertEqual(max(Decimal("0"), Decimal(line["farm_to_feed"]) - Decimal(line["balance"])),
                         self.need())
        self.assertEqual(Decimal(data["margin_percent"]), Decimal("5"))
        # Signed out, it is not offered.
        self.assertIn(APIClient().get("/api/v1/inventory/stock-transfer-farm-need",
                                      {"farm": self.farm.id}).status_code, (401, 403))
