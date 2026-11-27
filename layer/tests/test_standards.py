"""Versioned production standards: parsing, activation and immutability."""
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.test import TestCase
from django.urls import reverse

from layer.models import LayerBreed, LayerProductionStandard
from layer.tests.factories import superuser
from layer.views import parse_standard_rows

SAMPLE = """age_weeks,hen_day_pct,hen_housed_eggs,egg_weight_g,body_weight_g,feed_g_per_bird_day,cum_mortality_pct
17,,,,1380,82,0.6
18,5.0,0.4,43.5,1450,88,0.7
19,22\t1.9\t45.0\t1520\t95\t0.8
"""


class ParseTests(TestCase):
    def test_reads_header_commas_tabs_and_blanks(self):
        lines = parse_standard_rows(SAMPLE)
        self.assertEqual([l.age_weeks for l in lines], [17, 18, 19])
        self.assertIsNone(lines[0].hen_day_pct)                 # rearing week: no production yet
        self.assertEqual(lines[1].egg_weight_g, Decimal("43.5"))
        self.assertEqual(lines[2].hen_day_pct, Decimal("22"))

    def test_reports_every_bad_row_with_its_number(self):
        with self.assertRaises(ValidationError) as ctx:
            parse_standard_rows("18,abc\n19,5\n19,6\n20,101\nxx,1\n21")
        text = " | ".join(ctx.exception.messages)
        self.assertIn("Row 1", text)       # not a number
        self.assertIn("appears twice", text)
        self.assertIn("Row 4", text)       # hen-day above 100
        self.assertIn("age in weeks", text)
        self.assertIn("no values", text)

    def test_empty_input_is_refused(self):
        with self.assertRaises(ValidationError):
            parse_standard_rows("\n \n")


class LifecycleTests(TestCase):
    def setUp(self):
        self.client.force_login(superuser())
        self.breed = LayerBreed.objects.create(name="Lohmann Brown")

    def _draft(self, rows="18,5,0.4,43,1450,88,0.7"):
        std = LayerProductionStandard.objects.create(breed=self.breed, name="Guide")
        self.client.post(reverse("layer_standard_lines", args=[std.pk]), {"rows": rows})
        return LayerProductionStandard.objects.get(pk=std.pk)

    def test_versions_count_up_per_breed(self):
        a = LayerProductionStandard.objects.create(breed=self.breed)
        b = LayerProductionStandard.objects.create(breed=self.breed)
        other = LayerProductionStandard.objects.create(breed=LayerBreed.objects.create(name="Other"))
        self.assertEqual((a.version, b.version, other.version), (1, 2, 1))

    def test_lines_saved_and_replaced_wholesale(self):
        std = self._draft("18,5,0.4,43,1450,88,0.7\n19,22,1.9,45,1520,95,0.8")
        self.assertEqual(std.lines.count(), 2)
        self.client.post(reverse("layer_standard_lines", args=[std.pk]), {"rows": "20,40,4,46,1600,100,0.9"})
        self.assertEqual(list(std.lines.values_list("age_weeks", flat=True)), [20])

    def test_bad_rows_save_nothing(self):
        std = self._draft()
        self.client.post(reverse("layer_standard_lines", args=[std.pk]), {"rows": "18,500"})
        self.assertEqual(std.lines.count(), 1)

    def test_activating_retires_the_previous_active_version(self):
        v1 = self._draft()
        self.client.post(reverse("layer_standard_activate", args=[v1.pk]))
        v2 = self._draft("18,6,0.5,43,1455,88,0.7")
        self.client.post(reverse("layer_standard_activate", args=[v2.pk]))
        v1.refresh_from_db(), v2.refresh_from_db()
        self.assertEqual((v1.status, v2.status), ("retired", "active"))

    def test_cannot_activate_an_empty_standard(self):
        std = LayerProductionStandard.objects.create(breed=self.breed)
        self.client.post(reverse("layer_standard_activate", args=[std.pk]))
        std.refresh_from_db()
        self.assertEqual(std.status, "draft")

    def test_an_active_version_is_not_changed_without_a_reason(self):
        std = self._draft()
        self.client.post(reverse("layer_standard_activate", args=[std.pk]))
        self.client.post(reverse("layer_standard_lines", args=[std.pk]), {"rows": "30,50,9,50,1700,110,1"})
        self.assertEqual(list(std.lines.values_list("age_weeks", flat=True)), [18])
        # An administrator may open it, and is warned that it is in use.
        resp = self.client.get(reverse("layer_standard_edit", args=[std.pk]))
        self.assertContains(resp, "is in use")

    def test_new_version_copies_values_into_a_draft(self):
        std = self._draft("18,5,0.4,43,1450,88,0.7\n19,22,1.9,45,1520,95,0.8")
        self.client.post(reverse("layer_standard_activate", args=[std.pk]))
        self.client.post(reverse("layer_standard_new_version", args=[std.pk]))
        new = LayerProductionStandard.objects.get(breed=self.breed, version=2)
        self.assertEqual(new.status, "draft")
        self.assertEqual(new.lines.count(), 2)
        std.refresh_from_db()
        self.assertEqual(std.status, "active")                  # the old one is untouched until v2 is activated

    def test_a_version_in_use_is_not_deleted_without_a_reason(self):
        std = self._draft()
        self.client.post(reverse("layer_standard_activate", args=[std.pk]))
        self.client.post(reverse("layer_standard_delete", args=[std.pk]))
        self.assertTrue(LayerProductionStandard.objects.filter(pk=std.pk).exists())
