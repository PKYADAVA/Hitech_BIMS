"""A limited user cannot create a record outside their places, or move one there.

Only places a request *adds* count: saving also rewrites running figures on
later records, which may be another branch's, and moves nothing.
"""
import json
from datetime import timedelta

from django.core.cache import cache
from django.urls import reverse
from rest_framework.test import APIClient

from broiler.models import BroilerBatch, BroilerFarm, BroilerLine
from inventory.models import (ItemPriceList, StockIssue, StockIssueItem,
                              StockReceive, StockReceiveItem, StockTransfer)
from user.models import GroupAccessProfile
from user.services.place_guard import watching
from user.tests.test_record_reach import ReachTestCase

AJAX = {"HTTP_X_REQUESTED_WITH": "XMLHttpRequest"}


class WatchTests(ReachTestCase):
    """What counts as putting a record somewhere, whichever way it is saved."""

    def farm(self, side):
        return self.site[side]["farm"]

    def line_for(self, issue, side, quantity=1):
        return StockIssueItem.objects.create(
            issue=issue, item=self.item, quantity=quantity, location_type="farm",
            farm=self.farm(side), batch=self.site[side]["batch"])

    def saved_farm(self, side):
        """The farm as a screen reads it: its region is stored as text."""
        return BroilerFarm.objects.get(pk=self.farm(side).pk)

    def verdict(self, change):
        with watching() as watch:
            change()
        return watch.refused(self.user)

    def test_a_new_record_with_a_line_elsewhere(self):
        self.limit("farm")
        for side, refused in (("A", False), ("B", True)):
            with self.subTest(line_on=side):
                self.assertEqual(self.verdict(
                    lambda: self.line_for(self.issue(), side)), refused)

    def test_lines_deleted_and_made_again_in_the_same_places(self):
        issue = self.issue()
        self.line_for(issue, "A")
        self.line_for(issue, "B")          # filed before the user was limited
        self.limit("farm")

        def edit():
            issue.items.all().delete()
            self.line_for(issue, "A", 5)
            self.line_for(issue, "B", 5)

        self.assertFalse(self.verdict(edit))

    def test_a_line_moved_elsewhere(self):
        issue = self.issue()
        line = self.line_for(issue, "A")
        self.limit("farm")

        def move():
            line.farm, line.batch = self.farm("B"), self.site["B"]["batch"]
            line.save()

        self.assertTrue(self.verdict(move))

    def test_lines_replaced_with_ones_elsewhere(self):
        issue = self.issue()
        self.line_for(issue, "A")
        self.limit("farm")

        def replace():
            issue.items.all().delete()
            self.line_for(issue, "B")

        self.assertTrue(self.verdict(replace))

    def test_rewriting_another_places_record_without_moving_it(self):
        theirs = self.transfer("B", "B", "OTHERS")
        self.limit("branch")
        self.assertFalse(self.verdict(lambda: theirs.save(update_fields=["quantity"])))

    def test_deleting_puts_nothing_anywhere(self):
        issue = self.issue()
        self.line_for(issue, "A")
        self.limit("farm")
        self.assertFalse(self.verdict(issue.delete))

    def test_a_batch_on_another_farm(self):
        self.limit("branch")
        for side, refused in (("A", False), ("B", True)):
            with self.subTest(farm=side):
                self.assertEqual(self.verdict(lambda: BroilerBatch.objects.create(
                    broiler_farm=self.farm(side), batch_name="NEW-" + side,
                    start_date=self.today)), refused)

    def test_a_farm_moved_to_another_branch(self):
        self.limit("branch")
        farm = self.saved_farm("A")

        def move():
            farm.branch = self.site["B"]["branch"]
            farm.save()

        self.assertTrue(self.verdict(move))

    def test_a_farm_edited_where_it_is(self):
        self.limit("branch")
        farm = self.saved_farm("A")

        def rename():
            farm.farm_name = "Renamed"
            farm.save()

        self.assertFalse(self.verdict(rename))

    def test_a_farm_taken_off_the_users_line(self):
        line = BroilerLine.objects.create(
            description=self.farm("A").line, region=self.farm("A").region,
            branch=self.farm("A").branch)
        farm = self.saved_farm("A")
        profile = GroupAccessProfile.objects.create(group=self.role, all_lines=False)
        profile.lines.set([line])

        def refile():
            farm.line = "Somewhere else"
            farm.save()

        self.assertTrue(self.verdict(refile))

    def test_no_limit_refuses_nothing(self):
        self.assertFalse(self.verdict(lambda: self.line_for(self.issue(), "B")))


