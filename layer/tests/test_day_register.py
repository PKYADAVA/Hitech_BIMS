"""The website's Daily Record register: each row must agree with the record's own figures and add up across,
and a long list must not cost a query for every row."""
from datetime import date, timedelta
from decimal import Decimal

from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from layer import workflow
from layer.models import LayerDailyRecord, LayerFlock
from layer.services import day_context
from layer.tests.test_day_context import DAY, PLACED, Base


class RegisterBase(Base):
    def register(self, user=None):
        records = list(LayerDailyRecord.objects.select_related("flock", "shed").order_by("date", "id"))
        columns, cells = day_context.register(user or self.admin, records)
        headings = [heading for heading, _ in columns]
        self.assertTrue(all(len(row) == len(headings) for row in cells))
        return {record.pk: dict(zip(headings, row)) for record, row in zip(records, cells)}

    def row(self, record, **kw):
        return self.register(**kw)[record.pk]

    def assertReadsAcross(self, row):
        self.assertEqual(row["Opening birds"] + int(str(row["Other changes"]).replace(",", "")) - row["Dead"]
                         - row["Culled"], row["Closing birds"])


class BirdColumnTests(RegisterBase):
    def test_a_posted_row_agrees_with_the_record_and_adds_up_across(self):
        self.record(day=DAY - timedelta(days=1), dead=21)
        made = self.record(dead=7, culls=3)
        self.move(500)                                  # leaves Shed A the same day
        self.record(day=DAY + timedelta(days=1), dead=4)
        row = self.row(made)
        made = LayerDailyRecord.objects.get(pk=made.pk)
        self.assertEqual((row["Opening birds"], row["Closing birds"]), (made.opening_birds, made.closing_birds))
        self.assertEqual((row["Opening birds"], str(row["Other changes"]), row["Closing birds"]),
                         (5979, "-500", 5469))
        self.assertReadsAcross(row)

    def test_a_day_with_nothing_else_shows_no_change(self):
        row = self.row(self.record(dead=7))
        self.assertEqual(str(row["Other changes"]), "0")
        self.assertReadsAcross(row)

    def test_birds_coming_in_the_same_day_are_signed(self):
        self.move(500, day=DAY - timedelta(days=2))
        made = self.record(dead=1, shed=self.w["shed_b"])
        self.move(300)
        row = self.row(made)
        self.assertEqual(str(row["Other changes"]), "+300")
        self.assertReadsAcross(row)

    def test_an_entry_not_yet_posted_gives_no_closing_figure(self):
        draft = self.record(dead=5, posted=False)
        row = self.row(draft)
        self.assertEqual((row["Opening birds"], str(row["Other changes"]), row["Dead"], row["Closing birds"]),
                         (6000, "0", 5, "-"))

    def test_a_cancelled_entry_and_its_replacement_do_not_count_each_other_twice(self):
        wrong = self.record(dead=50)
        workflow.transition(wrong, "cancel", self.admin, reason="Wrong count")
        right = self.record(dead=5)
        shown = self.register()
        self.assertEqual((str(shown[wrong.pk]["Other changes"]), shown[wrong.pk]["Closing birds"]), ("-5", "-"))
        self.assertEqual((str(shown[right.pk]["Other changes"]), shown[right.pk]["Closing birds"]), ("0", 5995))
        self.assertReadsAcross(shown[right.pk])

    def test_a_posted_entry_moved_to_another_day_leaves_nothing_behind(self):
        made = self.record(dead=9)
        made.date = DAY + timedelta(days=2)
        workflow.amend(made, self.admin, "Wrong day", made.save)
        row = self.row(made)
        self.assertEqual((row["Opening birds"], str(row["Other changes"]), row["Closing birds"]),
                         (6000, "0", 5991))


