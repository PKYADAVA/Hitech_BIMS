"""The phone's save addresses ask for the rights the screens ask for.

Most of them run the web view's own code, which the web guard protects by
address.  Reached from the phone that guard never runs, so each has to check
for itself.
"""
import dataclasses
import datetime
import re
from unittest import mock

from django.contrib.auth.models import Group, User
from django.core.files.uploadedfile import SimpleUploadedFile
from django.db import transaction
from django.test import TestCase
from django.urls import get_resolver
from rest_framework.test import APIClient

from purchase.models import GeneralPurchase, Supplier
from user.models import (GroupAccessProfile, GroupMobileTabPermission,
                         GroupTabPermission)

#: Write addresses a user with no rights at all may get past the permission
#: gate on, and why.  A new address belongs here only with a reason; otherwise
#: give its view MatrixPermission or DocumentPermission.
OPEN_TO_ANY_LOGIN = {
    # Signing in, and the phone looking after itself.
    "LoginView", "LogoutView", "RefreshView", "ChangePasswordView",
    "SyncHeartbeatView", "DeviceRegisterView", "DeviceTestView",
    # The phone reporting its own errors (scrubbed, capped per user, read-only for admins).
    "MobileEventsView",
    # Field work on one's own day: using the screen is what these are for, and
    # the views hold them to the person's own route and trip.
    "CheckInView", "CheckOutView", "StartTripView", "SupervisorTripWriteView",
    # Saving the round the server suggested to a supervisor: their own farms, their own day,
    # refused to any login that is not a supervisor.
    "RoundSuggestionView",
    # Look the record up first, then apply their own rule to it.
    "ChangeRequestReviewView", "ChangeRequestCreateView",
    # Works out what a message would say; sends nothing.
    "SmsTransactionPreviewView",
    # One's own sign-ins: the phone reporting itself, and ending one's own sessions. Ending
    # somebody else's needs the permission, checked in the view (security/tests/test_access.py).
    "OwnDeviceReportView", "SessionRevokeView",
}


def api_routes():
    def walk(patterns, prefix=""):
        for pattern in patterns:
            path = prefix + str(pattern.pattern)
            if hasattr(pattern, "url_patterns"):
                yield from walk(pattern.url_patterns, path)
            else:
                yield path, pattern.callback

    yield from walk(get_resolver().url_patterns)


def concrete(path):
    url = path.replace("^", "").replace("$", "").replace("<str:decision>", "approve")
    return "/" + re.sub(r"<[^>]+>|\(\?P<[^>]+>[^)]*\)", "999999", url)


class PhoneTestCase(TestCase):
    def setUp(self):
        self.role = Group.objects.create(name="Phone Role")
        GroupAccessProfile.objects.create(group=self.role)   # set up, nothing ticked
        self.user = User.objects.create_user("phone", password="pw")
        self.user.groups.add(self.role)
        self.phone = APIClient()
        self.phone.force_authenticate(self.user)

    def grant(self, tab, *actions, **explicit):
        GroupTabPermission.objects.update_or_create(
            group=self.role, tab_code=tab,
            defaults=dict({"can_%s" % a: True for a in actions}, **explicit))


class EveryWriteAddressTests(PhoneTestCase):
    def test_no_rights_means_no_writing(self):
        got_past = []
        for path, callback in api_routes():
            view = getattr(callback, "cls", None) or getattr(callback, "view_class", None)
            if view is None or not path.startswith("api/v1") or "(?P<format>" in path:
                continue
            if view.__name__ in OPEN_TO_ANY_LOGIN:
                continue
            actions = getattr(callback, "actions", None)
            for method in ("post", "put", "patch", "delete"):
                if not (method in actions if actions is not None
                        else hasattr(view, method)):
                    continue
                url = concrete(path)
                try:
                    with transaction.atomic():
                        status = getattr(self.phone, method)(
                            url, {}, format="json").status_code
                        transaction.set_rollback(True)
                except Exception as error:      # it ran far enough to break
                    status = type(error).__name__
                if status not in (403, 405):
                    got_past.append("%s %s -> %s (%s)"
                                    % (method.upper(), url, status, view.__name__))
        self.assertEqual(got_past, [])


