"""The Data Backup page: who may use it, and what each button does."""
import datetime
import os
from unittest import mock

from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from alerthub.models import Notification
from databackup import pause, services, storage
from databackup.models import BackupEvent, BackupRun, BackupSettings
from databackup.tests.helpers import BackupSetup

ACTIONS = ("data_backup_start", "data_backup_cancel", "data_backup_resume", "data_backup_settings")


class PageBase(BackupSetup, TestCase):
    def setUp(self):
        super().setUp()
        self.owner = self.superuser()
        self.client.force_login(self.owner)

    def stored(self, **extra):
        run = self.make_run(file_name="hitech-bims-test.dump.htbk", size=6, **extra)
        with open(os.path.join(self.folder, run.file_name), "wb") as out:
            out.write(b"sealed")
        return run


class WhoTests(PageBase):
    def urls(self):
        run = self.stored()
        return [reverse(n) for n in ACTIONS] + [reverse("data_backup_download", args=[run.pk])]

    def test_only_a_superuser_gets_in_whatever_else_a_person_may_do(self):
        urls = self.urls()
        for user in (self.user(), self.user("manager", is_staff=True)):
            self.client.force_login(user)
            with self.subTest(user=user.username):
                self.assertEqual(self.client.get(reverse("data_backup")).status_code, 403)
                for url in urls:
                    self.assertEqual(self.client.post(url, {"password": "Secret-pass-1"}).status_code, 403, url)
        self.assertEqual(BackupRun.objects.exclude(status=BackupRun.SUCCESS).count(), 0)

    def test_someone_not_signed_in_is_sent_to_sign_in(self):
        self.client.logout()
        for url in [reverse("data_backup"), *self.urls()]:
            self.client.logout()
            response = self.client.post(url) if url != reverse("data_backup") else self.client.get(url)
            self.assertEqual(response.status_code, 302, url)
            self.assertIn("/login/", response["Location"])

    def test_not_while_viewing_as_someone_else_even_another_superuser(self):
        other = self.superuser("second")
        self.client.force_login(other)
        session = self.client.session
        session["impersonator_id"] = self.owner.pk
        session["impersonator_can_write"] = True
        session.save()
        self.assertEqual(self.client.get(reverse("data_backup")).status_code, 403)
        self.assertEqual(self.client.post(reverse("data_backup_start")).status_code, 403)

    def test_the_buttons_only_answer_to_post(self):
        for name in ACTIONS:
            self.assertEqual(self.client.get(reverse(name)).status_code, 405, name)

    def test_the_menu_shows_data_backup_to_superusers_only(self):
        link = f'href="{reverse("data_backup")}"'
        self.assertContains(self.client.get(reverse("home")), link)
        self.client.force_login(self.user())
        self.assertNotContains(self.client.get(reverse("home")), link)


