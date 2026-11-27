"""Attachments on Layer records, working as on the other modules' registers - with the rights, the unit limits
and the file checks that go with them. Attaching a file is never a change to the entry's figures."""
import io
import shutil
import tempfile
from datetime import date

from django.contrib.auth.models import Group
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import connection
from django.test import TestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from PIL import Image

from layer import attachments as svc
from layer import views, workflow
from layer.models import (LayerAttachment, LayerBirdLedger, LayerBranchAccess, LayerDailyRecord, LayerDocumentLog,
                          LayerFarmDocument, LayerFarmPhoto, LayerWorkflowPermission)
from layer.registry import ATTACHMENT_DOCS
from layer.tests.factories import housed_world, make_branch, plain_user, post
from user.access import resolve_action
from user.models import GroupTabPermission

TMP_MEDIA = tempfile.mkdtemp(prefix="layer_attach_media_")
TAB = "layer_daily_record_list"


def tearDownModule():
    shutil.rmtree(TMP_MEDIA, ignore_errors=True)


def png(name="slip.png"):
    buf = io.BytesIO()
    Image.new("RGB", (40, 30), (30, 120, 60)).save(buf, "PNG")
    return SimpleUploadedFile(name, buf.getvalue(), content_type="image/png")


def pdf(name="report.pdf", body=b"%PDF-1.4 test"):
    return SimpleUploadedFile(name, body, content_type="application/pdf")


@override_settings(MEDIA_ROOT=TMP_MEDIA)
class AttachBase(TestCase):
    def setUp(self):
        self.w = housed_world()
        self.admin = self.w["admin"]
        self.client.force_login(self.admin)
        self.doc = LayerDailyRecord.objects.create(date=date(2026, 3, 10), flock=self.w["flock"],
                                                   shed=self.w["shed_a"], mortality=5, culls=0)

    def url(self, doc=None):
        return reverse("layer_daily_record_attachments", args=[(doc or self.doc).pk])

    def upload(self, *files, doc=None, **data):
        return self.client.post(self.url(doc), {"files": list(files), **data})

    def user_with(self, name, tab=TAB, **rights):
        group = Group.objects.create(name=f"{name} group")
        GroupTabPermission.objects.create(group=group, tab_code=tab, **rights)
        return plain_user(name, [group]), group


# ==========================================================================
# wiring
# ==========================================================================
class WiringTests(AttachBase):
    def test_every_layer_document_takes_attachments_under_its_own_tab(self):
        self.assertEqual(set(ATTACHMENT_DOCS), set(views.DOCS))
        for key, cfg in views.DOCS.items():
            name = f"layer_{key}_attachments"
            self.assertTrue(reverse(name, args=[1]))
            self.assertEqual(resolve_action(name), (cfg["tab"], "view"), key)
            self.assertIn("attachments", [f.name for f in cfg["model"]._meta.private_fields], key)


