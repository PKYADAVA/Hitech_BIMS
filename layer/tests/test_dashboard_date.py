"""The date box on the Layer dashboard, on the website and on the phone.

The fixture has 6,000 birds placed in Shed A on 2 March 2026 and 3,100 eggs collected and graded on the 10th.
"Today" is held at 20 March."""
from datetime import date
from unittest import mock

from django.urls import reverse

from layer.models import LayerBirdTransfer, LayerDailyRecord, LayerHealthEvent, LayerVaccinationSchedule
from layer.services import overview, rearing
from layer.tests.factories import post
from layer.tests.test_phone_pages import PhoneBase

TODAY = date(2026, 3, 20)


class DayBase(PhoneBase):
    def setUp(self):
        super().setUp()
        clock = mock.patch("django.utils.timezone.localdate", return_value=TODAY)
        clock.start()
        self.addCleanup(clock.stop)

    def on(self, day):
        return overview.dashboard(self.admin, day)

    def record(self, day, dead, culls=0):
        return post(LayerDailyRecord.objects.create(date=day, flock=self.flock, shed=self.shed, mortality=dead,
                                                    culls=culls), self.admin)


class ChosenDayTests(DayBase):
    def test_nothing_nonsense_or_a_day_to_come_means_today(self):
        for text in (None, "", "yesterday", "2026-02-30", "2026-13-01", "2026-03-21", "2026-03-20"):
            with self.subTest(text=text):
                self.assertEqual(overview.chosen_day(text), TODAY)
        self.assertEqual(overview.chosen_day("2026-03-09"), date(2026, 3, 9))


class PastDayFiguresTests(DayBase):
    def test_before_the_birds_arrived_there_is_nothing(self):
        data = self.on(date(2026, 3, 1))
        self.assertEqual((data["live_birds"], data["active_flocks"]), (0, 0))
        self.assertEqual([(r["birds"], r["flocks"]) for r in data["shed_rows"]], [(0, ""), (0, "")])
        self.assertEqual((data["laying_cards"]["Eggs collected"], data["laying_cards"]["Graded eggs in stock"]), (0, 0))

    def test_eggs_and_egg_stock_are_those_of_the_day(self):
        before, after = self.on(date(2026, 3, 9)), self.on(date(2026, 3, 10))
        self.assertEqual((before["laying_cards"]["Eggs collected"], before["laying_cards"]["Graded eggs in stock"]),
                         (0, 0))
        self.assertEqual((after["laying_cards"]["Eggs collected"], int(after["laying_cards"]["Graded eggs in stock"])),
                         (3100, 3100))

    def test_deaths_and_birds_are_as_they_stood(self):
        self.record(date(2026, 3, 12), dead=7, culls=2)
        before, day, today = self.on(date(2026, 3, 11)), self.on(date(2026, 3, 12)), self.on(None)
        self.assertEqual((before["live_birds"], before["rearing_cards"]["Dead"], before["rearing_cards"]["Culled"]),
                         (6000, 0, 0))
        self.assertEqual((day["live_birds"], day["rearing_cards"]["Dead"], day["rearing_cards"]["Culled"]),
                         (5991, 7, 2))
        self.assertEqual((today["live_birds"], today["rearing_cards"]["Dead today"]), (5991, 0))
        self.assertEqual([r["birds"] for r in before["farm_rows"] if r["farm"] == self.farm], [6000])

    def test_a_shed_names_the_flocks_it_held_that_day(self):
        post(LayerBirdTransfer.objects.create(date=date(2026, 3, 12), flock=self.flock, from_shed=self.shed,
                                              to_shed=self.w["shed_b"], quantity=6000), self.admin)
        names = lambda data: {r["shed"].name: (r["birds"], r["flocks"]) for r in data["shed_rows"]}
        self.assertEqual(names(self.on(date(2026, 3, 11)))["Shed A"], (6000, self.flock.name))
        self.assertEqual(names(self.on(None)), {"Shed A": (0, ""), "Shed B": (6000, self.flock.name)})

    def test_medicine_given_later_does_not_reach_back_but_the_sale_hold_is_as_strict_as_before(self):
        self.flock.hatch_date = date(2026, 2, 1)
        self.flock.save()
        schedule = LayerVaccinationSchedule.objects.create(name="Newcastle", age_days=30, item=self.w["vaccine"],
                                                           withdrawal_days=0)
        post(LayerHealthEvent.objects.create(date=date(2026, 3, 15), flock=self.flock, shed=self.shed,
                                             kind="vaccination", schedule=schedule, item=self.w["vaccine"],
                                             quantity=6, birds_treated=6000, withdrawal_days=30), self.admin)
        earlier, today = self.on(date(2026, 3, 10))["rearing_cards"], self.on(None)["rearing_cards"]
        self.assertEqual((earlier["Vaccinations overdue"], earlier["Flocks on egg withdrawal"]), (1, 0))
        self.assertEqual((today["Vaccinations overdue"], today["Flocks on egg withdrawal"]), (0, 1))
        self.assertIsNotNone(rearing.egg_sale_blocked_until(self.flock, as_of=date(2026, 3, 10)))