class RightsHolderTests(PhoneTestCase):
    """The other half: a view naming the wrong screen would refuse everybody."""

    def guarded(self):
        from api.permissions import DocumentPermission

        for path, callback in api_routes():
            view = getattr(callback, "cls", None) or getattr(callback, "view_class", None)
            if (view is not None and path.startswith("api/v1")
                    and DocumentPermission in getattr(view, "permission_classes", [])):
                yield path, view

    def test_every_guarded_view_names_a_real_screen(self):
        from user.access import ALL_TAB_CODES

        found = list(self.guarded())
        self.assertGreater(len(found), 20)
        for _path, view in found:
            for name in ("tab_code", "limited_tab_code"):
                tab = getattr(view, name, None)
                if name == "tab_code" or tab:
                    with self.subTest(view=view.__name__, attribute=name):
                        self.assertIn(tab, ALL_TAB_CODES)

    def test_a_role_with_every_right_is_never_refused(self):
        """A role like any other, not an administrator.  The records named do
        not exist and the bodies are empty, so nothing is saved or sent; the
        only question is whether the permission gate lets the request in."""
        from user.access import ACTIONS, ALL_TAB_CODES

        GroupTabPermission.objects.bulk_create([
            GroupTabPermission(group=self.role, tab_code=tab,
                               **{"can_%s" % action: True for action in ACTIONS})
            for tab in ALL_TAB_CODES])
        refused = []
        for path, view in self.guarded():
            for method in ("post", "put", "delete"):
                if not hasattr(view, method):
                    continue
                url = concrete(path)
                try:
                    with transaction.atomic():
                        status = getattr(self.phone, method)(
                            url, {}, format="json").status_code
                        transaction.set_rollback(True)
                except Exception:               # it got in, then broke on nothing
                    continue
                if status == 403:
                    refused.append("%s %s (%s)" % (method.upper(), url, view.__name__))
        self.assertEqual(refused, [])


class FieldStaffTests(PhoneTestCase):
    """Add is enough to fill a capture's blanks and to finish a setup request
    draft: the app offers both to field staff who have no Edit."""

    CAPTURE = "farm_location_capture_list"
    SETUP = "farmer_farm_setup_request_list"
    FILL = "/api/v1/broiler/location-captures/999999/fill"
    SAVE = "/api/v1/broiler/farmer-farm-setup-requests/save/%d"
    CLEAR = "/api/v1/broiler/farmer-farm-setup-requests/%d/clear-location"

    def setUp(self):
        super().setUp()
        from broiler.models import Branch, FarmerFarmSetupRequest, Region

        region = Region.objects.create(description="East")
        branch = Branch.objects.create(branch_name="North", region=region, prefix="N")
        other = User.objects.create_user("colleague", password="pw")
        FarmerFarmSetupRequest.objects.bulk_create([FarmerFarmSetupRequest(
            branch=branch, submitted_by=other, farmer_name="F", farm_name="Farm",
            request_no="R-1")])
        self.draft = FarmerFarmSetupRequest.objects.get()

    def status(self, url, method="post"):
        with transaction.atomic():
            code = getattr(self.phone, method)(url, {}, format="json").status_code
            transaction.set_rollback(True)
        return code

    def test_add_alone_fills_a_capture(self):
        self.grant(self.CAPTURE, "view", "add")
        self.assertNotEqual(self.status(self.FILL), 403)

    def test_edit_alone_still_fills_one(self):
        self.grant(self.CAPTURE, "view", "edit")
        self.assertNotEqual(self.status(self.FILL), 403)

    def test_view_alone_does_not(self):
        self.grant(self.CAPTURE, "view")
        self.assertEqual(self.status(self.FILL), 403)

    def test_add_still_needs_save(self):
        self.grant(self.CAPTURE, "view", "add", can_save=False)
        self.assertEqual(self.status(self.FILL), 403)

    def test_mobile_access_can_still_take_it_away(self):
        self.grant(self.CAPTURE, "view", "add")
        GroupMobileTabPermission.objects.create(
            group=self.role, tab_code=self.CAPTURE, can_view=True, can_add=False)
        self.assertEqual(self.status(self.FILL), 403)

    def test_add_alone_finishes_a_colleagues_draft(self):
        self.grant(self.SETUP, "view", "add")
        self.assertNotEqual(self.status(self.SAVE % self.draft.pk), 403)

    def test_view_alone_cannot_touch_a_draft(self):
        self.grant(self.SETUP, "view")
        self.assertEqual(self.status(self.SAVE % self.draft.pk), 403)

    def test_add_does_not_change_one_already_submitted(self):
        from broiler.models import FarmerFarmSetupRequest

        FarmerFarmSetupRequest.objects.filter(pk=self.draft.pk).update(
            status="submitted")
        self.grant(self.SETUP, "view", "add")
        response = self.phone.post(self.SAVE % self.draft.pk,
                                   {"farm_name": "Changed"}, format="json")
        self.assertGreaterEqual(response.status_code, 400)
        self.draft.refresh_from_db()
        self.assertEqual(self.draft.farm_name, "Farm")

    def test_the_other_actions_still_need_their_own_right(self):
        self.grant(self.SETUP, "view", "add")
        self.assertEqual(self.status(self.CLEAR % self.draft.pk), 403)
        self.assertEqual(self.status(self.SAVE % self.draft.pk, "delete"), 403)
        self.grant(self.CAPTURE, "view", "add")
        self.assertEqual(self.status(
            "/api/v1/broiler/location-captures/999999/clear"), 403)
        self.assertEqual(self.status(
            "/api/v1/broiler/location-captures/save/999999"), 403)