class ThroughTheScreensTests(ReachTestCase):
    def setUp(self):
        super().setUp()
        cache.clear()

    def add_line(self, side):
        branch = self.site[side]["branch"]
        return self.client.post(reverse("broiler_line_list"), {
            "region": branch.region_id, "branch": branch.id,
            "description[]": ["New " + side]}, **AJAX)

    def test_a_new_line_only_in_their_branch(self):
        self.limit("branch")
        self.assertEqual(self.add_line("A").status_code, 201)
        response = self.add_line("B")
        self.assertEqual(response.status_code, 403)
        self.assertIn("nothing was saved", response.json()["error"])
        self.assertEqual(list(BroilerLine.objects.values_list("description", flat=True)),
                         ["New A"])

    def test_no_limit_saves_anywhere(self):
        self.assertEqual(self.add_line("B").status_code, 201)

    def test_a_plain_form_post_goes_back_with_the_reason(self):
        self.limit("branch")
        branch = self.site["B"]["branch"]
        response = self.client.post(
            reverse("broiler_line_list"),
            {"region": branch.region_id, "branch": branch.id,
             "description[]": ["Sneaked"]},
            HTTP_REFERER="http://testserver/broiler-line/")
        self.assertEqual(response.status_code, 302)
        self.assertEqual(response.url, "http://testserver/broiler-line/")
        self.assertFalse(BroilerLine.objects.exists())
        said = [str(m) for m in response.wsgi_request._messages]
        self.assertEqual(len(said), 1)
        self.assertIn("nothing was saved", said[0])

    def test_it_does_not_send_them_to_another_site(self):
        self.limit("branch")
        branch = self.site["B"]["branch"]
        response = self.client.post(
            reverse("broiler_line_list"),
            {"region": branch.region_id, "branch": branch.id,
             "description[]": ["Sneaked"]}, HTTP_REFERER="https://example.com/x")
        self.assertEqual(response.url, reverse("home"))


class StockTransferTests(ReachTestCase):
    """A whole save, figures and all."""

    def setUp(self):
        super().setUp()
        ItemPriceList.objects.create(
            item=self.item, price=30, effective_date=self.today - timedelta(days=30))
        received = StockReceive.objects.create(
            date=self.today - timedelta(days=10),
            chart_of_account=self.issue().chart_of_account)
        for side in "AB":
            StockReceiveItem.objects.create(
                receive=received, item=self.item, quantity=1000,
                location_type="warehouse", warehouse=self.site[side]["store"])

    def row(self, from_side, to_side):
        return {"date": self.today.isoformat(), "item": self.item.id, "quantity": "10",
                "rate": "30", "from_location_type": "warehouse",
                "from_location_id": self.site[from_side]["store"].id,
                "to_location_type": "farm",
                "to_location_id": self.site[to_side]["farm"].id,
                "to_batch": self.site[to_side]["batch"].id}

    def create(self, *rows):
        return self.client.post(
            reverse("stock_transfer_api_list"), json.dumps({"rows": list(rows)}),
            content_type="application/json", **AJAX)

    def test_within_their_farm(self):
        self.limit("farm")
        response = self.create(self.row("A", "A"))
        self.assertEqual(response.status_code, 201, response.content)

    def test_to_another_farm(self):
        self.limit("farm")
        self.assertEqual(self.create(self.row("A", "B")).status_code, 403)
        self.assertFalse(StockTransfer.objects.exists())

    def test_one_bad_row_saves_none(self):
        self.limit("farm")
        response = self.create(self.row("A", "A"), self.row("A", "B"))
        self.assertEqual(response.status_code, 403)
        self.assertFalse(StockTransfer.objects.exists())

    def test_from_another_warehouse(self):
        self.limit("warehouse")
        self.assertEqual(self.create(self.row("B", "A")).status_code, 403)
        self.assertFalse(StockTransfer.objects.exists())

    def test_moving_ones_own_transfer_away(self):
        self.assertEqual(self.create(self.row("A", "A")).status_code, 201)
        movement = StockTransfer.objects.get()
        self.limit("farm")
        response = self.client.put(
            self.url(movement), json.dumps(self.row("A", "B")),
            content_type="application/json", **AJAX)
        self.assertEqual(response.status_code, 403, response.content)
        movement.refresh_from_db()
        self.assertEqual(movement.to_farm_id, self.site["A"]["farm"].id)

    def test_editing_one_where_it_is(self):
        self.assertEqual(self.create(self.row("A", "A")).status_code, 201)
        movement = StockTransfer.objects.get()
        self.limit("farm")
        response = self.client.put(
            self.url(movement), json.dumps(dict(self.row("A", "A"), quantity="12")),
            content_type="application/json", **AJAX)
        self.assertEqual(response.status_code, 200, response.content)

    def test_later_figures_in_other_places_do_not_get_in_the_way(self):
        """The store sent to B's farm later on.  Saving an earlier transfer to
        A's farm rewrites that row's running stock, and that must be allowed."""
        later = dict(self.row("A", "B"), date=self.today.isoformat())
        self.assertEqual(self.create(later).status_code, 201)
        self.limit("farm")
        earlier = dict(self.row("A", "A"),
                       date=(self.today - timedelta(days=2)).isoformat())
        response = self.create(earlier)
        self.assertEqual(response.status_code, 201, response.content)