class AgeColumnTests(RegisterBase):
    def test_the_age_is_the_flocks_own_reckoning(self):
        made = self.record(dead=1)
        flock = LayerFlock.objects.get(pk=self.w["flock"].pk)
        self.assertIsNone(flock.hatch_date)
        self.assertEqual(self.row(made)["Age (wk)"], flock.age_weeks(DAY))
        self.assertEqual(self.row(made)["Age (wk)"], (DAY - PLACED).days // 7)
        flock.hatch_date = date(2025, 12, 1)
        flock.save()
        self.assertEqual(self.row(made)["Age (wk)"], flock.age_weeks(DAY))
        self.assertEqual(self.row(made)["Age (wk)"], 14)


class FeedAndConditionColumnTests(RegisterBase):
    def test_posted_feed_of_the_same_flock_shed_and_day_is_added_up(self):
        made = self.record(dead=1)
        self.feed("400.5")
        self.feed("100")
        self.feed("70", posted=False)
        self.feed("900", day=DAY - timedelta(days=1))
        self.assertEqual(self.row(made)["Feed posted (kg)"], Decimal("500.5"))

    def test_a_day_with_no_posted_feed_shows_a_dash(self):
        made = self.record(dead=1)
        self.feed("70", posted=False)
        self.assertEqual(self.row(made)["Feed posted (kg)"], "-")

    def test_a_user_who_may_not_see_feed_has_no_feed_column(self):
        self.record(dead=1)
        self.feed("400")
        clerk = self.user_with("layer_daily_record_list")
        columns, cells = day_context.register(clerk, list(LayerDailyRecord.objects.all()))
        self.assertNotIn("Feed posted (kg)", [heading for heading, _ in columns])
        self.assertNotIn(Decimal("400"), cells[0])

    def test_water_temperature_and_humidity_are_there_to_be_switched_on(self):
        made = self.record(dead=1, posted=False)
        LayerDailyRecord.objects.filter(pk=made.pk).update(
            water_litres=Decimal("1250.5"), temp_min_c=Decimal("22.0"), temp_max_c=Decimal("31.5"),
            humidity_pct=Decimal("60.0"))
        row = self.row(made)
        self.assertEqual((row["Water (litres)"], row["Temperature (C)"], row["Humidity (%)"]),
                         (Decimal("1250.5"), "22.0 - 31.5", Decimal("60.0")))
        columns, _ = day_context.register(self.admin, [])
        self.assertEqual([heading for heading, hidden in columns if hidden],
                         ["Water (litres)", "Temperature (C)", "Humidity (%)"])

    def test_blank_conditions_show_a_dash(self):
        row = self.row(self.record(dead=1))
        self.assertEqual((row["Water (litres)"], row["Temperature (C)"], row["Humidity (%)"]), ("-", "-", "-"))


class RegisterPageTests(RegisterBase):
    def html(self, name="layer_daily_record_list"):
        reply = self.client.get(reverse(name))
        self.assertEqual(reply.status_code, 200)
        return reply.content.decode()

    def test_the_page_has_the_fuller_columns_and_hides_the_extra_ones_to_start_with(self):
        self.record(dead=7)
        html = self.html()
        head = html[html.index("layer-register\" data-export"):]
        head = head[:head.index("</thead>")]
        for heading in ("Age (wk)", "Opening birds", "Other changes", "Closing birds", "Feed posted (kg)"):
            self.assertIn(f"<th>{heading}</th>", head)
        self.assertIn('<th class="layer-extra">Water (litres)</th>', head)
        self.assertIn('{ targets: "layer-extra", visible: false }', html)
        self.assertIn("<td>6,000</td>", html)
        self.assertIn("<td>5,993</td>", html)

    def test_another_register_keeps_its_own_columns(self):
        self.feed("400")
        html = self.html("layer_feed_consumption_list")
        self.assertIn("<th>g / bird</th>", html)
        self.assertNotIn('class="layer-extra"', html)

    def test_a_longer_list_costs_no_more_queries_than_a_short_one(self):
        self.record(day=DAY, dead=1)
        self.feed("100", day=DAY)

        def cost():
            records = list(LayerDailyRecord.objects.select_related("flock", "shed"))
            with CaptureQueriesContext(connection) as seen:
                day_context.register(self.admin, records)
            return len(seen)

        cost()                                          # the first call may fill a cache
        short = cost()
        for n in range(1, 7):
            self.record(day=DAY + timedelta(days=n), dead=1)
        self.assertEqual(cost(), short)