# ==========================================================================
# the address
# ==========================================================================
class UploadTests(AttachBase):
    def test_several_files_with_a_caption_and_who_added_them(self):
        resp = self.upload(png(), pdf(), caption="Gate register")
        self.assertEqual(resp.status_code, 201, resp.content)
        rows = self.client.get(self.url()).json()
        self.assertEqual([(r["image"], r["caption"], r["uploaded_by"]) for r in rows],
                         [(True, "Gate register", self.admin.username), (False, "Gate register", self.admin.username)])
        for r in rows:
            self.assertTrue(r["url"] and r["name"] and r["uploaded_at"])

    def test_files_are_kept_in_the_private_storage(self):
        field = LayerAttachment._meta.get_field("file")
        self.assertTrue(hasattr(field, "_storage_callable"))

    def test_unsafe_or_disguised_files_are_refused(self):
        for upload in (SimpleUploadedFile("page.html", b"<script>alert(1)</script>", "text/html"),
                       SimpleUploadedFile("drawing.svg", b"<svg onload='x'/>", "image/svg+xml"),
                       SimpleUploadedFile("page.png", b"<html><script>x</script></html>", "image/png"),
                       SimpleUploadedFile("fake.pdf", b"<html>", "application/pdf"),
                       SimpleUploadedFile("run.exe", b"MZ", "application/octet-stream")):
            resp = self.upload(upload)
            self.assertEqual(resp.status_code, 400, upload.name)
            self.assertIn(upload.name, resp.json()["error"])
        self.assertEqual(LayerAttachment.objects.count(), 0)

    def test_a_file_over_the_limit_is_refused(self):
        original = svc.MAX_BYTES
        svc.MAX_BYTES = 10
        try:
            self.assertIn("larger than", self.upload(pdf()).json()["error"])
        finally:
            svc.MAX_BYTES = original
        self.assertEqual(LayerAttachment.objects.count(), 0)

    def test_the_good_files_are_kept_when_one_is_refused(self):
        resp = self.upload(png(), SimpleUploadedFile("x.html", b"<b>", "text/html"))
        self.assertEqual(resp.status_code, 201)
        self.assertEqual(len(resp.json()["refused"]), 1)
        self.assertEqual(LayerAttachment.objects.count(), 1)

    def test_a_checked_picture_is_saved_whole(self):
        original = png()
        size = original.size
        self.upload(original)
        self.assertEqual(LayerAttachment.objects.get().file.size, size)

    def test_no_file_is_an_error(self):
        self.assertEqual(self.client.post(self.url(), {}).status_code, 400)

    def test_removing_takes_the_row_and_the_file(self):
        self.upload(png())
        row = LayerAttachment.objects.get()
        storage, name = row.file.storage, row.file.name
        self.assertTrue(storage.exists(name))
        self.assertEqual(self.client.delete(f"{self.url()}?attachment={row.pk}").status_code, 200)
        self.assertFalse(LayerAttachment.objects.exists())
        self.assertFalse(storage.exists(name))

    def test_a_file_cannot_be_removed_through_another_record(self):
        self.upload(png())
        row = LayerAttachment.objects.get()
        other = LayerDailyRecord.objects.create(date=date(2026, 3, 11), flock=self.w["flock"], shed=self.w["shed_a"])
        for query in (f"?attachment={row.pk}", "?attachment=abc", ""):
            self.assertEqual(self.client.delete(self.url(other) + query).status_code, 404, query)
        self.assertTrue(LayerAttachment.objects.filter(pk=row.pk).exists())

    def test_attaching_to_a_posted_entry_changes_nothing_in_it(self):
        post(self.doc, self.admin)
        before = (list(LayerBirdLedger.objects.values_list("pk", "quantity")), LayerDocumentLog.objects.count())
        self.assertEqual(self.upload(pdf()).status_code, 201)
        self.client.delete(f"{self.url()}?attachment={LayerAttachment.objects.get().pk}")
        self.doc.refresh_from_db()
        self.assertEqual(self.doc.status, "posted")
        self.assertEqual((list(LayerBirdLedger.objects.values_list("pk", "quantity")),
                          LayerDocumentLog.objects.count()), before)

    def test_deleting_an_entry_takes_its_attachments_with_it(self):
        self.upload(png())
        self.client.post(reverse("layer_daily_record_delete", args=[self.doc.pk]))
        self.assertEqual(LayerAttachment.objects.count(), 0)

    def test_deleting_a_posted_entry_still_works_and_takes_them_too(self):
        posted = post(self.doc, self.admin)
        self.upload(png(), doc=posted)
        workflow.remove(type(posted).objects.get(pk=posted.pk), self.admin, "Entered twice")
        self.assertEqual(LayerAttachment.objects.count(), 0)
        self.assertEqual(self.w["flock"].live_birds(), 6000)

    def test_it_needs_a_sign_in(self):
        self.client.logout()
        self.assertEqual(self.client.get(self.url()).status_code, 302)
        self.assertEqual(self.upload(png()).status_code, 302)


