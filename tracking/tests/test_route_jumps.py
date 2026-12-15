from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from django.test import SimpleTestCase

from tracking.services.route_service import travelled_pings

START = datetime(2026, 1, 1, 9, 0, tzinfo=timezone.utc)
# Degrees of latitude: 0.001 is about 111 m.
HOME, NEAR, FAR = 22.000, 22.001, 22.004


def pings(*rows, provider_id=None):
    """(seconds after nine, latitude, accuracy in metres)."""
    return [SimpleNamespace(recorded_at=START + timedelta(seconds=s), latitude=lat,
                            longitude=88.0, accuracy_m=acc, provider_id=provider_id)
            for s, lat, acc in rows]


def path(rows):
    return [p.latitude for p in travelled_pings(rows)]


class TravelledPingsTests(SimpleTestCase):
    def test_good_fixes_are_all_measured_there_and_back(self):
        rows = pings((0, HOME, 8), (30, FAR, 8), (60, HOME, 8))
        self.assertEqual(path(rows), [HOME, FAR, HOME])

    def test_rough_fix_jumping_away_and_back_adds_nothing(self):
        rows = pings((0, HOME, 100), (30, FAR, 100), (60, HOME, 100),
                     (90, FAR, 100), (120, HOME, 100))
        self.assertEqual(set(path(rows)), {HOME})

    def test_rough_fix_between_good_ones_is_skipped(self):
        rows = pings((0, HOME, 8), (30, FAR, 100), (60, NEAR, 8))
        self.assertEqual(path(rows), [HOME, NEAR])

    def test_travel_seen_only_roughly_is_still_measured(self):
        rows = pings((0, HOME, 100), (60, NEAR, 100), (120, FAR, 100))
        self.assertEqual(path(rows), [HOME, NEAR, FAR])

    def test_coming_back_long_after_is_real_travel(self):
        rows = pings((0, HOME, 100), (200, FAR, 100), (600, HOME, 100))
        self.assertEqual(path(rows), [HOME, FAR, HOME])

    def test_a_providers_fixes_are_left_alone(self):
        rows = pings((0, HOME, 100), (30, FAR, 100), (60, HOME, 100), provider_id=1)
        self.assertEqual(path(rows), [HOME, FAR, HOME])
