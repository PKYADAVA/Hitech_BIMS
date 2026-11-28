"""The pause itself: what it refuses, what keeps working, and how it ends."""
from io import StringIO

from django.core.management import call_command
from django.db import connection
from django.test import TestCase, TransactionTestCase, override_settings
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from broiler.models import Region
from databackup import pause, services
from databackup.models import BackupEvent, BackupRun, PauseState
from databackup.tests.helpers import BackupSetup
from sales.models import Customer

CUSTOMER = {"name": "Ravi Traders", "address": "Akbarpur", "mobile": "9990001111",
            "contact_type": "Supplier & Customer"}
AJAX = {"HTTP_X_REQUESTED_WITH": "XMLHttpRequest"}


class PauseBase(BackupSetup, TestCase):
    def setUp(self):
        super().setUp()
        self.owner = self.superuser()
        self.client.force_login(self.owner)


class PhaseTests(PauseBase):
    def phase(self, **pause_args):
        self.set_pause(**pause_args)
        return pause.current().phase

    def test_the_phases(self):
        self.assertEqual(self.phase(starts=None, ends=None), pause.IDLE)
        self.assertEqual(self.phase(starts=3, ends=18), pause.WARNING)
        self.assertEqual(self.phase(starts=-1, ends=14), pause.BACKUP)
        self.assertEqual(self.phase(starts=-60, ends=None), pause.HELD)

    def test_a_pause_that_has_run_out_is_over_with_nothing_having_to_happen(self):
        self.assertEqual(self.phase(starts=-20, ends=-1), pause.IDLE)
        self.assertEqual(self.client.post(reverse("region_create"), {"description": "UP"}).status_code, 201)

    def test_reading_the_state_adds_nothing_to_a_pages_query_count(self):
        with CaptureQueriesContext(connection) as seen:
            pause.current()
            with pause.writing():
                pass
        self.assertEqual(len(seen), 0)


class RefusedTests(PauseBase):
    def test_a_warning_still_lets_everyone_save(self):
        self.set_pause(starts=3, ends=18)
        self.assertEqual(self.client.post(reverse("region_create"), {"description": "UP"}).status_code, 201)

    def test_a_form_post_is_refused_with_a_way_back_and_nothing_is_saved(self):
        self.set_pause()
        response = self.client.post("/customer/add/", CUSTOMER)
        self.assertContains(response, "Your change was not saved", status_code=503)
        self.assertContains(response, "history.back()", status_code=503)
        self.assertEqual(response["X-Entries-Paused"], "1")
        self.assertEqual(response["Retry-After"], "60")
        self.assertEqual(Customer.objects.count(), 0)

    def test_a_save_sent_by_script_is_answered_in_json(self):
        self.set_pause()
        for headers in (AJAX, {"HTTP_SEC_FETCH_DEST": "empty"}, {"HTTP_ACCEPT": "application/json"}):
            with self.subTest(headers=headers):
                response = self.client.post(reverse("region_create"), {"description": "UP"}, **headers)
                self.assertEqual(response.status_code, 503)
                self.assertEqual(response.json()["code"], "backup_in_progress")
                self.assertIn("cannot save changes", response.json()["error"])
        self.assertEqual(Region.objects.count(), 0)

    def test_edit_and_delete_are_refused_too(self):
        region = Region.objects.create(description="UP")
        self.set_pause()
        put = self.client.put(reverse("region_edit", args=[region.pk]), '{"description": "MP"}',
                              content_type="application/json")
        gone = self.client.delete(reverse("region_delete", args=[region.pk]), **AJAX)
        self.assertEqual((put.status_code, gone.status_code), (503, 503))
        self.assertEqual(list(Region.objects.values_list("description", flat=True)), ["UP"])

    def test_the_django_admin_and_changing_a_password_are_paused_as_well(self):
        self.set_pause()
        for url in ("/admin/broiler/region/add/", reverse("update_password")):
            with self.subTest(url=url):
                self.assertEqual(self.client.post(url, {"description": "UP"}).status_code, 503)
        self.assertEqual(Region.objects.count(), 0)

    def test_a_phone_save_gets_the_phone_error_shape_and_is_not_remembered_as_done(self):
        from api.models import IdempotencyRecord
        self.set_pause()
        response = self.client.post("/api/v1/devices/register", {}, content_type="application/json",
                                    HTTP_IDEMPOTENCY_KEY="round-1")
        self.assertEqual(response.status_code, 503)           # 503: the phone keeps it and retries
        self.assertEqual(response.json()["error"]["code"], "backup_in_progress")
        self.assertEqual(IdempotencyRecord.objects.count(), 0)

    def test_held_after_a_backup_says_it_is_for_an_update(self):
        self.set_pause(starts=-120, ends=None, kept=True)
        response = self.client.post(reverse("region_create"), {"description": "UP"}, **AJAX)
        self.assertIn("system update", response.json()["error"])