class ButtonTests(PageBase):
    def test_back_up_now_warns_first_then_pauses(self):
        before = timezone.now()
        self.assertRedirects(self.client.post(reverse("data_backup_start")), reverse("data_backup"))
        run = BackupRun.objects.get()
        self.assertEqual((run.status, run.requested_by, run.keep_paused), (BackupRun.WAITING, self.owner, False))
        self.assertAlmostEqual((run.starts_at - before).total_seconds(), 300, delta=5)
        state = pause.current()
        self.assertEqual(state.phase, pause.WARNING)
        self.assertEqual(state.ends_at - state.starts_at, datetime.timedelta(minutes=15))

    def test_back_up_and_keep_paused_is_remembered(self):
        self.client.post(reverse("data_backup_start"), {"keep_paused": "1"})
        self.assertTrue(BackupRun.objects.get().keep_paused)
        self.assertTrue(pause.current().kept)

    def test_only_one_backup_at_a_time_and_none_while_entries_are_held(self):
        self.client.post(reverse("data_backup_start"))
        response = self.client.post(reverse("data_backup_start"), follow=True)
        self.assertContains(response, "already waiting or running")
        self.assertEqual(BackupRun.objects.count(), 1)
        services.cancel()
        self.set_pause(starts=-30, ends=None, kept=True)
        self.assertContains(self.client.post(reverse("data_backup_start"), follow=True), "Resume entries first")
        self.assertEqual(BackupRun.objects.count(), 1)

    def test_cancel_and_resume_work_during_a_pause(self):
        services.request_backup(self.owner, starts_at=timezone.now())
        self.assertTrue(pause.is_paused())
        self.client.post(reverse("data_backup_cancel"))
        self.assertFalse(pause.is_paused())
        self.set_pause(starts=-30, ends=None, kept=True)
        self.client.post(reverse("data_backup_resume"))
        self.assertFalse(pause.is_paused())

    def test_without_a_passphrase_nothing_starts_and_the_page_says_why(self):
        with self.settings(BACKUP_PASSPHRASE="short"):
            page = self.client.get(reverse("data_backup"))
            self.assertContains(page, "Backups cannot be taken yet")
            self.assertContains(page, "BACKUP_PASSPHRASE")
            self.assertContains(self.client.post(reverse("data_backup_start"), follow=True), "BACKUP_PASSPHRASE")
        self.assertEqual(BackupRun.objects.count(), 0)
        self.assertFalse(pause.is_paused())

    def test_an_old_pg_dump_or_a_public_backup_folder_stops_it(self):
        with mock.patch("databackup.pgtools.major_version", return_value=9):
            self.assertTrue(any("is version 9" in p for p in services.problems()))
        with mock.patch("databackup.pgtools.find", return_value=None):
            self.assertTrue(any("were not found" in p for p in services.problems()))
        from django.conf import settings
        with self.settings(BACKUP_DIR=os.path.join(settings.MEDIA_ROOT, "backups")):
            self.assertTrue(any("website serves" in p for p in services.problems()))

    def test_if_the_backup_process_cannot_start_entries_are_not_left_waiting_for_it(self):
        with mock.patch("databackup.runner.start", side_effect=OSError("no")), self.assertLogs("databackup"):
            with self.assertRaises(services.BackupRefused):
                services.request_backup(self.owner)
        self.assertEqual(BackupRun.objects.get().status, BackupRun.FAILED)
        self.assertEqual(pause.current().phase, pause.IDLE)

    def test_the_settings_save_within_their_limits(self):
        values = {"nightly_enabled": "on", "nightly_time": "01:30", "warning_minutes": 10,
                  "max_minutes": 20, "retention_days": 45}
        self.client.post(reverse("data_backup_settings"), values)
        config = BackupSettings.load()
        self.assertEqual((config.nightly_time, config.warning_minutes, config.max_minutes, config.retention_days),
                         (datetime.time(1, 30), 10, 20, 45))
        self.assertTrue(BackupEvent.objects.filter(action="Changed the settings").exists())
        bad = dict(values, max_minutes=500, retention_days=0)
        response = self.client.post(reverse("data_backup_settings"), bad, follow=True)
        self.assertContains(response, "Stop a backup after (minutes)")
        self.assertEqual(BackupSettings.load().max_minutes, 20)

    def test_the_page_lists_history_and_warns_when_no_scheduler_is_running(self):
        self.stored()
        self.make_run(status=BackupRun.FAILED, error="pg_dump failed: boom")
        page = self.client.get(reverse("data_backup"))
        self.assertContains(page, "pg_dump failed: boom")
        self.assertContains(page, "the backup scheduler is not running")
        self.assertContains(page, "js-download", count=2)        # one button, and the script that opens it
        BackupSettings.objects.filter(pk=1).update(scheduler_seen_at=timezone.now())
        self.assertNotContains(self.client.get(reverse("data_backup")), "scheduler is not running")


class DownloadTests(PageBase):
    def get(self, run, password="Secret-pass-1", **extra):
        return self.client.post(reverse("data_backup_download", args=[run.pk]), {"password": password}, **extra)

    def test_the_right_password_gives_the_file_and_is_recorded(self):
        run = self.stored()
        response = self.get(run)
        self.assertEqual(response.status_code, 200)
        self.assertEqual(b"".join(response.streaming_content), b"sealed")
        self.assertIn("attachment", response["Content-Disposition"])
        self.assertIn("no-store", response["Cache-Control"])
        self.assertTrue(BackupEvent.objects.filter(action="Downloaded a backup", run=run, user=self.owner).exists())

    def test_a_wrong_password_gives_nothing_and_five_make_you_wait(self):
        run = self.stored()
        for _ in range(5):
            self.assertRedirects(self.get(run, "guess"), reverse("data_backup"))
        response = self.get(run, follow=True)
        self.assertContains(response, "Too many wrong passwords")
        self.assertEqual(BackupEvent.objects.filter(action="Wrong password for a download").count(), 5)
        self.assertFalse(BackupEvent.objects.filter(action="Downloaded a backup").exists())

    def test_a_download_works_during_a_pause(self):
        run = self.stored()
        self.set_pause(starts=-30, ends=None, kept=True)
        self.assertEqual(self.get(run).status_code, 200)

    def test_nothing_to_download_for_a_failed_removed_or_missing_file(self):
        failed = self.make_run(status=BackupRun.FAILED)
        removed = self.make_run(file_name="x.htbk", removed_at=timezone.now())
        missing = self.make_run(file_name="not-there.htbk")
        for run in (failed, removed, missing):
            self.assertContains(self.get(run, follow=True), "no longer available")

    def test_the_backup_folder_is_not_one_the_website_serves(self):
        files = storage.get_storage()
        self.assertEqual(os.path.abspath(files.location), os.path.abspath(self.folder))
        self.assertIsNone(storage.folder_problem())

    def test_two_folder_checks_at_once_do_not_trip_over_each_other(self):
        """The page, the backup process and the scheduler all check the folder, and the page reloads just as a
        backup starts. One check run in the middle of another must not make either say it cannot write."""
        real_remove = os.remove
        other = []

        def remove_after_another_check(path):
            if not other:                       # another process runs its whole check just now
                other.append("running")
                other[0] = storage.folder_problem()
            real_remove(path)

        with mock.patch("databackup.storage.os.remove", side_effect=remove_after_another_check):
            mine = storage.folder_problem()
        self.assertEqual((mine, other), (None, [None]))
        self.assertEqual(os.listdir(self.folder), [])

    def test_a_folder_that_was_written_to_is_writable_even_if_the_test_file_cannot_be_removed(self):
        with mock.patch("databackup.storage.os.remove", side_effect=PermissionError("in use")):
            self.assertIsNone(storage.folder_problem())

    def test_a_folder_that_cannot_be_written_to_still_stops_it(self):
        with mock.patch("builtins.open", side_effect=PermissionError("denied")):
            self.assertIn("cannot write", storage.folder_problem())

    def test_on_spaces_backups_are_private_with_no_public_address(self):
        with self.settings(USE_SPACES=True, AWS_DEFAULT_ACL="public-read", AWS_QUERYSTRING_AUTH=False,
                           AWS_STORAGE_BUCKET_NAME="bucket", AWS_S3_OBJECT_PARAMETERS={"CacheControl": "x"}):
            files = storage.get_storage()
        self.assertEqual((files.default_acl, files.querystring_auth, files.location),
                         ("private", True, "backups"))


