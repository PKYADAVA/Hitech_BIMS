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
            "enabled": "on", "radius_m": "250", "mode": "flag", "min_accuracy_m": "40", "enabled_web": "on", "enabled_app": "on",
            "require_gps": "on", "check_distance": "on", "rule_%d" % self.worker.pk: "on", "apprule_%d" % self.worker.pk: "on",
            "radius_%d" % self.worker.pk: "80",
            "mode_%d" % self.worker.pk: "block"})
        self.assertEqual(response.status_code, 302)
        company = Company.get_solo()
        self.assertEqual((company.enabled, company.radius_m, company.mode), (True, 250, "flag"))
        own = Own.objects.get(user=self.worker)
        self.assertEqual((own.rule, own.radius_m, own.mode), ("on", 80, "block"))
        # Back to Follow company removes the person's own row.
        self.client.post(reverse("daily_entry_geofence"), {
            "radius_m": "250", "mode": "flag", "min_accuracy_m": "40", "enabled_web": "on", "enabled_app": "on",
            "rule_%d" % self.worker.pk: "follow"})
        self.assertFalse(Own.objects.filter(user=self.worker).exists())
        self.assertFalse(Company.get_solo().enabled)

    def test_a_bad_distance_saves_nothing(self):
        self.client.force_login(self.boss)
        self.client.post(reverse("daily_entry_geofence"), {"enabled": "on", "radius_m": "5", "mode": "block", "min_accuracy_m": "50", "enabled_web": "on", "enabled_app": "on"})
        self.assertFalse(Company.get_solo().enabled)


# ---- accuracy, require-GPS, audit trail, anomalies, offline ---------------

from datetime import timedelta  # noqa: E402

from django.utils import timezone  # noqa: E402

from broiler.models import GpsConfigChange, GpsValidationRecord  # noqa: E402
from broiler.services.entry_geofence import log_refusal  # noqa: E402


class AccuracyAndRequirementTests(base.TestCase):
    def setUp(self):
        super().setUp()
        self.person = User.objects.create_user("walker", password="pw")
        self.farm = SimpleNamespace(farm_name="Test Farm", farm_latitude=LAT, farm_longitude=LON)

    def test_a_poor_fix_is_asked_again_not_judged_on_distance(self):
        turn_on(mode="block")
        verdict = assess(self.person, self.farm, *FAR, accuracy=120)
        self.assertEqual(verdict.reason, "poor_accuracy")
        self.assertIn("accurate to 120 m", verdict.refusal)
        self.assertNotIn("km from", verdict.refusal)

    def test_a_poor_fix_is_flagged_as_inaccurate_not_as_away(self):
        turn_on(mode="flag")
        verdict = assess(self.person, self.farm, *NEAR, accuracy=120)
        self.assertEqual((verdict.refusal, verdict.away, verdict.reason), ("", True, "poor_accuracy"))

    def test_a_good_fix_is_judged_on_distance(self):
        turn_on(mode="block")
        self.assertEqual(assess(self.person, self.farm, *NEAR, accuracy=20).refusal, "")
        self.assertEqual(assess(self.person, self.farm, *FAR, accuracy=20).reason, "outside_radius")

    def test_an_unknown_accuracy_is_not_held_against_an_older_phone(self):
        turn_on(mode="block")
        self.assertEqual(assess(self.person, self.farm, *NEAR).refusal, "")

    def test_the_minimum_accuracy_is_the_companys_setting(self):
        turn_on(mode="block")
        company = Company.get_solo()
        company.min_accuracy_m = 200
        company.save()
        self.assertEqual(assess(self.person, self.farm, *NEAR, accuracy=120).refusal, "")

    def test_gps_not_required_lets_an_entry_with_no_position_through_unchecked(self):
        turn_on(mode="block")
        company = Company.get_solo()
        company.require_gps = False
        company.save()
        self.assertFalse(assess(self.person, self.farm, None, None).checked)
        # ...but a position that does arrive is still judged.
        self.assertEqual(assess(self.person, self.farm, *FAR).reason, "outside_radius")


