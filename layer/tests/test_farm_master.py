"""The Farm Master: register, detail, form, photos, documents - and the figures behind them.

Unit -> Farm -> Shed -> Flock. The farm stores only what is true of the place; every number shown about
it (sheds, capacity, live birds, active flocks) is worked out from the sheds and the bird ledger, so these
tests hold the figures to that ledger and check the page never writes to it.
"""
import io
import shutil
import tempfile
from datetime import date, timedelta
from decimal import Decimal

from django.contrib.auth.models import Group
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import connection
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from PIL import Image

from inventory.models import StockIssue, StockReceive
from layer.forms import LayerFarmDocumentForm, LayerFarmForm, LayerFarmPhotoForm
from layer.models import (LayerBirdLedger, LayerBranchAccess, LayerDailyRecord, LayerFarm, LayerFarmDocument,
                          LayerFarmPhoto, LayerFlock, LayerShed)
from layer.tests.factories import (housed_world, make_branch, make_placement, make_receipt, make_world,
                                   plain_user, post)
from layer.views_farm import farm_queryset
from user.models import GroupTabPermission

TMP_MEDIA = tempfile.mkdtemp(prefix="layer_farm_media_")


def tearDownModule():
    shutil.rmtree(TMP_MEDIA, ignore_errors=True)


def png(name="farm.png", size=(40, 30)):
    buf = io.BytesIO()
    Image.new("RGB", size, (30, 120, 60)).save(buf, "PNG")
    return SimpleUploadedFile(name, buf.getvalue(), content_type="image/png")


def pdf(name="lease.pdf", body=b"%PDF-1.4 test"):
    return SimpleUploadedFile(name, body, content_type="application/pdf")


def farm_body(unit, **over):
    body = {"name": "Riverside Layer Farm", "branch": unit.pk, "farm_type": "leased", "category": "laying",
            "address": "Plot 4, Kusmhi road", "state": "Uttar Pradesh", "district": "Gorakhpur",
            "latitude": "26.760600", "longitude": "83.373200", "total_area_acres": "3.50",
            "water_source": "borewell", "electricity_details": "Grid 40 kVA", "biosecurity_class": "high",
            "remarks": "", "is_active": "on"}
    body.update(over)
    return body


@override_settings(MEDIA_ROOT=TMP_MEDIA)
class FarmBase(TestCase):
    def setUp(self):
        self.w = housed_world()
        self.admin, self.farm = self.w["admin"], self.w["farm"]
        self.client.force_login(self.admin)

    def user_with(self, name, **rights):
        group = Group.objects.create(name=f"{name} group")
        GroupTabPermission.objects.create(group=group, tab_code="layer_farm_list", **rights)
        user = plain_user(name, [group])
        return user, group


