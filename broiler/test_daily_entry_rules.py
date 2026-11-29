"""What a Daily Entry may record, on every route that can save or delete one.

The rules live in ``broiler.services.daily_entry_rules``. These go through the
doors that use them: the two web pages (one endpoint), an approved change
request, and the phone's API.
"""
import json
from decimal import Decimal
from io import StringIO

from django.contrib.auth.models import User
from django.core.cache import cache
from django.core.exceptions import ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.test import override_settings
from django.urls import reverse
from rest_framework_simplejwt.tokens import RefreshToken

from broiler.models import BroilerBatch, DailyEntry
from broiler.test_daily_entry_safety import DailyEntryEndpointTestCase
from inventory.models import Item, ItemCategory, StockTransfer, Warehouse

API = "/api/v1/broiler/daily-entries/"
ESC = chr(92)       # the backslash that opens a script escape


class RuleTestCase(DailyEntryEndpointTestCase):
    def setUp(self):
        cache.clear()
        super().setUp()
        self.boss = User.objects.create_superuser("boss", "b@test.local", "pw")
        self.client.force_login(self.boss)

    def place(self, birds):
        chicks = Item.objects.create(
            item_code="ITM-0900", description="Day Old Chicks",
            category=ItemCategory.objects.create(name="Chicks"), standard_cost_per_unit=0)
        StockTransfer.objects.create(
            date=self.batch.start_date, item=chicks, quantity=birds,
            from_location_type="warehouse", from_warehouse=Warehouse.objects.first(),
            to_location_type="farm", to_farm=self.farm, to_batch=self.batch)

    def another_batch(self, name="B-3", start=None):
        return BroilerBatch.objects.create(
            broiler_farm=self.farm, batch_name=name,
            start_date=start or self.batch.start_date)

    def row(self, ago, **extra):
        return {"date": self.day(ago), "batch": self.batch.id, **extra}

    def feed_row(self, ago, kg):
        # Ids and figures as text, which is how the pages send them.
        return self.row(ago, feed_1=str(self.feed.id), feed_1_qty=kg)

    def close_batch(self):
        BroilerBatch.objects.filter(pk=self.batch.pk).update(
            end_date=self.today, is_closed=True)

    def assert_refused(self, response, words):
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn(words, response.content.decode())


class OneEntryADayTests(RuleTestCase):
    def test_a_second_entry_for_the_day_is_refused(self):
        self.entry(ago=5)
        self.assert_refused(self.add([self.row(5)]), "already has an entry")
        self.assertEqual(DailyEntry.objects.count(), 1)

    def test_the_same_day_twice_on_one_sheet_names_the_second_row(self):
        response = self.add([self.row(5), self.row(4), self.row(5)])
        self.assert_refused(response, "already has an entry")
        self.assertEqual(response.json()["row"], 3)
        self.assertTrue(response.json()["error"].startswith("Row 3 ("))
        self.assertEqual(DailyEntry.objects.count(), 0)

    def test_an_entry_cannot_be_moved_onto_a_taken_day(self):
        self.entry(ago=5)
        later = self.entry(ago=4)
        self.assert_refused(self.change(later, date=self.day(5)), "already has an entry")

    def test_an_old_duplicate_can_still_be_corrected(self):
        self.entry(ago=5)
        twin = self.entry(ago=5)
        self.assertEqual(self.change(twin, remarks="checked").status_code, 200)

    def test_two_open_batches_can_each_have_the_day(self):
        second = self.another_batch()
        response = self.add([self.row(5), self.row(5, batch=second.id)])
        self.assertEqual(response.status_code, 201, response.content)

    def test_with_two_open_batches_one_must_be_named(self):
        self.another_batch()
        self.assert_refused(self.add([{"date": self.day(5)}]), "more than one open batch")

    def test_an_edit_that_names_no_batch_keeps_the_entry_s_own(self):
        saved = self.entry(ago=5)
        self.another_batch("B-newer", start=self.today)
        self.assertEqual(self.change(saved, batch="").status_code, 200)
        saved.refresh_from_db()
        self.assertEqual(saved.batch_id, self.batch.id)