class AuditTests(base.DailyEntryEndpointTestCase):
    def setUp(self):
        super().setUp()
        self.login(*base.TABS, view=True, add=True, edit=True, delete=True)
        self.user = User.objects.get(pk=self.client.session["_auth_user_id"])
        type(self.farm).objects.filter(pk=self.farm.pk).update(farm_latitude=LAT, farm_longitude=LON)
        self.farm.refresh_from_db()
        self.phone = APIClient()
        self.phone.force_authenticate(self.user)

    def phone_save(self, position, ago=4, key=None, **extra):
        body = {"supervisor": self.sup.id, "farm": self.farm.id, "batch": self.batch.id,
                "date": self.day(ago), "entry_latitude": position[0],
                "entry_longitude": position[1], **extra}
        headers = {"HTTP_IDEMPOTENCY_KEY": key} if key else {}
        return self.phone.post("/api/v1/broiler/daily-entries/", body, format="json", **headers)

    def test_an_allowed_entry_leaves_its_evidence(self):
        turn_on()
        taken = (timezone.now() - timedelta(seconds=20)).isoformat()
        response = self.phone_save(NEAR, key="tx-1", entry_accuracy_m=12.5,
                                   entry_position_at=taken, entry_device="Pixel 7")
        self.assertEqual(response.status_code, 201, response.content)
        record = GpsValidationRecord.objects.get()
        entry = DailyEntry.objects.get()
        self.assertEqual((record.entry, record.user, record.farm, record.result, record.source),
                         (entry, self.user, self.farm, "allowed", "phone"))
        self.assertEqual((record.transaction_id, record.accuracy_m, record.device), ("tx-1", 12.5, "Pixel 7"))
        self.assertEqual((record.farm_latitude, record.farm_longitude), (LAT, LON))
        self.assertAlmostEqual(record.latitude, NEAR[0])
        self.assertAlmostEqual(record.distance_m, 300, delta=3)
        self.assertEqual(record.captured_at.isoformat(), entry.entry_position_at.isoformat())
        self.assertEqual(entry.entry_accuracy_m, 12.5)
        self.assertEqual(record.rule["radius_m"], 500)
        self.assertEqual(record.rule["mode"], "block")
        self.assertEqual(record.sync_status, "online")

    def test_a_refused_attempt_is_kept_too_with_no_entry(self):
        turn_on()
        self.assertEqual(self.phone_save(FAR).status_code, 400)
        record = GpsValidationRecord.objects.get()
        self.assertEqual((record.result, record.reason, record.entry), ("rejected", "outside_radius", None))
        self.assertEqual(DailyEntry.objects.count(), 0)

    def test_a_website_refusal_is_kept_even_though_the_sheet_rolls_back(self):
        turn_on()
        row = {"date": self.day(5), "batch": self.batch.id,
               "entry_latitude": FAR[0], "entry_longitude": FAR[1]}
        self.assertEqual(self.add([row]).status_code, 400)
        record = GpsValidationRecord.objects.get()
        self.assertEqual((record.result, record.source), ("rejected", "web"))

    def test_a_website_save_is_recorded_with_its_transaction(self):
        turn_on(mode="flag")
        row = {"date": self.day(5), "batch": self.batch.id, "transaction_id": "web-9",
               "entry_latitude": FAR[0], "entry_longitude": FAR[1], "entry_accuracy_m": 8}
        self.assertEqual(self.add([row]).status_code, 201)
        record = GpsValidationRecord.objects.get()
        self.assertEqual((record.result, record.reason, record.transaction_id, record.source),
                         ("flagged", "outside_radius", "web-9", "web"))
        self.assertEqual(DailyEntry.objects.get().gps_reason, "outside_radius")

    def test_nothing_is_recorded_while_the_rule_is_off(self):
        self.phone_save(NEAR)
        self.assertEqual(GpsValidationRecord.objects.count(), 0)

    def test_a_resent_transaction_never_leaves_a_second_saved_record(self):
        turn_on()
        self.assertEqual(self.phone_save(NEAR, key="tx-dup").status_code, 201)
        self.phone_save(NEAR, key="tx-dup")        # the same entry arriving again
        self.assertEqual(GpsValidationRecord.objects.filter(result="allowed").count(), 1)
        self.assertEqual(DailyEntry.objects.count(), 1)

    def test_an_offline_entry_is_judged_on_its_own_position_and_time(self):
        turn_on()
        early = (timezone.now() - timedelta(hours=6)).isoformat()
        far_then = self.phone_save(FAR, entry_position_at=early)
        self.assertEqual(far_then.status_code, 400)        # never approved by arriving late
        response = self.phone_save(NEAR, ago=3, entry_position_at=early, key="tx-off")
        self.assertEqual(response.status_code, 201, response.content)
        record = GpsValidationRecord.objects.get(result="allowed")
        self.assertEqual(record.sync_status, "offline_synced")
        self.assertLess(record.captured_at, record.received_at - timedelta(hours=5))
        self.assertNotIn("stale_position", record.anomalies)

    def test_the_header_marks_a_queued_entry_as_offline(self):
        turn_on()
        body = {"supervisor": self.sup.id, "farm": self.farm.id, "batch": self.batch.id,
                "date": self.day(4), "entry_latitude": NEAR[0], "entry_longitude": NEAR[1]}
        self.phone.post("/api/v1/broiler/daily-entries/", body, format="json",
                        HTTP_X_SYNC_ORIGIN="offline-queue")
        self.assertEqual(GpsValidationRecord.objects.get().sync_status, "offline_synced")

    def test_a_rule_change_after_capture_is_noted_for_review(self):
        taken = timezone.now() - timedelta(hours=3)
        GpsConfigChange.objects.create(scope="company", field="radius_m", old_value="500",
                                       new_value="300", company_version=2)
        turn_on()
        self.phone_save(NEAR, entry_position_at=taken.isoformat())
        self.assertIn("rule_changed_since_capture", GpsValidationRecord.objects.get().anomalies)

    def test_a_poor_fix_is_refused_and_recorded_as_such(self):
        turn_on()
        response = self.phone_save(NEAR, entry_accuracy_m=300)
        self.assertEqual(response.status_code, 400)
        self.assertIn("accurate to 300 m", response.content.decode())
        self.assertEqual(GpsValidationRecord.objects.get().reason, "poor_accuracy")

    def test_oddities_are_recorded_but_never_refuse_on_their_own(self):
        turn_on()
        response = self.phone_save(NEAR, entry_mocked=True, entry_accuracy_m=0)
        self.assertEqual(response.status_code, 201, response.content)
        self.assertEqual(set(GpsValidationRecord.objects.get().anomalies),
                         {"mock_location", "perfect_accuracy"})

    def test_an_impossible_journey_is_noted(self):
        turn_on(radius=50000)
        now = timezone.now()
        self.phone_save(NEAR, ago=4, entry_position_at=(now - timedelta(minutes=30)).isoformat())
        far = (LAT + 1.5, LON)          # ~170 km away, half an hour later
        type(self.farm).objects.filter(pk=self.farm.pk).update(
            farm_latitude=far[0], farm_longitude=far[1])
        self.phone_save(far, ago=3, entry_position_at=now.isoformat())
        last = GpsValidationRecord.objects.order_by("-id").first()
        self.assertIn("impossible_travel", last.anomalies)

    def test_the_phone_cannot_forge_the_reason(self):
        self.phone_save(NEAR, gps_reason="outside_radius", away_from_farm=True)
        entry = DailyEntry.objects.get()
        self.assertEqual((entry.gps_reason, entry.away_from_farm), ("", False))

    def test_an_entry_never_moves_the_farms_own_position(self):
        turn_on()
        self.phone_save(NEAR)
        self.farm.refresh_from_db()
        self.assertEqual((self.farm.farm_latitude, self.farm.farm_longitude), (LAT, LON))


