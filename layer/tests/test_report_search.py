"""Search and sorting on the reports: offered only when every row is on the page, with the totals held below the
rows, and nothing about the exports changed. What the table does in a browser is checked there."""
from unittest import mock

from layer.tests.test_ui_audit_faults import ReportBase

TABLE = 'id="layer-report-table"'


class SearchableReportTests(ReportBase):
    def setUp(self):
        super().setUp()
        self.days(30)

    def body_and_foot(self, html):
        table = html[html.index("layer-report\""):]
        table = table[:table.index("</table>")]
        body = table[table.index("<tbody>"):table.index("</tbody>")]
        foot = table[table.index("<tfoot>"):table.index("</tfoot>")] if "<tfoot>" in table else ""
        return body, foot

    def test_every_row_is_sent_together_so_search_and_sorting_reach_them_all(self):
        reply = self.report()
        self.assertTrue(reply.context["searchable"])
        self.assertIsNone(reply.context["page_obj"])
        body, _ = self.body_and_foot(reply.content.decode())
        self.assertEqual(body.count("<tr"), 30)
        self.assertContains(reply, TABLE)
        self.assertContains(reply, "Totals, Excel, PDF and Print cover every row the filters match.")

    def test_the_script_runs_after_the_table_library_and_the_date_sorting(self):
        """Written in the page's content it ran before the library had loaded, and did nothing."""
        html = self.report().content.decode()
        started = html.index('$("#layer-report-table").DataTable(')
        self.assertLess(html.index("jquery.dataTables.min.js"), started)
        self.assertLess(html.index('ext.type.order["layer-date-pre"] = function'), started)
        self.assertEqual(html.count('$("#layer-report-table").DataTable('), 1)

    def test_the_totals_row_stands_outside_the_rows_that_are_sorted(self):
        body, foot = self.body_and_foot(self.report().content.decode())
        self.assertNotIn(">Total<", body)
        self.assertIn(">Total<", foot)
        self.assertEqual(foot.count("<tr"), 1)

    @mock.patch("layer.ui.REPORT_LIMIT", 29)
    def test_a_report_too_long_to_send_together_keeps_to_pages_and_says_so(self):
        reply = self.report()
        self.assertFalse(reply.context["searchable"])
        self.assertNotContains(reply, TABLE)
        self.assertContains(reply, "This report has 30 rows, shown a page at a time.")
        self.assertContains(reply, "page=2")
        body, foot = self.body_and_foot(reply.content.decode())
        self.assertEqual((body.count("<tr"), foot.count("<tr")), (25, 1))

    def test_the_printed_page_has_no_table_tools(self):
        reply = self.report(print="all")
        self.assertNotContains(reply, TABLE)
        self.assertEqual(self.body_and_foot(reply.content.decode())[0].count("<tr"), 30)

    def test_exports_and_the_phone_are_as_they_were(self):
        rows = self.report(export="json").json()["rows"]
        self.assertEqual((len(rows), rows[-1][0]), (31, "Total"))


class NothingToSearchTests(ReportBase):
    def test_an_empty_report_keeps_its_message_and_takes_no_table_tools(self):
        reply = self.report()                     # the table tools cannot take a message row
        self.assertNotContains(reply, TABLE)
        self.assertContains(reply, "Nothing matches these filters.")

    def test_a_report_without_totals_has_no_foot(self):
        reply = self.report("layer_flock_register_report")
        self.assertContains(reply, TABLE)
        self.assertNotContains(reply, "<tfoot>")