class FigureTests(RuleTestCase):
    def test_figures_that_make_no_sense_are_refused_in_words(self):
        cases = [
            ({"feed_1": self.feed.id, "feed_1_qty": "-5"}, "cannot be negative"),
            ({"avg_weight_gms": "-1"}, "cannot be negative"),
            ({"mortality": "-1"}, "cannot be negative"),
            ({"avg_weight_gms": "heavy"}, "must be a number"),
            ({"mortality": "2.5"}, "must be a whole number"),
            ({"feed_1_qty": "5"}, "no feed item"),
            ({"feed_1": 999999, "feed_1_qty": "5"}, "no longer exists"),
            ({"date": "not-a-date"}, "not a valid date"),
        ]
        for extra, words in cases:
            with self.subTest(extra=extra):
                self.assert_refused(self.add([{**self.row(5), **extra}]), words)
        self.assertEqual(DailyEntry.objects.count(), 0)

    def test_a_day_before_the_batch_was_placed_is_refused(self):
        self.assert_refused(self.add([self.row(30)]), "before this batch was placed")

    def test_bad_lookups_are_refused_not_crashed_on(self):
        for url in (reverse("daily_entry_farm_lookup") + "?farm=abc",
                    reverse("daily_entry_stock_lookup") + "?farm=1&item=x&date=2026-01-01",
                    reverse("daily_entry_stock_lookup") + "?farm=1&item=1&date=junk"):
            with self.subTest(url=url):
                self.assertEqual(self.send("get", url).status_code, 400)


class BirdCountTests(RuleTestCase):
    def setUp(self):
        super().setUp()
        self.place(100)

    def test_more_losses_than_live_birds_are_refused(self):
        self.entry(ago=6, mortality=40)
        self.assert_refused(self.add([self.row(5, mortality="50", culls="11")]),
                            "only 60 birds are alive")

    def test_exactly_the_live_birds_is_allowed(self):
        self.entry(ago=6, mortality=40)
        self.assertEqual(self.add([self.row(5, mortality="60")]).status_code, 201)

    def test_the_rows_above_on_the_sheet_are_counted(self):
        response = self.add([self.row(6, mortality="70"), self.row(5, mortality="40")])
        self.assert_refused(response, "only 30 birds are alive")
        self.assertEqual(DailyEntry.objects.count(), 0)

    def test_a_backdated_loss_leaves_room_for_the_later_ones(self):
        self.entry(ago=4, mortality=80)
        self.assert_refused(self.add([self.row(6, mortality="30")]), "leave only 20")

    def test_an_edit_that_lowers_an_impossible_figure_is_allowed(self):
        wrong = self.entry(ago=5, mortality=500)
        self.assertEqual(self.change(wrong, mortality="400").status_code, 200)
        self.assert_refused(self.change(wrong, mortality="450"), "alive")


class FeedStockTests(RuleTestCase):
    """100 kg delivered 15 days ago."""

    def stock(self):
        return list(DailyEntry.objects.order_by("date", "id")
                    .values_list("feed_1_stock", flat=True))

    def test_text_ids_are_counted_against_the_stock(self):
        self.assertEqual(self.add([self.feed_row(5, "90")]).status_code, 201)
        self.assert_refused(self.add([self.feed_row(4, "90")]), "only 10")

    def test_a_backdated_row_cannot_leave_a_later_day_short(self):
        self.assertEqual(self.add([self.feed_row(3, "80")]).status_code, 201)
        self.assert_refused(self.add([self.feed_row(6, "40")]), "short later")
        self.assertEqual(self.add([self.feed_row(6, "20")]).status_code, 201)
        self.assertEqual(self.stock(), [Decimal("80"), Decimal("0")])

    def test_raising_an_earlier_row_cannot_leave_a_later_day_short(self):
        self.add([self.feed_row(6, "20"), self.feed_row(3, "80")])
        first = DailyEntry.objects.order_by("date").first()
        self.assert_refused(
            self.change(first, feed_1=self.feed.id, feed_1_qty="30"), "short later")
        self.assertEqual(
            self.change(first, feed_1=self.feed.id, feed_1_qty="10").status_code, 200)
        self.assertEqual(self.stock(), [Decimal("90"), Decimal("10")])

    def two_batches_feeding(self):
        sister = self.another_batch()
        response = self.add([self.feed_row(6, "60"),
                             {**self.feed_row(3, "10"), "batch": sister.id}])
        self.assertEqual(response.status_code, 201, response.content)

    def test_deleting_restates_another_batch_s_stock_on_the_farm(self):
        self.two_batches_feeding()
        first = DailyEntry.objects.get(batch=self.batch)
        self.assertEqual(self.remove(first).status_code, 200)
        self.assertEqual(self.stock(), [Decimal("90")])

    def test_deleting_a_whole_batch_restates_the_rest(self):
        self.two_batches_feeding()
        self.assertEqual(self.remove_batch(self.batch).status_code, 200)
        self.assertEqual(self.stock(), [Decimal("90")])


