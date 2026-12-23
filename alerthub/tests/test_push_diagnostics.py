"""What the log says when Expo reports a push was not delivered.

Expo answers a failed delivery with a code (``DeveloperError``), a message and a
"fault". The server used to keep only the code, so a run of ``DeveloperError``
lines could not say whether the Firebase setup, a phone or the message was at
fault. These pin the additions — and, as carefully, what did *not* change: the
code that is stored and compared, which phones are forgotten, and that an alert
whose push failed is still in the bell.

No test here can send a push: ``requests.post`` is replaced wherever Expo would
be called.
"""
import json
from unittest import mock

from django.contrib.auth.models import User
from django.test import SimpleTestCase, TestCase
from rest_framework.test import APIClient

from alerthub.models import Notification, NotificationRecipient
from alerthub.push import check_receipts, send_alert_push
from notification.models import DeviceToken
from notification.push import (Refusal, _clean, _refusal, get_receipts,
                               refusal_kind, send_push)

TOKEN = "ExponentPushToken[AbCdEfGhIjKlMnOpQrStUv]"
PROVIDER_SETUP = "DeveloperError [provider setup]"


def expo(body, status=200):
    """Stand in for Expo's answer. Nothing is sent anywhere."""
    answer = mock.Mock(status_code=status, content=b"x")
    answer.json.return_value = body
    return mock.patch("notification.push.requests.post", return_value=answer)


def failed(error="DeveloperError", **extra):
    return {"status": "error", "message": extra.pop("message", "The request was refused."),
            "details": {"error": error, **extra}}


class RefusalTextTests(SimpleTestCase):
    def test_it_is_the_code_to_everything_that_compares_or_stores_it(self):
        refusal = _refusal(failed("DeviceNotRegistered"))
        self.assertIsInstance(refusal, Refusal)
        self.assertEqual(refusal, "DeviceNotRegistered")
        self.assertEqual(hash(refusal), hash("DeviceNotRegistered"))
        self.assertEqual(json.dumps({"errors": [refusal]}), '{"errors": ["DeviceNotRegistered"]}')
        self.assertEqual({refusal}, {"DeviceNotRegistered"})

    def test_the_code_falls_back_as_it_always_did(self):
        self.assertEqual(_refusal({"status": "error", "message": "Nope"}), "Nope")
        self.assertEqual(_refusal({"status": "error"}), "refused")

    def test_the_detail_names_the_code_whose_fault_and_what_expo_said(self):
        ticket = failed(fault="developer", httpStatus=404, message="Something about FCM")
        self.assertEqual(
            _refusal(ticket).detail,
            "DeveloperError [provider setup] fault=developer http=404 - Something about FCM")

    def test_codes_are_told_apart_by_whose_problem_they_are(self):
        self.assertEqual(refusal_kind("DeviceNotRegistered"), "phone no longer registered")
        for code in ("DeveloperError", "InvalidCredentials", "MismatchSenderId", "InvalidProviderToken"):
            self.assertEqual(refusal_kind(code), "provider setup", code)
        self.assertEqual(refusal_kind("MessageTooBig"), "message payload")
        self.assertEqual(refusal_kind("MessageRateExceeded"), "rate limit")
        self.assertEqual(refusal_kind("SomethingNew"), "other")

    def test_the_tickets_details_are_never_copied_whole(self):
        """Expo puts the phone's token in ``details``; only named fields are read."""
        ticket = failed(fault="developer", expoPushToken=TOKEN, extra="SHOULD-NOT-APPEAR")
        self.assertNotIn("AbCdEf", _refusal(ticket).detail)
        self.assertNotIn("SHOULD-NOT-APPEAR", _refusal(ticket).detail)


