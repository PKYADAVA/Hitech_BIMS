"""Editing a disease from the phone must save, whether or not it names a batch."""
from __future__ import annotations

from django.contrib.auth import get_user_model
from django.test import TestCase

from broiler.models import BroilerDisease

PATH = "/api/v1/broiler/diseases/"


class DiseasePhoneEditTests(TestCase):
    def setUp(self):
        user = get_user_model().objects.create_superuser("dis", "dis@x.com", "Str0ngPass!")
        self.client.force_login(user)
        self.disease = BroilerDisease.objects.create(
            disease_code="D1", disease_name="Coccidiosis",
            symptoms="Bloody droppings", diagnosis="Give coccidiostat")

    def test_json_patch_without_a_batch(self):
        r = self.client.patch(f"{PATH}{self.disease.id}/", {"disease_name": "Coccidiosis 2"},
                              content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)

    def test_full_put_without_a_batch(self):
        r = self.client.put(
            f"{PATH}{self.disease.id}/",
            {"disease_code": "D1", "disease_name": "Coccidiosis 3", "batch": None,
             "symptoms": "x", "diagnosis": "y"},
            content_type="application/json")
        self.assertEqual(r.status_code, 200, r.content)

    def test_multipart_put_without_a_batch(self):
        from django.test.client import encode_multipart, BOUNDARY, MULTIPART_CONTENT
        body = encode_multipart(BOUNDARY, {"disease_code": "D1", "disease_name": "Cocci 4",
                                           "batch": "", "symptoms": "x", "diagnosis": "y"})
        r = self.client.put(f"{PATH}{self.disease.id}/", body, content_type=MULTIPART_CONTENT)
        self.assertEqual(r.status_code, 200, r.content)

    def test_multipart_patch_without_a_batch(self):
        from django.test.client import encode_multipart, BOUNDARY, MULTIPART_CONTENT
        body = encode_multipart(BOUNDARY, {"disease_name": "Cocci 5", "symptoms": "x"})
        r = self.client.patch(f"{PATH}{self.disease.id}/", body, content_type=MULTIPART_CONTENT)
        self.assertEqual(r.status_code, 200, r.content)


class DiseaseWebEditTests(TestCase):
    """The website's Edit form posts to /broiler_disease/<id>/update/."""

    def setUp(self):
        user = get_user_model().objects.create_superuser("disw", "disw@x.com", "Str0ngPass!")
        self.client.force_login(user)
        self.disease = BroilerDisease.objects.create(
            disease_code="D1", disease_name="Coccidiosis",
            symptoms="Bloody droppings", diagnosis="Give coccidiostat")

    def test_edit_saves_the_new_text(self):
        r = self.client.post(f"/broiler_disease/{self.disease.id}/update/", {
            "disease_code": "D9", "disease_name": "Newcastle",
            "symptoms": "Twisted neck", "diagnosis": "Vaccinate"})
        self.assertEqual(r.status_code, 200, r.content)
        self.disease.refresh_from_db()
        self.assertEqual((self.disease.disease_code, self.disease.disease_name,
                          self.disease.symptoms, self.disease.diagnosis),
                         ("D9", "Newcastle", "Twisted neck", "Vaccinate"))

    def test_add_still_creates(self):
        r = self.client.post("/create-broiler-disease/", {
            "disease_code": "D2", "disease_name": "IBD", "symptoms": "a", "diagnosis": "b"})
        self.assertEqual(r.status_code, 201, r.content)
        self.assertEqual(BroilerDisease.objects.count(), 2)