class ClosedBatchTests(RuleTestCase):
    def setUp(self):
        super().setUp()
        self.saved = self.entry(ago=5)
        self.close_batch()

    def test_nothing_new_can_be_added(self):
        self.assert_refused(self.add([self.row(4)]), "closed")

    def test_it_cannot_be_edited_deleted_or_wiped(self):
        for response in (self.change(self.saved, mortality="1"), self.remove(self.saved),
                         self.remove_batch(self.batch)):
            self.assert_refused(response, "closed")
        self.assertEqual(DailyEntry.objects.count(), 1)

    def test_an_approved_change_request_cannot_get_round_it(self):
        from broiler.views import _delete_daily_entry, _save_daily_entry

        with self.assertRaises(ValidationError):
            _save_daily_entry({"mortality": "7"}, self.saved.id)
        with self.assertRaises(ValidationError):
            _delete_daily_entry(DailyEntry.objects.get(pk=self.saved.pk))
        self.saved.refresh_from_db()
        self.assertEqual(self.saved.mortality, 0)


class ApprovalRuleTests(RuleTestCase):
    def test_an_approved_edit_is_held_to_the_same_rules(self):
        from broiler.views import _save_daily_entry

        self.entry(ago=5)
        later = self.entry(ago=4)
        with self.assertRaises(ValidationError):
            _save_daily_entry({"date": self.day(5)}, later.id)


@override_settings(STORAGES={
    "default": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
    "private_media": {"BACKEND": "django.core.files.storage.InMemoryStorage"},
    "staticfiles": {"BACKEND": "django.contrib.staticfiles.storage.StaticFilesStorage"}})
class ScreenTests(RuleTestCase):
    def attach(self, entry, name, body, content_type):
        return self.client.post(
            reverse("daily_entry_attachments", args=[entry.id]),
            {"files": SimpleUploadedFile(name, body, content_type=content_type)})

    def test_only_real_pictures_and_pdfs_can_be_attached(self):
        entry = self.entry()
        for name, body in (("proof.html", b"<script>1</script>"),
                           ("proof.svg", b"<svg/>"),
                           ("proof.pdf", b"<script>1</script>"),
                           ("proof.png", b"<html></html>")):
            with self.subTest(name=name):
                self.assertEqual(self.attach(entry, name, body, "text/html").status_code, 400)
        self.assertEqual(entry.attachments.count(), 0)

    def test_a_pdf_and_a_picture_are_accepted(self):
        entry = self.entry()
        for name, body in (("a.pdf", b"%PDF-1.4 x"), ("a.png", b"\x89PNG\r\n\x1a\n0000")):
            with self.subTest(name=name):
                response = self.attach(entry, name, body, "application/octet-stream")
                self.assertEqual(response.status_code, 201, response.content)

    def test_edit_screens_still_offer_a_feed_made_inactive(self):
        saved = self.entry(feed_1=self.feed, feed_1_qty=Decimal("5"))
        Item.objects.filter(pk=self.feed.pk).update(is_active=False)
        for name in ("daily_entry_edit", "daily_entry_single_edit"):
            with self.subTest(page=name):
                items = self.client.get(reverse(name, args=[saved.id])).context["items"]
                self.assertIn(self.feed.id, [i.id for i in items])
        for name in ("daily_entry_add", "daily_entry_single_add"):
            with self.subTest(page=name):
                items = self.client.get(reverse(name)).context["items"]
                self.assertNotIn(self.feed.id, [i.id for i in items])

    def test_a_name_cannot_become_markup_on_the_entry_pages(self):
        Item.objects.filter(pk=self.feed.pk).update(description="<img src=x onerror=alert(1)>")
        for name in ("daily_entry_add", "daily_entry_single_add"):
            with self.subTest(page=name):
                html = self.client.get(reverse(name)).content.decode()
                # What the script would turn back into a real tag...
                self.assertNotIn(ESC + "u003Cimg src", html)
                # ...and the harmless text it carries instead.
                self.assertIn(ESC + "u0026lt" + ESC + "u003Bimg src", html)

    def test_the_register_gets_the_whole_history_of_listed_batches_only(self):
        self.entry(ago=15)
        self.entry(ago=2)
        self.entry(ago=14, farm=self.other_farm, batch=self.other_batch)
        url = reverse("daily_entry_api_list") + "?whole_batches=1&from_date=" + self.day(3)
        rows = self.send("get", url).json()
        self.assertEqual({r["batch"] for r in rows}, {self.batch.id})
        self.assertEqual(len(rows), 2)

    def test_both_registers_offer_the_entry_export(self):
        for name in ("daily_entry_list", "daily_entry_single_list"):
            with self.subTest(page=name):
                html = self.client.get(reverse(name)).content.decode()
                self.assertIn("function exportDailyEntries", html)
                self.assertIn("All entries (CSV)", html)


