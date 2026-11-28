"""The phone's last gaps: several entries at once, files sent with a new entry, the fill-in rules the
web's pages have, and a narration preview that names the lines before anything is saved."""
import shutil
import tempfile
import uuid
from datetime import date
from unittest import mock

from django.contrib.auth.models import Group
from django.core.cache import cache
from django.test import TestCase, override_settings
from django.urls import reverse

from layer import api as layer_api
from layer.models import (LayerAttachment, LayerDailyRecord, LayerEggGrading, LayerEggSale, LayerEggTransfer,
                          LayerEntryLocation, LayerSalesOrder, LayerShed, LayerShedAccess, LayerStockVerification,
                          LayerVaccinationSchedule, WorkflowDocument)
from layer.multi import MAX_ROWS
from layer.registry import MULTI
from layer.tests.factories import housed_world, plain_user, sales_world
from layer.tests.test_api import BASE, ApiBase, jpost
from layer.tests.test_attachments import pdf, png
from user.models import GroupTabPermission

TMP_MEDIA = tempfile.mkdtemp(prefix="layer_phone_media_")


def tearDownModule():
    shutil.rmtree(TMP_MEDIA, ignore_errors=True)


class Manifest(ApiBase):
    def items(self):
        data = self.data(self.client.get(f"{BASE}/manifest"))
        return {i["key"]: i for s in data["sections"] for i in s["items"]}

    def test_every_tab_with_a_table_on_the_web_offers_several_at_once_on_the_phone(self):
        items = self.items()
        offered = {key for key, item in items.items() if item.get("multi")}
        self.assertEqual(offered, set(MULTI))
        for key in offered:
            rules, names = items[key]["multi"], {f["name"] for f in items[key]["fields"]}
            self.assertEqual(rules["path"], f"layer/{items[key]['kind']}s/{key}/batch")
            self.assertEqual(rules["max_rows"], MAX_ROWS)
            self.assertTrue(rules["rows"], key)
            self.assertLessEqual(set(rules["common"]) | set(rules["rows"]), names, key)
            self.assertFalse(set(rules["common"]) & set(rules["rows"]), key)

    def test_the_shared_fields_and_the_left_out_ones_are_the_webs(self):
        items = self.items()
        self.assertEqual(items["daily_record"]["multi"]["common"], ["date", "supervisor"])
        self.assertNotIn("feeder_type", items["shed"]["multi"]["rows"])

    def test_only_those_who_may_add_are_offered_it(self):
        group = Group.objects.create(name="Viewers")
        GroupTabPermission.objects.create(group=group, tab_code="layer_daily_record_list", can_view=True)
        self.client.force_login(plain_user("viewer", [group]))
        self.assertIsNone(self.items()["daily_record"].get("multi"))

    def test_a_scheduled_vaccination_says_what_it_fills_in(self):
        schedule = LayerVaccinationSchedule.objects.create(
            name="ND booster", breed=self.w["breed"], age_days=42, route="water", item=self.w["vaccine"],
            withdrawal_days=7)
        fills = self.items()["health_event"]["fills"]
        self.assertEqual(fills["schedule"][str(schedule.pk)],
                         {"kind": "vaccination", "item": self.w["vaccine"].pk, "route": "water",
                          "withdrawal_days": 7})
        self.assertEqual(self.items()["daily_record"]["fills"], {})

    def test_only_documents_say_files_may_come_with_a_new_entry(self):
        items = self.items()
        self.assertIs(items["daily_record"]["attachments"]["with_entry"], True)
        self.assertIs(items["farm"]["attachments"]["with_entry"], False)


