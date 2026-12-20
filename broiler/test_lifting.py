"""Ready Bird Lifting: the challan, its weighments, and what posting does to the flock.

What these pin down:

* the totals come from the weighment rows, to three decimals, never from the client;
* a retry of anything that already landed (create, weighment, post) changes nothing;
* posting takes the birds off the flock, once — and when the Bird Sale is raised
  from the challan the sale carries them, so they do not come off twice;
* a posted challan can no longer be edited, and more birds than the batch holds
  cannot be posted.
"""
import uuid
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone

from broiler.models import (BirdSale, Branch, BroilerBatch, BroilerFarm, Farmer,
                            LiftingChallan, LiftingWeighment, Region, Supervisor)
from broiler.views import _flock_counts
from inventory.models import Item, ItemCategory, StockTransfer, Warehouse
from sales.models import Customer

CH = "/api/v1/broiler/lifting-challans/"
WG = "/api/v1/broiler/lifting-weighments/"
SIGN = [[[0.1, 0.1], [0.5, 0.6], [0.9, 0.2]]]
TICKED = {k: True for k in LiftingChallan.CHECKLIST_KEYS}


def body(resp):
    """The envelope's payload, whatever it wraps it in."""
    j = resp.json()
    return j.get("data", j) if isinstance(j, dict) else j


