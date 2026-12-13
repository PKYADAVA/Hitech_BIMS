"""Broiler > Utilities > My Route Today on the website: a day's rounds and who has checked in."""
import datetime

from django.contrib.auth.models import Group, User
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from broiler.models import (Branch, BroilerFarm, Farmer, FarmRoute, FarmRouteStop, Region, Supervisor)
from broiler.services.route_trip import check_in, check_out, create_trip
from hr.models import Employee
from user.models import GroupTabPermission


class MyRoutePageTests(TestCase):
    def setUp(self):
        cache.clear()
        self.admin = User.objects.create_superuser("mr_admin", "mr@x.com", "Str0ngPass!")
        region = Region.objects.create(description="North")
        self.branch = Branch.objects.create(branch_name="Ayodhya", region=region, prefix="AY")
        self.farmer = Farmer.objects.create(farmer_name="Ramesh")
        self.asha = self.supervisor("Asha")
        self.bala = self.supervisor("Bala")
        self.today = timezone.localdate()
        self.route = self.round_for(self.asha, "Green Farm")
        self.other = self.round_for(self.bala, "River Farm")

    def supervisor(self, name):
        employee = Employee.objects.create(full_name=name)
        return Supervisor.objects.create(name=name, branch=self.branch, employee=employee)

    def round_for(self, supervisor, farm_name, date=None, **extra):
        farm = BroilerFarm.objects.create(farm_name=farm_name, branch=self.branch, supervisor=supervisor,
                                          farmer=self.farmer)
        route = FarmRoute.objects.create(date=date or self.today, branch=self.branch, supervisor=supervisor,
                                         **extra)
        FarmRouteStop.objects.create(route=route, sequence=1, kind=FarmRouteStop.KIND_START, label="Office",
                                     latitude=26.7, longitude=82.1)
        FarmRouteStop.objects.create(route=route, sequence=2, farm=farm, latitude=26.8, longitude=82.2)
        return route

    def page(self, user=None, **params):
        self.client.force_login(user or self.admin)
        response = self.client.get(reverse("my_route_today"), params)
        self.assertEqual(response.status_code, 200)
        return response

    def numbers(self, response):
        return {r["route"].route_no for r in response.context["rounds"]}

    def test_it_shows_todays_rounds_only(self):
        old = self.round_for(self.asha, "Old Farm", date=self.today - datetime.timedelta(days=3))
        self.assertEqual(self.numbers(self.page()), {self.route.route_no, self.other.route_no})
        self.assertEqual(self.numbers(self.page(date=old.date.isoformat())), {old.route_no})

    def test_a_template_and_a_cancelled_round_are_left_out(self):
        self.round_for(self.asha, "Template Farm", is_template=True)
        self.round_for(self.asha, "Dropped Farm", status=FarmRoute.STATUS_CANCELLED)
        self.assertEqual(self.numbers(self.page()), {self.route.route_no, self.other.route_no})

    def test_a_date_that_cannot_exist_means_today(self):
        self.assertEqual(self.page(date="2026-13-45").context["day"], self.today.isoformat())

    def test_the_check_in_and_check_out_show(self):
        farm_id = self.route.stops.get(kind=FarmRouteStop.KIND_FARM).farm_id
        create_trip(self.route, created_by=self.admin)
        arrived = timezone.now().replace(second=0, microsecond=0)
        check_in(self.route, farm_id, when=arrived)
        response = self.page(supervisor=self.asha.id)
        self.assertEqual(response.context["rounds"][0]["stops"][1]["state"], "here")
        self.assertContains(response, "Checked in")
        check_out(self.route, farm_id, when=arrived + datetime.timedelta(minutes=25))
        response = self.page(supervisor=self.asha.id)
        row = response.context["rounds"][0]["stops"][1]
        self.assertEqual((row["state"], row["minutes"]), ("visited", 25))
        self.assertEqual(response.context["reached_total"], 1)
        self.assertContains(response, timezone.localtime(arrived).strftime("%H:%M"))

    def test_a_supervisors_login_opens_on_their_own_round_and_may_pick_all(self):
        login = User.objects.create_superuser("mr_asha", "as@x.com", "Str0ngPass!")
        self.asha.employee.user = login
        self.asha.employee.save()
        self.assertEqual(self.numbers(self.page(login)), {self.route.route_no})
        self.assertEqual(self.numbers(self.page(login, supervisor="")),
                         {self.route.route_no, self.other.route_no})

    def test_it_answers_to_the_route_history_tick(self):
        member = User.objects.create_user("mr_member", "mm@x.com", "Str0ngPass!")
        group = Group.objects.create(name="Route Staff")
        member.groups.add(group)
        GroupTabPermission.objects.create(group=group, tab_code="farm_map_planner", can_view=True)
        self.client.force_login(member)
        self.assertNotEqual(self.client.get(reverse("my_route_today")).status_code, 200)
        cache.clear()
        GroupTabPermission.objects.create(group=group, tab_code="route_history", can_view=True)
        response = self.client.get(reverse("my_route_today"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, reverse("my_route_today"))