class InactiveFarmTests(DayBase):
    def test_an_inactive_farm_with_birds_is_still_counted_and_says_it_is_inactive(self):
        self.farm.is_active = False
        self.farm.save()
        data = self.on(None)
        self.assertEqual(data["live_birds"], 6000)
        self.assertEqual([(r["farm"].pk, r["birds"]) for r in data["farm_rows"]], [(self.farm.pk, 6000)])
        self.assertContains(self.client.get(reverse("layer_dashboard")), ">Inactive</span>")
        farms = self.blocks(self.data(self.get("pages/dashboard")), "list", "Farms")[0]["rows"]
        self.assertIn("inactive farm", farms[0]["subtitle"])

    def test_an_inactive_farm_with_no_birds_that_day_is_left_off(self):
        self.farm.is_active = False
        self.farm.save()
        data = self.on(date(2026, 3, 1))                             # before the birds arrived
        self.assertEqual((data["farm_rows"], data["shed_rows"]), ([], []))


class WebDateBoxTests(DayBase):
    def open(self, query=""):
        response = self.client.get(reverse("layer_dashboard") + query)
        self.assertEqual(response.status_code, 200)
        return response

    def test_today_unless_a_day_is_asked_for(self):
        page = self.open()
        self.assertFalse(page.context["past"])
        self.assertContains(page, 'value="2026-03-20" max="2026-03-20"')
        self.assertContains(page, "Dead today")
        self.assertNotContains(page, ">Today</a>")

    def test_a_past_day_says_so_and_offers_the_way_back(self):
        page = self.open("?date=2026-03-09")
        self.assertContains(page, 'value="2026-03-09"')
        self.assertContains(page, "09-Mar-2026")
        self.assertContains(page, "Flocks with birds")
        self.assertContains(page, ">Today</a>")
        self.assertNotContains(page, "Dead today")

    def test_a_bad_date_in_the_address_shows_today(self):
        self.assertFalse(self.open("?date=2026-02-30").context["past"])


class PhoneDateBoxTests(DayBase):
    def test_the_page_asks_for_a_date_box_and_starts_at_today(self):
        page = self.data(self.get("pages/dashboard"))
        self.assertEqual(page["date"], {"param": "date", "value": "2026-03-20", "today": "2026-03-20"})
        self.assertEqual(self.blocks(page, "note"), [])
        self.assertEqual(self.figure(page, "Dead today"), "0")

    def test_a_past_day_gives_that_days_figures_like_the_website(self):
        self.record(date(2026, 3, 12), dead=7)
        page = self.data(self.get("pages/dashboard?date=2026-03-12"))
        self.assertEqual(page["date"]["value"], "2026-03-12")
        self.assertIn("12-Mar-2026", self.blocks(page, "note")[0]["text"])
        self.assertEqual((self.figure(page, "Dead"), self.figure(page, "Live birds")), ("7", "5,993"))
        self.assertEqual(self.blocks(page, "list", "Flocks with birds")[0]["rows"][0]["badge"], "5,993")
        self.assertEqual(self.blocks(page, "figures", "Awaiting action now")[0]["title"], "Awaiting action now")
        web = self.client.get(reverse("layer_dashboard") + "?date=2026-03-12").context
        self.assertEqual(self.figure(page, "Dead"), str(web["rearing_cards"]["Dead"]))

    def test_the_date_does_not_open_the_dashboard_to_someone_without_it(self):
        self.clerk(layer_daily_record_list="view")
        self.assertEqual(self.get("pages/dashboard?date=2026-03-12").status_code, 403)
