"""The several-at-once screen: how it is laid out. The saving rules are in test_multi.py and are not touched
here; these only check the leading columns, the row count, the totals and the phone cards are on the page."""
import re

from layer import multi
from layer.registry import MULTI
from layer.tests.test_multi import Base


class ScreenTests(Base):
    def get(self, key):
        reply = self.client.get(self.url(key))
        self.assertEqual(reply.status_code, 200)
        return reply

    def test_every_cell_carries_its_heading_for_the_phone_cards(self):
        for key in MULTI:
            with self.subTest(tab=key):
                html = self.get(key).content.decode()
                body = html.split('id="multi-rows"', 1)[1].split("</tbody>", 1)[0]
                cells = re.findall(r"<td[^>]*>", body)
                self.assertTrue(cells)
                self.assertTrue(all("tools" in c or "data-label=" in c for c in cells), key)

    def test_the_buttons_and_the_row_count_sit_in_one_bar_that_stays_in_view(self):
        html = self.get("daily_record").content.decode()
        self.assertIn('class="multi-actions"', html)
        self.assertIn('id="multi-count"', html)
        self.assertIn("position: sticky; bottom: 0", html)

    def test_the_flock_and_shed_columns_are_pinned_where_they_lead_the_row(self):
        html = self.get("daily_record").content.decode()
        row = html.split('id="multi-rows"', 1)[1].split("</tr>", 1)[0]
        self.assertIn("lead lead-1", row)
        self.assertIn("lead lead-2", row)
        self.assertEqual(row.count("lead lead-"), 2)                      # no more than two are pinned

    def test_a_form_that_starts_with_a_text_box_pins_nothing(self):
        html = self.get("shed").content.decode()
        row = html.split('id="multi-rows"', 1)[1].split("</tr>", 1)[0]
        self.assertNotIn("lead lead-", row)

    def test_a_form_with_one_picker_first_pins_only_that_one(self):
        html = self.get("customer_receipt").content.decode()
        row = html.split('id="multi-rows"', 1)[1].split("</tr>", 1)[0]
        self.assertIn("lead lead-1", row)
        self.assertNotIn("lead lead-2", row)

    def test_totals_are_offered_for_counts_and_amounts_only(self):
        for key, names in multi.TOTAL_COLUMNS.items():
            with self.subTest(tab=key):
                html = self.get(key).content.decode()
                self.assertIn('id="multi-totals"', html)
                self.assertEqual(sorted(re.findall(r'data-total="([a-z_0-9]+)"', html)), sorted(names))
        for key in ("health_event", "egg_rate", "vaccination_schedule", "feed_schedule", "weight_record",
                    "egg_inspection"):
            with self.subTest(tab=key):
                self.assertNotIn('id="multi-totals"', self.get(key).content.decode())

    def test_a_unit_that_changes_from_row_to_row_is_never_totalled(self):
        self.assertNotIn("material_qty", multi.TOTAL_COLUMNS["egg_packing"])
        self.assertNotIn("health_event", multi.TOTAL_COLUMNS)              # medicines are counted in mixed units
        self.assertNotIn("birds_treated", sum(multi.TOTAL_COLUMNS.values(), ()))

    def test_the_headings_know_their_field_and_whether_it_is_totalled(self):
        headings = self.get("daily_record").context["headings"]
        by_name = {h["name"]: h["total"] for h in headings}
        self.assertTrue(by_name["mortality"] and by_name["culls"])
        self.assertFalse(by_name["water_litres"])

    def test_the_screen_still_saves_exactly_as_before(self):
        rows = [self.dead(self.w["shed_b"], 3), self.blank_daily()]
        reply = self.send("daily_record", rows, {"date": "2026-03-10"})
        self.assertEqual(reply.status_code, 302)