class PurchaseDocumentTests(PhoneTestCase):
    URL = "/api/v1/purchase/general-purchases/save/%d"
    TAB = "general_purchase_list"

    def setUp(self):
        super().setUp()
        supplier = Supplier.objects.create(name="A Supplier")
        GeneralPurchase.objects.bulk_create([GeneralPurchase(
            supplier=supplier, purchase_no="GP-1", date=datetime.date(2026, 11, 1))])
        self.pk = GeneralPurchase.objects.get().pk

    def test_no_rights_reads_nothing_and_deletes_nothing(self):
        self.assertEqual(self.phone.get(self.URL % self.pk).status_code, 403)
        self.assertEqual(self.phone.delete(self.URL % self.pk).status_code, 403)
        self.assertEqual(GeneralPurchase.objects.count(), 1)

    def test_view_reads_but_does_not_delete(self):
        self.grant(self.TAB, "view")
        self.assertEqual(self.phone.get(self.URL % self.pk).status_code, 200)
        self.assertEqual(self.phone.delete(self.URL % self.pk).status_code, 403)
        self.assertEqual(GeneralPurchase.objects.count(), 1)

    def test_delete_deletes(self):
        self.grant(self.TAB, "view", "delete")
        self.assertEqual(self.phone.delete(self.URL % self.pk).status_code, 200)
        self.assertEqual(GeneralPurchase.objects.count(), 0)

    def test_editing_needs_edit_and_update(self):
        self.grant(self.TAB, "view", "edit", can_update=False)
        response = self.phone.put(self.URL % self.pk, {}, format="json")
        self.assertEqual(response.status_code, 403)
        self.grant(self.TAB, "view", "edit", can_update=True)
        response = self.phone.put(self.URL % self.pk, {}, format="json")
        self.assertNotEqual(response.status_code, 403)

    def test_a_new_one_needs_add_and_save(self):
        url = "/api/v1/purchase/general-purchases/save"
        self.grant(self.TAB, "view", "add", can_save=False)
        self.assertEqual(self.phone.post(url, {}, format="json").status_code, 403)
        self.grant(self.TAB, "view", "add", can_save=True)
        self.assertNotEqual(self.phone.post(url, {}, format="json").status_code, 403)

    def test_mobile_access_still_narrows_it(self):
        self.grant(self.TAB, "view", "delete")
        GroupMobileTabPermission.objects.create(
            group=self.role, tab_code=self.TAB, can_view=True, can_delete=False)
        self.assertEqual(self.phone.delete(self.URL % self.pk).status_code, 403)
        self.assertEqual(GeneralPurchase.objects.count(), 1)

    def attach(self):
        photo = SimpleUploadedFile("bill.jpg", b"not really a photo", "image/jpeg")
        return self.phone.post("/api/v1/purchase/general-purchases/save",
                               {"reference_document_1": photo}, format="multipart")

    def test_a_file_needs_upload_as_well(self):
        self.grant(self.TAB, "view", "add", can_upload=False)
        response = self.attach()
        self.assertEqual(response.status_code, 403)
        self.assertIn("Upload", response.content.decode())

    def test_with_upload_the_file_gets_through_to_the_form(self):
        self.grant(self.TAB, "view", "add", can_upload=True)
        self.assertNotEqual(self.attach().status_code, 403)

    def test_upload_left_blank_follows_add(self):
        self.grant(self.TAB, "view", "add")
        self.assertNotEqual(self.attach().status_code, 403)