# ==========================================================================
# rights and unit limits
# ==========================================================================
class RightsTests(AttachBase):
    def setUp(self):
        super().setUp()
        self.upload(png())
        self.row = LayerAttachment.objects.get()

    def codes(self, user):
        self.client.force_login(user)
        got = (self.client.get(self.url()).status_code, self.upload(pdf()).status_code)
        return got + (self.client.delete(f"{self.url()}?attachment={self.row.pk}").status_code,)

    def test_view_only_may_look_but_not_add_or_remove(self):
        self.assertEqual(self.codes(self.user_with("viewer", can_view=True)[0]), (200, 403, 403))

    def test_uploading_takes_the_add_right(self):
        self.assertEqual(self.codes(self.user_with("adder", can_view=True, can_add=True)[0]), (200, 201, 403))

    def test_removing_takes_the_edit_right(self):
        self.assertEqual(self.codes(self.user_with("editor", can_view=True, can_edit=True)[0]), (200, 403, 200))

    def test_another_tabs_rights_do_not_open_it(self):
        user = self.user_with("farmonly", tab="layer_farm_list", can_view=True, can_add=True, can_edit=True)[0]
        self.client.force_login(user)
        self.assertNotIn(self.client.get(self.url()).status_code, (200, 201))
        self.assertNotIn(self.upload(pdf()).status_code, (200, 201))
        self.assertEqual(LayerAttachment.objects.count(), 1)

    def test_a_record_outside_the_users_units_is_not_found(self):
        user, group = self.user_with("elsewhere", can_view=True, can_add=True, can_edit=True)
        LayerBranchAccess.objects.create(group=group).branches.add(make_branch())
        self.assertEqual(self.codes(user), (404, 404, 404))
        self.assertEqual(LayerAttachment.objects.count(), 1)


# ==========================================================================
# the register, the record page and the entry form
# ==========================================================================
class RegisterTests(AttachBase):
    def test_the_register_shows_a_thumbnail_a_count_and_the_paperclip(self):
        self.upload(png(), pdf())
        html = self.client.get(reverse(TAB)).content.decode()
        for needle in (">Attachments</th>", 'class="lat-thumbs lat-view"', '<span class="lat-more">2</span>',
                       'title="Upload attachment"', 'id="latUploadModal"', "data-paste-drop", self.url()):
            self.assertIn(needle, html)

    def test_the_paperclip_and_the_delete_button_follow_the_rights(self):
        self.upload(png())
        user, _ = self.user_with("viewer", can_view=True)
        self.client.force_login(user)
        html = self.client.get(reverse(TAB)).content.decode()
        self.assertIn("lat-view", html)
        self.assertNotIn('title="Upload attachment"', html)
        self.assertIn('data-can-remove=""', html)
        page = self.client.get(reverse("layer_daily_record_detail", args=[self.doc.pk])).content.decode()
        self.assertNotIn('class="btn btn-sm btn-outline-success lat-upload', page)
        self.assertNotIn('title="Delete attachment"', page)

    def test_the_record_page_lists_the_files(self):
        self.upload(pdf("vet.pdf"), caption="Vet note")
        page = self.client.get(reverse("layer_daily_record_detail", args=[self.doc.pk])).content.decode()
        for needle in ("Attachments (1)", "Vet note", "vet", 'title="Delete attachment"', "lat-upload"):
            self.assertIn(needle, page)

    def test_every_register_has_the_column(self):
        for key, cfg in views.DOCS.items():
            resp = self.client.get(reverse(cfg["tab"]))
            self.assertContains(resp, ">Attachments</th>", msg_prefix=key)
            self.assertContains(resp, 'id="latUploadModal"', msg_prefix=key)

    def test_more_rows_with_files_do_not_add_queries(self):
        self.upload(png())

        def queries():
            with CaptureQueriesContext(connection) as seen:
                self.client.get(reverse(TAB))
            return sum(1 for q in seen.captured_queries if "layerattachment" in q["sql"].lower())

        self.assertEqual(queries(), 1)
        for day in (11, 12, 13):
            extra = LayerDailyRecord.objects.create(date=date(2026, 3, day), flock=self.w["flock"],
                                                    shed=self.w["shed_a"])
            self.upload(png(), doc=extra)
        self.assertEqual(queries(), 1)