@override_settings(MEDIA_ROOT=TMP_MEDIA)
class FilesWithANewEntry(ApiBase):
    URL = f"{BASE}/docs/daily_record/"

    def send(self, *files, key=None, **over):
        headers = {"HTTP_IDEMPOTENCY_KEY": key} if key else {}
        return self.client.post(self.URL, {**self.record_body(**over), "files": list(files)}, **headers)

    def test_the_entry_and_its_files_arrive_together(self):
        response = self.send(png(), pdf())
        self.assertEqual(response.status_code, 201, response.content)
        body = self.data(response)
        record = LayerDailyRecord.objects.get()
        self.assertEqual((record.mortality, record.attachments.count()), (5, 2))
        self.assertEqual(len(body["attachments"]), 2)
        self.assertEqual((body["warnings"], body["not_posted"]), ([], False))

    def test_multipart_text_is_read_like_the_phone_sends_it(self):
        response = self.send(png(), then="post")
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(LayerDailyRecord.objects.get().status, WorkflowDocument.POSTED)

    def test_a_file_that_is_not_acceptable_never_loses_the_entry(self):
        body = self.data(self.send(png(), pdf("fake.pdf", b"not a pdf at all")))
        self.assertEqual(LayerDailyRecord.objects.get().attachments.count(), 1)
        self.assertEqual(len(body["warnings"]), 1)
        self.assertIn("fake.pdf", body["warnings"][0])
        self.assertFalse(body["not_posted"])

    def test_if_storage_fails_nothing_is_saved_and_the_retry_saves_it_once(self):
        key = str(uuid.uuid4())
        self.client.raise_request_exception = False
        with mock.patch.object(LayerAttachment.objects, "create", side_effect=OSError("disk full")):
            failed = self.send(png(), key=key)
        self.assertEqual(failed.status_code, 500)
        self.assertFalse(LayerDailyRecord.objects.exists())
        again = self.send(png(), key=key)
        self.assertEqual(again.status_code, 201, again.content)
        self.send(png(), key=key)                                  # the answer was lost: sent once more
        self.assertEqual((LayerDailyRecord.objects.count(), LayerAttachment.objects.count()), (1, 1))

    def test_changing_a_draft_does_not_take_files_this_way(self):
        record = self.make_record()
        response = self.client.post(self.URL, {})                 # sanity: an empty new entry is refused
        self.assertEqual(response.status_code, 400)
        jpost(self.client, f"{BASE}/docs/daily_record/{record.pk}/", self.record_body(mortality=1), method="put")
        self.assertEqual(record.attachments.count(), 0)