@override_settings(ROOT_URLCONF="databackup.tests.urls_writes")
class SavingByLookingTests(BackupSetup, TransactionTestCase):
    """Not wrapped in a test transaction, so that a refusal behaves as it does on the live ERP."""

    def setUp(self):
        super().setUp()
        self.client.force_login(self.superuser())

    def test_a_page_that_saves_when_opened_saves_nothing_during_a_pause(self):
        self.set_pause()
        response = self.client.get("/test/saves-when-opened/", HTTP_SEC_FETCH_DEST="document")
        self.assertContains(response, "Your change was not saved", status_code=503)
        self.assertEqual(Region.objects.count(), 0)

    def test_the_same_for_the_phone(self):
        self.set_pause()
        response = self.client.get("/api/v1/test-saves-when-opened/")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["code"], "backup_in_progress")
        self.assertEqual(Region.objects.count(), 0)

    def test_without_a_pause_it_works_as_before(self):
        self.assertEqual(self.client.get("/test/saves-when-opened/").status_code, 200)
        self.assertEqual(Region.objects.count(), 1)

    def test_which_statements_count_as_writing_and_which_tables_are_let_through(self):
        for sql, table in [('INSERT INTO "broiler_region" ("code") VALUES (%s)', "broiler_region"),
                           ('  update public.sales_customer set x = 1', "sales_customer"),
                           ('DELETE FROM ONLY "auth_user" WHERE id = 1', "auth_user"),
                           ('TRUNCATE TABLE "layer_layerflock"', "layer_layerflock"),
                           ('SELECT * FROM "broiler_region" FOR UPDATE', None),
                           ('SAVEPOINT "s1"', None)]:
            with self.subTest(sql=sql):
                self.assertEqual(pause.written_table(sql), table)
        self.assertTrue("django_session".startswith(pause.VIEWING_TABLE_PREFIXES))
        self.assertFalse("auth_user".startswith(pause.VIEWING_TABLE_PREFIXES))


class StillWorkingTests(PauseBase):
    def test_pages_can_be_viewed(self):
        services.request_backup(self.owner, starts_at=timezone.now())    # as a real pause begins
        self.assertTrue(pause.is_paused())
        for name in ("home", "region", "region_list", "data_backup"):
            with self.subTest(page=name):
                self.assertEqual(self.client.get(reverse(name)).status_code, 200)

    def test_signing_in_and_out_work(self):
        self.set_pause()
        self.client.logout()
        response = self.client.post(reverse("login"), {"username": "owner", "password": "Secret-pass-1"})
        self.assertNotEqual(response.status_code, 503)
        self.assertIn("_auth_user_id", self.client.session)
        phone = self.client.post("/api/v1/auth/login", {"username": "owner", "password": "Secret-pass-1"},
                                 content_type="application/json")
        self.assertEqual(phone.status_code, 200, phone.content[:300])

    def test_device_readings_are_not_turned_away_by_the_pause(self):
        self.set_pause()
        for url in ("/api/tracking/webhook/999999/", "/environmental-monitoring/api/ingest/",
                    "/api/v1/sync/heartbeat"):
            with self.subTest(url=url):
                self.assertNotEqual(self.client.post(url, {}, content_type="application/json").status_code, 503)

    def test_an_outside_clock_is_told_skipped_not_failed(self):
        self.set_pause()
        response = self.client.post("/tasks/alert-scan/")
        self.assertEqual(response.status_code, 200)
        self.assertIn("skipped", response.json())

    def test_scheduled_jobs_that_change_records_skip_while_paused(self):
        self.set_pause()
        for command in ("run_alert_scan", "send_scheduled_notifications", "purge_idempotency",
                        "send_layer_summary"):
            with self.subTest(command=command):
                out = StringIO()
                call_command(command, stdout=out)
                self.assertIn("Skipped: entries are paused", out.getvalue())

    def test_if_the_state_cannot_be_read_nobody_is_locked_out(self):
        from unittest import mock
        self.set_pause()
        with mock.patch.object(pause, "_one", side_effect=RuntimeError("no table yet")), \
                self.assertLogs("databackup.pause", "ERROR"):
            self.assertEqual(self.client.post(reverse("region_create"), {"description": "UP"}).status_code, 201)


class PreparingTests(PauseBase):
    def test_settings_records_that_pages_make_on_first_opening_are_made_when_a_backup_is_announced(self):
        from django.apps import apps
        makers = [m for m in apps.get_models() if callable(getattr(m, "get_solo", None))]
        self.assertGreater(len(makers), 10)
        services.request_backup(self.owner)
        self.assertEqual([m._meta.label for m in makers if not m.objects.exists()], [])


class EndingTests(PauseBase):
    def test_cancel_ends_the_backup_and_the_pause(self):
        run = services.request_backup(self.owner)
        self.assertTrue(services.cancel(self.owner))
        run.refresh_from_db()
        self.assertEqual(run.status, BackupRun.CANCELLED)
        self.assertEqual(pause.current().phase, pause.IDLE)
        self.assertFalse(services.cancel(self.owner))

    def test_resume_ends_a_held_pause(self):
        run = self.make_run()
        self.set_pause(starts=-60, ends=None, kept=True, run=run)
        self.assertTrue(services.resume(self.owner))
        self.assertFalse(pause.is_paused())
        self.assertTrue(BackupEvent.objects.filter(action="Resumed entries", run=run).exists())

    def test_the_server_command_resumes_when_the_page_cannot_be_used(self):
        self.set_pause(starts=-60, ends=None, kept=True)
        out = StringIO()
        call_command("resume_entries", stdout=out)
        self.assertIn("Entries have resumed", out.getvalue())
        self.assertFalse(pause.is_paused())
        self.assertEqual(PauseState.objects.get().starts_at, None)
