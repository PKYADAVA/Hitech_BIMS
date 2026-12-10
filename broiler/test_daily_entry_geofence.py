"""Where a Daily Entry may be made from: the company rule, one person's own,
the phone and the website, and what each does with an entry that is too far."""
from types import SimpleNamespace

from django.contrib.auth.models import User
from django.urls import reverse
from rest_framework.test import APIClient

from broiler import test_daily_entry_safety as base
from broiler.models import (DailyEntry, DailyEntryGeofenceSettings as Company,
                            DailyEntryGeofenceUserRule as Own)
from broiler.services.entry_geofence import assess, distance_m, rule_for

LAT, LON = 21.1458, 79.0882
NEAR = (LAT + 0.0027, LON)          # about 300 m north
FAR = (LAT + 0.02, LON)             # about 2.2 km north


def turn_on(radius=500, mode="block"):
    settings = Company.get_solo()
    settings.enabled, settings.radius_m, settings.mode = True, radius, mode
    settings.save()


class DistanceTests(base.TestCase):
    def test_a_known_distance(self):
        self.assertAlmostEqual(distance_m(LAT, LON, LAT + 0.0027, LON), 300, delta=3)
        self.assertEqual(distance_m(LAT, LON, LAT, LON), 0)


class RuleTests(base.TestCase):
    def setUp(self):
        super().setUp()
        self.person = User.objects.create_user("walker", password="pw")

    def test_off_until_switched_on(self):
        self.assertFalse(rule_for(self.person).active)

    def test_follows_the_company_by_default(self):
        turn_on(radius=700, mode="flag")
        rule = rule_for(self.person)
        self.assertEqual((rule.active, rule.radius_m, rule.mode), (True, 700, "flag"))

    def test_a_person_can_be_switched_off_or_on_alone(self):
        turn_on()
        Own.objects.create(user=self.person, rule="off")
        self.assertFalse(rule_for(self.person).active)
        company = Company.get_solo()
        company.enabled = False
        company.save()
        Own.objects.filter(user=self.person).update(rule="on")
        self.assertTrue(rule_for(self.person).active)

    def test_a_persons_own_distance_and_action_win_when_given(self):
        turn_on(radius=500, mode="block")
        Own.objects.create(user=self.person, rule="on", radius_m=100, mode="flag")
        rule = rule_for(self.person)
        self.assertEqual((rule.radius_m, rule.mode), (100, "flag"))
        Own.objects.filter(user=self.person).update(radius_m=None, mode="")
        rule = rule_for(self.person)
        self.assertEqual((rule.radius_m, rule.mode), (500, "block"))


class AssessTests(base.TestCase):
    def setUp(self):
        super().setUp()
        self.person = User.objects.create_user("walker", password="pw")
        self.farm = SimpleNamespace(farm_name="Test Farm", farm_latitude=LAT, farm_longitude=LON)

    def test_nothing_is_checked_while_off(self):
        self.assertFalse(assess(self.person, self.farm, *FAR).checked)

    def test_a_farm_with_no_position_is_refused_in_either_mode(self):
        self.farm.farm_latitude = None
        for mode in ("block", "flag"):
            turn_on(mode=mode)
            self.assertIn("not on file", assess(self.person, self.farm, *NEAR).refusal)

    def test_near_passes_with_its_distance(self):
        turn_on()
        verdict = assess(self.person, self.farm, *NEAR)
        self.assertEqual((verdict.refusal, verdict.away), ("", False))
        self.assertAlmostEqual(verdict.distance_m, 300, delta=3)

    def test_far_is_refused_or_flagged_as_set(self):
        turn_on(mode="block")
        verdict = assess(self.person, self.farm, *FAR)
        self.assertIn("2.2 km", verdict.refusal)
        turn_on(mode="flag")
        verdict = assess(self.person, self.farm, *FAR)
        self.assertEqual((verdict.refusal, verdict.away), ("", True))

    def test_no_position_is_refused_when_blocking_and_flagged_otherwise(self):
        turn_on(mode="block")
        self.assertIn("position is needed", assess(self.person, self.farm, None, None).refusal)
        turn_on(mode="flag")
        verdict = assess(self.person, self.farm, None, None)
        self.assertEqual((verdict.refusal, verdict.away, verdict.distance_m), ("", True, None))