class CaughtErrorTests(ReachTestCase):
    """A limited user's save runs in one transaction.  A screen that catches a
    database error and answers with a message must still manage to."""

    def test_a_duplicate_still_gets_its_own_message(self):
        from account.models import PaymentMode

        self.limit("branch")

        def create():
            return self.client.post(
                reverse("payment_mode_master_create"),
                json.dumps({"name": "Counter UPI"}),
                content_type="application/json", **AJAX)

        self.assertEqual(create().status_code, 201)
        again = create()
        self.assertEqual(again.status_code, 400, again.content)
        self.assertIn("already exists", again.json()["error"])
        self.assertEqual(PaymentMode.objects.filter(name="Counter UPI").count(), 1)


class FromThePhoneTests(ReachTestCase):
    URL = "/api/v1/broiler/batches/save/%d"

    def setUp(self):
        super().setUp()
        from rest_framework_simplejwt.tokens import RefreshToken

        self.phone = APIClient()
        self.phone.credentials(HTTP_AUTHORIZATION="Bearer %s"
                               % RefreshToken.for_user(self.user).access_token)

    def send(self, side, key):
        """A queued line-of-business save, through the phone's own address."""
        return self.phone.post(
            "/api/v1/broiler/batches/save",
            {"broiler_farm_id": self.site[side]["farm"].id,
             "shed": self.shed(side).id, "breed": self.breed().id},
            format="json", HTTP_IDEMPOTENCY_KEY=key)

    def shed(self, side):
        from broiler.models import BroilerFarmShed

        farm = self.site[side]["farm"]
        return BroilerFarmShed.objects.filter(farm=farm).first() or \
            BroilerFarmShed.objects.create(farm=farm, shed_name="Shed " + side)

    def breed(self):
        from broiler.models import Breed

        return Breed.objects.get_or_create(description="Cobb")[0]

    def test_the_phone_is_held_to_the_same(self):
        self.limit("branch")
        before = BroilerBatch.objects.count()
        response = self.send("B", "k1")
        self.assertEqual(response.status_code, 403, response.content)
        self.assertEqual(BroilerBatch.objects.count(), before)
        response = self.send("A", "k2")
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(BroilerBatch.objects.count(), before + 1)

    def test_a_refused_entry_goes_through_once_the_limit_is_put_right(self):
        self.limit("branch")
        self.assertEqual(self.send("B", "same-key").status_code, 403)
        self.limit("branch", "B")
        response = self.send("B", "same-key")
        self.assertEqual(response.status_code, 201, response.content)
