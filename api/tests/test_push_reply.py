"""A push Expo refuses must not be counted or logged as sent."""
from unittest import mock

from django.test import SimpleTestCase

from notification.push import get_receipts, send_push


def reply(body, status=200):
    answer = mock.Mock(status_code=status, content=b"x")
    answer.json.return_value = body
    return mock.patch("notification.push.requests.post", return_value=answer)


class PushReplyTests(SimpleTestCase):
    def test_a_message_asks_to_drop_down_on_android(self):
        with reply({"data": [{"status": "ok", "id": "1"}]}) as post:
            send_push(["a"], "T", "B")
        message = post.call_args.kwargs["json"][0]
        self.assertEqual((message["channelId"], message["priority"]), ("alerts", "high"))

    def test_accepted_messages_are_counted(self):
        with reply({"data": [{"status": "ok", "id": "1"}, {"status": "ok", "id": "2"}]}):
            result = send_push(["a", "b"], "T", "B")
        self.assertEqual(result["sent"], 2)
        self.assertNotIn("error", result)

    def test_a_refused_message_is_not_counted_and_says_why(self):
        tickets = [{"status": "ok", "id": "1"},
                   {"status": "error", "message": "no key", "details": {"error": "InvalidCredentials"}}]
        with reply({"data": tickets}), self.assertLogs("notification.push", "WARNING") as logs:
            result = send_push(["a", "b"], "T", "B")
        self.assertEqual((result["sent"], result["error"]), (1, "InvalidCredentials"))
        self.assertIn("InvalidCredentials", logs.output[0])

    def test_an_answer_with_no_tickets_is_not_a_send(self):
        with reply({"errors": [{"code": "PUSH_TOO_MANY"}]}, status=400), self.assertLogs("notification.push", "WARNING"):
            result = send_push(["a"], "T", "B")
        self.assertEqual(result["sent"], 0)

    def test_a_page_that_is_not_json_is_not_a_send(self):
        answer = mock.Mock(status_code=502, content=b"<html>")
        answer.json.side_effect = ValueError("not json")
        with mock.patch("notification.push.requests.post", return_value=answer), \
                self.assertLogs("notification.push", "WARNING"):
            self.assertEqual(send_push(["a"], "T", "B")["sent"], 0)

    def test_a_phone_that_no_longer_exists_is_named(self):
        tickets = [{"status": "error", "details": {"error": "DeviceNotRegistered"}}]
        with reply({"data": tickets}), self.assertLogs("notification.push", "WARNING"):
            result = send_push(["gone"], "T", "B")
        self.assertEqual((result["dead"], result["refused"]), (["gone"], []))

    def test_more_than_a_hundred_go_in_several_requests(self):
        with reply({"data": [{"status": "ok", "id": "x"}]}) as post, self.assertLogs("notification.push", "WARNING"):
            post.return_value.json.side_effect = [
                {"data": [{"status": "ok", "id": str(n)} for n in range(100)]},
                {"errors": []},
            ]
            result = send_push([str(n) for n in range(130)], "T", "B")
        self.assertEqual(post.call_count, 2)
        self.assertEqual((result["sent"], len(result["refused"])), (100, 30))

    def test_phones_of_two_projects_are_sent_project_by_project(self):
        def expo(url, json, **kwargs):
            sent_to = [m["to"] for m in json]
            answer = mock.Mock(status_code=200, content=b"x")
            if "old" in sent_to and len(sent_to) > 1:
                answer.status_code = 400
                answer.json.return_value = {"errors": [{
                    "code": "PUSH_TOO_MANY_EXPERIENCE_IDS",
                    "details": {"@was/app": ["old"], "@now/app": ["a", "b"]},
                }]}
            else:
                answer.json.return_value = {"data": [{"status": "ok", "id": t} for t in sent_to]}
            return answer

        with mock.patch("notification.push.requests.post", side_effect=expo) as post:
            result = send_push(["a", "old", "b"], "T", "B")
        self.assertEqual(post.call_count, 3)
        self.assertEqual((result["sent"], result["refused"]), (3, []))
        self.assertNotIn("error", result)

    def test_one_unreadable_token_does_not_silence_the_others(self):
        def expo(url, json, **kwargs):
            sent_to = [m["to"] for m in json]
            answer = mock.Mock(status_code=200, content=b"x")
            if "bad" in sent_to:
                answer.status_code = 400
                answer.json.return_value = {"errors": [{"code": "VALIDATION_ERROR",
                                                        "message": "not a push token"}]}
            else:
                answer.json.return_value = {"data": [{"status": "ok", "id": t} for t in sent_to]}
            return answer

        with mock.patch("notification.push.requests.post", side_effect=expo), \
                self.assertLogs("notification.push", "WARNING"):
            result = send_push(["a", "bad", "b"], "T", "B")
        self.assertEqual((result["sent"], result["refused"]), (2, ["bad"]))
        self.assertEqual(result["error"], "Expo answered 400: not a push token")

    def test_receipts_are_read_as_delivered_or_why_not(self):
        answer = {"data": {"1": {"status": "ok"},
                           "2": {"status": "error", "details": {"error": "InvalidCredentials"}}}}
        with reply(answer):
            self.assertEqual(get_receipts(["1", "2", "3"]), {"1": "", "2": "InvalidCredentials"})