class EntryFormTests(AttachBase):
    def body(self, **over):
        out = {"date": "2026-03-12", "flock": self.w["flock"].pk, "shed": self.w["shed_a"].pk, "mortality": "2",
               "culls": "0"}
        out.update(over)
        return out

    def made(self):
        return LayerDailyRecord.objects.exclude(pk=self.doc.pk).get()

    def test_the_form_has_an_attachments_box(self):
        html = self.client.get(reverse("layer_daily_record_add")).content.decode()
        for needle in ('name="attachments"', 'name="attachment_caption"', "data-paste-drop"):
            self.assertIn(needle, html)
        self.assertIn("instanceof File", html)                   # the live narration does not send the files

    def test_the_masters_forms_have_no_box(self):
        self.assertNotIn('name="attachments"', self.client.get(reverse("layer_breed_add")).content.decode())

    def test_files_are_saved_with_a_new_entry(self):
        self.client.post(reverse("layer_daily_record_add"),
                         self.body(attachments=[png(), pdf()], attachment_caption="Morning sheet"))
        self.assertEqual([a.caption for a in self.made().attachments.all()], ["Morning sheet", "Morning sheet"])

    def test_save_and_post_keeps_the_files(self):
        self.client.post(reverse("layer_daily_record_add"), self.body(attachments=[png()], then="post"))
        self.assertEqual((self.made().status, self.made().attachments.count()), ("posted", 1))

    def test_a_refused_file_never_loses_the_entry(self):
        resp = self.client.post(reverse("layer_daily_record_add"),
                                self.body(attachments=[SimpleUploadedFile("x.html", b"<b>", "text/html")]),
                                follow=True)
        self.assertEqual(self.made().attachments.count(), 0)
        said = [str(m) for m in resp.context["messages"]]      # the page escapes them into its toast script
        self.assertTrue(any(m.startswith("Not attached - x.html") for m in said), said)

    def test_a_refused_entry_attaches_nothing(self):
        resp = self.client.post(reverse("layer_daily_record_add"), self.body(mortality="-3", attachments=[png()]))
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(LayerAttachment.objects.count(), 0)

    def edit(self, **over):
        body = self.body(date="2026-03-10", mortality="5")
        body.update(over)
        return self.client.post(reverse("layer_daily_record_edit", args=[self.doc.pk]), body, follow=True)

    def test_a_file_can_be_added_to_a_posted_entry_without_correcting_it(self):
        post(self.doc, self.admin)
        # exactly what the form would send back unchanged
        form = self.client.get(reverse("layer_daily_record_edit", args=[self.doc.pk])).context["form"]
        unchanged = {name: ("" if form[name].value() is None else form[name].value()) for name in form.fields}
        before = (LayerBirdLedger.objects.count(), LayerDocumentLog.objects.count())
        resp = self.client.post(reverse("layer_daily_record_edit", args=[self.doc.pk]),
                                {**unchanged, "attachments": [pdf()]}, follow=True)
        self.assertContains(resp, "1 file(s) attached.")
        self.assertEqual(self.doc.attachments.count(), 1)
        self.assertEqual((LayerBirdLedger.objects.count(), LayerDocumentLog.objects.count()), before)

    def test_a_correction_keeps_the_files_old_and_new(self):
        post(self.doc, self.admin)
        self.upload(png())
        self.edit(mortality="7", amend_reason="Counted again", attachments=[pdf()])
        self.doc.refresh_from_db()
        self.assertEqual((self.doc.mortality, self.doc.attachments.count()), (7, 2))
        self.assertEqual(self.w["flock"].live_birds(), 5993)

    def test_the_form_attaches_only_for_a_user_with_the_add_right(self):
        user, _ = self.user_with("editor", can_view=True, can_edit=True)
        self.client.force_login(user)
        self.assertNotIn('name="attachments"',
                         self.client.get(reverse("layer_daily_record_edit", args=[self.doc.pk])).content.decode())
        resp = self.edit(mortality="6", attachments=[png()])
        self.doc.refresh_from_db()
        self.assertEqual((self.doc.mortality, self.doc.attachments.count()), (6, 0))
        self.assertContains(resp, "not attached")