class ConfigHistoryTests(base.TestCase):
    def setUp(self):
        super().setUp()
        self.boss = User.objects.create_superuser("boss", password="pw")
        self.worker = User.objects.create_user("worker", password="pw")
        self.client.force_login(self.boss)

    def save(self, **extra):
        data = {"radius_m": "500", "min_accuracy_m": "50", "enabled_web": "on", "enabled_app": "on", "mode": "block", "require_gps": "on", "check_distance": "on",
                "applies_to": "daily_entry"}
        data.update(extra)
        return self.client.post(reverse("daily_entry_geofence"), data)

    def test_every_company_change_is_recorded_with_who_and_a_new_version(self):
        self.save(enabled="on", radius_m="300", min_accuracy_m="25", mode="flag")
        changes = {c.field: (c.old_value, c.new_value) for c in GpsConfigChange.objects.filter(scope="company")}
        self.assertEqual(changes["enabled"], ("off", "on"))
        self.assertEqual(changes["radius_m"], ("500", "300"))
        self.assertEqual(changes["min_accuracy_m"], ("50", "25"))
        self.assertEqual(changes["mode"], ("block", "flag"))
        self.assertTrue(all(c.by == self.boss for c in GpsConfigChange.objects.all()))
        self.assertEqual(Company.get_solo().version, 2)

    def test_saving_with_nothing_changed_records_nothing_and_keeps_the_version(self):
        self.save()
        self.assertEqual(GpsConfigChange.objects.count(), 0)
        self.assertEqual(Company.get_solo().version, 1)

    def test_a_users_override_is_recorded(self):
        self.save(**{"rule_%d" % self.worker.pk: "on", "apprule_%d" % self.worker.pk: "on",
                     "radius_%d" % self.worker.pk: "120"})
        fields = {c.field: c.new_value for c in GpsConfigChange.objects.filter(scope="user")}
        self.assertEqual(fields, {"rule": "on", "app_rule": "on", "radius_m": "120"})
        self.assertEqual(GpsConfigChange.objects.filter(scope="user")[0].target_user, self.worker)

    def test_a_bad_accuracy_saves_nothing(self):
        self.save(min_accuracy_m="2", enabled="on")
        self.assertFalse(Company.get_solo().enabled)

    def test_the_audit_page_is_for_superusers_and_lists_what_was_seen(self):
        GpsValidationRecord.objects.create(user=self.worker, result="flagged",
                                           reason="outside_radius", distance_m=2200, rule={})
        page = self.client.get(reverse("daily_entry_geofence_audit"))
        self.assertContains(page, "outside_radius")
        self.client.force_login(self.worker)
        self.assertEqual(self.client.get(reverse("daily_entry_geofence_audit")).status_code, 403)

    def test_an_employee_cannot_change_the_rule(self):
        self.client.force_login(self.worker)
        self.assertEqual(self.save(enabled="on").status_code, 403)
        self.assertFalse(Company.get_solo().enabled)


# ---- other transactions: Medicine & Vaccine Consumption --------------------

from broiler.models import MedicineVaccineEntry  # noqa: E402


