"""The web record page: key figures as cards, lines as a table, and the questions that need a reason behind
their buttons. Only the arrangement is new: the record's own description (PDF, phone) is as before."""
import re
from datetime import date
from html import unescape

from django.test import TestCase
from django.urls import reverse

from layer import api, formats, record_page, views, workflow
from layer.models import (LayerDailyRecord, LayerEggGrading, LayerEggSaleReturn, LayerEggSaleReturnLine,
                          LayerSalesOrder)
from layer.tests.factories import plain_user, post, sales_world
from layer.tests.test_commercial import make_sale


class Base(TestCase):
    def setUp(self):
        self.w = sales_world()
        self.admin = self.w["admin"]
        self.client.force_login(self.admin)
        self.sale = post(make_sale(self.w), self.admin)

    def open(self, key, record):
        reply = self.client.get(reverse(f"layer_{key}_detail", args=[record.pk]))
        self.assertEqual(reply.status_code, 200)
        return reply

    @staticmethod
    def words(html):
        """What a reader sees: no scripts, no styles, no tags."""
        html = re.sub(r"(?s)<(script|style)\b.*?</\1>", " ", html)
        return " ".join(unescape(re.sub(r"<[^>]+>", " ", html)).split())

    @staticmethod
    def part(html, marker, end="</table>"):
        start = html.index(marker)
        return html[start:html.index(end, start)]


class CardsAndLinesTests(Base):
    def test_the_cards_repeat_the_records_own_values_and_say_them_once(self):
        reply = self.open("egg_sale", self.sale)
        cards = reply.context["figure_cards"]
        self.assertEqual([label for label, _ in cards], ["Total eggs", "Eggs before tax", "Total amount"])
        own = dict(views.DOCS["egg_sale"]["detail_rows"](self.sale))
        for label, value in cards:
            self.assertEqual(value, own[label], label)
        shown = [str(label) for label, _ in reply.context["shown_rows"]]
        self.assertFalse(set(shown) & {label for label, _ in cards})
        self.assertFalse([label for label in shown if label.startswith("Grade ")])
        self.assertIn("Customer", shown)

    def test_a_sales_lines_are_one_table_with_the_stored_totals(self):
        html = self.open("egg_sale", self.sale).content.decode()
        table = self.words(self.part(html, 'class="table table-sm mb-0 text-nowrap layer-lines"'))
        for line in self.sale.lines.select_related("grade"):
            self.assertIn(f"{line.grade.code} - {line.grade.name} {formats.number(line.quantity)} "
                          f"{formats.number(line.rate)} {formats.money(line.amount)}", table)
        self.assertIn(f"Total {formats.number(self.sale.total_eggs)} {formats.money(self.sale.taxable_amount)}",
                      table)
        self.assertNotIn("Tax %", table)                                      # nothing taxed on this sale

    def test_tax_adds_its_columns_and_a_return_has_its_own_table(self):
        taxed = make_sale(self.w, qty={"M": 100}, day=date(2026, 3, 12))
        line = taxed.lines.get()
        line.tax_percent = 5
        line.save()
        taxed.recalculate()
        taxed.save()
        reply = self.open("egg_sale", post(taxed, self.admin))
        self.assertEqual(reply.context["lines_table"]["head"], ["Grade", "Eggs", "Rate", "Amount", "Tax %", "Tax"])
        self.assertEqual(dict(reply.context["figure_cards"])["Tax"], formats.money(taxed.tax_amount))
        sale_return = LayerEggSaleReturn.objects.create(date=date(2026, 3, 13), sale=self.sale, reason="Cracked")
        LayerEggSaleReturnLine.objects.create(sale_return=sale_return, grade=self.w["grades"]["M"], quantity=40)
        sale_return.recalculate()
        sale_return.save()
        reply = self.open("egg_sale_return", sale_return)
        self.assertEqual(reply.context["lines_table"]["rows"][0][1], 40)
        self.assertEqual([label for label, _ in reply.context["figure_cards"]], ["Credit amount"])

    def test_grading_shows_its_grades_in_a_table(self):
        grading = LayerEggGrading.objects.get()
        reply = self.open("egg_grading", grading)
        table = reply.context["lines_table"]
        self.assertEqual([r[1] for r in table["rows"]], [line.quantity for line in grading.lines.all()])
        self.assertEqual(table["foot"], ["Total", grading.graded_total])
        self.assertEqual([str(label) for label, _ in reply.context["shown_rows"]], ["Farm", "Egg store"])

    def test_everything_in_the_records_description_is_still_on_the_page(self):
        grading = LayerEggGrading.objects.get()
        for key, record in (("egg_sale", self.sale), ("egg_grading", grading),
                            ("daily_record", LayerDailyRecord.objects.get())):
            reply = self.open(key, record)
            seen = self.words(reply.content.decode())
            for row in views.DOCS[key]["detail_rows"](record):
                label, value = row
                if isinstance(row, record_page.LineRow):      # said in the table: every figure of it is there
                    for number in re.findall(r"\d[\d,]*(?:\.\d+)?", str(formats.number(value))):
                        self.assertIn(number, seen, f"{key} {label}")
                else:
                    self.assertIn(" ".join(str(formats.number(value)).split()), seen, f"{key} {label}")

    def test_the_phone_and_pdf_still_get_every_row(self):
        rows = views.DOCS["egg_sale"]["detail_rows"](self.sale)
        grades = [str(label) for label, _ in rows if str(label).startswith("Grade ")]
        self.assertEqual(len(grades), 2)
        sent = [label for label, _ in api._detail("egg_sale", views.DOCS["egg_sale"], self.sale, self.admin)["rows"]]
        for label in grades + ["Total eggs", "Total amount"]:
            self.assertIn(label, sent)
        pdf = self.client.get(reverse("layer_egg_sale_detail", args=[self.sale.pk]), {"export": "pdf"})
        self.assertEqual((pdf.status_code, pdf.content[:5]), (200, b"%PDF-"))

    def test_every_card_label_belongs_to_a_record_that_can_show_it(self):
        self.assertLessEqual(set(record_page.CARDS) | set(record_page.LINES), set(views.DOCS))
        self.assertFalse(set(record_page.CARDS) & set(record_page.HAND_WRITTEN))