class SeveralDocumentsAtOnce(ApiBase):
    URL = f"{BASE}/docs/daily_record/batch"

    def setUp(self):
        super().setUp()
        from layer.tests.factories import make_placement, make_receipt, post
        receipt = post(make_receipt(self.w, qty=3000, free=0, dead=0), self.admin)
        post(make_placement(self.w, receipt, self.w["shed_b"], 2000), self.admin)

    def rows(self, *mortality):
        sheds = [self.w["shed_a"], self.w["shed_b"]]
        return [{"date": "2026-03-10", "flock": self.w["flock"].pk, "shed": sheds[i].pk, "mortality": m, "culls": 0}
                for i, m in enumerate(mortality)]

    def send(self, rows, then="", url=None, **headers):
        body = {"rows": rows, **({"then": then} if then else {})}
        return self.client.post(url or self.URL, data=body, content_type="application/json", **headers)

    def test_every_row_becomes_its_own_draft(self):
        response = self.send(self.rows(3, 4))
        self.assertEqual(response.status_code, 201, response.content)
        body = self.data(response)
        self.assertEqual((body["count"], body["posted"], body["warnings"]), (2, False, []))
        self.assertEqual(len({row["title"] for row in body["saved"]}), 2)
        self.assertEqual(sorted(LayerDailyRecord.objects.values_list("mortality", "status")),
                         [(3, "draft"), (4, "draft")])

    def test_save_and_post_posts_them_all(self):
        body = self.data(self.send(self.rows(3, 4), then="post"))
        self.assertTrue(body["posted"])
        self.assertEqual(set(LayerDailyRecord.objects.values_list("status", flat=True)), {"posted"})

    def test_a_row_that_is_wrong_saves_nothing_and_is_named(self):
        rows = self.rows(3, 4)
        rows[1]["shed"] = ""
        response = self.send(rows)
        self.assertEqual(response.status_code, 400)
        fields = response.json()["error"]["fields"]
        self.assertIn("row_2", fields)
        self.assertNotIn("row_1", fields)
        self.assertIn("Row 2", fields["non_field_errors"][0])
        self.assertFalse(LayerDailyRecord.objects.exists())

    def test_two_rows_for_the_same_shed_and_day_save_nothing(self):
        rows = self.rows(3, 4)
        rows[1]["shed"] = rows[0]["shed"]
        response = self.send(rows)
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("row_2", response.json()["error"]["fields"])
        self.assertFalse(LayerDailyRecord.objects.exists())

    def test_what_cannot_be_posted_is_kept_as_drafts_with_the_reason(self):
        response = self.send(self.rows(3, 999999), then="post")          # more deaths than the shed holds
        self.assertEqual(response.status_code, 201, response.content)
        body = self.data(response)
        self.assertEqual((body["count"], body["posted"]), (2, False))
        self.assertIn("Row 2", body["warnings"][0])
        self.assertIn("drafts", body["warnings"][1])
        self.assertEqual(set(LayerDailyRecord.objects.values_list("status", flat=True)), {"draft"})
        self.assertEqual(self.live(self.w["shed_a"]), 6000)              # the first row's posting undone too

    def live(self, shed):
        from layer.services.flock import shed_birds
        return shed_birds(shed.pk)

    def test_someone_who_may_not_post_keeps_drafts(self):
        group = Group.objects.create(name="Entry only")
        GroupTabPermission.objects.create(group=group, tab_code="layer_daily_record_list", can_view=True, can_add=True)
        self.client.force_login(plain_user("entry", [group]))
        body = self.data(self.send(self.rows(1, 2), then="post"))
        self.assertFalse(body["posted"])
        self.assertTrue(body["warnings"])
        self.assertEqual(set(LayerDailyRecord.objects.values_list("status", flat=True)), {"draft"})

    def test_it_needs_the_tabs_add_right(self):
        group = Group.objects.create(name="Viewers")
        GroupTabPermission.objects.create(group=group, tab_code="layer_daily_record_list", can_view=True)
        self.client.force_login(plain_user("viewer", [group]))
        self.assertEqual(self.send(self.rows(1)).status_code, 403)
        self.assertFalse(LayerDailyRecord.objects.exists())

    def test_a_shed_outside_the_users_list_is_refused(self):
        group = Group.objects.create(name="Shed A only")
        GroupTabPermission.objects.create(group=group, tab_code="layer_daily_record_list", can_view=True, can_add=True)
        user = plain_user("limited", [group])
        LayerShedAccess.objects.create(group=group).sheds.add(self.w["shed_a"])
        self.client.force_login(user)
        response = self.send(self.rows(1, 2))
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("row_2", response.json()["error"]["fields"])
        self.assertFalse(LayerDailyRecord.objects.exists())

    def test_a_batch_sent_twice_is_saved_once(self):
        key = str(uuid.uuid4())
        first = self.send(self.rows(3, 4), HTTP_IDEMPOTENCY_KEY=key)
        second = self.send(self.rows(3, 4), HTTP_IDEMPOTENCY_KEY=key)
        self.assertEqual((first.status_code, second.status_code), (201, 201))
        self.assertEqual(LayerDailyRecord.objects.count(), 2)

    def test_the_phones_position_is_recorded_on_each_new_entry(self):
        rows = [{**r, "entry_latitude": "26.45", "entry_longitude": "82.53", "entry_accuracy": "12"}
                for r in self.rows(1, 2)]
        self.assertEqual(self.send(rows).status_code, 201)
        self.assertEqual(LayerEntryLocation.objects.count(), 2)

    def test_empty_and_oversized_batches_are_refused(self):
        for rows in ([], "x", [1, 2], self.rows(1) * (MAX_ROWS + 1)):
            self.assertEqual(self.send(rows).status_code, 400, str(rows)[:40])
        self.assertFalse(LayerDailyRecord.objects.exists())

    def test_a_tab_without_a_table_refuses(self):
        for url in (f"{BASE}/docs/chick_receipt/batch", f"{BASE}/masters/daily_record/batch",
                    f"{BASE}/docs/nothing/batch"):
            self.assertEqual(self.send(self.rows(1), url=url).status_code, 404, url)


class SeveralMastersAtOnce(ApiBase):
    URL = f"{BASE}/masters/shed/batch"

    def send(self, rows):
        return jpost(self.client, self.URL, {"rows": rows})

    def row(self, name, **over):
        return {"farm": self.w["farm"].pk, "name": name, "shed_type": "layer", "housing": "cage",
                "capacity": 1000, "is_active": True, **over}

    def test_several_sheds_are_added(self):
        before = LayerShed.objects.count()
        response = self.send([self.row("Shed X"), self.row("Shed Y")])
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(LayerShed.objects.count(), before + 2)
        self.assertEqual([r["title"] for r in self.data(response)["saved"]],
                         [str(s) for s in LayerShed.objects.order_by("-pk")[:2]][::-1])

    def test_a_clash_between_two_rows_adds_neither(self):
        before = LayerShed.objects.count()
        response = self.send([self.row("Shed Z"), self.row("Shed Z")])
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("row_2", response.json()["error"]["fields"])
        self.assertEqual(LayerShed.objects.count(), before)