# ==========================================================================
# the figures
# ==========================================================================
class FarmFigureTests(FarmBase):
    def figures(self, farm=None):
        row = farm_queryset(self.admin).get(pk=(farm or self.farm).pk)
        return row.shed_count, row.total_capacity, row.live_birds, row.active_flocks

    def test_every_figure_is_worked_out_not_stored(self):
        for stored in ("shed_count", "total_capacity", "live_birds", "active_flocks", "capacity"):
            self.assertNotIn(stored, [f.name for f in LayerFarm._meta.fields])
        sheds, capacity, birds, flocks = self.figures()
        self.assertEqual((sheds, capacity, birds, flocks), (2, 16000, 6000, 1))

    def test_live_birds_are_the_ledger_summed_over_the_farms_sheds(self):
        ledger = sum(LayerBirdLedger.objects.filter(shed__farm=self.farm).values_list("quantity", flat=True))
        self.assertEqual(self.figures()[2], ledger)
        self.assertEqual(self.figures()[2], self.w["flock"].live_birds())

    def test_a_posted_mortality_reaches_the_farm_without_anyone_updating_a_number(self):
        post(LayerDailyRecord.objects.create(date=date(2026, 3, 10), flock=self.w["flock"], shed=self.w["shed_a"],
                                             mortality=25, culls=5), self.admin)
        self.assertEqual(self.figures()[2], 5970)

    def test_a_second_flock_does_not_multiply_the_capacity_or_the_shed_count(self):
        second = LayerFlock.objects.create(name="F-second", farm=self.farm, breed=self.w["breed"])
        w2 = dict(self.w, flock=second)
        receipt = post(make_receipt(w2, qty=2000, free=0, dead=0, on=date(2026, 3, 3)), self.admin)
        post(make_placement(w2, receipt, self.w["shed_b"], 2000, on=date(2026, 3, 4)), self.admin)
        sheds, capacity, birds, flocks = self.figures()
        self.assertEqual((sheds, capacity, birds, flocks), (2, 16000, 8000, 2))

    def test_the_detail_page_adds_up_to_the_register(self):
        resp = self.client.get(reverse("layer_farm_detail", args=[self.farm.pk]))
        self.assertEqual(sum(r["live"] for r in resp.context["sheds"]), self.figures()[2])
        self.assertEqual(sum(r["live"] for r in resp.context["flocks"]), self.figures()[2])

    def test_capacity_used_is_a_share_of_the_summed_shed_capacity(self):
        resp = self.client.get(reverse("layer_farm_detail", args=[self.farm.pk]))
        self.assertEqual(resp.context["utilisation"], round(6000 * 100 / 16000))

    def test_a_farm_with_no_shed_has_zero_everything(self):
        empty = LayerFarm.objects.create(name="Empty Farm", branch=self.w["branch"])
        self.assertEqual(self.figures(empty), (0, 0, 0, 0))
        self.assertEqual(self.client.get(reverse("layer_farm_detail", args=[empty.pk])).status_code, 200)

    def test_figures_only_count_this_farms_own_sheds(self):
        other = make_world(branch=self.w["branch"])
        self.assertEqual(self.figures(), (2, 16000, 6000, 1))
        self.assertEqual(self.figures(other["farm"])[2], 0)