class SanitisingTests(SimpleTestCase):
    def test_a_push_token_in_expos_message_is_hidden(self):
        text = '"%s" is not a registered push notification recipient' % TOKEN
        self.assertEqual(_clean(text), '"[token]" is not a registered push notification recipient')
        self.assertNotIn("AbCdEf", _refusal(failed(message=text)).detail)

    def test_keys_credentials_and_headers_are_hidden(self):
        for secret in (
            "Bearer ya29.a0AfH6SMBxyz_abcdefghijklmnop",
            "ya29.a0AfH6SMBxyz_abcdefghijklmnop",
            "AIzaSyD-9tSrke72PouQMnMX-a7eZSW0jkFMBWY",
            "Authorization: Basic dXNlcjpwYXNz",
            "private_key: abc123",
            "-----BEGIN PRIVATE KEY-----\nMIIEvQIBADANBgkqhkiG9w0B\n-----END PRIVATE KEY-----",
            "QUJDREVGR0hJSktMTU5PUFFSU1RVVldYWVowMTIzNDU2Nzg5",   # any long opaque string
        ):
            cleaned = _clean("failed with %s today" % secret)
            self.assertNotIn(secret.split()[-1][:12], cleaned, secret)
            self.assertIn("[redacted]", cleaned, secret)
            self.assertTrue(cleaned.startswith("failed with ") and cleaned.endswith(" today"), cleaned)

    def test_it_is_one_short_line(self):
        cleaned = _clean("line one\nline two\t\x00end " + "word " * 100)
        self.assertNotIn("\n", cleaned)
        self.assertNotIn("\x00", cleaned)
        self.assertLessEqual(len(cleaned), 203)
        self.assertTrue(cleaned.endswith("..."))

    def test_ordinary_text_is_left_alone(self):
        self.assertEqual(_clean("Unable to deliver the message"), "Unable to deliver the message")


class MissingCodeFallbackTests(SimpleTestCase):
    """With no ``details.error``, Expo's sentence stands in for the code — and is stored and logged."""

    def test_the_sentence_that_stands_in_for_the_code_is_cleaned(self):
        sentence = '"%s" is not a registered push notification recipient' % TOKEN
        refusal = _refusal({"status": "error", "message": sentence})
        self.assertEqual(refusal, '"[token]" is not a registered push notification recipient')
        self.assertNotIn("AbCdEf", refusal)
        self.assertNotIn("AbCdEf", refusal.detail)
        self.assertNotIn("ExponentPushToken", refusal.detail)

    def test_the_log_detail_says_the_sentence_once(self):
        refusal = _refusal({"status": "error", "message": "The recipient could not be reached"})
        self.assertEqual(refusal.detail, "The recipient could not be reached [other]")

    def test_a_credential_in_that_sentence_is_hidden_too(self):
        refusal = _refusal({"status": "error",
                            "message": "FCM said: Authorization: Bearer ya29.a0AfH6SMBxyz_abcdefghijklmnop"})
        self.assertNotIn("ya29", refusal)
        self.assertNotIn("ya29", refusal.detail)
        self.assertIn("[redacted]", refusal)

    def test_it_is_kept_short(self):
        self.assertLessEqual(len(_refusal({"status": "error", "message": "word " * 200})), 203)

    def test_a_real_code_and_the_old_fallbacks_are_untouched(self):
        self.assertEqual(_refusal(failed("DeviceNotRegistered")), "DeviceNotRegistered")
        self.assertEqual(_refusal(failed("DeveloperError")), "DeveloperError")
        self.assertEqual(_refusal({"status": "error", "message": "Nope"}), "Nope")
        self.assertEqual(_refusal({"status": "error"}), "refused")


