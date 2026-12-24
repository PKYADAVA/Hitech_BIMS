"""Ready Bird Lifting on the website: the register, the page, the pink challan and the Bird Sale hand-off."""
import json
import uuid

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.test import TestCase
from django.urls import reverse

from broiler.models import BirdSale, LiftingChallan
from broiler import test_lifting as base
from broiler.test_lifting import CH, body
from user.models import GroupTabPermission


class LiftingWebTests(TestCase):
    def setUp(self):
        base.LiftingTests.setUp(self)            # farm, batch, customer, a superuser logged in
        self.make = lambda **kw: base.LiftingTests.make(self, **kw)
        self.weigh = lambda *a, **kw: base.LiftingTests.weigh(self, *a, **kw)
        self.ready = lambda **kw: base.LiftingTests.ready(self, **kw)
        self.act = lambda *a, **kw: base.LiftingTests.act(self, *a, **kw)

    def posted(self, rows=3):
        c = self.ready(birds_each=100, rows=rows)
        self.assertEqual(self.act(c, "post").status_code, 200)
        c.refresh_from_db()
        return c

    # -- pages ----------------------------------------------------------------------

    def test_the_register_lists_challans_and_filters_them(self):
        c = self.make(vehicle="UP45 AT 0563")
        r = self.client.get(reverse("ready_bird_lifting_list"))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, c.challan_no)
        none = self.client.get(reverse("ready_bird_lifting_list") + "?status=posted")
        self.assertNotContains(none, c.challan_no)
        found = self.client.get(reverse("ready_bird_lifting_list") + "?q=0563")
        self.assertContains(found, c.challan_no)

    def test_the_page_opens_new_and_for_an_existing_challan(self):
        self.assertEqual(self.client.get(reverse("ready_bird_lifting_add")).status_code, 200)
        c = self.make()
        r = self.client.get(reverse("ready_bird_lifting_detail", args=[c.id]))
        self.assertEqual(r.status_code, 200)
        self.assertContains(r, "Ready Bird Lifting")
        self.assertContains(r, "Yadav Farm")             # the masters ride along for the drop-downs
        self.assertContains(r, "Metro Poultry")

    def test_the_challan_prints_sixty_lines_and_continues_on_a_second_sheet(self):
        c = self.make()
        for n in range(1, 66):
            self.weigh(c, n, 20, "40.000")
        r = self.client.get(reverse("ready_bird_lifting_print", args=[c.id]))
        self.assertEqual(r.status_code, 200)
        self.assertEqual(r.content.decode().count('<div class="sheet">'), 2)
        self.assertContains(r, "PREVIEW")                 # a draft is marked, not passed off as final
        self.assertContains(r, "1300")                    # total birds
        self.assertContains(r, "2600.000")                # total weight

    def test_a_posted_challan_prints_without_the_preview_mark_and_with_its_balance(self):
        c = self.posted()
        r = self.client.get(reverse("ready_bird_lifting_print", args=[c.id]))
        self.assertNotContains(r, "PREVIEW")
        self.assertContains(r, c.challan_no)
        self.assertContains(r, str(c.birds_after))

    def test_the_phone_gets_the_same_pink_challan_without_the_print_bar(self):
        c = self.posted()
        web = self.client.get(reverse("ready_bird_lifting_print", args=[c.id]))
        phone = self.client.get(f"{CH}{c.id}/print-html/")
        self.assertEqual(phone.status_code, 200, phone.content)
        self.assertTrue(phone["Content-Type"].startswith("text/html"))
        self.assertContains(phone, "Ready Bird Delivery Challan")
        self.assertContains(phone, c.challan_no)
        self.assertContains(phone, str(c.birds_after))
        self.assertNotContains(phone, 'class="btn-print"')      # no Print/Close bar inside the app
        self.assertContains(web, 'class="btn-print"')            # the website keeps it
        # Everything else is the one template: the sheets are the same.
        sheet = lambda r: r.content.decode().split('<div class="sheet">', 1)[1].split("Printed ", 1)[0]
        self.assertEqual(sheet(phone), sheet(web))

    def test_the_phone_print_answers_whatever_the_app_says_it_accepts(self):
        c = self.posted()
        for accept in ("text/html", "application/json", "application/json, text/plain, */*", "*/*"):
            r = self.client.get(f"{CH}{c.id}/print-html/", HTTP_ACCEPT=accept)
            self.assertEqual(r.status_code, 200, accept)
            self.assertContains(r, "Ready Bird Delivery Challan")

    def test_a_draft_prints_to_the_phone_marked_as_a_preview(self):
        c = self.make()
        self.weigh(c, 1, 20, "40.000")
        self.assertContains(self.client.get(f"{CH}{c.id}/print-html/"), "PREVIEW")

    def test_a_cancelled_challan_has_nothing_to_print_on_the_phone_either(self):
        c = self.make()
        self.assertEqual(self.act(c, "cancel", reason="wrong farm").status_code, 200)
        self.assertEqual(self.client.get(f"{CH}{c.id}/print-html/").status_code, 404)

    def test_the_phone_print_needs_a_sign_in(self):
        c = self.make()
        self.client.logout()
        self.assertIn(self.client.get(f"{CH}{c.id}/print-html/").status_code, (401, 403))

    def test_nothing_opens_without_the_lifting_tab(self):
        user = get_user_model().objects.create_user("clerk", password="x")
        group = Group.objects.create(name="Clerks")
        user.groups.add(group)
        GroupTabPermission.objects.create(group=group, tab_code="bird_sale_list", can_view=True, can_add=True)
        c = self.make()
        self.client.force_login(user)
        for url in (reverse("ready_bird_lifting_list"), reverse("ready_bird_lifting_add"),
                    reverse("ready_bird_lifting_detail", args=[c.id]),
                    reverse("ready_bird_lifting_print", args=[c.id])):
            self.assertIn(self.client.get(url).status_code, (302, 403), url)

    # -- the Bird Sale hand-off ------------------------------------------------------

    def test_the_bird_sale_form_opens_with_the_posted_challan_in_it(self):
        c = self.posted()
        r = self.client.get(reverse("bird_sale_add") + "?challan=%d" % c.id)
        self.assertEqual(r.status_code, 200)
        prefill = json.loads(r.context["challan_json"])
        self.assertEqual(prefill["challan"], c.id)
        self.assertEqual(prefill["birds"], 300)
        self.assertEqual(prefill["farm"], self.farm.id)

    def test_an_unposted_or_invoiced_challan_does_not_prefill(self):
        draft = self.make()
        r = self.client.get(reverse("bird_sale_add") + "?challan=%d" % draft.id)
        self.assertEqual(json.loads(r.context["challan_json"]), None)

    def test_saving_the_sale_from_the_web_form_takes_over_the_birds_once(self):
        c = self.posted()
        row = {"date": self.today.isoformat(), "sale_type": "customer", "customer": self.customer.id,
               "farm": self.farm.id, "batch": self.batch.id, "birds": 300, "net_weight": "660.75",
               "rate": "100", "challan": c.id}
        r = self.client.post(reverse("bird_sale_api_list"), json.dumps({"rows": [row]}),
                             content_type="application/json")
        self.assertEqual(r.status_code, 201, r.content)
        c.refresh_from_db()
        self.assertIsNotNone(c.bird_sale_id)
        self.assertEqual(BirdSale.objects.count(), 1)
        # Counted once: the sale carries them now, the challan no longer does.
        stock = body(self.client.get(f"{CH}stock/?farm={self.farm.id}"))
        self.assertEqual(stock["available_birds"], 700)
        # A second sale from the same challan is refused and saves nothing.
        again = self.client.post(reverse("bird_sale_api_list"), json.dumps({"rows": [row]}),
                                 content_type="application/json")
        self.assertGreaterEqual(again.status_code, 400)
        self.assertEqual(BirdSale.objects.count(), 1)

    def test_a_sale_for_another_farms_challan_is_refused(self):
        c = self.posted()
        other = LiftingChallan.objects.get(pk=c.pk)
        row = {"date": self.today.isoformat(), "sale_type": "customer", "customer": self.customer.id,
               "farm": self.farm.id, "batch": self.batch.id, "birds": 300, "net_weight": "660.75",
               "rate": "100", "challan": other.id + 999}
        r = self.client.post(reverse("bird_sale_api_list"), json.dumps({"rows": [row]}),
                             content_type="application/json")
        self.assertGreaterEqual(r.status_code, 400)
        self.assertEqual(BirdSale.objects.count(), 0)

    # -- web-only fields ---------------------------------------------------------------

    def test_signatures_on_paper_count_and_a_timing_correction_is_logged(self):
        c = self.make()
        self.weigh(c, 1, 100, "220.000")
        self.client.patch(f"{CH}{c.id}/", {"lift_start": "2026-12-20T10:00:00+05:30"}, content_type="application/json")
        self.client.patch(f"{CH}{c.id}/", {"lift_start": "2026-12-20T10:30:00+05:30"}, content_type="application/json")
        self.assertTrue(c.logs.filter(action="timing").exists())
        r = self.client.patch(f"{CH}{c.id}/", {"checklist": base.TICKED, "paper_signatures": ["supervisor", "bogus"]},
                              content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)
        c.refresh_from_db()
        self.assertEqual(c.paper_signatures, ["supervisor"])
        self.assertEqual(self.act(c, "post").status_code, 200)   # paper signature stands in for a drawn one

    def test_a_correction_through_the_bulk_sync_is_logged_row_by_row(self):
        c = self.posted(rows=2)
        self.act(c, "reopen", reason="fix a weight")
        rows = [{"client_uuid": str(w.client_uuid), "serial": w.serial, "birds": w.birds,
                 "weight": str(w.weight)} for w in c.weighments.order_by("serial")]
        known = [r["client_uuid"] for r in rows]
        rows[1]["weight"] = "219.000"
        r = self.client.post(f"{CH}{c.id}/sync-weighments/", {"replace": True, "known_uuids": known, "weighments": rows},
                             content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)
        edit = c.logs.get(action="row_edit")
        self.assertIn("220.250", edit.detail)
        self.assertIn("219.000", edit.detail)
        r = self.client.post(f"{CH}{c.id}/sync-weighments/", {"replace": True, "known_uuids": known, "weighments": rows[:1]},
                             content_type="application/json")
        self.assertTrue(c.logs.filter(action="row_delete").exists())