# ==========================================================================
# the register
# ==========================================================================
class FarmRegisterTests(FarmBase):
    def setUp(self):
        super().setUp()
        self.other_unit = make_branch("Gorakhpur Unit")
        self.leased = LayerFarm.objects.create(
            name="Leafy Leased Farm", branch=self.other_unit, farm_type="leased", district="Gorakhpur",
            manager=None, is_active=False)

    def rows(self, query=""):
        resp = self.client.get(reverse("layer_farm_list") + query)
        self.assertEqual(resp.status_code, 200)
        return [r.name for r in resp.context["rows"]]

    def test_the_register_lists_every_farm_with_its_figures(self):
        self.assertCountEqual(self.rows(), [self.farm.name, "Leafy Leased Farm"])
        resp = self.client.get(reverse("layer_farm_list"))
        row = next(r for r in resp.context["rows"] if r.pk == self.farm.pk)
        self.assertEqual((row.shed_count, row.total_capacity, row.live_birds, row.active_flocks), (2, 16000, 6000, 1))

    def test_search_covers_code_name_unit_and_place(self):
        self.assertEqual(self.rows("?q=leafy"), ["Leafy Leased Farm"])
        self.assertEqual(self.rows(f"?q={self.farm.code}"), [self.farm.name])
        self.assertEqual(self.rows("?q=gorakhpur"), ["Leafy Leased Farm"])           # unit name and district

    def test_each_filter_narrows(self):
        self.assertEqual(self.rows(f"?unit={self.other_unit.pk}"), ["Leafy Leased Farm"])
        self.assertEqual(self.rows("?farm_type=leased"), ["Leafy Leased Farm"])
        self.assertEqual(self.rows("?status=inactive"), ["Leafy Leased Farm"])
        self.assertEqual(self.rows("?status=active"), [self.farm.name])
        from hr.models import Employee
        manager = Employee.objects.create(full_name="Farm Boss")
        LayerFarm.objects.filter(pk=self.farm.pk).update(manager=manager)
        self.assertEqual(self.rows(f"?manager={manager.pk}"), [self.farm.name])

    def test_a_filter_with_a_nonsense_value_is_ignored_not_an_error(self):
        self.assertCountEqual(self.rows("?farm_type=zzz&unit=abc&status=maybe&manager=x"),
                              [self.farm.name, "Leafy Leased Farm"])

    def test_the_headline_figures_are_for_everything_not_the_filtered_rows(self):
        resp = self.client.get(reverse("layer_farm_list") + "?farm_type=leased")
        k = resp.context["kpis"]
        self.assertEqual((k["farms"], k["active"], k["sheds"], k["capacity"], k["birds"], k["flocks"]),
                         (2, 1, 2, 16000, 6000, 1))
        self.assertEqual(k["utilisation"], round(6000 * 100 / 16000))

    def test_every_farm_is_sent_together_for_the_table_to_page(self):
        for i in range(30):
            LayerFarm.objects.create(name=f"Bulk {i:02d}", branch=self.w["branch"])
        resp = self.client.get(reverse("layer_farm_list"))
        self.assertEqual(len(resp.context["rows"]), 32)
        self.assertEqual(resp.context["more"], 0)
        self.assertContains(resp, "layer-register")
        # an old ?page= link still opens the whole register
        self.assertEqual(len(self.client.get(reverse("layer_farm_list") + "?page=2").context["rows"]), 32)

    def test_the_page_has_breadcrumbs_cards_filters_and_the_quick_add_drawer(self):
        html = self.client.get(reverse("layer_farm_list")).content.decode()
        for needle in ("ds-breadcrumb", "lm-kpi", 'name="unit"', 'name="farm_type"', 'name="manager"', 'name="status"',
                       'id="farmDrawer"', "Add farm"):
            self.assertIn(needle, html)

    def test_a_user_limited_to_one_unit_sees_only_its_farms(self):
        user, group = self.user_with("scoped", can_view=True, can_edit=True)
        LayerBranchAccess.objects.create(group=group).branches.add(self.other_unit)
        self.client.force_login(user)
        self.assertEqual(self.rows(), ["Leafy Leased Farm"])
        self.assertEqual(self.client.get(reverse("layer_farm_detail", args=[self.farm.pk])).status_code, 404)
        self.assertEqual(self.client.get(reverse("layer_farm_edit", args=[self.farm.pk])).status_code, 404)

    def test_a_view_only_user_gets_no_add_edit_or_delete(self):
        user, _ = self.user_with("viewer", can_view=True)
        self.client.force_login(user)
        html = self.client.get(reverse("layer_farm_list")).content.decode()
        for hidden in ("Add farm", "Quick add", 'title="Edit"', 'title="Delete"', "Deactivate",
                       'title="Upload attachment"'):
            self.assertNotIn(hidden, html)
        self.assertEqual(self.client.post(reverse("layer_farm_add"), farm_body(self.w["branch"])).status_code, 403)
        self.assertEqual(self.client.post(reverse("layer_farm_delete", args=[self.leased.pk])).status_code, 403)
        self.assertTrue(LayerFarm.objects.filter(pk=self.leased.pk).exists())

    def test_the_existing_tab_rights_decide_each_button(self):
        user, _ = self.user_with("editor", can_view=True, can_edit=True)
        self.client.force_login(user)
        html = self.client.get(reverse("layer_farm_list")).content.decode()
        self.assertIn('title="Edit"', html)
        self.assertNotIn('title="Delete"', html)