class PhoneTests(RuleTestCase):
    def setUp(self):
        super().setUp()
        self.client.logout()
        self.user = self.boss

    def call(self, method, url, body=None):
        extra = {"HTTP_AUTHORIZATION": "Bearer %s"
                 % RefreshToken.for_user(self.user).access_token}
        if body is not None:
            extra.update(data=json.dumps(body), content_type="application/json")
        return getattr(self.client, method)(url, **extra)

    def file(self, ago=5, **extra):
        return self.call("post", API, {
            "farm": self.farm.id, "batch": self.batch.id, "date": self.day(ago),
            "supervisor": self.sup.id, **extra})

    def use_role(self, **rights):
        """Switch the phone to a user holding only these rights on Daily Entry."""
        farms = rights.pop("farms", None)
        self.login("daily_entry_list", farms=farms, **rights)
        self.client.logout()
        self.user = User.objects.exclude(pk=self.boss.pk).get()

    def test_the_same_figures_again_make_no_second_entry(self):
        self.assertEqual(self.file(mortality=3, avg_weight_gms="850").status_code, 201)
        self.assertLess(self.file(mortality=3, avg_weight_gms="850.00").status_code, 300)
        self.assertEqual(DailyEntry.objects.count(), 1)

    def test_a_different_weight_or_feed_is_a_conflict(self):
        self.file(avg_weight_gms="850", feed_1=self.feed.id, feed_1_qty="5")
        self.assertEqual(self.file(avg_weight_gms="900").status_code, 409)
        self.assertEqual(
            self.file(feed_1=self.feed.id, feed_1_qty="6").status_code, 409)

    def test_accept_mine_replaces_the_entry(self):
        self.file(mortality=7)
        forced = self.file(mortality=10, __resolve_conflict="accept_offline")
        self.assertEqual(forced.status_code, 201, forced.content)
        self.assertEqual(list(DailyEntry.objects.values_list("mortality", flat=True)), [10])

    def test_accept_mine_needs_the_right_to_edit(self):
        self.file(mortality=7)
        self.use_role(view=True, add=True)
        self.assert_refused(self.file(mortality=10, __resolve_conflict="accept_offline"),
                            "right to edit")
        self.assertEqual(DailyEntry.objects.get().mortality, 7)

    def test_the_farm_limit_holds_on_the_phone(self):
        self.use_role(farms=[self.other_farm], view=True, add=True)
        self.assert_refused(self.file(), "do not have access to this farm")
        for url in ("/api/v1/broiler/daily-entry-lookup?farm=%d" % self.farm.id,
                    "/api/v1/broiler/daily-entry-stock?farm=%d&item=%d&date=%s"
                    % (self.farm.id, self.feed.id, self.day(0))):
            with self.subTest(url=url):
                self.assertEqual(self.call("get", url).status_code, 403)

    def test_the_rules_apply_and_say_why(self):
        self.place(10)
        response = self.file(mortality=11)
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("only 10 birds are alive",
                      json.loads(response.content)["error"]["message"])

    def test_an_edit_on_the_phone_keeps_to_the_rules(self):
        self.file(ago=5)
        self.file(ago=4)
        later = DailyEntry.objects.order_by("-date").first()
        self.assert_refused(self.call("patch", "%s%d/" % (API, later.id), {"date": self.day(5)}),
                            "already has an entry")
        response = self.call("patch", "%s%d/" % (API, later.id), {"mortality": 2})
        self.assertEqual(response.status_code, 200, response.content)

    def test_a_phone_delete_follows_the_web_s_rules_and_restates_stock(self):
        sister = self.another_batch()
        first = self.entry(ago=6, feed_1=self.feed, feed_1_qty=Decimal("60"))
        newer = self.entry(ago=5)
        other = self.entry(ago=3, batch=sister, feed_1=self.feed, feed_1_qty=Decimal("10"),
                           feed_1_stock=Decimal("30"))
        self.assert_refused(self.call("delete", "%s%d/" % (API, first.id)), "most recent")
        self.assertEqual(self.call("delete", "%s%d/" % (API, newer.id)).status_code, 204)
        self.assertEqual(self.call("delete", "%s%d/" % (API, first.id)).status_code, 204)
        other.refresh_from_db()
        self.assertEqual(other.feed_1_stock, Decimal("90"))
        kept = self.entry(ago=2)
        self.close_batch()
        self.assert_refused(self.call("delete", "%s%d/" % (API, kept.id)), "closed")
        self.assert_refused(self.call(
            "delete", "/api/v1/broiler/daily-entries/group?batch=%d" % self.batch.id), "closed")
        self.assertTrue(DailyEntry.objects.filter(pk=kept.pk).exists())


class LiveDataCheckTests(RuleTestCase):
    def test_it_finds_bad_records_and_changes_nothing(self):
        self.place(10)
        self.entry(ago=5, mortality=20)
        self.entry(ago=5)
        before = list(DailyEntry.objects.values().order_by("id"))
        out = StringIO()
        call_command("check_daily_entries", stdout=out)
        text = out.getvalue()
        self.assertIn("More than one entry for a batch on one day: 1", text)
        self.assertIn("deaths and culls exceed the birds placed: 1", text)
        self.assertEqual(list(DailyEntry.objects.values().order_by("id")), before)
