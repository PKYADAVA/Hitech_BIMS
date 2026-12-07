"""Photo checksums reported by the phone are kept with the write they came with.

The phone hashes each photo when it is captured and sends the result on an
X-Evidence header. The server records it on the idempotency record, beside the
transaction's own key, device and times. It is what the phone CLAIMS: nothing
here proves the received file matches, and these tests do not pretend it does.

The thing that matters most is the negative: bad, huge or missing evidence must
never stop a write being saved.
"""
import json

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import SimpleTestCase, TestCase
from rest_framework_simplejwt.tokens import RefreshToken

from api.middleware import _parse_evidence
from api.models import IdempotencyRecord
from broiler.models import Farmer

PATH = "/api/v1/broiler/farmers/"
H1 = "a" * 64
H2 = "b" * 64


def header(*items):
    return json.dumps(list(items))


class ParseEvidenceTests(SimpleTestCase):

    def test_keeps_a_well_formed_entry(self):
        out = _parse_evidence(header({"f": "mort_image", "n": "a.jpg", "h": H1,
                                      "s": 1234, "t": "2026-12-06T10:00:00Z"}))
        self.assertEqual(out, [{"field": "mort_image", "name": "a.jpg", "sha256": H1,
                                "size": 1234, "captured_at": "2026-12-06T10:00:00Z"}])

    def test_nothing_in_means_nothing_out(self):
        for raw in (None, "", "   "):
            self.assertIsNone(_parse_evidence(raw))

    def test_not_json_is_ignored(self):
        self.assertIsNone(_parse_evidence("{not json"))

    def test_json_that_is_not_a_list_is_ignored(self):
        self.assertIsNone(_parse_evidence('{"h": "%s"}' % H1))

    def test_an_entry_without_a_valid_checksum_is_dropped(self):
        out = _parse_evidence(header({"f": "x", "h": "short"}, {"f": "y", "h": H2}))
        self.assertEqual([e["field"] for e in out], ["y"])

    def test_upper_case_or_non_hex_checksums_are_refused(self):
        self.assertIsNone(_parse_evidence(header({"f": "x", "h": "A" * 64})))
        self.assertIsNone(_parse_evidence(header({"f": "x", "h": "g" * 64})))

    def test_a_header_over_the_limit_is_ignored(self):
        self.assertIsNone(_parse_evidence(header({"f": "x" * 5000, "h": H1})))

    def test_only_the_first_twelve_entries_are_kept(self):
        items = [{"f": f"f{i}", "h": H1} for i in range(20)]
        self.assertEqual(len(_parse_evidence(header(*items))), 12)

    def test_strings_are_clipped_and_odd_sizes_become_null(self):
        out = _parse_evidence(header({"f": "f" * 500, "n": "n" * 500, "h": H1, "s": -5,
                                      "t": "t" * 500}))[0]
        self.assertEqual(len(out["field"]), 100)
        self.assertEqual(len(out["name"]), 200)
        self.assertEqual(len(out["captured_at"]), 40)
        self.assertIsNone(out["size"])

    def test_a_boolean_is_not_a_size(self):
        out = _parse_evidence(header({"f": "x", "h": H1, "s": True}))[0]
        self.assertIsNone(out["size"])

    def test_non_dict_entries_are_skipped(self):
        out = _parse_evidence(json.dumps(["x", 3, None, {"f": "ok", "h": H1}]))
        self.assertEqual([e["field"] for e in out], ["ok"])


class EvidenceStoredTests(TestCase):
    """Farmer is the subject only because it is the plainest write in the API."""

    def setUp(self):
        cache.clear()
        User = get_user_model()
        self.user = User.objects.create_superuser("evi", "e@x.com", "Str0ngPass!")
        token = RefreshToken.for_user(self.user).access_token
        self.auth = {"HTTP_AUTHORIZATION": f"Bearer {token}"}

    def post(self, name, key, evidence=None):
        extra = dict(self.auth, HTTP_IDEMPOTENCY_KEY=key)
        if evidence is not None:
            extra["HTTP_X_EVIDENCE"] = evidence
        return self.client.post(PATH, data=json.dumps({"farmer_name": name}),
                                content_type="application/json", **extra)

    def test_evidence_is_stored_with_the_record(self):
        r = self.post("E. One", "k-1", header(
            {"f": "mort_image", "n": "a.jpg", "h": H1, "s": 10, "t": "2026-12-06T10:00:00Z"}))
        self.assertEqual(r.status_code, 201)
        record = IdempotencyRecord.objects.get(key="k-1")
        self.assertEqual(record.evidence[0]["sha256"], H1)
        self.assertEqual(record.evidence[0]["field"], "mort_image")

    def test_a_write_without_evidence_still_saves(self):
        r = self.post("E. Two", "k-2")
        self.assertEqual(r.status_code, 201)
        self.assertIsNone(IdempotencyRecord.objects.get(key="k-2").evidence)

    def test_garbage_evidence_does_not_stop_the_save(self):
        r = self.post("E. Three", "k-3", "{{{ not json")
        self.assertEqual(r.status_code, 201)
        self.assertTrue(Farmer.objects.filter(farmer_name="E. Three").exists())
        self.assertIsNone(IdempotencyRecord.objects.get(key="k-3").evidence)

    def test_an_oversized_header_does_not_stop_the_save(self):
        r = self.post("E. Four", "k-4", "[" + ("x" * 6000) + "]")
        self.assertEqual(r.status_code, 201)
        self.assertIsNone(IdempotencyRecord.objects.get(key="k-4").evidence)

    def test_a_replay_keeps_the_first_evidence(self):
        self.post("E. Five", "k-5", header({"f": "x", "h": H1}))
        again = self.post("E. Five", "k-5", header({"f": "x", "h": H2}))
        self.assertEqual(again["Idempotent-Replay"], "true")
        self.assertEqual(IdempotencyRecord.objects.get(key="k-5").evidence[0]["sha256"], H1)
        self.assertEqual(Farmer.objects.filter(farmer_name="E. Five").count(), 1)