class PhoneUploadColumnTests(PhoneTestCase):
    """Mobile Access has its own Upload tick, on the screens that send files."""

    TAB = "general_purchase_list"

    def setUp(self):
        super().setUp()
        self.grant(self.TAB, "view", "add", "upload")

    def tick(self, **values):
        GroupMobileTabPermission.objects.update_or_create(
            group=self.role, tab_code=self.TAB,
            defaults=dict({"can_view": True, "can_add": True}, **values))

    def attach(self):
        photo = SimpleUploadedFile("bill.jpg", b"not really a photo", "image/jpeg")
        return self.phone.post("/api/v1/purchase/general-purchases/save",
                               {"reference_document_1": photo},
                               format="multipart").status_code

    def test_unticking_it_stops_files_from_the_phone_only(self):
        from user.access import user_can

        self.tick(can_upload=False)
        self.assertEqual(self.attach(), 403)
        self.assertTrue(user_can(self.user, self.TAB, "upload"))

    def test_the_rest_of_the_save_still_works_without_it(self):
        self.tick(can_upload=False)
        response = self.phone.post("/api/v1/purchase/general-purchases/save", {},
                                   format="json")
        self.assertNotEqual(response.status_code, 403)

    def test_ticks_saved_before_the_column_follow_add(self):
        self.tick()
        self.assertNotEqual(self.attach(), 403)

    def test_ticked_there_gives_it_whatever_the_web_says(self):
        """The phone decides on its own: the web's Upload being off does not shut the phone."""
        self.grant(self.TAB, "view", "add", can_upload=False)
        self.tick(can_upload=True)
        self.assertNotEqual(self.attach(), 403)

    def test_only_screens_that_send_files_offer_it(self):
        from user.services.mobile_access import (PHONE_UPLOAD_TABS,
                                                 screens_by_module)

        offering = {screen["tab"] for _k, _t, screens in screens_by_module()
                    for screen in screens if "upload" in screen["actions"]}
        self.assertEqual(offering, set(PHONE_UPLOAD_TABS))

    def test_the_editor_saves_it_and_leaves_other_screens_blank(self):
        boss = User.objects.create_superuser("boss", "b@x.com", "Str0ngPass!")
        self.client.force_login(boss)
        url = "/mobile-access/form/"
        page = self.client.get(url, {"group": self.role.pk}).content.decode()
        self.assertIn('name="p_%s_upload"' % self.TAB, page)
        self.assertNotIn('name="p_items_upload"', page)
        self.client.post(url, {"group": self.role.pk,
                               "p_%s_view" % self.TAB: "on",
                               "p_%s_add" % self.TAB: "on"})
        saved = {r.tab_code: r.can_upload for r in
                 GroupMobileTabPermission.objects.filter(group=self.role)}
        self.assertIs(saved[self.TAB], False)
        self.assertIsNone(saved["items"])