# ==========================================================================
# the form
# ==========================================================================
class FarmFormTests(FarmBase):
    def create(self, **over):
        return self.client.post(reverse("layer_farm_add"), farm_body(self.w["branch"], **over))

    def test_a_farm_is_created_with_every_detail_an_auto_code_and_an_audit_stamp(self):
        resp = self.create()
        farm = LayerFarm.objects.get(name="Riverside Layer Farm")
        self.assertRedirects(resp, reverse("layer_farm_detail", args=[farm.pk]))
        self.assertTrue(farm.code.startswith("LF-"))
        self.assertEqual((farm.farm_type, farm.category, farm.state, farm.district, farm.biosecurity_class),
                         ("leased", "laying", "Uttar Pradesh", "Gorakhpur", "high"))
        self.assertEqual((farm.latitude, farm.longitude, farm.total_area_acres), (26.7606, 83.3732, Decimal("3.50")))
        self.assertEqual((farm.created_by, farm.modified_by), (self.admin, self.admin))

    def test_editing_keeps_who_created_it_and_records_who_changed_it(self):
        self.create()
        farm = LayerFarm.objects.get(name="Riverside Layer Farm")
        other = self.w["admin"].__class__.objects.create_superuser("second", "s@example.com", "pw")
        self.client.force_login(other)
        self.client.post(reverse("layer_farm_edit", args=[farm.pk]), farm_body(self.w["branch"], district="Basti"))
        farm.refresh_from_db()
        self.assertEqual((farm.district, farm.created_by, farm.modified_by), ("Basti", self.admin, other))

    def test_a_name_is_required_and_unique(self):
        self.assertEqual(self.create(name="").status_code, 200)
        self.assertEqual(self.create(name=self.farm.name).status_code, 200)
        self.assertEqual(LayerFarm.objects.filter(name=self.farm.name).count(), 1)

    def test_a_pin_needs_both_coordinates(self):
        resp = self.create(latitude="26.5", longitude="")
        self.assertContains(resp, "Give both latitude and longitude")
        self.assertFalse(LayerFarm.objects.filter(name="Riverside Layer Farm").exists())
        self.assertEqual(self.create(latitude="", longitude="").status_code, 302)

    def test_coordinates_and_area_are_range_checked(self):
        self.assertEqual(self.create(latitude="95", longitude="83").status_code, 200)
        self.assertEqual(self.create(latitude="26", longitude="190").status_code, 200)
        self.assertEqual(self.create(total_area_acres="-1").status_code, 200)

    def test_a_choice_left_blank_keeps_the_default(self):
        form = LayerFarmForm(farm_body(self.w["branch"], farm_type="", category="", biosecurity_class=""), user=self.admin)
        self.assertTrue(form.is_valid(), form.errors)
        farm = form.save()
        self.assertEqual((farm.farm_type, farm.category, farm.biosecurity_class), ("own", "mixed", "medium"))

    def test_editing_with_a_blank_choice_keeps_what_the_farm_had(self):
        LayerFarm.objects.filter(pk=self.farm.pk).update(farm_type="contract")
        self.farm.refresh_from_db()
        form = LayerFarmForm(farm_body(self.w["branch"], name=self.farm.name, farm_type=""), instance=self.farm, user=self.admin)
        self.assertTrue(form.is_valid(), form.errors)
        self.assertEqual(form.save().farm_type, "contract")

    def test_only_units_the_user_may_see_are_offered(self):
        other = make_branch("Hidden Unit")
        user, group = self.user_with("scoped", can_view=True, can_add=True)
        LayerBranchAccess.objects.create(group=group).branches.add(self.w["branch"])
        self.client.force_login(user)
        self.assertEqual(self.create(branch=other.pk).status_code, 200)
        self.assertFalse(LayerFarm.objects.filter(name="Riverside Layer Farm").exists())

    def test_the_quick_add_drawer_creates_a_farm_from_the_essentials(self):
        resp = self.client.post(reverse("layer_farm_add"), {
            "name": "Quick Farm", "branch": self.w["branch"].pk, "farm_type": "own", "category": "rearing",
            "state": "Bihar", "district": "Patna", "manager": "", "is_active": "on"})
        farm = LayerFarm.objects.get(name="Quick Farm")
        self.assertRedirects(resp, reverse("layer_farm_detail", args=[farm.pk]))
        self.assertEqual((farm.category, farm.state, farm.latitude), ("rearing", "Bihar", None))

    def test_an_old_style_post_without_any_new_field_still_works(self):
        resp = self.client.post(reverse("layer_farm_add"), {"name": "Plain Farm", "branch": self.w["branch"].pk})
        self.assertEqual(resp.status_code, 302)
        farm = LayerFarm.objects.get(name="Plain Farm")
        self.assertEqual((farm.farm_type, farm.category, farm.biosecurity_class), ("own", "mixed", "medium"))

    def test_the_form_page_has_its_sections_and_a_map(self):
        html = self.client.get(reverse("layer_farm_add")).content.decode()
        for needle in ("Basic details", "Location", "People", "Infrastructure and stores", "Status and remarks",
                       'id="farm-map"', "Use my location", "leaflet"):
            self.assertIn(needle, html)

    def test_the_edit_form_places_the_existing_pin(self):
        html = self.client.get(reverse("layer_farm_edit", args=[self.farm.pk])).content.decode()
        self.assertIn('name="latitude"', html)
        self.assertIn("Basic details", html)