class SendPathTests(SimpleTestCase):
    def test_a_refused_message_keeps_its_code_and_adds_a_log_line_without_the_token(self):
        body = {"data": [failed(fault="developer", message='"%s" could not be sent' % TOKEN)]}
        with expo(body), self.assertLogs("notification.push", "WARNING") as logs:
            result = send_push([TOKEN], "T", "B")
        self.assertEqual(result["error"], "DeveloperError")           # unchanged
        self.assertEqual((result["refused"], result["dead"], result["sent"]), ([TOKEN], [], 0))
        text = "\n".join(logs.output)
        self.assertIn("push: Expo refused a message: " + PROVIDER_SETUP + " fault=developer", text)
        self.assertNotIn("AbCdEf", text)
        self.assertIn("1 of 1 not accepted by Expo: DeveloperError", text)   # the old line

    def test_a_dead_phone_is_still_dead_not_refused(self):
        body = {"data": [failed("DeviceNotRegistered")]}
        with expo(body), self.assertLogs("notification.push", "WARNING") as logs:
            result = send_push([TOKEN], "T", "B")
        self.assertEqual((result["dead"], result["refused"]), ([TOKEN], []))
        self.assertIn("DeviceNotRegistered [phone no longer registered]", "\n".join(logs.output))

    def test_one_line_per_distinct_reason_not_per_phone(self):
        tokens = ["ExponentPushToken[%02d]" % n for n in range(5)]
        with expo({"data": [failed(fault="developer") for _ in tokens]}), \
                self.assertLogs("notification.push", "WARNING") as logs:
            send_push(tokens, "T", "B")
        self.assertEqual(sum("Expo refused a message" in line for line in logs.output), 1)

    def test_a_refusal_with_no_code_does_not_put_the_token_in_the_result_or_the_log(self):
        sentence = '"%s" is not a registered push notification recipient' % TOKEN
        with expo({"data": [{"status": "error", "message": sentence}]}), \
                self.assertLogs("notification.push", "WARNING") as logs:
            result = send_push([TOKEN], "T", "B")
        self.assertEqual(result["refused"], [TOKEN])           # the phone is still named for the caller
        self.assertNotIn("AbCdEf", result["error"])
        self.assertNotIn("AbCdEf", "\n".join(logs.output))
        self.assertIn("[token]", result["error"])

    def test_a_whole_request_refused_in_words_does_not_put_the_token_in_the_result_or_the_log(self):
        body = {"errors": [{"code": "VALIDATION_ERROR", "message": "%s is not valid" % TOKEN}]}
        with expo(body, status=400), self.assertLogs("notification.push", "WARNING") as logs:
            result = send_push([TOKEN], "T", "B")
        self.assertEqual(result["error"], "Expo answered 400: [token] is not valid")
        self.assertNotIn("AbCdEf", "\n".join(logs.output))

    def test_an_accepted_message_logs_nothing(self):
        with expo({"data": [{"status": "ok", "id": "t1"}]}), \
                self.assertNoLogs("notification.push", "WARNING"):
            self.assertEqual(send_push([TOKEN], "T", "B")["sent"], 1)


class ReceiptReadingTests(SimpleTestCase):
    def test_a_receipt_still_reads_as_the_code_or_empty(self):
        answer = {"data": {"1": {"status": "ok"}, "2": failed(fault="developer", httpStatus=404)}}
        with expo(answer):
            found = get_receipts(["1", "2", "3"])
        self.assertEqual(found, {"1": "", "2": "DeveloperError"})
        self.assertEqual(found["2"].detail,
                         "DeveloperError [provider setup] fault=developer http=404 - The request was refused.")