class RetryAfterTheRoleIsPutRightTests(PhoneTestCase):
    """The phone keeps a refused save and sends it again under the same key.

    The server remembers answers by key so a replay cannot file a thing twice.
    A refusal for want of a right wrote nothing, and must not be remembered:
    otherwise putting the role right would change nothing for that entry.
    """

    TAB = "general_purchase_list"

    def setUp(self):
        super().setUp()
        from rest_framework_simplejwt.tokens import RefreshToken

        supplier = Supplier.objects.create(name="A Supplier")
        GeneralPurchase.objects.bulk_create([GeneralPurchase(
            supplier=supplier, purchase_no="GP-1", date=datetime.date(2026, 11, 1))])
        self.url = ("/api/v1/purchase/general-purchases/save/%d"
                    % GeneralPurchase.objects.get().pk)
        # A real token: the duplicate guard finds the user from it.
        self.phone = APIClient()
        self.phone.credentials(HTTP_AUTHORIZATION="Bearer %s"
                               % RefreshToken.for_user(self.user).access_token)

    def send(self):
        return self.phone.delete(self.url, HTTP_IDEMPOTENCY_KEY="queued-entry-1")

    def test_the_same_entry_goes_through_after_the_role_is_fixed(self):
        self.assertEqual(self.send().status_code, 403)
        self.grant(self.TAB, "view", "delete")
        response = self.send()
        self.assertEqual(response.status_code, 200)
        self.assertNotIn("Idempotent-Replay", response.headers)
        self.assertEqual(GeneralPurchase.objects.count(), 0)

    def test_a_save_that_did_happen_is_still_not_done_twice(self):
        self.grant(self.TAB, "view", "delete")
        self.assertEqual(self.send().status_code, 200)
        again = self.send()
        self.assertEqual(again.status_code, 200)
        self.assertEqual(again.headers.get("Idempotent-Replay"), "true")


class ChicksPlacementOnThePhoneTests(PhoneTestCase):
    """The phone's Chicks Placement screen saves through Stock Transfer, so its
    rights open that address, for placements only."""

    URL = "/api/v1/inventory/stock-transfers/save/%d"

    def setUp(self):
        super().setUp()
        from inventory.models import Item, ItemCategory, StockTransfer, Warehouse

        item = Item.objects.create(
            description="Feed", category=ItemCategory.objects.create(name="Feed"),
            valuation_method="Weighted Average", standard_cost_per_unit=1,
            usage="Consumed", source="Purchased", type="Raw Material",
            item_account="Expense")
        a, b = (Warehouse.objects.create(name=n) for n in ("From", "To"))
        StockTransfer.objects.bulk_create([StockTransfer(
            date=datetime.date(2026, 11, 1), item=item, quantity=1, trnum="ST-1",
            from_warehouse=a, to_location_type="warehouse", to_warehouse=b)])
        self.pk = StockTransfer.objects.get().pk
        self.grant("chicks_placement_list", "view", "add", "edit", "delete")

    def test_an_ordinary_transfer_stays_closed(self):
        from inventory.models import StockTransfer

        self.assertEqual(self.phone.get(self.URL % self.pk).status_code, 403)
        self.assertNotEqual(self.phone.delete(self.URL % self.pk).status_code, 200)
        self.assertEqual(StockTransfer.objects.count(), 1)

    def test_stock_transfer_rights_open_it(self):
        self.grant("stock_transfer_list", "view")
        self.assertEqual(self.phone.get(self.URL % self.pk).status_code, 200)


class SmsFromThePhoneTests(PhoneTestCase):
    def setUp(self):
        super().setUp()
        from notification.conf import load_config
        from notification.models import SmsTemplate
        from notification.services.sms_service import SmsService

        # The view is handed a mock sender of this test's own.  Changing the
        # settings is not enough: a developer's .env may name a real gateway,
        # and the app builds one sender and goes on using it, so a test could
        # send for real, here or in whichever test runs next.
        sender = SmsService(config=dataclasses.replace(load_config(),
                                                       enabled=True, mock=True))
        patcher = mock.patch("notification.api.get_sms_service", return_value=sender)
        patcher.start()
        self.addCleanup(patcher.stop)

        self.template = SmsTemplate.objects.create(name="Hello", body="Hello")
        self.url = "/api/v1/sms/templates/%d/send" % self.template.pk

    def send(self):
        return self.phone.post(self.url, {"phone": "9999999999"}, format="json")

    def test_sending_needs_add_on_transaction_send(self):
        from notification.models import SmsMessage

        self.assertEqual(self.send().status_code, 403)
        self.assertEqual(SmsMessage.objects.count(), 0)

    def test_with_it_the_message_goes(self):
        from notification.models import SmsMessage

        self.grant("sms_transaction", "view", "add")
        self.assertEqual(self.send().status_code, 200)
        # The mock sender numbers its messages "mock-..."; the gateway does not.
        self.assertTrue(SmsMessage.objects.get().gateway_message_id.startswith("mock-"))