# ==========================================================================
# farms: their own photographs and documents
# ==========================================================================
class FarmAttachmentTests(AttachBase):
    def setUp(self):
        super().setUp()
        self.farm = self.w["farm"]

    def farm_url(self):
        return reverse("layer_farm_attachments", args=[self.farm.pk])

    def send(self, upload, **data):
        return self.client.post(self.farm_url(), {"files": [upload], **data})

    def counts(self):
        return LayerFarmPhoto.objects.count(), LayerFarmDocument.objects.count()

    def test_a_picture_is_kept_as_a_private_paper_unless_called_a_photograph(self):
        self.send(png("lease-scan.png"))
        self.assertEqual(self.counts(), (0, 1))
        self.assertEqual(LayerFarmDocument.objects.get().doc_type, "other")
        self.send(png("gate.png"), kind="photo", caption="Main gate")
        self.assertEqual(self.counts(), (1, 1))
        self.assertEqual(LayerAttachment.objects.count(), 0)                    # nothing kept twice

    def test_the_chosen_document_type_and_caption_are_used(self):
        self.send(pdf("a.pdf"), kind="lease", caption="Five year lease")
        row = LayerFarmDocument.objects.get()
        self.assertEqual((row.doc_type, row.title, row.uploaded_by), ("lease", "Five year lease", self.admin))

    def test_an_unknown_type_is_treated_as_a_private_paper(self):
        self.send(png(), kind="public")
        self.assertEqual(self.counts(), (0, 1))

    def test_the_farms_own_checks_still_apply(self):
        self.assertEqual(self.send(pdf(), kind="photo").status_code, 400)
        self.assertEqual(self.send(SimpleUploadedFile("x.html", b"<b>", "text/html")).status_code, 400)
        self.assertEqual(self.counts(), (0, 0))

    def test_the_list_holds_both_and_a_paper_is_downloaded_through_the_guarded_address(self):
        self.send(png("gate.png"), kind="photo")
        self.send(pdf("a.pdf"), kind="licence", caption="Pollution licence")
        rows = self.client.get(self.farm_url()).json()
        self.assertEqual([r["id"][0] for r in rows], ["p", "d"])
        self.assertIn(f"/layer/farms/{self.farm.pk}/documents/", rows[1]["url"])
        self.assertIn("Pollution licence", rows[1]["caption"])

    def test_either_kind_can_be_removed_but_only_from_its_own_farm(self):
        self.send(png(), kind="photo")
        self.send(pdf())
        ids = [r["id"] for r in self.client.get(self.farm_url()).json()]
        other = housed_world()["farm"]
        for ident in ids + ["x1", "p", "999999"]:
            url = reverse("layer_farm_attachments", args=[other.pk])
            self.assertEqual(self.client.delete(f"{url}?attachment={ident}").status_code, 404, ident)
        for ident in ids:
            self.assertEqual(self.client.delete(f"{self.farm_url()}?attachment={ident}").status_code, 200, ident)
        self.assertEqual(self.counts(), (0, 0))

    def test_it_takes_the_edit_right_as_the_farms_own_page_does(self):
        user, _ = self.user_with("adder", tab="layer_farm_list", can_view=True, can_add=True)
        self.client.force_login(user)
        self.assertEqual(self.client.get(self.farm_url()).status_code, 200)
        self.assertEqual(self.send(pdf()).status_code, 403)

    def test_a_farm_outside_the_users_units_is_not_found(self):
        user, group = self.user_with("elsewhere", tab="layer_farm_list", can_view=True, can_edit=True)
        LayerBranchAccess.objects.create(group=group).branches.add(make_branch())
        self.client.force_login(user)
        self.assertEqual(self.client.get(self.farm_url()).status_code, 404)
        self.assertEqual(self.send(pdf()).status_code, 404)

    def test_the_farm_register_has_the_column_and_the_question(self):
        self.send(pdf())
        html = self.client.get(reverse("layer_farm_list")).content.decode()
        for needle in (">Attachments</th>", "lat-thumbs", 'title="Upload attachment"', 'id="latKind"',
                       'value="other" selected'):
            self.assertIn(needle, html)

    def test_the_farm_pages_own_boxes_accept_paste_and_drop(self):
        html = self.client.get(reverse("layer_farm_detail", args=[self.farm.pk])).content.decode()
        self.assertEqual(html.count('data-paste-drop="plain"'), 2)