class GeofenceSaveTests(base.DailyEntryEndpointTestCase):
    def setUp(self):
        super().setUp()
        self.login(*base.TABS, view=True, add=True, edit=True, delete=True)
        self.user = User.objects.get(pk=self.client.session["_auth_user_id"])
        self.put_farm(LAT, LON)
        self.phone = APIClient()
        self.phone.force_authenticate(self.user)

    def put_farm(self, lat, lon):
        # An update, not save(): the fixture farm's region is not a plain value.
        type(self.farm).objects.filter(pk=self.farm.pk).update(
            farm_latitude=lat, farm_longitude=lon)
        self.farm.refresh_from_db()

    def sheet(self, position=None, ago=5):
        row = {"date": self.day(ago), "batch": self.batch.id}
        if position:
            row["entry_latitude"], row["entry_longitude"] = position
        return self.add([row])

    def phone_save(self, position=None, ago=4):
        body = {"supervisor": self.sup.id, "farm": self.farm.id, "batch": self.batch.id,
                "date": self.day(ago)}
        if position:
            body["entry_latitude"], body["entry_longitude"] = position
        return self.phone.post("/api/v1/broiler/daily-entries/", body, format="json")

    def test_everything_saves_as_before_while_off(self):
        self.assertEqual(self.sheet().status_code, 201)
        self.assertEqual(self.phone_save(ago=4).status_code, 201)

    def test_website_near_saves_and_keeps_the_distance(self):
        turn_on()
        self.assertEqual(self.sheet(NEAR).status_code, 201)
        entry = DailyEntry.objects.get()
        self.assertFalse(entry.away_from_farm)
        self.assertAlmostEqual(entry.distance_from_farm_m, 300, delta=3)

    def test_website_far_is_refused_and_nothing_is_saved(self):
        turn_on()
        response = self.sheet(FAR)
        self.assertEqual(response.status_code, 400, response.content)
        self.assertIn("2.2 km", response.content.decode())
        self.assertEqual(DailyEntry.objects.count(), 0)

    def test_website_with_no_position_is_refused_when_blocking(self):
        turn_on()
        self.assertEqual(self.sheet().status_code, 400)
        self.assertEqual(DailyEntry.objects.count(), 0)

    def test_website_far_is_saved_and_flagged_when_flagging(self):
        turn_on(mode="flag")
        self.assertEqual(self.sheet(FAR).status_code, 201)
        entry = DailyEntry.objects.get()
        self.assertTrue(entry.away_from_farm)
        self.assertGreater(entry.distance_from_farm_m, 2000)

    def test_a_farm_without_a_position_cannot_be_entered(self):
        self.put_farm(None, None)
        turn_on(mode="flag")
        response = self.sheet(NEAR)
        self.assertEqual(response.status_code, 400)
        self.assertIn("not on file", response.content.decode())
        self.assertEqual(self.phone_save(NEAR).status_code, 400)

    def test_phone_near_far_and_flag(self):
        turn_on()
        self.assertEqual(self.phone_save(NEAR, ago=4).status_code, 201)
        refused = self.phone_save(FAR, ago=3)
        self.assertEqual(refused.status_code, 400, refused.content)
        self.assertIn("2.2 km", refused.content.decode())
        turn_on(mode="flag")
        self.assertEqual(self.phone_save(FAR, ago=3).status_code, 201)
        flagged = DailyEntry.objects.get(date=base.timezone.localdate() - base.timedelta(days=3))
        self.assertTrue(flagged.away_from_farm)

    def test_the_phone_cannot_write_the_flag_itself(self):
        body = {"supervisor": self.sup.id, "farm": self.farm.id, "batch": self.batch.id,
                "date": self.day(4), "away_from_farm": True, "distance_from_farm_m": 99999}
        self.assertEqual(self.phone.post("/api/v1/broiler/daily-entries/", body, format="json").status_code, 201)
        entry = DailyEntry.objects.get()
        self.assertEqual((entry.away_from_farm, entry.distance_from_farm_m), (False, None))

    def test_one_person_off_while_the_company_is_on(self):
        turn_on()
        Own.objects.create(user=self.user, rule="off")
        self.assertEqual(self.sheet().status_code, 201)

    def test_an_edit_with_no_position_is_not_judged_again(self):
        entry = self.entry(ago=3)
        turn_on()
        self.assertEqual(self.change(entry, mortality=2).status_code, 200)

    def test_the_register_returns_the_distance_and_flag(self):
        self.entry(ago=3, distance_from_farm_m=1234, away_from_farm=True)
        row = self.send("get", reverse("daily_entry_api_list")).json()[0]
        self.assertEqual((row["distance_from_farm_m"], row["away_from_farm"]), (1234, True))

    def test_sheet_pages_know_whether_to_ask_the_browser(self):
        for name in ("daily_entry_add", "daily_entry_single_add"):
            self.assertContains(self.client.get(reverse(name)), "geofence-active")
        turn_on()
        page = self.client.get(reverse("daily_entry_add"))
        self.assertContains(page, '<script id="geofence-active" type="application/json">true</script>')


class GeofencePageTests(base.TestCase):
    def setUp(self):
        super().setUp()
        self.boss = User.objects.create_superuser("boss", password="pw")
        self.worker = User.objects.create_user("worker", password="pw")

    def test_only_a_superuser_gets_in(self):
        self.client.force_login(self.worker)
        self.assertEqual(self.client.get(reverse("daily_entry_geofence")).status_code, 403)
        self.assertEqual(self.client.post(reverse("daily_entry_geofence"), {"radius_m": "50"}).status_code, 403)

    def test_saving_the_company_rule_and_one_person(self):
        self.client.force_login(self.boss)
        self.assertEqual(self.client.get(reverse("daily_entry_geofence")).status_code, 200)
        response = self.client.post(reverse("daily_entry_geofence"), {
            "enabled": "on", "radius_m": "250", "mode": "flag",
            "rule_%d" % self.worker.pk: "on", "radius_%d" % self.worker.pk: "80",
            "mode_%d" % self.worker.pk: "block"})
        self.assertEqual(response.status_code, 302)
        company = Company.get_solo()
        self.assertEqual((company.enabled, company.radius_m, company.mode), (True, 250, "flag"))
        own = Own.objects.get(user=self.worker)
        self.assertEqual((own.rule, own.radius_m, own.mode), ("on", 80, "block"))
        # Back to Follow company removes the person's own row.
        self.client.post(reverse("daily_entry_geofence"), {
            "radius_m": "250", "mode": "flag", "rule_%d" % self.worker.pk: "follow"})
        self.assertFalse(Own.objects.filter(user=self.worker).exists())
        self.assertFalse(Company.get_solo().enabled)

    def test_a_bad_distance_saves_nothing(self):
        self.client.force_login(self.boss)
        self.client.post(reverse("daily_entry_geofence"), {"enabled": "on", "radius_m": "5", "mode": "block"})
        self.assertFalse(Company.get_solo().enabled)