class OtherTransactionTests(base.DailyEntryEndpointTestCase):
    TABS = ("daily_entry_list", "medicine_entry_list")

    def setUp(self):
        super().setUp()
        self.login(*self.TABS, view=True, add=True, edit=True, delete=True)
        self.user = User.objects.get(pk=self.client.session["_auth_user_id"])
        type(self.farm).objects.filter(pk=self.farm.pk).update(farm_latitude=LAT, farm_longitude=LON)
        self.farm.refresh_from_db()
        self.phone = APIClient()
        self.phone.force_authenticate(self.user)

    def cover(self, *kinds):
        company = Company.get_solo()
        company.applies_to = list(kinds)
        company.save()

    def medicine_web(self, position=None, ago=3):
        row = {"farm": self.farm.id, "batch": self.batch.id, "date": self.day(ago),
               "item": self.feed.id, "qty": "1"}
        if position:
            row["entry_latitude"], row["entry_longitude"] = position
        return self.send("post", reverse("medicine_entry_api_list"),
                         {"supervisor": self.sup.id, "date": self.day(ago), "rows": [row]})

    def medicine_phone(self, position=None, ago=3):
        row = {"farm": self.farm.id, "batch": self.batch.id, "date": self.day(ago),
               "item": self.feed.id, "qty": "1"}
        if position:
            row["entry_latitude"], row["entry_longitude"] = position
        return self.phone.post("/api/v1/broiler/medicine-entries/save",
                               {"supervisor": self.sup.id, "date": self.day(ago), "rows": [row]},
                               format="json")

    def test_only_daily_entry_is_covered_until_the_company_adds_more(self):
        self.assertEqual(Company.get_solo().applies_to, ["daily_entry"])
        turn_on()
        self.assertEqual(self.medicine_web().status_code, 201)          # not covered: unchecked
        self.assertEqual(self.add([{"date": self.day(5), "batch": self.batch.id}]).status_code, 400)

    def test_medicine_on_the_website_follows_the_same_rule(self):
        turn_on()
        self.cover("daily_entry", "medicine_entry")
        refused = self.medicine_web(FAR)
        self.assertEqual(refused.status_code, 400, refused.content)
        self.assertIn("2.2 km", refused.content.decode())
        self.assertEqual(MedicineVaccineEntry.objects.count(), 0)
        self.assertEqual(self.medicine_web(NEAR).status_code, 201)
        saved = GpsValidationRecord.objects.get(result="allowed")
        self.assertEqual((saved.kind, saved.source, saved.object_id),
                         ("medicine_entry", "web", MedicineVaccineEntry.objects.get().id))
        self.assertIsNone(saved.entry)
        self.assertEqual(GpsValidationRecord.objects.filter(result="rejected", kind="medicine_entry").count(), 1)

    def test_medicine_on_the_phone_follows_the_same_rule(self):
        turn_on()
        self.cover("medicine_entry")
        self.assertEqual(self.medicine_phone(FAR).status_code, 400)
        self.assertEqual(self.medicine_phone(NEAR).status_code, 201)
        self.assertEqual(GpsValidationRecord.objects.get(result="allowed").source, "phone")
        # Daily Entry is not covered in this setup, so it saves from anywhere.
        self.assertEqual(self.add([{"date": self.day(5), "batch": self.batch.id}]).status_code, 201)

    def test_a_medicine_refusal_names_the_medicine_entry_not_the_daily_entry(self):
        turn_on()
        self.cover("medicine_entry")
        body = self.medicine_phone(FAR).content.decode()
        self.assertIn("A Medicine & Vaccine entry has to be made within", body.replace("&amp;", "&").replace("\u0026", "&"))
        self.assertNotIn("A Daily Entry has to be made", body)

    def test_the_phone_form_sends_its_position_as_text_and_keeps_it_with_the_row(self):
        turn_on()
        self.cover("medicine_entry")
        row = {"farm": self.farm.id, "batch": self.batch.id, "date": self.day(3),
               "item": self.feed.id, "qty": "1",
               # Exactly what the app's Medicine form sends: every value a string.
               "entry_latitude": str(NEAR[0]), "entry_longitude": str(NEAR[1]),
               "entry_accuracy_m": "9.5", "entry_position_at": "", "entry_mocked": "",
               "transaction_id": "phone-save-1-1"}
        response = self.phone.post("/api/v1/broiler/medicine-entries/save",
                                   {"supervisor": self.sup.id, "date": self.day(3), "rows": [row]},
                                   format="json")
        self.assertEqual(response.status_code, 201)
        record = GpsValidationRecord.objects.get(transaction_id="phone-save-1-1")
        self.assertEqual((record.result, record.source), ("allowed", "phone"))
        self.assertEqual(float(record.accuracy_m), 9.5)
        # A far reading from the same form is refused, and nothing is saved.
        row.update(entry_latitude=str(FAR[0]), transaction_id="phone-save-2-1")
        refused = self.phone.post("/api/v1/broiler/medicine-entries/save",
                                  {"supervisor": self.sup.id, "date": self.day(4), "rows": [dict(row, date=self.day(4))]},
                                  format="json")
        self.assertEqual(refused.status_code, 400)

    def test_the_settings_page_chooses_what_is_covered_and_records_it(self):
        boss = User.objects.create_superuser("boss", password="pw")
        self.client.force_login(boss)
        response = self.client.post(reverse("daily_entry_geofence"), {
            "enabled": "on", "radius_m": "500", "min_accuracy_m": "50", "enabled_web": "on", "enabled_app": "on", "mode": "block",
            "require_gps": "on", "check_distance": "on", "applies_to": ["daily_entry", "medicine_entry", "nonsense"]})
        self.assertEqual(response.status_code, 302)
        self.assertEqual(Company.get_solo().applies_to, ["daily_entry", "medicine_entry"])
        change = GpsConfigChange.objects.get(field="applies_to")
        self.assertEqual((change.old_value, change.new_value), ("daily_entry", "daily_entry,medicine_entry"))


# ---- farms without a position, and who may open the page -------------------