class DeliveryFollowUpTests(TestCase):
    """The same receipts through ``check_receipts``: what is logged, stored and deleted."""

    def setUp(self):
        self.asha = User.objects.create_user("asha", password="x")
        self.ravi = User.objects.create_user("ravi", password="x")
        DeviceToken.objects.create(user=self.asha, token="a", platform="android")
        DeviceToken.objects.create(user=self.ravi, token="r", platform="android")
        self.alert = Notification.objects.create(
            rule_key="t", module="broiler", title="Private title", message="Private message")
        for user in (self.asha, self.ravi):
            NotificationRecipient.objects.create(notification=self.alert, user=user)
        accepted = {"sent": 2, "ids": {"ticket-a": "a", "ticket-r": "r"}, "dead": [], "refused": []}
        with mock.patch("notification.push.send_push", return_value=accepted):
            send_alert_push(self.alert, [self.asha, self.ravi])

    def follow_up(self, receipts):
        with expo({"data": receipts}), self.assertLogs("alerthub.push", "WARNING") as logs:
            check_receipts()
        self.alert.refresh_from_db()
        return self.alert.metadata["push"], "\n".join(logs.output)

    def test_developer_error_is_logged_in_full_and_deletes_no_phone(self):
        report, text = self.follow_up({"ticket-a": failed(fault="developer", httpStatus=404),
                                       "ticket-r": failed(fault="developer", httpStatus=404)})
        self.assertIn("alerthub: push for notification %s was not delivered: %s fault=developer http=404"
                      % (self.alert.pk, PROVIDER_SETUP), text)
        self.assertEqual(sorted(DeviceToken.objects.values_list("token", flat=True)), ["a", "r"])
        self.assertEqual(report["errors"], ["DeveloperError"])
        self.assertTrue(all(type(e) is str for e in report["errors"]))
        self.assertEqual(report["users"], {str(self.asha.pk): "failed", str(self.ravi.pk): "failed"})
        self.assertEqual(report["delivered"], 0)

    def test_a_dead_phone_is_forgotten_exactly_as_before(self):
        report, text = self.follow_up({"ticket-a": {"status": "ok"},
                                       "ticket-r": failed("DeviceNotRegistered")})
        self.assertIn("DeviceNotRegistered [phone no longer registered]", text)
        self.assertEqual(list(DeviceToken.objects.values_list("token", flat=True)), ["a"])
        self.assertEqual(report["users"], {str(self.asha.pk): "delivered", str(self.ravi.pk): "failed"})
        self.assertEqual(report["errors"], ["DeviceNotRegistered"])

    def test_one_dead_and_one_misconfigured_are_told_apart_and_only_the_dead_one_goes(self):
        _report, text = self.follow_up({"ticket-a": failed(fault="developer"),
                                        "ticket-r": failed("DeviceNotRegistered")})
        self.assertIn("[provider setup]", text)
        self.assertIn("[phone no longer registered]", text)
        self.assertEqual(list(DeviceToken.objects.values_list("token", flat=True)), ["a"])

    def test_the_log_carries_neither_the_phones_token_nor_the_alerts_words(self):
        _report, text = self.follow_up({
            "ticket-a": failed(fault="developer", expoPushToken=TOKEN,
                               message='"%s" Private message' % TOKEN),
            "ticket-r": {"status": "ok"}})
        self.assertNotIn("AbCdEf", text)
        self.assertNotIn("ExponentPushToken", text)

    def test_a_receipt_with_no_code_is_stored_and_logged_without_the_token(self):
        sentence = '"%s" could not be delivered' % TOKEN
        report, text = self.follow_up({"ticket-a": {"status": "error", "message": sentence},
                                       "ticket-r": {"status": "ok"}})
        self.assertEqual(report["errors"], ['"[token]" could not be delivered'])
        self.assertNotIn("AbCdEf", text)
        self.assertNotIn("AbCdEf", json.dumps(report))
        self.assertEqual(sorted(DeviceToken.objects.values_list("token", flat=True)), ["a", "r"])

    def test_the_alert_is_still_in_the_bell_after_its_push_failed(self):
        self.follow_up({"ticket-a": failed(fault="developer"), "ticket-r": failed(fault="developer")})
        self.assertTrue(Notification.objects.filter(pk=self.alert.pk).exists())
        api = APIClient()
        api.force_authenticate(self.asha)
        answer = api.get("/api/alerthub/notifications/unread_count/")
        self.assertEqual(answer.status_code, 200)
        self.assertEqual(list(answer.json().values()), [1])

    def test_delivered_receipts_log_nothing(self):
        with expo({"data": {"ticket-a": {"status": "ok"}, "ticket-r": {"status": "ok"}}}), \
                self.assertNoLogs("alerthub.push", "WARNING"):
            self.assertEqual(check_receipts(), 2)
        self.alert.refresh_from_db()
        self.assertEqual(self.alert.metadata["push"]["delivered"], 2)

    def test_an_answer_not_ready_yet_is_asked_about_again(self):
        with expo({"data": {"ticket-a": failed(fault="developer")}}), \
                self.assertLogs("alerthub.push", "WARNING"):
            check_receipts()
        self.alert.refresh_from_db()
        self.assertEqual(list(self.alert.metadata["push"]["pending"]), ["ticket-r"])
