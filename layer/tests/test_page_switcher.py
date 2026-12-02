"""With the side rail, a Layer section's pages are one switcher instead of a strip that repeats the rail."""
from django.test import TestCase
from django.urls import reverse

from layer import ui
from layer.registry import MODULE
from layer.tests.factories import housed_world
from user.models import UserProfile


class SwitcherTests(TestCase):
    def setUp(self):
        self.w = housed_world()
        self.client.force_login(self.w["admin"])

    def layout(self, value):
        UserProfile.objects.update_or_create(user=self.w["admin"], defaults={"nav_layout": value})

    def test_the_side_rail_gets_a_switcher_listing_every_page_of_the_section_and_no_strip(self):
        self.layout("side")
        reply = self.client.get(reverse("layer_egg_grading_list"))
        self.assertContains(reply, 'class="module-subnav layer-switcher"')
        self.assertNotContains(reply, 'class="subnav-tabs"')
        pages = reply.context["layer_subnav"]
        self.assertGreater(len(pages), 4)
        for page in pages:
            self.assertContains(reply, f'href="{page["url"]}"')
        self.assertContains(reply, f"{len(pages)} pages in this section")
        self.assertContains(reply, 'aria-current="page"')                       # the page being read is marked

    def test_the_button_names_the_page_being_read(self):
        self.layout("side")
        reply = self.client.get(reverse("layer_equipment_list"))
        self.assertContains(reply, '<i class="fas fa-list me-1"></i>Equipment</button>')

    def test_the_top_bar_keeps_its_strip(self):
        self.layout("top")
        reply = self.client.get(reverse("layer_egg_grading_list"))
        self.assertContains(reply, 'class="subnav-tabs"')
        self.assertNotContains(reply, "layer-switcher")

    def test_it_offers_only_pages_the_user_may_open(self):
        self.layout("side")
        pages = ui.subnav("layer_egg_grading_list", {"layer_egg_grading_list", "layer_egg_packing_list"})
        self.assertEqual([p["label"] for p in pages], ["Egg Grading", "Egg Packing"])

    def test_every_section_page_still_renders_in_both_layouts(self):
        for layout in ("side", "top"):
            self.layout(layout)
            for section in MODULE["sections"]:
                code = section["tabs"][0][0]
                with self.subTest(layout=layout, code=code):
                    self.assertEqual(self.client.get(reverse(code)).status_code, 200)