class WithoutFarmLocationTests(base.DailyEntryEndpointTestCase):
    def setUp(self):
        super().setUp()
        self.login(*base.TABS, view=True, add=True, edit=True, delete=True)
        self.user = User.objects.get(pk=self.client.session["_auth_user_id"])
        self.phone = APIClient()
        self.phone.force_authenticate(self.user)
        turn_on()                       # the fixture farm has no position

    def allow(self, on=True):
        company = Company.get_solo()
        company.allow_without_farm_location = on
        company.save()

    def test_refused_by_default_with_the_way_out(self):
        response = self.add([{"date": self.day(5), "batch": self.batch.id,
                              "entry_latitude": NEAR[0], "entry_longitude": NEAR[1]}])
        self.assertEqual(response.status_code, 400)
        self.assertIn("not on file", response.content.decode())

    def test_accepted_unchecked_and_noted_when_the_company_allows_it(self):
        self.allow()
        response = self.add([{"date": self.day(5), "batch": self.batch.id,
                              "entry_latitude": NEAR[0], "entry_longitude": NEAR[1]}])
        self.assertEqual(response.status_code, 201, response.content)
        entry = DailyEntry.objects.get()
        self.assertEqual((entry.gps_reason, entry.away_from_farm, entry.distance_from_farm_m),
                         ("farm_no_position", False, None))
        record = GpsValidationRecord.objects.get()
        self.assertEqual((record.result, record.reason), ("allowed", "farm_no_position"))
        self.assertTrue(record.rule["allow_without_farm_location"])

    def test_the_phone_gets_the_same_choice(self):
        body = {"supervisor": self.sup.id, "farm": self.farm.id, "batch": self.batch.id,
                "date": self.day(4), "entry_latitude": NEAR[0], "entry_longitude": NEAR[1]}
        self.assertEqual(self.phone.post("/api/v1/broiler/daily-entries/", body, format="json").status_code, 400)
        self.allow()
        self.assertEqual(self.phone.post("/api/v1/broiler/daily-entries/", body, format="json").status_code, 201)

    def test_the_setting_is_saved_and_recorded(self):
        boss = User.objects.create_superuser("boss", password="pw")
        self.client.force_login(boss)
        self.client.post(reverse("daily_entry_geofence"), {
            "enabled": "on", "radius_m": "500", "min_accuracy_m": "50", "enabled_web": "on", "enabled_app": "on", "mode": "block",
            "require_gps": "on", "check_distance": "on", "applies_to": "daily_entry", "allow_without_farm_location": "on"})
        self.assertTrue(Company.get_solo().allow_without_farm_location)
        self.assertTrue(GpsConfigChange.objects.filter(field="allow_without_farm_location").exists())


class PageAccessTests(base.TestCase):
    """The page is the Users module's GPS Restriction tab in the access matrix."""

    def setUp(self):
        super().setUp()
        self.worker = User.objects.create_user("worker", password="pw")
        self.other = User.objects.create_user("other", password="pw")

    def grant(self, **rights):
        from django.contrib.auth.models import Group
        from user.models import GroupAccessProfile, GroupTabPermission
        group = Group.objects.create(name="gps-admins")
        GroupAccessProfile.objects.create(group=group)
        GroupTabPermission.objects.create(
            group=group, tab_code="daily_entry_geofence",
            **{"can_%s" % k: True for k in rights})
        self.worker.groups.add(group)

    def post(self, **extra):
        data = {"radius_m": "500", "min_accuracy_m": "50", "enabled_web": "on", "enabled_app": "on", "mode": "block", "require_gps": "on", "check_distance": "on",
                "applies_to": "daily_entry"}
        data.update(extra)
        return self.client.post(reverse("daily_entry_geofence"), data)

    def test_a_user_without_the_tab_cannot_open_or_change_it(self):
        self.client.force_login(self.worker)
        self.assertEqual(self.client.get(reverse("daily_entry_geofence")).status_code, 403)
        self.assertEqual(self.post(enabled="on").status_code, 403)

    def test_view_only_opens_it_but_cannot_save(self):
        self.grant(view=True)
        self.client.force_login(self.worker)
        self.assertEqual(self.client.get(reverse("daily_entry_geofence")).status_code, 200)
        self.assertEqual(self.client.get(reverse("daily_entry_geofence_audit")).status_code, 200)
        self.assertEqual(self.post(enabled="on").status_code, 403)
        self.assertFalse(Company.get_solo().enabled)

    def test_an_administrator_with_change_can_save_but_not_their_own_row(self):
        self.grant(view=True, edit=True, add=True)
        self.client.force_login(self.worker)
        response = self.post(enabled="on", **{
            "rule_%d" % self.worker.pk: "off", "rule_%d" % self.other.pk: "on"})
        self.assertEqual(response.status_code, 302)
        self.assertTrue(Company.get_solo().enabled)
        self.assertEqual(Own.objects.get(user=self.other).rule, "on")
        self.assertFalse(Own.objects.filter(user=self.worker).exists())

    def test_the_page_is_in_the_users_module_menu(self):
        from user.access import ALL_TAB_CODES
        self.assertIn("daily_entry_geofence", ALL_TAB_CODES)
        boss = User.objects.create_superuser("boss", password="pw")
        self.client.force_login(boss)
        page = self.client.get(reverse("daily_entry_geofence"))
        self.assertContains(page, "GPS Restriction")


