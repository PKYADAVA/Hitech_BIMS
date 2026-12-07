"""The Layer list pages as ERP registers: the table tools on every list, the export buttons under the Print right,
all matching rows shown together up to a limit, and an empty table with no rows of its own.

What the browser does with them (sorting, the pinned Action column) is checked in test_ui."""
import re
from unittest import mock

from django.urls import reverse

from layer.models import LayerBreed
from layer.registry import MODULE
from layer.tests.test_phone_pages import PhoneBase

LISTS = [code for section in MODULE["sections"] if section["label"] not in ("Dashboard", "Reports", "Settings")
         for code, _ in section["tabs"]]


class RegisterBase(PhoneBase):
    def html(self, name, query=""):
        response = self.client.get(reverse(name) + query)
        self.assertEqual(response.status_code, 200, name)
        return response.content.decode()

    def web_clerk(self, **tabs):
        """A clerk signed in on the website, not the phone.

        ``clerk`` signs in with a phone token, and since Mobile Access decides the phone on its own a
        request carrying one no longer falls back to the web matrix. These pages are the website's, and
        their buttons follow the web matrix, so the test has to arrive the way a person at a desk does."""
        user, group = self.clerk(**tabs)
        self.client.defaults.pop("HTTP_AUTHORIZATION", None)
        self.client.force_login(user)
        return user, group

    def table(self, html):
        """The register's opening tag and the text of its body."""
        found = re.search(r'(<table[^>]*layer-register[^>]*>)(.*?)</table>', html, re.S)
        self.assertIsNotNone(found, "no register table")
        return found.group(1), found.group(2).split("<tbody>")[1].split("</tbody>")[0]


class EveryListTests(RegisterBase):
    def test_every_layer_list_is_a_register_with_the_table_tools_and_an_action_column(self):
        self.assertGreater(len(LISTS), 30)
        for name in LISTS:
            with self.subTest(page=name):
                html = self.html(name)
                tag, body = self.table(html)
                self.assertIn('data-export="1"', tag)
                self.assertIn("layer-date-pre", html)                       # the script that builds the table
                headings = re.findall(r"<th[^>]*>(.*?)</th>", html.split("<tbody>")[0], re.S)
                self.assertIn(headings[-1].strip(), ("Action", "Actions"))  # last, so it is the one pinned
                self.assertNotIn("colspan", body)                           # an empty-message row breaks the tools

    def test_an_empty_register_has_no_rows_and_carries_its_message(self):
        tag, body = self.table(self.html("layer_egg_transfer_list"))
        self.assertNotIn("<tr", body)
        self.assertIn('data-empty="No entries here yet. Use Add to enter the first one."', tag)


class ExportRightTests(RegisterBase):
    def test_without_the_print_right_the_export_buttons_are_off(self):
        self.web_clerk(layer_daily_record_list="view", layer_breed_list="view print")
        self.assertIn('data-export=""', self.table(self.html("layer_daily_record_list"))[0])
        self.assertIn('data-export="1"', self.table(self.html("layer_breed_list"))[0])


class AllRowsTogetherTests(RegisterBase):
    def breeds(self, n):
        for i in range(n):
            LayerBreed.objects.create(name=f"Breed {i:02d}", strain="x")
        return LayerBreed.objects.count()

    def test_more_than_a_screenful_is_sent_at_once_so_search_and_export_cover_it(self):
        total = self.breeds(40)
        html = self.html("layer_breed_list")
        self.assertEqual(self.table(html)[1].count("<tr"), total)
        self.assertNotIn("Showing the first", html)

    def test_beyond_the_limit_the_page_says_so_and_the_filters_still_reach_the_rest(self):
        total = self.breeds(5)
        with mock.patch("layer.ui.LIST_LIMIT", 3):
            html = self.html("layer_breed_list")
            self.assertEqual(self.table(html)[1].count("<tr"), 3)
            self.assertIn(f"Showing the first 3 of {total} records", html)
            self.assertIn("Breed 04", self.html("layer_breed_list", "?q=Breed+04"))
        with mock.patch("layer.ui.LIST_LIMIT", 0):
            self.assertIn("Showing the first 0 of", self.html("layer_daily_record_list"))

    def test_the_filters_have_a_way_to_clear_them(self):
        for name in ("layer_daily_record_list", "layer_breed_list", "layer_flock_list", "layer_standard_list"):
            with self.subTest(page=name):
                self.assertIn('href="?">Clear</a>', self.html(name))
