"""A register or report must not ask the database more questions for every extra row it lists: with many records
that is what makes a page slow. Each page is loaded with a few rows and then with many; the number of queries
must not grow with them."""
from datetime import date, timedelta

from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse

from layer.models import LayerDailyRecord, LayerEggCollection, LayerEggSale, LayerEggSaleLine, LayerFeedConsumption
from layer.tests.factories import housed_world, make_customer, make_egg_world, post

FEW, MANY = 3, 25


class QueryBase(TestCase):
    def setUp(self):
        self.w = housed_world(feed_kg=5000)
        self.client.force_login(self.w["admin"])
        self.day = date(2026, 3, 1)

    def queries(self, url):
        with CaptureQueriesContext(connection) as seen:
            reply = self.client.get(url)
        self.assertEqual(reply.status_code, 200, url)
        return len(seen)

    def assert_flat(self, url):
        self.add_records(FEW)
        few = self.queries(url)
        self.add_records(MANY - FEW)
        many = self.queries(url)
        self.assertLessEqual(many, few + 2, f"{url}: {few} queries with {FEW} rows, {many} with {MANY}")


class QueryCountTests(QueryBase):
    def add_records(self, n):
        for _ in range(n):
            self.day += timedelta(days=1)
            LayerDailyRecord.objects.create(date=self.day, flock=self.w["flock"], shed=self.w["shed_a"],
                                            mortality=1, culls=0)

    def test_the_daily_record_register(self):
        self.assert_flat(reverse("layer_daily_record_list"))

    def test_the_mortality_report(self):
        self.assert_flat(reverse("layer_mortality_report"))

    def test_the_flock_register_report(self):
        self.assert_flat(reverse("layer_flock_register_report"))
        

    def test_the_daily_record_register_as_a_phone_list(self):
        self.add_records(FEW)
        url = "/api/v1/layer/docs/daily_record/"
        few = self.queries(url)
        self.add_records(MANY - FEW)
        self.assertLessEqual(self.queries(url), few + 2)


    def test_a_closing_figure_worked_out_for_a_page_is_the_one_a_single_record_gives(self):
        from layer.services import day_context
        self.add_records(6)
        records = list(LayerDailyRecord.objects.order_by("date"))
        post(records[1], self.w["admin"])
        post(records[4], self.w["admin"])
        alone = {r.pk: r.birds_in_shed() for r in records}               # one query for each, as it always was
        fresh = list(LayerDailyRecord.objects.order_by("date"))
        day_context.warm_birds(fresh)
        self.assertEqual({r.pk: r.birds_in_shed() for r in fresh}, alone)
        self.assertEqual(len(alone), 6)


class OtherRegisterQueryTests(QueryBase):
    def setUp(self):
        super().setUp()
        make_egg_world(self.w)
        self.customer = make_customer()

    def add_records(self, n):
        for _ in range(n):
            self.day += timedelta(days=1)
            LayerEggCollection.objects.create(date=self.day, flock=self.w["flock"], shed=self.w["shed_a"],
                                              round=self.w["morning"], good=100)
            LayerFeedConsumption.objects.create(date=self.day, flock=self.w["flock"], shed=self.w["shed_a"],
                                                item=self.w["feed"], quantity_kg=10)
            sale = LayerEggSale.objects.create(date=self.day, farm=self.w["farm"], customer=self.customer)
            LayerEggSaleLine.objects.create(sale=sale, grade=self.w["grades"]["M"], quantity=10, rate=3)

    def test_the_registers_and_phone_lists_of_other_documents(self):
        self.add_records(FEW)
        urls = [reverse("layer_egg_collection_list"), reverse("layer_feed_consumption_list"),
                reverse("layer_egg_sale_list")] + [f"/api/v1/layer/docs/{k}/" for k in
                                                   ("egg_collection", "feed_consumption", "egg_sale")]
        few = {u: self.queries(u) for u in urls}
        self.add_records(MANY - FEW)
        for url in urls:
            with self.subTest(url=url):
                self.assertLessEqual(self.queries(url), few[url] + 2)

    def test_every_report_with_eggs_feed_sales_and_deaths_behind_it(self):
        from layer import api as layer_api
        original = self.add_records

        def everything(n):
            for _ in range(n):
                original(1)
                LayerDailyRecord.objects.create(date=self.day, flock=self.w["flock"], shed=self.w["shed_a"],
                                                mortality=1, culls=0)
        self.add_records = everything
        urls = [reverse(tab) for tab, _title in layer_api._report_items()]
        self.add_records(FEW)
        few = {u: self.queries(u) for u in urls}
        self.add_records(MANY - FEW)
        for url in urls:
            with self.subTest(url=url):
                many = self.queries(url)
                self.assertLessEqual(many, few[url] + 2, f"{url}: {few[url]} queries with {FEW} rows, {many} with {MANY}")