class FarmNoticeTests(base.DailyEntryEndpointTestCase):
    """The person is told as soon as the farm is picked, not after typing the figures."""

    def setUp(self):
        super().setUp()
        self.login(*base.TABS, view=True, add=True, edit=True, delete=True)
        self.user = User.objects.get(pk=self.client.session["_auth_user_id"])
        self.phone = APIClient()
        self.phone.force_authenticate(self.user)

    def web(self):
        return self.send("get", "%s?farm=%d" % (reverse("daily_entry_farm_lookup"), self.farm.id)).json()

    def phone_lookup(self):
        return self.phone.get("/api/v1/broiler/daily-entry-lookup?farm=%d" % self.farm.id).json()["data"]

    def test_nothing_is_said_while_the_rule_is_off(self):
        self.assertEqual(self.web()["gps_notice"], "")

    def test_an_unmapped_farm_says_what_to_do_on_both_doors(self):
        turn_on()
        for notice in (self.web()["gps_notice"], self.phone_lookup()["gps_notice"]):
            self.assertIn("no position on file", notice)
            self.assertIn("Farm Geo Positioning & Photos", notice)
            self.assertIn("Get Position", notice)

    def test_a_mapped_farm_or_an_allowed_one_says_nothing(self):
        turn_on()
        type(self.farm).objects.filter(pk=self.farm.pk).update(farm_latitude=LAT, farm_longitude=LON)
        self.assertEqual(self.web()["gps_notice"], "")
        type(self.farm).objects.filter(pk=self.farm.pk).update(farm_latitude=None, farm_longitude=None)
        company = Company.get_solo()
        company.allow_without_farm_location = True
        company.save()
        self.assertEqual(self.web()["gps_notice"], "")

    def test_the_medicine_form_is_told_too_and_only_when_medicine_is_covered(self):
        self.login("daily_entry_list", "medicine_entry_list", view=True, add=True, edit=True, delete=True)
        turn_on()
        url = "%s?farm=%d" % (reverse("medicine_entry_farm_lookup"), self.farm.id)
        self.assertEqual(self.send("get", url).json()["gps_notice"], "")     # only Daily Entry is covered
        company = Company.get_solo()
        company.applies_to = ["daily_entry", "medicine_entry"]
        company.save()
        notice = self.send("get", url).json()["gps_notice"]
        self.assertIn("no position on file", notice)
        self.assertIn("Medicine & Vaccine entry", notice)
        self.assertNotIn("Daily Entry", notice)

    def test_the_refusal_at_save_carries_the_same_instructions(self):
        turn_on()
        response = self.add([{"date": self.day(5), "batch": self.batch.id}])
        self.assertIn("Get Position", response.content.decode())

    def test_the_sheets_show_the_notice(self):
        for name in ("daily_entry_add", "daily_entry_single_add"):
            self.assertContains(self.client.get(reverse(name)), "showGpsNotice")


class PerUserFarmLocationChoiceTests(base.DailyEntryEndpointTestCase):
    """A company default for farms without a location, and a user's own choice over it."""

    def setUp(self):
        super().setUp()
        self.login(*base.TABS, view=True, add=True, edit=True, delete=True)
        self.user = User.objects.get(pk=self.client.session["_auth_user_id"])
        turn_on()                                  # the fixture farm has no position

    def company_allows(self, on):
        company = Company.get_solo()
        company.allow_without_farm_location = on
        company.save()

    def own(self, choice, rule="on"):
        Own.objects.update_or_create(user=self.user, defaults={
            "rule": rule, "allow_without_farm": choice})

    def entry(self):
        return self.add([{"date": self.day(5), "batch": self.batch.id,
                          "entry_latitude": NEAR[0], "entry_longitude": NEAR[1]}])

    def test_the_company_default_applies_with_no_choice_of_their_own(self):
        self.company_allows(True)
        self.own("")
        self.assertEqual(self.entry().status_code, 201)

    def test_their_own_choice_overwrites_a_default_that_allows(self):
        self.company_allows(True)
        self.own("no")
        response = self.entry()
        self.assertEqual(response.status_code, 400)
        self.assertIn("not on file", response.content.decode())

    def test_their_own_choice_overwrites_a_default_that_refuses(self):
        self.company_allows(False)
        self.own("yes")
        self.assertEqual(self.entry().status_code, 201)

    def test_the_notice_follows_the_users_choice_too(self):
        url = "%s?farm=%d" % (reverse("daily_entry_farm_lookup"), self.farm.id)
        self.company_allows(True)
        self.own("no")
        self.assertIn("no position on file", self.send("get", url).json()["gps_notice"])
        self.company_allows(False)
        self.own("yes")
        self.assertEqual(self.send("get", url).json()["gps_notice"], "")

    def test_the_settings_page_saves_it_and_records_the_change(self):
        boss = User.objects.create_superuser("boss", password="pw")
        self.client.force_login(boss)
        self.client.post(reverse("daily_entry_geofence"), {
            "radius_m": "500", "min_accuracy_m": "50", "enabled_web": "on", "enabled_app": "on", "mode": "block", "require_gps": "on", "check_distance": "on",
            "applies_to": "daily_entry", "rule_%d" % self.user.pk: "on",
            "nofarm_%d" % self.user.pk: "yes"})
        self.assertEqual(Own.objects.get(user=self.user).allow_without_farm, "yes")
        self.assertTrue(GpsConfigChange.objects.filter(
            scope="user", field="allow_without_farm", new_value="yes").exists())
        # Back to following the company clears it.
        self.client.post(reverse("daily_entry_geofence"), {
            "radius_m": "500", "min_accuracy_m": "50", "enabled_web": "on", "enabled_app": "on", "mode": "block", "require_gps": "on", "check_distance": "on",
            "applies_to": "daily_entry", "rule_%d" % self.user.pk: "follow"})
        self.assertFalse(Own.objects.filter(user=self.user).exists())