# ==========================================================================
# photos and documents
# ==========================================================================
class FarmFilesTests(FarmBase):
    def photo_url(self, farm=None):
        return reverse("layer_farm_photo_add", args=[(farm or self.farm).pk])

    def doc_url(self, farm=None):
        return reverse("layer_farm_document_add", args=[(farm or self.farm).pk])

    def test_several_photos_can_be_added_at_once_with_a_caption(self):
        self.client.post(self.photo_url(), {"images": [png("a.png"), png("b.png")], "caption": "Main gate"})
        photos = LayerFarmPhoto.objects.filter(farm=self.farm)
        self.assertEqual(photos.count(), 2)
        self.assertEqual(set(photos.values_list("caption", flat=True)), {"Main gate"})
        self.assertEqual(photos.first().uploaded_by, self.admin)

    def test_something_that_is_not_a_picture_is_refused(self):
        resp = self.client.post(self.photo_url(), {"images": SimpleUploadedFile("x.png", b"not an image", "image/png")},
                                follow=True)
        self.assertFalse(LayerFarmPhoto.objects.exists())
        self.assertContains(resp, "x.png")

    def test_an_oversized_photo_is_refused(self):
        original = LayerFarmPhotoForm.MAX_BYTES
        LayerFarmPhotoForm.MAX_BYTES = 10
        try:
            self.client.post(self.photo_url(), {"images": png()})
        finally:
            LayerFarmPhotoForm.MAX_BYTES = original
        self.assertFalse(LayerFarmPhoto.objects.exists())

    def test_posting_no_file_adds_nothing(self):
        self.client.post(self.photo_url(), {"caption": "x"})
        self.assertFalse(LayerFarmPhoto.objects.exists())

    def test_a_photo_can_be_removed_and_its_file_goes_with_it(self):
        self.client.post(self.photo_url(), {"images": png()})
        photo = LayerFarmPhoto.objects.get()
        path = photo.image.path
        self.client.post(reverse("layer_farm_photo_delete", args=[self.farm.pk, photo.pk]))
        self.assertFalse(LayerFarmPhoto.objects.exists())
        import os
        self.assertFalse(os.path.exists(path))

    def test_a_photo_cannot_be_removed_through_another_farm(self):
        self.client.post(self.photo_url(), {"images": png()})
        photo = LayerFarmPhoto.objects.get()
        other = make_world()["farm"]
        resp = self.client.post(reverse("layer_farm_photo_delete", args=[other.pk, photo.pk]))
        self.assertEqual(resp.status_code, 404)
        self.assertTrue(LayerFarmPhoto.objects.exists())

    def test_a_document_is_stored_with_its_type_title_and_expiry(self):
        self.client.post(self.doc_url(), {"doc_type": "lease", "title": "Lease 2026", "file": pdf(),
                                          "valid_until": str(date.today() + timedelta(days=200))})
        doc = LayerFarmDocument.objects.get()
        self.assertEqual((doc.farm, doc.doc_type, doc.title, doc.uploaded_by), (self.farm, "lease", "Lease 2026", self.admin))
        self.assertFalse(doc.expired)

    def test_an_expired_document_is_flagged(self):
        self.client.post(self.doc_url(), {"doc_type": "licence", "title": "Old", "file": pdf(),
                                          "valid_until": str(date.today() - timedelta(days=1))})
        self.assertTrue(LayerFarmDocument.objects.get().expired)
        self.assertContains(self.client.get(reverse("layer_farm_detail", args=[self.farm.pk])), "Expired")

    def test_only_document_file_types_are_accepted(self):
        for name in ("run.exe", "page.html", "script.js"):
            self.client.post(self.doc_url(), {"doc_type": "other", "title": name, "file": pdf(name)})
        self.assertFalse(LayerFarmDocument.objects.exists())
        for name in ("a.pdf", "b.jpg", "c.docx", "d.xlsx"):
            self.client.post(self.doc_url(), {"doc_type": "other", "title": name, "file": pdf(name)})
        self.assertEqual(LayerFarmDocument.objects.count(), 4)

    def test_an_oversized_document_is_refused(self):
        original = LayerFarmDocumentForm.MAX_BYTES
        LayerFarmDocumentForm.MAX_BYTES = 5
        try:
            self.client.post(self.doc_url(), {"doc_type": "other", "title": "Big", "file": pdf()})
        finally:
            LayerFarmDocumentForm.MAX_BYTES = original
        self.assertFalse(LayerFarmDocument.objects.exists())

    def test_a_document_downloads_to_someone_who_may_see_the_farm(self):
        self.client.post(self.doc_url(), {"doc_type": "lease", "title": "Lease", "file": pdf(body=b"%PDF-secret")})
        doc = LayerFarmDocument.objects.get()
        resp = self.client.get(reverse("layer_farm_document_download", args=[self.farm.pk, doc.pk]))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(b"".join(resp.streaming_content), b"%PDF-secret")
        self.assertIn("attachment", resp["Content-Disposition"])

    def test_a_document_is_not_handed_to_a_user_who_cannot_see_the_farm(self):
        self.client.post(self.doc_url(), {"doc_type": "lease", "title": "Lease", "file": pdf()})
        doc = LayerFarmDocument.objects.get()
        user, group = self.user_with("outsider", can_view=True)
        LayerBranchAccess.objects.create(group=group).branches.add(make_branch("Elsewhere"))
        self.client.force_login(user)
        self.assertEqual(self.client.get(reverse("layer_farm_document_download", args=[self.farm.pk, doc.pk])).status_code, 404)
        self.client.logout()
        self.assertEqual(self.client.get(reverse("layer_farm_document_download", args=[self.farm.pk, doc.pk])).status_code, 302)

    def test_a_missing_file_is_a_clean_404_not_an_error(self):
        self.client.post(self.doc_url(), {"doc_type": "lease", "title": "Lease", "file": pdf()})
        doc = LayerFarmDocument.objects.get()
        import os
        os.remove(doc.file.path)
        self.assertEqual(self.client.get(reverse("layer_farm_document_download", args=[self.farm.pk, doc.pk])).status_code, 404)

    def test_files_need_the_edit_right_but_a_viewer_may_download(self):
        self.client.post(self.doc_url(), {"doc_type": "lease", "title": "Lease", "file": pdf()})
        doc = LayerFarmDocument.objects.get()
        viewer, _ = self.user_with("viewer", can_view=True)
        self.client.force_login(viewer)
        self.assertEqual(self.client.post(self.photo_url(), {"images": png()}).status_code, 403)
        self.assertEqual(self.client.post(self.doc_url(), {"doc_type": "other", "title": "x", "file": pdf()}).status_code, 403)
        self.assertEqual(self.client.post(reverse("layer_farm_document_delete", args=[self.farm.pk, doc.pk])).status_code, 403)
        self.assertEqual(self.client.get(reverse("layer_farm_document_download", args=[self.farm.pk, doc.pk])).status_code, 200)
        self.assertEqual(LayerFarmPhoto.objects.count(), 0)
        self.assertEqual(LayerFarmDocument.objects.count(), 1)

    def test_documents_use_the_private_storage_and_photos_the_public_one(self):
        from Hitech_BIMS.storage_backends import private_media_storage
        self.assertIs(LayerFarmDocument._meta.get_field("file")._storage_callable, private_media_storage)
        self.assertFalse(hasattr(LayerFarmPhoto._meta.get_field("image"), "_storage_callable"))


