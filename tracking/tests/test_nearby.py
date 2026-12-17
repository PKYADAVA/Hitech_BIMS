"""A location with no street address is named after what BIMS has nearby."""
from django.contrib.auth.models import Group
from django.urls import reverse
from django.utils import timezone

from broiler.models import Branch, BroilerFarm, Farmer, Region, Supervisor
from hr.models import Employee
from tracking.models import EmployeeGeofence, EmployeeRoute, EmployeeRoutePoint
from tracking.services import nearby
from user.models import GroupAccessProfile

from .test_apis import ApiTestCase

HERE = (26.4300, 82.5400)


def farm(branch, name, latitude, longitude):
    supervisor = Supervisor.objects.create(branch=branch, name=f"{name} sup")
    farmer = Farmer.objects.create(farmer_name=f"{name} farmer")
    return BroilerFarm.objects.create(
        branch=branch, supervisor=supervisor, farmer=farmer, farm_name=name,
        region=branch.region.description, line="L1", farm_capacity=1000,
        farm_latitude=latitude, farm_longitude=longitude)


class NearbyTests(ApiTestCase):
    def setUp(self):
        super().setUp()
        region = Region.objects.create(description="East")
        self.branch = Branch.objects.create(branch_name="Akbarpur", region=region, prefix="AKB")
        self.other = Branch.objects.create(branch_name="Basti", region=region, prefix="BST")

    def test_names_the_closest_with_the_distance(self):
        farm(self.branch, "Far Farm", 26.48, 82.54)
        farm(self.branch, "Near Farm", 26.44, 82.54)
        self.assertEqual(nearby.describe(self.user, *HERE), "1.1 km from Near Farm")

    def test_a_saved_place_counts_and_close_by_reads_as_there(self):
        EmployeeGeofence.objects.create(
            name="Head Office", geofence_type="office",
            center_latitude="26.4301", center_longitude="82.5400")
        self.assertEqual(nearby.describe(self.user, *HERE), "At Head Office")

    def test_nothing_near_says_nothing(self):
        farm(self.branch, "Another District", 27.40, 82.54)
        self.assertEqual(nearby.describe(self.user, *HERE), "")

    def test_another_branchs_farm_is_not_named(self):
        group = Group.objects.create(name="Akbarpur team")
        GroupAccessProfile.objects.create(group=group, all_branches=False).branches.set(
            [self.branch])
        self.user.groups.add(group)
        farm(self.other, "Other Branch Farm", 26.4301, 82.54)
        farm(self.branch, "Own Farm", 26.44, 82.54)
        self.assertEqual(nearby.describe(self.user, *HERE), "1.1 km from Own Farm")

    def test_the_route_page_gets_it_only_when_there_is_no_address(self):
        farm(self.branch, "Near Farm", 26.44, 82.54)
        employee = Employee.objects.create(full_name="Rahul")
        route = EmployeeRoute.objects.create(employee=employee, date=timezone.localdate())
        point = EmployeeRoutePoint.objects.create(
            route=route, sequence=1, latitude="26.4300", longitude="82.5400",
            started_at=timezone.now())
        url = reverse("api_tracking_route")

        _response, data = self.get_json(url, employee=employee.pk)
        self.assertEqual(data["last_location"]["near"], "1.1 km from Near Farm")

        point.address = "Station Road"
        point.save(update_fields=["address"])
        _response, data = self.get_json(url, employee=employee.pk)
        self.assertNotIn("near", data["last_location"])