# ---- the website and the phone app are set separately ----------------------

class SeparateDoorsTests(base.DailyEntryEndpointTestCase):
    def setUp(self):
        super().setUp()
        self.login(*base.TABS, view=True, add=True, edit=True, delete=True)
        self.user = User.objects.get(pk=self.client.session["_auth_user_id"])
        type(self.farm).objects.filter(pk=self.farm.pk).update(farm_latitude=LAT, farm_longitude=LON)
        self.farm.refresh_from_db()
        self.phone = APIClient()
        self.phone.force_authenticate(self.user)

    def company(self, web=True, app=True):
        company = Company.get_solo()
        company.enabled, company.enabled_web, company.enabled_app = True, web, app
        company.save()

    def web_far(self, ago=5):
        return self.add([{"date": self.day(ago), "batch": self.batch.id,
                          "entry_latitude": FAR[0], "entry_longitude": FAR[1]}])

    def phone_far(self, ago=4):
        return self.phone.post("/api/v1/broiler/daily-entries/", {
            "supervisor": self.sup.id, "farm": self.farm.id, "batch": self.batch.id,
            "date": self.day(ago), "entry_latitude": FAR[0], "entry_longitude": FAR[1]},
            format="json")

    def test_the_company_can_restrict_only_the_phone(self):
        self.company(web=False, app=True)
        self.assertEqual(self.web_far().status_code, 201)
        self.assertEqual(self.phone_far().status_code, 400)

    def test_the_company_can_restrict_only_the_website(self):
        self.company(web=True, app=False)
        self.assertEqual(self.web_far().status_code, 400)
        self.assertEqual(self.phone_far().status_code, 201)

    def test_a_user_can_be_exempt_on_one_door_only(self):
        self.company()
        Own.objects.create(user=self.user, rule="off", app_rule="follow")
        self.assertEqual(self.web_far().status_code, 201)       # exempt on the website
        self.assertEqual(self.phone_far().status_code, 400)     # still held on the phone

    def test_a_user_can_be_held_on_one_door_while_the_company_is_off(self):
        company = Company.get_solo()
        company.enabled = False
        company.save()
        Own.objects.create(user=self.user, rule="follow", app_rule="on")
        self.assertEqual(self.web_far().status_code, 201)
        self.assertEqual(self.phone_far().status_code, 400)

    def test_the_audit_says_which_door(self):
        self.company(web=False, app=True)
        self.phone_far()
        self.assertEqual(GpsValidationRecord.objects.get().rule["channel"], "phone")

    def test_the_notice_follows_the_door(self):
        type(self.farm).objects.filter(pk=self.farm.pk).update(farm_latitude=None, farm_longitude=None)
        self.company(web=False, app=True)
        web = self.send("get", "%s?farm=%d" % (reverse("daily_entry_farm_lookup"), self.farm.id)).json()
        phone = self.phone.get("/api/v1/broiler/daily-entry-lookup?farm=%d" % self.farm.id).json()["data"]
        self.assertEqual(web["gps_notice"], "")
        self.assertIn("no position on file", phone["gps_notice"])

    def test_the_page_saves_doors_for_company_and_user(self):
        boss = User.objects.create_superuser("boss", password="pw")
        self.client.force_login(boss)
        base_post = {"radius_m": "500", "min_accuracy_m": "50", "mode": "block",
                     "require_gps": "on", "check_distance": "on", "applies_to": "daily_entry", "enabled": "on",
                     "enabled_app": "on"}                       # website left unticked
        self.client.post(reverse("daily_entry_geofence"), {
            **base_post, "rule_%d" % self.user.pk: "follow", "apprule_%d" % self.user.pk: "off"})
        company = Company.get_solo()
        self.assertEqual((company.enabled_web, company.enabled_app), (False, True))
        own = Own.objects.get(user=self.user)
        self.assertEqual((own.rule, own.app_rule), ("follow", "off"))   # exempt on the phone only
        changed = {c.field for c in GpsConfigChange.objects.filter(scope="user")}
        self.assertIn("app_rule", changed)

    def test_existing_rules_keep_covering_both_doors_after_the_upgrade(self):
        from importlib import import_module

        from django.apps import apps
        Own.objects.create(user=self.user, rule="on")            # as set before the split
        import_module("broiler.migrations.0088_gps_channels").both_doors(apps, None)
        self.assertEqual(Own.objects.get(user=self.user).app_rule, "on")

    def test_the_two_selects_can_disagree_and_both_are_kept(self):
        boss = User.objects.create_superuser("boss2", password="pw")
        self.client.force_login(boss)
        self.client.post(reverse("daily_entry_geofence"), {
            "radius_m": "500", "min_accuracy_m": "50", "enabled_web": "on", "enabled_app": "on",
            "mode": "block", "require_gps": "on", "check_distance": "on", "applies_to": "daily_entry", "enabled": "on",
            "rule_%d" % self.user.pk: "on", "apprule_%d" % self.user.pk: "off"})
        own = Own.objects.get(user=self.user)
        self.assertEqual((own.rule, own.app_rule), ("on", "off"))
        self.assertEqual(self.web_far().status_code, 400)       # held on the website
        self.assertEqual(self.phone_far().status_code, 201)     # exempt on the phone
        page = self.client.get(reverse("daily_entry_geofence"))
        self.assertContains(page, 'name="apprule_%d"' % self.user.pk)