class LiftingTests(TestCase):
    def setUp(self):
        self.today = timezone.localdate()
        region = Region.objects.create(description="East")
        branch = Branch.objects.create(branch_name="Akbarpur", region=region, prefix="AKB")
        sup = Supervisor.objects.create(branch=branch, name="R. Verma")
        farmer = Farmer.objects.create(farmer_name="S. Yadav")
        self.farm = BroilerFarm.objects.create(
            branch=branch, supervisor=sup, farmer=farmer, region=region,
            line="L1", farm_name="Yadav Farm", farm_capacity=9000)
        self.batch = BroilerBatch.objects.create(
            broiler_farm=self.farm, batch_name="B-1", start_date=self.today - timedelta(days=38))
        chick = Item.objects.create(item_code="CHK-1", description="Day Old Chick",
                                    category=ItemCategory.objects.create(name="Day Old Chicks"),
                                    standard_cost_per_unit=0)
        StockTransfer.objects.create(
            date=self.batch.start_date, item=chick, quantity=1000,
            from_location_type="warehouse", from_warehouse=Warehouse.objects.create(name="Store"),
            to_location_type="farm", to_farm=self.farm, to_batch=self.batch)
        self.customer = Customer.objects.create(name="Metro Poultry")
        self.user = get_user_model().objects.create_superuser("lift", "l@x.com", "Str0ngPass!")
        self.client.force_login(self.user)

    # -- helpers --------------------------------------------------------------

    def make(self, **extra):
        data = {"farm": self.farm.id, "batch": self.batch.id, "customer": self.customer.id,
                "vehicle": "UP45 AT 0563", "date": self.today.isoformat(),
                "client_uuid": str(uuid.uuid4()), **extra}
        r = self.client.post(CH, data, content_type="application/json")
        self.assertEqual(r.status_code, 201, r.content)
        return LiftingChallan.objects.get(pk=body(r)["id"])

    def weigh(self, challan, serial, birds, weight, **extra):
        r = self.client.post(WG, {"challan": challan.id, "serial": serial, "birds": birds,
                                  "weight": str(weight), "client_uuid": str(uuid.uuid4()), **extra},
                             content_type="application/json")
        self.assertIn(r.status_code, (200, 201), r.content)
        return r

    def ready(self, birds_each=100, rows=3):
        """A challan with weighments, ticked and signed — everything posting wants."""
        c = self.make()
        for n in range(1, rows + 1):
            self.weigh(c, n, birds_each, "220.250")
        self.client.patch(f"{CH}{c.id}/", {"checklist": TICKED, "supervisor_signature": SIGN},
                          content_type="application/json")
        return LiftingChallan.objects.get(pk=c.pk)

    def act(self, challan, name, **payload):
        return self.client.post(f"{CH}{challan.id}/{name}/", payload, content_type="application/json")

    # -- challan and weighments ------------------------------------------------

    def test_challan_number_is_minted_and_the_batch_comes_from_the_farm(self):
        c = self.make()
        self.assertRegex(c.challan_no, r"^BL-\d{4}-000001$")
        self.assertEqual(c.status, LiftingChallan.STATUS_DRAFT)
        self.assertEqual(c.batch_id, self.batch.id)
        self.assertEqual(c.farmer_id, self.farm.farmer_id)

    def test_a_retried_create_returns_the_same_challan(self):
        uid = str(uuid.uuid4())
        a = self.make(client_uuid=uid)
        r = self.client.post(CH, {"farm": self.farm.id, "customer": self.customer.id, "client_uuid": uid},
                             content_type="application/json")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(body(r)["id"], a.id)
        self.assertEqual(LiftingChallan.objects.count(), 1)

    def test_totals_are_summed_from_the_rows_to_three_decimals(self):
        c = self.make()
        self.weigh(c, 1, 15, "35.250")
        self.weigh(c, 2, 15, "34.150")
        self.weigh(c, 3, 10, "20.001")
        c.refresh_from_db()
        self.assertEqual(c.total_birds, 40)
        self.assertEqual(c.total_weight, Decimal("89.401"))
        self.assertEqual(c.avg_weight, Decimal("2.235"))
        self.assertEqual(c.status, LiftingChallan.STATUS_IN_PROGRESS)

    def test_editing_and_deleting_a_row_recomputes_the_totals(self):
        c = self.make()
        r = self.weigh(c, 1, 10, "20.000")
        self.weigh(c, 2, 10, "20.000")
        wid = body(r)["id"]
        self.client.patch(f"{WG}{wid}/", {"weight": "25.500"}, content_type="application/json")
        c.refresh_from_db()
        self.assertEqual(c.total_weight, Decimal("45.500"))
        self.client.delete(f"{WG}{wid}/")
        c.refresh_from_db()
        self.assertEqual((c.total_birds, c.total_weight), (10, Decimal("20.000")))

    def test_a_retried_weighment_is_not_recorded_twice(self):
        c = self.make()
        uid = str(uuid.uuid4())
        payload = {"challan": c.id, "serial": 1, "birds": 10, "weight": "20.000", "client_uuid": uid}
        self.client.post(WG, payload, content_type="application/json")
        r = self.client.post(WG, payload, content_type="application/json")
        self.assertEqual(r.status_code, 200)
        self.assertEqual(c.weighments.count(), 1)

    def test_zero_birds_or_weight_is_refused(self):
        c = self.make()
        for birds, weight in ((0, "10.000"), (10, "0.000")):
            r = self.client.post(WG, {"challan": c.id, "serial": 1, "birds": birds, "weight": weight},
                                 content_type="application/json")
            self.assertEqual(r.status_code, 400)

    def test_offline_sync_skips_what_landed_and_reports_a_serial_clash(self):
        c = self.make()
        u1, u2, u3 = (str(uuid.uuid4()) for _ in range(3))
        rows = [{"client_uuid": u1, "serial": 1, "birds": 10, "weight": "20.000"},
                {"client_uuid": u2, "serial": 2, "birds": 10, "weight": "21.000"}]
        first = body(self.act(c, "sync-weighments", weighments=rows))
        self.assertEqual(len(first["saved"]), 2)
        # The same upload again, plus a different row claiming serial 2.
        again = body(self.act(c, "sync-weighments", weighments=rows + [
            {"client_uuid": u3, "serial": 2, "birds": 5, "weight": "9.000"}]))
        self.assertTrue(all(s.get("duplicate") for s in again["saved"]))
        self.assertEqual(len(again["conflicts"]), 1)
        c.refresh_from_db()
        self.assertEqual(c.weighments.count(), 2)
        self.assertEqual(c.total_birds, 20)

    def test_replace_sync_applies_edits_renumbers_and_deletes(self):
        c = self.make()
        u1, u2, u3 = (str(uuid.uuid4()) for _ in range(3))
        rows = [{"client_uuid": u, "serial": n, "birds": 10, "weight": "20.000"}
                for n, u in enumerate((u1, u2, u3), start=1)]
        self.act(c, "sync-weighments", weighments=rows, replace=True, known_uuids=[])
        # The phone deletes row 2, renumbers, and corrects row 3's weight.
        after = [{"client_uuid": u1, "serial": 1, "birds": 10, "weight": "20.000"},
                 {"client_uuid": u3, "serial": 2, "birds": 12, "weight": "25.500"}]
        res = body(self.act(c, "sync-weighments", weighments=after, replace=True, known_uuids=[u1, u2, u3]))
        self.assertEqual(res["conflicts"], [])
        c.refresh_from_db()
        self.assertEqual([(w.serial, w.birds, str(w.weight)) for w in c.weighments.all()],
                         [(1, 10, "20.000"), (2, 12, "25.500")])
        self.assertEqual((c.total_birds, c.total_weight), (22, Decimal("45.500")))

    def test_replace_sync_keeps_a_row_another_device_added(self):
        c = self.make()
        mine, theirs = str(uuid.uuid4()), str(uuid.uuid4())
        self.weigh(c, 1, 10, "20.000", client_uuid=mine)
        self.weigh(c, 2, 5, "9.000", client_uuid=theirs)           # the phone never saw this one
        res = body(self.act(c, "sync-weighments", replace=True, known_uuids=[mine],
                            weighments=[{"client_uuid": mine, "serial": 1, "birds": 10, "weight": "20.000"}]))
        self.assertEqual(len(res["conflicts"]), 1)
        self.assertEqual(c.weighments.count(), 2)

    def test_a_challan_can_be_found_by_its_client_uuid(self):
        uid = str(uuid.uuid4())
        c = self.make(client_uuid=uid)
        r = self.client.get(CH, {"client_uuid": uid})
        self.assertEqual(r.status_code, 200)
        self.assertEqual([x["id"] for x in body(r)], [c.id])

    # -- posting -----------------------------------------------------------------

    def test_posting_needs_the_checklist_and_the_signature(self):
        c = self.make()
        self.weigh(c, 1, 100, "220.000")
        r = self.act(c, "post")
        self.assertEqual(r.status_code, 400)
        self.client.patch(f"{CH}{c.id}/", {"checklist": TICKED}, content_type="application/json")
        self.assertEqual(self.act(c, "post").status_code, 400)          # still unsigned
        self.client.patch(f"{CH}{c.id}/", {"supervisor_signature": SIGN}, content_type="application/json")
        self.assertEqual(self.act(c, "post").status_code, 200)

    def test_posting_takes_the_birds_off_the_flock_once(self):
        c = self.ready(birds_each=100, rows=3)                          # 300 birds
        self.assertEqual(_flock_counts(self.batch)["live"], 1000)
        r = self.act(c, "post")
        self.assertEqual(r.status_code, 200, r.content)
        c.refresh_from_db()
        self.assertEqual(c.status, LiftingChallan.STATUS_POSTED)
        self.assertEqual((c.birds_before, c.birds_after), (1000, 700))
        self.assertEqual(_flock_counts(self.batch)["live"], 700)

    def test_posting_refuses_totals_that_are_not_what_was_verified(self):
        c = self.ready(birds_each=100, rows=3)                          # 300 birds, 660.750 kg
        bad = self.act(c, "post", expected_birds=290, expected_weight="660.750")
        self.assertEqual(bad.status_code, 400)
        self.assertIn("verified", bad.content.decode())
        c.refresh_from_db()
        self.assertNotEqual(c.status, LiftingChallan.STATUS_POSTED)
        ok = self.act(c, "post", expected_birds=300, expected_weight="660.750")
        self.assertEqual(ok.status_code, 200, ok.content)

    def test_posting_twice_does_not_deduct_twice(self):
        c = self.ready()
        self.act(c, "post")
        again = self.act(c, "post")
        self.assertEqual(again.status_code, 200)
        self.assertTrue(body(again)["already_posted"])
        self.assertEqual(_flock_counts(self.batch)["live"], 700)

    def test_more_birds_than_the_batch_holds_cannot_be_posted(self):
        c = self.ready(birds_each=400, rows=3)                          # 1,200 against 1,000
        r = self.act(c, "post")
        self.assertEqual(r.status_code, 400)
        self.assertIn("1000", r.content.decode())
        c.refresh_from_db()
        self.assertNotEqual(c.status, LiftingChallan.STATUS_POSTED)
        self.assertEqual(_flock_counts(self.batch)["live"], 1000)

    def test_a_draft_takes_nothing_off_the_flock(self):
        self.ready()
        self.assertEqual(_flock_counts(self.batch)["live"], 1000)

    def test_a_posted_challan_is_locked(self):
        c = self.ready()
        self.act(c, "post")
        r = self.client.post(WG, {"challan": c.id, "serial": 9, "birds": 1, "weight": "2.000"},
                             content_type="application/json")
        self.assertEqual(r.status_code, 400)
        w = c.weighments.first()
        self.assertEqual(self.client.delete(f"{WG}{w.id}/").status_code, 400)
        self.assertEqual(self.client.patch(f"{CH}{c.id}/", {"vehicle": "XX"},
                                           content_type="application/json").status_code, 400)
        self.assertEqual(self.act(c, "cancel").status_code, 400)
        self.assertEqual(self.client.delete(f"{CH}{c.id}/").status_code, 400)

    def test_a_cancelled_challan_cannot_be_posted(self):
        c = self.ready()
        self.assertEqual(self.act(c, "cancel").status_code, 200)
        self.assertEqual(self.act(c, "post").status_code, 400)

    # -- the register's filter bar, as the phone and the website both use it -----------------

    def test_the_register_filters_by_date_and_branch_over_every_challan(self):
        old = self.make()
        LiftingChallan.objects.filter(pk=old.pk).update(date=self.today - timedelta(days=30))
        recent = self.make()

        def ids(query):
            r = self.client.get(f"{CH}?page_size=50&{query}")
            self.assertEqual(r.status_code, 200, r.content)
            return {row["id"] for row in body(r)}

        self.assertEqual(ids(""), {old.id, recent.id})
        self.assertEqual(ids(f"from_date={(self.today - timedelta(days=6)).isoformat()}"), {recent.id})
        self.assertEqual(ids(f"to_date={(self.today - timedelta(days=7)).isoformat()}"), {old.id})
        self.assertEqual(ids(f"branch={self.farm.branch_id}"), {old.id, recent.id})
        self.assertEqual(ids(f"branch={self.farm.branch_id + 999}"), set())

    def test_the_filter_options_name_the_branches(self):
        r = self.client.get("/api/v1/broiler/lifting-filters")
        self.assertEqual(r.status_code, 200, r.content)
        places = body(r)["places"]
        self.assertEqual([b["name"] for b in places["branch"]], ["Akbarpur"])

    # -- the Bird Sale hand-off --------------------------------------------------------

    def test_the_bird_sale_raised_from_a_challan_carries_the_birds_once(self):
        c = self.ready(birds_each=100, rows=3)
        posted = body(self.act(c, "post"))
        pre = posted["invoice_prefill"]
        self.assertEqual((pre["birds"], pre["farm"], pre["batch"], pre["vehicle"]),
                         (300, self.farm.id, self.batch.id, "UP45 AT 0563"))
        self.assertEqual(pre["net_weight"], "660.75")          # 3 x 220.250, two decimals for the invoice
        self.assertEqual(_flock_counts(self.batch)["live"], 700)

        r = self.client.post("/api/v1/broiler/bird-sales/", {
            "date": self.today.isoformat(), "sale_type": "customer", "customer": self.customer.id,
            "farm": self.farm.id, "batch": self.batch.id, "birds": pre["birds"],
            "net_weight": pre["net_weight"], "rate": "100.00", "challan": c.id,
        }, content_type="application/json")
        self.assertEqual(r.status_code, 201, r.content)
        c.refresh_from_db()
        self.assertEqual(c.bird_sale.birds, 300)
        # Counted through the sale now, not through the challan as well.
        self.assertEqual(_flock_counts(self.batch)["live"], 700)
        # And one challan can be invoiced once.
        again = self.client.post("/api/v1/broiler/bird-sales/", {
            "date": self.today.isoformat(), "sale_type": "customer", "customer": self.customer.id,
            "farm": self.farm.id, "batch": self.batch.id, "birds": 300, "net_weight": "660.00",
            "rate": "100.00", "challan": c.id}, content_type="application/json")
        self.assertEqual(again.status_code, 400)
        self.assertEqual(BirdSale.objects.count(), 1)

    def test_an_unposted_challan_cannot_be_invoiced(self):
        c = self.ready()
        r = self.client.post("/api/v1/broiler/bird-sales/", {
            "date": self.today.isoformat(), "sale_type": "customer", "customer": self.customer.id,
            "farm": self.farm.id, "batch": self.batch.id, "birds": 300, "net_weight": "660.00",
            "rate": "100.00", "challan": c.id}, content_type="application/json")
        self.assertEqual(r.status_code, 400)
        self.assertEqual(BirdSale.objects.count(), 0)

    # -- stock panel --------------------------------------------------------------------

    def test_the_stock_panel_reports_the_live_birds(self):
        r = self.client.get(f"{CH}stock/?farm={self.farm.id}")
        self.assertEqual(r.status_code, 200, r.content)
        data = body(r)
        self.assertEqual(data["available_birds"], 1000)
        self.assertEqual(data["batch"], self.batch.id)

    # -- dashboard tiles ----------------------------------------------------------------

    def test_the_dashboard_counts_only_posted_liftings_for_today(self):
        draft = self.make()                      # open: must not inflate today's tiles
        self.weigh(draft, 1, 40, "90.000")
        done = self.ready(birds_each=100, rows=2)
        self.assertEqual(self.act(done, "post").status_code, 200)
        data = body(self.client.get(f"{CH}summary/"))
        self.assertEqual(data["today_count"], 1)
        self.assertEqual(data["birds"], 200)
        self.assertEqual(data["pending_challans"], 1)

    # -- reopening a posted challan ---------------------------------------------------

    def test_reopen_needs_a_reason_and_gives_the_birds_back(self):
        c = self.ready(birds_each=100, rows=2)
        self.assertEqual(self.act(c, "post").status_code, 200)
        self.assertEqual(body(self.client.get(f"{CH}stock/?farm={self.farm.id}"))["available_birds"], 800)
        self.assertEqual(self.act(c, "reopen").status_code, 400)          # no reason
        r = self.act(c, "reopen", reason="Row 2 was keyed as 100, it was 80")
        self.assertEqual(r.status_code, 200, r.content)
        c.refresh_from_db()
        self.assertEqual(c.status, LiftingChallan.STATUS_IN_PROGRESS)
        self.assertIsNone(c.birds_before)
        self.assertEqual(body(self.client.get(f"{CH}stock/?farm={self.farm.id}"))["available_birds"], 1000)

    def test_a_reopened_challan_can_be_corrected_and_posted_again_with_every_step_logged(self):
        c = self.ready(birds_each=100, rows=2)
        self.act(c, "post")
        self.act(c, "reopen", reason="wrong count")
        row = c.weighments.get(serial=2)
        r = self.client.patch(f"{WG}{row.id}/", {"birds": 80}, content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)
        self.client.patch(f"{CH}{c.id}/", {"checklist": TICKED, "supervisor_signature": SIGN},
                          content_type="application/json")
        done = self.act(c, "post")
        self.assertEqual(done.status_code, 200, done.content)
        c.refresh_from_db()
        self.assertEqual((c.status, c.total_birds, c.birds_after), ("posted", 180, 820))
        actions = list(c.logs.values_list("action", flat=True))
        self.assertEqual(actions.count("post"), 2)
        self.assertIn("reopen", actions)
        edit = c.logs.get(action="row_edit")
        self.assertIn("100 birds", edit.detail)
        self.assertIn("80 birds", edit.detail)
        history = body(self.client.get(f"{CH}{c.id}/"))["history"]
        self.assertEqual(history[-1]["action"], "post")

    def test_a_challan_with_a_bird_sale_cannot_be_reopened(self):
        c = self.ready(birds_each=100, rows=3)
        self.act(c, "post")
        r = self.client.post("/api/v1/broiler/bird-sales/", {
            "date": self.today.isoformat(), "sale_type": "customer", "customer": self.customer.id,
            "farm": self.farm.id, "batch": self.batch.id, "birds": 300, "net_weight": "660.75",
            "rate": "100.00", "challan": c.id}, content_type="application/json")
        self.assertEqual(r.status_code, 201, r.content)
        again = self.act(c, "reopen", reason="oops")
        self.assertEqual(again.status_code, 400)
        c.refresh_from_db()
        self.assertEqual(c.status, LiftingChallan.STATUS_POSTED)

    def test_only_a_posted_challan_can_be_reopened(self):
        c = self.ready()
        self.assertEqual(self.act(c, "reopen", reason="x").status_code, 400)