class NarrationNamesTheLines(TestCase):
    def setUp(self):
        cache.clear()
        self.w = sales_world()
        self.client.force_login(self.w["admin"])
        self.s, self.m = self.w["grades"]["S"], self.w["grades"]["M"]

    def preview(self, key, data, pk=None):
        url = reverse("layer_narration_preview", args=[key]) + (f"?pk={pk}" if pk else "")
        response = self.client.post(url, data)
        self.assertEqual(response.status_code, 200, response.content)
        return response.json()["narration"]

    def sale(self, **over):
        return {"date": "2026-05-04", "farm": self.w["farm"].pk, "customer": self.w["customer"].pk,
                f"qty_{self.m.pk}": "500", **over}

    def test_a_sale_names_its_lines_and_totals_them_before_it_is_saved(self):
        text = self.preview("egg_sale", self.sale(**{f"qty_{self.s.pk}": "100", f"rate_{self.s.pk}": "3.5"}))
        self.assertIn("Sold 600 eggs", text)
        self.assertIn(f"100 {self.s.code} @ 3.5", text)
        self.assertIn(f"500 {self.m.code} @ 5", text)                      # the rate master's rate
        self.assertIn("total 2,850.00", text)
        self.assertFalse(LayerEggSale.objects.exists())

    def test_tax_and_billed_freight_are_in_the_total(self):
        text = self.preview("egg_sale", self.sale(**{f"tax_{self.m.pk}": "10", "freight_type": "include_in_bill",
                                                     "freight_amount": "50"}))
        self.assertIn("total 2,800.00", text)

    def test_what_is_previewed_is_what_gets_saved(self):
        data = self.sale()
        previewed = self.preview("egg_sale", data)
        response = self.client.post(reverse("layer_egg_sale_add"), data)
        self.assertEqual(response.status_code, 302, getattr(response, "context", None))
        self.assertEqual(LayerEggSale.objects.get().narration, previewed)

    def test_a_sales_order(self):
        text = self.preview("sales_order", self.sale())
        self.assertIn("for 500 eggs", text)
        self.assertIn(f"500 {self.m.code} @ 5", text)
        self.assertFalse(LayerSalesOrder.objects.exists())

    def test_a_grading_a_transfer_and_a_return(self):
        text = self.preview("egg_grading", {"date": "2026-05-04", "farm": self.w["farm"].pk,
                                            "ungraded_used": "10", f"grade_{self.m.pk}": "9", "wastage": "1"})
        self.assertIn(f"9 {self.m.code}", text)
        from layer.tests.factories import make_world
        other = make_world()["farm"]
        text = self.preview("egg_transfer", {"date": "2026-05-04", "from_farm": self.w["farm"].pk,
                                             "to_farm": other.pk, f"qty_{self.m.pk}": "40", "ungraded_qty": "5"})
        self.assertIn("Moved 45 eggs", text)
        self.assertIn(f"40 {self.m.code}, 5 ungraded", text)
        self.assertFalse(LayerEggGrading.objects.filter(date=date(2026, 5, 4)).exists())
        self.assertFalse(LayerEggTransfer.objects.exists())

    def test_a_draft_stock_count_says_what_was_counted_not_that_nothing_differs(self):
        item = self.m.item
        data = {"date": "2026-05-04", "farm": self.w["farm"].pk, f"count_{item.pk}": "1490"}
        previewed = self.preview("stock_verification", data)
        self.assertIn("counted", previewed)
        self.assertIn("1,490.000", previewed)
        self.assertNotIn("no differences", previewed)
        self.assertEqual(self.client.post(reverse("layer_stock_verification_add"), data).status_code, 302)
        count = LayerStockVerification.objects.get()
        self.assertEqual(count.narration, previewed)
        from layer.tests.factories import post
        posted = post(count, self.w["admin"])
        posted.refresh_from_db()
        self.assertIn("-10.000", posted.narration)
        again = self.preview("stock_verification", {**data, f"count_{item.pk}": "1500"}, pk=posted.pk)
        self.assertIn("counted", again)                                    # a correction being typed

    def test_editing_previews_the_typed_lines_not_the_saved_ones(self):
        self.assertEqual(self.client.post(reverse("layer_egg_sale_add"), self.sale()).status_code, 302)
        saved = LayerEggSale.objects.get()
        text = self.preview("egg_sale", self.sale(**{f"qty_{self.m.pk}": "200"}), pk=saved.pk)
        self.assertIn("Sold 200 eggs", text)
        saved.refresh_from_db()
        self.assertEqual((saved.total_eggs, saved.lines.get().quantity), (500, 500))

    def test_the_preview_needs_the_documents_own_tab(self):
        group = Group.objects.create(name="Dashboard only")
        GroupTabPermission.objects.create(group=group, tab_code="layer_dashboard", can_view=True)
        self.client.force_login(plain_user("looker", [group]))
        response = self.client.post(reverse("layer_narration_preview", args=["egg_sale"]), self.sale())
        self.assertEqual(response.status_code, 403)
