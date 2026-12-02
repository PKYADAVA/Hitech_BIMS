"""The line on the egg pages that shows where an egg goes: collection, grading, packing, stock."""
from django.test import SimpleTestCase, TestCase
from django.urls import reverse

from layer import ui
from layer.tests.factories import housed_world

STEPS = ["Collection", "Grading", "Packing", "Stock"]


class FlowTests(SimpleTestCase):
    def test_a_page_on_the_flow_marks_itself_and_links_the_others(self):
        flow = ui.egg_flow("layer_egg_grading_list", None)
        self.assertEqual([s["label"] for s in flow], STEPS)
        self.assertEqual([s["here"] for s in flow], [False, True, False, False])
        self.assertEqual(flow[1]["url"], "")                                  # not a link to itself
        self.assertEqual(flow[0]["url"], reverse("layer_egg_collection_list"))
        self.assertEqual(flow[3]["url"], reverse("layer_egg_stock_report"))

    def test_a_step_the_user_may_not_open_is_shown_but_not_linked(self):
        flow = ui.egg_flow("layer_egg_collection_list", {"layer_egg_collection_list", "layer_egg_stock_report"})
        self.assertEqual([bool(s["url"]) for s in flow], [False, False, False, True])
        self.assertEqual([s["label"] for s in flow], STEPS)

    def test_other_pages_have_no_flow(self):
        for code in ("layer_daily_record_list", "layer_egg_sale_list", "layer_egg_inspection_list", ""):
            self.assertIsNone(ui.egg_flow(code, None), code)


class PageTests(TestCase):
    def setUp(self):
        self.w = housed_world()
        self.client.force_login(self.w["admin"])

    def test_the_four_screens_carry_the_line_and_each_marks_its_own_step(self):
        for name, here in (("layer_egg_collection_list", 0), ("layer_egg_collection_add", 0),
                           ("layer_egg_grading_list", 1), ("layer_egg_grading_add", 1),
                           ("layer_egg_packing_list", 2), ("layer_egg_packing_add", 2),
                           ("layer_egg_stock_report", 3)):
            with self.subTest(name=name):
                reply = self.client.get(reverse(name))
                self.assertEqual(reply.status_code, 200)
                self.assertContains(reply, 'aria-label="Egg flow"')
                self.assertEqual([s["label"] for s in reply.context["egg_flow"] if s["here"]], [STEPS[here]])

    def test_other_pages_do_not(self):
        for name in ("layer_daily_record_list", "layer_egg_sale_list", "layer_egg_inspection_list", "layer_dashboard"):
            with self.subTest(name=name):
                self.assertNotContains(self.client.get(reverse(name)), 'aria-label="Egg flow"')