class ReasonButtonTests(Base):
    def markup(self, key, record):
        """The page without its scripts, which name the same boxes."""
        return re.sub(r"(?s)<script\b.*?</script>", "", self.open(key, record).content.decode())

    def form_of(self, html, box):
        return self.part(html, f'id="{box}"', "</form>")

    def test_cancel_and_delete_wait_behind_header_buttons_and_ask_why(self):
        html = self.markup("egg_sale", self.sale)
        header = self.part(html, 'class="page-header-right d-print-none layer-record-actions"', 'class="row g-3"')
        self.assertIn('data-bs-target="#layer-ask-cancel"', header)
        self.assertIn('data-bs-target="#layer-ask-delete"', header)
        self.assertEqual(html.count('name="reason"'), 2)                   # no reason box lies open on the page
        for box, address in (("layer-ask-cancel", reverse("layer_egg_sale_action", args=[self.sale.pk])),
                             ("layer-ask-delete", reverse("layer_egg_sale_delete", args=[self.sale.pk]))):
            form = self.form_of(html, box)
            self.assertIn(address, form, box)
            self.assertIn('name="reason" required', form, box)
        self.assertIn('name="action" value="cancel"', self.form_of(html, "layer-ask-cancel"))
        self.assertIn("This cannot be undone.", self.form_of(html, "layer-ask-delete"))

    def test_a_draft_offers_its_next_step_at_the_top_and_nothing_to_cancel(self):
        order = LayerSalesOrder.objects.create(date=date(2026, 3, 11), farm=self.w["farm"],
                                               customer=self.w["customer"])
        reply = self.open("sales_order", order)
        header = self.part(reply.content.decode(), 'class="page-header-right d-print-none layer-record-actions"', 'class="row g-3"')
        self.assertIn('name="action" value="submit"', header)
        self.assertNotIn("layer-ask-cancel", header)
        self.assertNotIn('id="layer-ask-delete"', reply.content.decode())
        workflow.transition(order, "submit", self.admin)
        html = self.open("sales_order", order).content.decode()
        self.assertIn('id="layer-ask-reject"', html)
        self.assertIn('name="action" value="reject"', self.form_of(html, "layer-ask-reject"))

    def test_someone_who_may_only_look_gets_no_button_and_no_question(self):
        from django.contrib.auth.models import Group

        from user.models import GroupTabPermission

        group = Group.objects.create(name="Lookers")
        GroupTabPermission.objects.create(group=group, tab_code="layer_egg_sale_list", can_view=True)
        self.client.force_login(plain_user("looker", [group]))
        html = self.markup("egg_sale", self.sale)
        for absent in ('name="reason"', "layer-ask-cancel", "layer-ask-delete", 'name="action"'):
            self.assertNotIn(absent, html)

    def test_cancelling_through_the_question_still_needs_the_reason(self):
        url = reverse("layer_egg_sale_action", args=[self.sale.pk])
        self.client.post(url, {"action": "cancel", "reason": "   "})
        self.sale.refresh_from_db()
        self.assertEqual(self.sale.status, "posted")
        self.client.post(url, {"action": "cancel", "reason": "Wrong customer"})
        self.sale.refresh_from_db()
        self.assertEqual((self.sale.status, self.sale.cancel_reason.lower()), ("cancelled", "wrong customer"))