class LiftingOwnPermissionTests(TestCase):
    """Ready Bird Lifting has a tab of its own: Bird Sale rights neither give nor are needed for it."""

    def setUp(self):
        LiftingTests.setUp(self)        # the same farm, batch and customer

    def as_group(self, tab, **flags):
        from django.contrib.auth.models import Group
        from user.models import GroupTabPermission
        user = get_user_model().objects.create_user("worker", password="x")
        group = Group.objects.create(name="Weighers")
        user.groups.add(group)
        GroupTabPermission.objects.create(group=group, tab_code=tab, **flags)
        self.client.force_login(user)

    def test_bird_sale_rights_alone_do_not_open_lifting(self):
        self.as_group("bird_sale_list", can_view=True, can_add=True, can_edit=True)
        self.assertEqual(self.client.get(CH).status_code, 403)
        r = self.client.post(CH, {"farm": self.farm.id, "customer": self.customer.id,
                                  "client_uuid": str(uuid.uuid4())}, content_type="application/json")
        self.assertEqual(r.status_code, 403)

    def test_the_lifting_tab_opens_lifting_without_bird_sale(self):
        self.as_group("ready_bird_lifting_list", can_view=True, can_add=True)
        self.assertEqual(self.client.get(CH).status_code, 200)
        r = self.client.post(CH, {"farm": self.farm.id, "customer": self.customer.id,
                                  "client_uuid": str(uuid.uuid4())}, content_type="application/json")
        self.assertEqual(r.status_code, 201, r.content)
        # Raising the sale from it is still the Bird Sale tab's decision.
        self.assertEqual(self.client.get("/api/v1/broiler/bird-sales/").status_code, 403)

    def test_reopening_needs_the_edit_tick(self):
        from user.models import GroupTabPermission  # noqa: F401  (the group is made by as_group)
        self.as_group("ready_bird_lifting_list", can_view=True, can_add=True)
        r = self.client.post(CH, {"farm": self.farm.id, "customer": self.customer.id,
                                  "client_uuid": str(uuid.uuid4())}, content_type="application/json")
        cid = body(r)["id"]
        LiftingChallan.objects.filter(pk=cid).update(status="posted")
        denied = self.client.post(f"{CH}{cid}/reopen/", {"reason": "x"}, content_type="application/json")
        self.assertEqual(denied.status_code, 403)