# ==========================================================================
# the phone
# ==========================================================================
class PhoneAttachmentTests(AttachBase):
    def api(self, kind="docs", key="daily_record", pk=None):
        return f"/api/v1/layer/{kind}/{key}/{pk or self.doc.pk}/attachments"

    def test_the_menu_says_which_records_take_files_and_the_limits(self):
        manifest = self.client.get("/api/v1/layer/manifest").json()["data"]
        items = {(i["kind"], i["key"]): i for s in manifest["sections"] for i in s["items"]}
        for key in views.DOCS:
            if ("doc", key) in items:
                self.assertEqual(items[("doc", key)]["attachments"]["max_mb"], 10, key)
        farm = items[("master", "farm")]["attachments"]
        self.assertEqual(farm["default_kind"], "other")
        self.assertIn("photo", [k["value"] for k in farm["kinds"]])
        self.assertNotIn("attachments", items[("master", "breed")])

    def test_upload_list_and_remove(self):
        resp = self.client.post(self.api(), {"files": [png()], "caption": "From the shed"})
        self.assertEqual(resp.status_code, 201, resp.content)
        data = resp.json()["data"]
        self.assertEqual((data["saved"], data["can_attach"], data["can_detach"]), (1, True, True))
        self.assertEqual(data["attachments"][0]["caption"], "From the shed")
        detail = self.client.get(f"/api/v1/layer/docs/daily_record/{self.doc.pk}/").json()["data"]
        self.assertEqual(len(detail["attachments"]), 1)
        ident = data["attachments"][0]["id"]
        gone = self.client.delete(f"{self.api()}?attachment={ident}")
        self.assertEqual((gone.status_code, gone.json()["data"]["attachments"]), (200, []))

    def test_the_same_files_are_refused(self):
        resp = self.client.post(self.api(), {"files": [SimpleUploadedFile("x.html", b"<b>", "text/html")]})
        self.assertEqual(resp.status_code, 400)
        self.assertEqual(LayerAttachment.objects.count(), 0)

    def test_farm_files_from_the_phone(self):
        farm = self.w["farm"]
        resp = self.client.post(self.api("masters", "farm", farm.pk), {"files": [pdf()], "kind": "insurance"})
        self.assertEqual(resp.status_code, 201, resp.content)
        row = resp.json()["data"]["attachments"][0]
        self.assertNotIn(f"/layer/farms/{farm.pk}/documents/", row["url"])       # a token cannot use the web view
        detail = self.client.get(f"/api/v1/layer/masters/farm/{farm.pk}/").json()["data"]
        self.assertEqual(len(detail["attachments"]), 1)

    def test_other_records_take_none(self):
        self.assertEqual(self.client.get(self.api("masters", "breed", self.w["breed"].pk)).status_code, 404)
        self.assertEqual(self.client.get(self.api("things", "daily_record")).status_code, 404)

    def test_rights_and_unit_limits_hold_on_the_phone_too(self):
        user, group = self.user_with("viewer", can_view=True)
        self.client.force_login(user)
        self.assertEqual(self.client.post(self.api(), {"files": [png()]}).status_code, 403)
        self.assertEqual(self.client.delete(self.api() + "?attachment=1").status_code, 403)
        LayerBranchAccess.objects.create(group=group).branches.add(make_branch())
        self.assertEqual(self.client.get(self.api()).status_code, 404)
        self.assertFalse(LayerWorkflowPermission.objects.exists())
