"""The nightly feed-ledger check an outside scheduler calls.

It is reachable by anyone who knows the URL (the repository is public), looks
at business records, and must never repair anything by itself. So these tests
are about: who may call it, that it detects a drift and says so once, that
repeating it does not pile up alerts or rows, that it never writes to the
ledger, and that one bad batch does not hide the others.
"""
from unittest import mock

from django.db.models import F
from django.test import TestCase, override_settings

from alerts.models import Alert
from broiler.models import DailyEntry, FeedLedgerIssue as Issue, FeedRequirementLedger as L
from broiler.services import feed_ledger as fl
from broiler.services import feed_ledger_reconcile as rec
from broiler.test_feed_ledger_hardening import Hard

URL = "/tasks/reconcile-feed-ledger/"
TOKEN = "a-long-random-string"


def post(client, token=TOKEN):
    headers = {"HTTP_X_ALERT_SCAN_TOKEN": token} if token else {}
    return client.post(URL, **headers)


@override_settings(ALERT_SCAN_TOKEN=TOKEN)
class AuthenticationTests(Hard, TestCase):
    def setUp(self):
        self.build()

    def test_the_right_token_runs_the_check(self):
        r = post(self.client)
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.json()["ok"])

    def test_a_wrong_token_is_a_404_not_a_403(self):
        self.assertEqual(post(self.client, "nope").status_code, 404)

    def test_no_token_is_a_404(self):
        self.assertEqual(post(self.client, None).status_code, 404)

    def test_a_get_is_refused(self):
        self.assertEqual(self.client.get(URL, HTTP_X_ALERT_SCAN_TOKEN=TOKEN).status_code, 405)

    def test_a_logged_in_user_without_the_token_gets_nothing(self):
        from django.contrib.auth import get_user_model
        self.client.force_login(get_user_model().objects.create_superuser("root", "r@x.com", "Str0ng!Pass"))
        self.assertEqual(post(self.client, None).status_code, 404)

    @override_settings(ALERT_SCAN_TOKEN="")
    def test_with_no_token_configured_the_endpoint_does_not_exist(self):
        self.assertEqual(post(self.client, "").status_code, 404)
        self.assertEqual(post(self.client, TOKEN).status_code, 404)

    def test_a_refused_call_checks_nothing(self):
        with mock.patch.object(rec, "reconcile_all") as run:
            post(self.client, "nope")
        run.assert_not_called()


@override_settings(ALERT_SCAN_TOKEN=TOKEN)
class DetectionTests(Hard, TestCase):
    def setUp(self):
        self.build()
        with self.commit():
            self.e = self.entry(2, mortality=3)

    def drift(self):
        """A change that bypasses the signals: the ledger no longer matches."""
        DailyEntry.objects.filter(pk=self.e.pk).update(mortality=F("mortality") + 40)

    def mismatch_alerts(self):
        return Alert.objects.filter(event_type="feedledgerissue_created").count()

    def test_agreeing_records_report_ok_and_open_nothing(self):
        r = post(self.client).json()
        self.assertEqual((r["ok"], r["mismatched"], r["failed"], r["checked"]), (True, 0, 0, 1))
        self.assertEqual(Issue.objects.filter(kind=Issue.KIND_MISMATCH).count(), 0)

    def test_a_drift_is_detected_recorded_and_announced(self):
        self.drift()
        r = post(self.client)
        body = r.json()
        self.assertEqual(r.status_code, 200)               # the check ran; the alert is the signal
        self.assertEqual((body["ok"], body["mismatched"]), (False, 1))
        self.assertEqual(body["mismatched_batches"], [self.batch.id])
        issue = Issue.objects.get(kind=Issue.KIND_MISMATCH, resolved_at__isnull=True)
        self.assertEqual((issue.batch_id, issue.occurrences), (self.batch.id, 1))
        self.assertEqual(self.mismatch_alerts(), 1)

    def test_it_never_repairs_the_ledger(self):
        self.drift()
        before = list(L.objects.order_by("id").values_list("id", flat=True))
        with mock.patch.object(fl, "sync_batch", side_effect=AssertionError("repair attempted")), \
                mock.patch.object(fl, "sync_batch_safely", side_effect=AssertionError("repair attempted")):
            post(self.client)
            post(self.client)
        self.assertEqual(list(L.objects.order_by("id").values_list("id", flat=True)), before)

    def test_repeated_runs_count_sightings_but_do_not_pile_up_alerts(self):
        self.drift()
        for _ in range(3):
            post(self.client)
        issues = Issue.objects.filter(kind=Issue.KIND_MISMATCH)
        self.assertEqual(issues.count(), 1)
        self.assertEqual(issues.get().occurrences, 3)
        self.assertEqual(self.mismatch_alerts(), 1)

    def test_an_issue_closes_itself_once_the_ledger_is_repaired_by_a_person(self):
        self.drift()
        post(self.client)
        fl.sync_batch(self.batch.id, "repaired by hand")          # the person's decision
        body = post(self.client).json()
        self.assertTrue(body["ok"])
        self.assertEqual(Issue.objects.filter(kind=Issue.KIND_MISMATCH, resolved_at__isnull=True).count(), 0)

    def test_a_drift_that_comes_back_opens_a_new_issue_and_a_new_alert(self):
        self.drift()
        post(self.client)
        fl.sync_batch(self.batch.id, "repaired by hand")
        post(self.client)
        self.drift()
        post(self.client)
        self.assertEqual(Issue.objects.filter(kind=Issue.KIND_MISMATCH).count(), 2)
        self.assertEqual(self.mismatch_alerts(), 2)

    def test_the_answer_carries_counts_and_batch_numbers_only(self):
        self.drift()
        body = post(self.client).json()
        self.assertEqual(set(body), {"ok", "checked", "mismatched", "failed", "mismatched_batches",
                                     "failed_batches", "seconds", "open_issues"})

    def test_the_run_is_logged_with_its_time_and_counts(self):
        self.drift()
        with self.assertLogs("broiler.services.feed_ledger_reconcile", level="INFO") as cm:
            post(self.client)
        text = "\n".join(cm.output)
        self.assertIn("checked 1 batches, 1 mismatched, 0 could not be checked", text)
        self.assertRegex(text, r"in \d+\.\d\ds")
        self.assertIn(str([self.batch.id]), text)               # which batches differ