# ==========================================================================
# deleting, and what a farm page never touches
# ==========================================================================
class FarmDeleteAndSideEffectTests(FarmBase):
    def test_a_farm_with_sheds_cannot_be_deleted(self):
        resp = self.client.post(reverse("layer_farm_delete", args=[self.farm.pk]), follow=True)
        self.assertTrue(LayerFarm.objects.filter(pk=self.farm.pk).exists())
        self.assertContains(resp, "cannot be deleted")

    def test_an_empty_farm_can_be_deleted_with_its_photos_and_documents(self):
        empty = LayerFarm.objects.create(name="Empty Farm", branch=self.w["branch"])
        self.client.post(reverse("layer_farm_photo_add", args=[empty.pk]), {"images": png()})
        self.client.post(reverse("layer_farm_document_add", args=[empty.pk]),
                         {"doc_type": "other", "title": "x", "file": pdf()})
        self.client.post(reverse("layer_farm_delete", args=[empty.pk]))
        self.assertFalse(LayerFarm.objects.filter(pk=empty.pk).exists())
        self.assertEqual((LayerFarmPhoto.objects.count(), LayerFarmDocument.objects.count()), (0, 0))

    def test_deactivating_a_farm_keeps_it_and_all_its_history(self):
        self.client.post(reverse("layer_farm_toggle_active", args=[self.farm.pk]))
        self.farm.refresh_from_db()
        self.assertFalse(self.farm.is_active)
        self.assertEqual(self.w["flock"].live_birds(), 6000)

    def test_nothing_on_the_farm_pages_writes_to_the_bird_ledger_or_to_stock(self):
        before = (LayerBirdLedger.objects.count(), StockIssue.objects.count(), StockReceive.objects.count(),
                  self.w["flock"].live_birds())
        self.client.post(reverse("layer_farm_add"), farm_body(self.w["branch"]))
        self.client.post(reverse("layer_farm_edit", args=[self.farm.pk]),
                         farm_body(self.w["branch"], name=self.farm.name, district="Basti"))
        self.client.post(reverse("layer_farm_photo_add", args=[self.farm.pk]), {"images": png()})
        self.client.post(reverse("layer_farm_document_add", args=[self.farm.pk]),
                         {"doc_type": "other", "title": "x", "file": pdf()})
        self.client.post(reverse("layer_farm_toggle_active", args=[self.farm.pk]))
        for name in ("layer_farm_list", "layer_farm_detail", "layer_farm_edit"):
            args = [self.farm.pk] if name != "layer_farm_list" else []
            self.client.get(reverse(name, args=args))
        after = (LayerBirdLedger.objects.count(), StockIssue.objects.count(), StockReceive.objects.count(),
                 self.w["flock"].live_birds())
        self.assertEqual(before, after)

    def test_placing_birds_still_checks_the_shed_capacity(self):
        """The capacity rule lives with the placement, untouched by the Farm Master."""
        from django.core.exceptions import ValidationError
        tight = LayerShed.objects.create(farm=self.farm, name="Tight", capacity=100)
        receipt = post(make_receipt(self.w, qty=500, free=0, dead=0, on=date(2026, 3, 5)), self.admin)
        placement = make_placement(self.w, receipt, tight, 300, on=date(2026, 3, 6))
        with self.assertRaises(ValidationError):
            from layer import workflow
            workflow.transition(placement, "submit", self.admin)
            workflow.transition(placement, "post", self.admin)
        self.assertEqual(LayerBirdLedger.objects.filter(shed=tight).count(), 0)