class RunnerTests(PageBase):
    def test_the_backup_process_is_started_on_its_own_and_what_it_says_is_kept(self):
        from databackup import runner
        run = self.make_run(status=BackupRun.WAITING)
        with self.settings(BACKUP_RUNNER="process", BASE_DIR=self.folder),                 mock.patch("databackup.runner.subprocess.Popen") as started:
            runner.start(run)
        command, options = started.call_args.args[0], started.call_args.kwargs
        self.assertEqual(command[-2:], ["run_backup", str(run.pk)])
        self.assertEqual(options["stdout"].name, os.path.join(self.folder, "logs", "backup-process.log"))
        self.assertIs(options["stdout"], options["stderr"])
        self.assertTrue(options["stdout"].closed)                  # the web server does not hold it open
        self.assertTrue(options.get("creationflags") or options.get("start_new_session"))


class NoticeTests(PageBase):
    def status(self):
        self.client.logout()                                    # it is asked without cookies
        return self.client.get(reverse("data_backup_status")).json()

    def test_what_the_notice_is_told(self):
        self.assertEqual(self.status()["phase"], "idle")
        run = services.request_backup(self.owner)
        data = self.status()
        self.assertEqual((data["phase"], data["run"]), ("warning", run.pk))
        self.assertTrue(290 <= data["starts_in"] <= 300)
        self.set_pause(run=run)
        self.assertIn("cannot save changes", self.status()["message"])
        services.cancel(self.owner)
        self.assertEqual(self.status()["last"], {"id": run.pk, "status": "cancelled"})

    def test_it_tells_nothing_about_who_or_where(self):
        services.request_backup(self.owner, starts_at=timezone.now())
        self.assertEqual(set(self.status()), {"phase", "kept", "run", "starts_in", "message", "last"})

    def test_signed_in_pages_carry_the_notice_and_the_sign_in_page_does_not(self):
        self.assertContains(self.client.get(reverse("home")), "js/backup_notice.js")
        self.client.logout()
        self.assertNotContains(self.client.get(reverse("login")), "backup_notice")


class FailureAlertTests(PageBase):
    def test_a_failed_backup_alerts_the_superusers_only(self):
        self.user()
        run = services.request_backup(self.owner)
        with self.assertLogs("databackup.services", "ERROR"):
            services.fail(run.pk, "disk full")
        alert = Notification.objects.get(rule__rule_key="system.backup_failed")
        self.assertIn("disk full", alert.message)
        self.assertEqual([r.user for r in alert.recipients.all()], [self.owner])

    def test_a_backup_whose_process_died_is_given_up_on_and_entries_resume(self):
        run = services.request_backup(self.owner, starts_at=timezone.now())
        BackupRun.objects.filter(pk=run.pk).update(
            heartbeat_at=timezone.now() - datetime.timedelta(seconds=200))
        with self.assertLogs("databackup.services", "ERROR"):
            self.client.get(reverse("data_backup_status"))
        run.refresh_from_db()
        self.assertEqual(run.status, BackupRun.FAILED)
        self.assertIn("stopped without finishing", run.error)
        self.assertFalse(pause.is_paused())
        self.assertEqual(Notification.objects.filter(rule__rule_key="system.backup_failed").count(), 1)

    def test_a_backup_that_is_alive_is_left_alone(self):
        run = services.request_backup(self.owner)
        services.reap()
        run.refresh_from_db()
        self.assertEqual(run.status, BackupRun.WAITING)
