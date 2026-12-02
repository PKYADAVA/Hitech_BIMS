"""The flock form shows its opening-balance details only for an opening-balance flock. What the server accepts
is unchanged."""
from datetime import date

from django.test import TestCase
from django.urls import reverse

from layer.models import LayerFlock
from layer.tests.factories import make_world, superuser


class FlockFormTests(TestCase):
    def setUp(self):
        self.w = make_world()
        self.client.force_login(superuser("flockboss"))

    def body(self, name, **fields):
        return {"name": name, "farm": self.w["farm"].pk, "breed": self.w["breed"].pk, "hatch_date": "",
                "opening_eggs_laid": "0", **fields}

    def test_the_page_carries_the_script_that_shows_the_details_only_for_opening_flocks(self):
        reply = self.client.get(reverse("layer_flock_add"))
        self.assertTemplateUsed(reply, "layer_flock_form.html")
        html = reply.content.decode()
        self.assertIn('id="id_opening_eggs_laid"', html)
        self.assertIn('getElementById("id_is_opening_balance")', html)

    def test_the_edit_page_uses_it_too(self):
        reply = self.client.get(reverse("layer_flock_edit", args=[self.w["flock"].pk]))
        self.assertTemplateUsed(reply, "layer_flock_form.html")

    def test_eggs_laid_before_go_live_are_still_refused_for_an_ordinary_flock(self):
        reply = self.client.post(reverse("layer_flock_add"), self.body("PLAIN-1", opening_eggs_laid="500"))
        self.assertContains(reply, "Only an opening-balance flock has eggs laid before go-live.")
        self.assertFalse(LayerFlock.objects.filter(name="PLAIN-1").exists())

    def test_an_opening_balance_flock_still_needs_its_hatch_date(self):
        reply = self.client.post(reverse("layer_flock_add"), self.body("OPEN-1", is_opening_balance="on"))
        self.assertContains(reply, "An opening-balance flock needs its hatch date to work out age.")

    def test_an_opening_balance_flock_is_saved_with_its_eggs(self):
        reply = self.client.post(reverse("layer_flock_add"), self.body(
            "OPEN-2", is_opening_balance="on", hatch_date=date(2026, 1, 5).isoformat(), opening_eggs_laid="1200"))
        self.assertEqual(reply.status_code, 302)
        flock = LayerFlock.objects.get(name="OPEN-2")
        self.assertEqual((flock.is_opening_balance, flock.opening_eggs_laid), (True, 1200))