# ==========================================================================
# the phone API and the demo data
# ==========================================================================
class FarmApiAndSeedTests(FarmBase):
    def test_the_phone_gets_the_new_farm_fields_from_the_server_without_an_app_change(self):
        manifest = self.client.get("/api/v1/layer/manifest").json()["data"]
        farm = next(i for s in manifest["sections"] for i in s["items"] if i["key"] == "farm")
        fields = {f["name"]: f for f in farm["fields"]}
        for name in ("farm_type", "category", "state", "district", "manager", "total_area_acres", "water_source",
                     "electricity_details", "biosecurity_class", "remarks", "latitude", "longitude"):
            self.assertIn(name, fields)
        self.assertEqual({o["value"] for o in fields["farm_type"]["options"]}, {"own", "leased", "contract"})

    def test_a_farm_can_be_created_from_the_phone_with_the_new_fields(self):
        resp = self.client.post("/api/v1/layer/masters/farm/", farm_body(self.w["branch"], name="Phone Farm"),
                                content_type="application/json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(LayerFarm.objects.get(name="Phone Farm").district, "Gorakhpur")

    def test_an_older_phone_sending_only_the_old_fields_still_works(self):
        resp = self.client.post("/api/v1/layer/masters/farm/", {"name": "Old Phone Farm", "branch": self.w["branch"].pk},
                                content_type="application/json")
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertEqual(LayerFarm.objects.get(name="Old Phone Farm").farm_type, "own")

    def test_the_demo_details_fill_only_what_is_blank_and_never_overwrite(self):
        from layer.management.commands.seed_layer_demo import Command
        sunrise = LayerFarm.objects.create(name="Sunrise Layer Farm", branch=self.w["branch"])
        green = LayerFarm.objects.create(name="Green Valley Layer Farm", branch=self.w["branch"], district="Typed By A Person")
        cmd = Command()
        cmd.stdout = io.StringIO()
        masters = {"supervisor": None}
        cmd._farm_details(self.admin, masters)
        sunrise.refresh_from_db(), green.refresh_from_db()
        self.assertEqual((sunrise.state, sunrise.district, sunrise.farm_type), ("Uttar Pradesh", "Ambedkar Nagar", "own"))
        self.assertEqual(green.district, "Typed By A Person")                     # not overwritten
        self.assertEqual(green.state, "Uttar Pradesh")                            # blank, so filled
        again = LayerFarm.objects.get(pk=sunrise.pk).modified_by
        cmd._farm_details(self.admin, masters)
        self.assertEqual(LayerFarm.objects.get(pk=sunrise.pk).modified_by, again)


# ==========================================================================
# the migration
# ==========================================================================
class FarmMasterMigrationTests(TransactionTestCase):
    """0017 only adds: farms that exist keep everything and take the defaults, and it reverses cleanly."""

    before = [("layer", "0016_layer_summary")]
    after = [("layer", "0017_farm_master")]

    def _migrate(self, targets):
        executor = MigrationExecutor(connection)
        executor.migrate(targets)
        return executor.loader.project_state(targets).apps

    def tearDown(self):
        executor = MigrationExecutor(connection)
        executor.migrate(executor.loader.graph.leaf_nodes())

    def test_existing_farms_survive_and_take_the_defaults(self):
        old = self._migrate(self.before)
        Branch, Farm = old.get_model("layer", "LayerBranch"), old.get_model("layer", "LayerFarm")
        unit = Branch.objects.create(name="Old Unit", code="LBR-9001")
        farm = Farm.objects.create(name="Old Farm", code="LF-9001", branch=unit, address="Somewhere", latitude=26.5,
                                   longitude=82.5)
        new = self._migrate(self.after)
        Farm = new.get_model("layer", "LayerFarm")
        row = Farm.objects.get(pk=farm.pk)
        self.assertEqual((row.name, row.address, row.latitude, row.longitude), ("Old Farm", "Somewhere", 26.5, 82.5))
        self.assertEqual((row.farm_type, row.category, row.biosecurity_class), ("own", "mixed", "medium"))
        self.assertEqual((row.state, row.district, row.manager_id, row.total_area_acres), ("", "", None, None))
        self.assertTrue(new.get_model("layer", "LayerFarmPhoto").objects.count() == 0)

    def test_it_reverses_cleanly(self):
        self._migrate(self.after)
        old = self._migrate(self.before)
        with self.assertRaises(LookupError):
            old.get_model("layer", "LayerFarmPhoto")
        self.assertEqual(old.get_model("layer", "LayerFarm").objects.count(), 0)

    def test_the_models_and_migrations_agree(self):
        call_command("makemigrations", "--check", "--dry-run", verbosity=0)