# ---- "Check distance from farm" off: only the farm's own position is needed ----

class FarmPositionOnlyTests(base.DailyEntryEndpointTestCase):
    def setUp(self):
        super().setUp()
        self.login(*base.TABS, view=True, add=True, edit=True, delete=True)
        self.user = User.objects.get(pk=self.client.session["_auth_user_id"])
        type(self.farm).objects.filter(pk=self.farm.pk).update(farm_latitude=LAT, farm_longitude=LON)
        self.farm.refresh_from_db()
        self.phone = APIClient()
        self.phone.force_authenticate(self.user)
        company = Company.get_solo()
        company.enabled, company.check_distance = True, False
        company.save()

    def web(self, ago=5, **position):
        return self.add([dict({"date": self.day(ago), "batch": self.batch.id}, **position)])

    def test_a_far_entry_is_saved_and_never_flagged(self):
        response = self.web(entry_latitude=FAR[0], entry_longitude=FAR[1])
        self.assertEqual(response.status_code, 201)
        entry = DailyEntry.objects.get()
        self.assertFalse(entry.away_from_farm)
        self.assertEqual(entry.gps_reason, "")

    def test_an_entry_with_no_position_at_all_is_saved(self):
        self.assertEqual(self.web().status_code, 201)

    def test_a_vague_fix_is_not_refused(self):
        self.assertEqual(
            self.web(entry_latitude=FAR[0], entry_longitude=FAR[1], entry_accuracy_m=900)
            .status_code, 201)

    def test_a_farm_with_no_position_is_still_refused(self):
        type(self.farm).objects.filter(pk=self.farm.pk).update(farm_latitude=None, farm_longitude=None)
        self.assertEqual(self.web(entry_latitude=NEAR[0], entry_longitude=NEAR[1]).status_code, 400)
        self.assertFalse(DailyEntry.objects.exists())

    def test_the_audit_notes_it_as_allowed_without_a_distance_verdict(self):
        self.web(entry_latitude=FAR[0], entry_longitude=FAR[1])
        record = GpsValidationRecord.objects.get()
        self.assertEqual((record.result, record.reason), ("allowed", "distance_not_checked"))
        self.assertFalse(record.rule["check_distance"])

    def test_the_phone_is_told_not_to_insist_on_a_position(self):
        phone = self.phone.get("/api/v1/broiler/daily-entry-lookup?farm=%d" % self.farm.id).json()["data"]
        self.assertIs(phone["gps_distance"], False)
        Company.objects.update(check_distance=True)
        phone = self.phone.get("/api/v1/broiler/daily-entry-lookup?farm=%d" % self.farm.id).json()["data"]
        self.assertIs(phone["gps_distance"], True)

    def test_the_phone_save_is_not_refused_for_distance(self):
        response = self.phone.post("/api/v1/broiler/daily-entries/", {
            "supervisor": self.sup.id, "farm": self.farm.id, "batch": self.batch.id,
            "date": self.day(4), "entry_latitude": FAR[0], "entry_longitude": FAR[1]}, format="json")
        self.assertEqual(response.status_code, 201)

    def test_the_website_stops_asking_the_browser_for_a_position(self):
        from broiler.services.entry_geofence import needs_position

        self.assertFalse(needs_position(self.user, "daily_entry", "web"))
        Company.objects.update(check_distance=True)
        self.assertTrue(needs_position(self.user, "daily_entry", "web"))

    def test_a_person_can_be_set_the_other_way(self):
        Own.objects.create(user=self.user, rule="on", app_rule="on", check_distance="yes")
        self.assertEqual(
            self.web(entry_latitude=FAR[0], entry_longitude=FAR[1]).status_code, 400)
        Own.objects.filter(user=self.user).update(check_distance="")      # follows company: off
        self.assertEqual(
            self.web(ago=4, entry_latitude=FAR[0], entry_longitude=FAR[1]).status_code, 201)
        Company.objects.update(check_distance=True)
        Own.objects.filter(user=self.user).update(check_distance="no")    # own choice beats company
        self.assertEqual(
            self.web(ago=3, entry_latitude=FAR[0], entry_longitude=FAR[1]).status_code, 201)

    def test_the_page_saves_the_choice_and_logs_the_change(self):
        boss = User.objects.create_superuser("boss", password="pw")
        self.client.force_login(boss)
        post = {"radius_m": "500", "min_accuracy_m": "50", "mode": "block", "enabled": "on",
                "enabled_web": "on", "enabled_app": "on", "applies_to": "daily_entry",
                "rule_%d" % self.user.pk: "on", "apprule_%d" % self.user.pk: "on",
                "dist_%d" % self.user.pk: "yes"}
        self.client.post(reverse("daily_entry_geofence"), dict(post, check_distance="on"))
        self.assertTrue(Company.get_solo().check_distance)
        self.assertEqual(Own.objects.get(user=self.user).check_distance, "yes")
        self.client.post(reverse("daily_entry_geofence"), post)           # switch left unticked
        self.assertFalse(Company.get_solo().check_distance)
        self.assertTrue(GpsConfigChange.objects.filter(
            scope="company", field="check_distance", new_value="off").exists())
        self.assertTrue(GpsConfigChange.objects.filter(
            scope="user", field="check_distance", new_value="yes").exists())