@override_settings(ALERT_SCAN_TOKEN=TOKEN)
class ErrorHandlingTests(Hard, TestCase):
    def setUp(self):
        self.build()
        self.b2 = self.second_batch(n=1000)

    def test_one_batch_that_cannot_be_checked_does_not_hide_the_others(self):
        real = rec.reconcile_batch

        def flaky(batch, *a, **k):
            if batch.pk == self.b2.pk:
                raise RuntimeError("boom")
            return real(batch, *a, **k)

        with mock.patch.object(rec, "reconcile_batch", side_effect=flaky), \
                self.assertLogs("broiler.services.feed_ledger_reconcile", level="ERROR"):
            r = post(self.client)
        body = r.json()
        self.assertEqual(r.status_code, 500)                  # so the scheduler goes red
        self.assertEqual((body["ok"], body["checked"], body["failed"]), (False, 1, 1))
        self.assertEqual(body["failed_batches"], [self.b2.id])

    def test_a_crash_of_the_whole_check_is_a_500_that_names_no_detail(self):
        with mock.patch.object(rec, "detect_only", side_effect=RuntimeError("secret detail")), \
                self.assertLogs("api.tasks", level="ERROR"):
            r = post(self.client)
        self.assertEqual(r.status_code, 500)
        self.assertNotIn("secret detail", r.content.decode())

    def test_a_run_already_in_progress_is_skipped_not_doubled(self):
        with mock.patch.object(rec, "detect_only", return_value=None):
            r = post(self.client)
        self.assertEqual(r.status_code, 409)

    def test_the_lock_is_released_after_a_run(self):
        from django.db import connection
        rec.detect_only()
        with connection.cursor() as cur:
            cur.execute("SELECT pg_try_advisory_lock(%s)", [rec._LOCK_KEY])
            self.assertTrue(cur.fetchone()[0])
            cur.execute("SELECT pg_advisory_unlock(%s)", [rec._LOCK_KEY])

    def test_the_lock_is_released_even_when_the_run_fails(self):
        from django.db import connection
        with mock.patch.object(rec, "reconcile_all", side_effect=RuntimeError("x")):
            with self.assertRaises(RuntimeError):
                rec.detect_only()
        with connection.cursor() as cur:
            cur.execute("SELECT pg_try_advisory_lock(%s)", [rec._LOCK_KEY])
            self.assertTrue(cur.fetchone()[0])
            cur.execute("SELECT pg_advisory_unlock(%s)", [rec._LOCK_KEY])


class CommandStillBehavesTests(Hard, TestCase):
    def test_the_command_exits_nonzero_when_a_batch_cannot_be_checked(self):
        from io import StringIO

        from django.core.management import call_command
        self.build()
        with mock.patch.object(rec, "reconcile_batch", side_effect=RuntimeError("boom")), \
                self.assertLogs("broiler.services.feed_ledger_reconcile", level="ERROR"):
            with self.assertRaises(SystemExit) as cm:
                call_command("reconcile_feed_ledger", stdout=StringIO(), stderr=StringIO())
        self.assertEqual(cm.exception.code, 1)
