# pylint: disable=no-member
"""Builds per-day route summaries from raw GPS pings.

Runs inside the sync pipeline right after new history lands, so
``employee_route`` / ``employee_route_points`` are always current and no
report or dashboard ever aggregates over ``employee_location_history``
at request time.
"""

import logging
from bisect import bisect_left, bisect_right
from datetime import datetime, time as dt_time, timedelta

from django.db import transaction
from django.utils import timezone

from ..models import (
    EmployeeAttendanceBreak,
    EmployeeLocationHistory,
    EmployeeRoute,
    EmployeeRoutePoint,
    TrackingSettings,
)
from .geo import encode_polyline, haversine_km

logger = logging.getLogger("tracking.routes")

#: Consecutive pings within this radius count as "not moving".
STOP_RADIUS_KM = 0.05  # 50 m
#: GPS jitter guard: a leg implying > this speed is discarded from distance.
MAX_PLAUSIBLE_SPEED_KMH = 160.0

#: The phone app's own fixes worse than this come from masts, not GPS, and jump
#: about. A provider's fixes are counted as they arrive.
ROUGH_ACCURACY_M = 50
#: A run of rough fixes that is back within this distance of where it left...
JUMP_RETURN_KM = 0.03
#: ...within this long was the position jumping, not the person travelling.
JUMP_WINDOW = timedelta(minutes=5)
#: Good fixes this close in time make a rough one between them unnecessary.
BRIDGE_WINDOW = timedelta(minutes=2)


def _rough(ping):
    return ping.provider_id is None and (ping.accuracy_m or 0) > ROUGH_ACCURACY_M


def travelled_pings(pings):
    """The pings distance is measured along, with the phone's jumps left out.

    Every ping is still stored, drawn and counted for stops; only the kilometres
    skip these.
    """
    good = [i for i, ping in enumerate(pings) if not _rough(ping)]
    kept = []
    for i, ping in enumerate(pings):
        if _rough(ping):
            nxt = bisect_right(good, i)
            if 0 < nxt < len(good) and (
                    pings[good[nxt]].recorded_at - pings[good[nxt - 1]].recorded_at
                    <= BRIDGE_WINDOW):
                continue
        for j in range(len(kept) - 2, -1, -1):
            if ping.recorded_at - kept[j].recorded_at > JUMP_WINDOW:
                break
            if (all(_rough(k) for k in kept[j + 1:])
                    and haversine_km(kept[j].latitude, kept[j].longitude,
                                     ping.latitude, ping.longitude) <= JUMP_RETURN_KM):
                del kept[j + 1:]
                break
        kept.append(ping)
    return kept


def leg_km(prev, current):
    """Kilometres from one ping to the next, or 0 for a jump no vehicle could make."""
    km = haversine_km(prev.latitude, prev.longitude, current.latitude, current.longitude)
    seconds = (current.recorded_at - prev.recorded_at).total_seconds()
    if seconds > 0 and km / (seconds / 3600) <= MAX_PLAUSIBLE_SPEED_KMH:
        return km
    return 0.0


def path_km(path, start, end):
    """Kilometres driven between two moments, measured along the path ``travelled_pings`` kept.

    The same legs the day's Distance adds up, so the timeline's Travelled rows add up to it too. With
    no recorded ping in between there is no path to follow, so the straight line is all there is.
    """
    times = [ping.recorded_at for ping in path]
    low = bisect_left(times, start.recorded_at)
    high = bisect_right(times, end.recorded_at) - 1
    if high <= low:
        return haversine_km(start.latitude, start.longitude, end.latitude, end.longitude)
    return sum(leg_km(a, b) for a, b in zip(path[low:high], path[low + 1:high + 1]))


class RouteBuilder:
    """Recomputes one employee's route summary for one calendar day."""

    def __init__(self, settings: TrackingSettings = None):
        self._settings = settings or TrackingSettings.get_solo()

    def rebuild(self, employee, day, provider=None) -> EmployeeRoute:
        """Aggregate the day's pings into an EmployeeRoute (+ points).

        Idempotent: deletes and recreates the day's route points, so it can
        run after every incremental history sync.
        """
        day_start = timezone.make_aware(datetime.combine(day, dt_time.min))
        day_end = day_start + timedelta(days=1)
        pings = list(
            EmployeeLocationHistory.objects
            .filter(employee=employee, recorded_at__gte=day_start, recorded_at__lt=day_end)
            .order_by("recorded_at")
        )

        with transaction.atomic():
            route, _created = EmployeeRoute.objects.select_for_update().get_or_create(
                employee=employee, date=day, defaults={"provider": provider}
            )
            route.points.all().delete()
            if not pings:
                self._reset_empty(route)
                return route
            self._aggregate(route, pings)
            route.is_finalized = day < timezone.localdate()
            if provider is not None:
                route.provider = provider
            route.save()
        return route

    @staticmethod
    def _reset_empty(route):
        route.total_distance_km = 0
        route.points_count = 0
        route.stops_count = 0
        route.polyline = ""
        route.first_point_at = None
        route.last_point_at = None
        route.travel_time = None
        route.idle_time = None
        route.average_speed_kmh = None
        route.max_speed_kmh = None
        route.save()

    def _aggregate(self, route, pings):
        total_km = 0.0
        idle = timedelta()
        max_speed = 0.0
        idle_threshold = timedelta(minutes=self._settings.idle_after_minutes)

        # A break (punched out, then in again) splits the day into runs, and
        # nothing is counted from one run to the next.
        cuts = self._break_midpoints(route.employee_id, pings)
        runs = [([pings[0]], [])]  # (pings, stops) of each run
        run_no = bisect_right(cuts, pings[0].recorded_at)
        off = timedelta()

        stops = []  # (first_ping, last_ping) of each stationary cluster
        cluster_start = pings[0]
        cluster_last = pings[0]

        for prev, current in zip(pings, pings[1:]):
            current_run = bisect_right(cuts, current.recorded_at)
            if current_run != run_no:
                before = len(stops)
                self._close_cluster(stops, cluster_start, cluster_last, idle_threshold)
                runs[-1][1].extend(stops[before:])
                runs.append(([current], []))
                run_no = current_run
                off += current.recorded_at - prev.recorded_at
                cluster_start = cluster_last = current
                continue
            runs[-1][0].append(current)
            if current.speed_kmh:
                max_speed = max(max_speed, current.speed_kmh)

            # Stationary-cluster detection for stops/idle time.
            from_cluster_km = haversine_km(cluster_start.latitude, cluster_start.longitude,
                                           current.latitude, current.longitude)
            if from_cluster_km <= STOP_RADIUS_KM:
                cluster_last = current
            else:
                before = len(stops)
                self._close_cluster(stops, cluster_start, cluster_last, idle_threshold)
                runs[-1][1].extend(stops[before:])
                cluster_start = cluster_last = current
        before = len(stops)
        self._close_cluster(stops, cluster_start, cluster_last, idle_threshold)
        runs[-1][1].extend(stops[before:])

        paths = [travelled_pings(run_pings) for run_pings, _stops in runs]
        for path in paths:
            total_km += sum(leg_km(prev, current) for prev, current in zip(path, path[1:]))

        first, last = pings[0], pings[-1]
        elapsed = last.recorded_at - first.recorded_at
        idle = sum((s[1].recorded_at - s[0].recorded_at for s in stops), timedelta())
        travel = max(elapsed - off - idle, timedelta())
        travel_hours = travel.total_seconds() / 3600

        route.total_distance_km = round(total_km, 2)
        route.points_count = len(pings)
        route.first_point_at = first.recorded_at
        route.last_point_at = last.recorded_at
        route.travel_time = travel
        route.idle_time = idle
        route.average_speed_kmh = round(total_km / travel_hours, 1) if travel_hours > 0.01 else None
        route.max_speed_kmh = max_speed or None
        route.start_address = first.address
        route.end_address = last.address
        route.polyline = encode_polyline((p.latitude, p.longitude) for p in pings)
        route.stops_count = len(stops)

        self._write_points(route, runs, paths)

    @staticmethod
    def _break_midpoints(employee_id, pings):
        """The middle of each break inside these pings: a ping either side of
        it belongs to the spell before or after, clock drift included."""
        gaps = EmployeeAttendanceBreak.objects.filter(
            attendance__employee_id=employee_id,
            in_at__gte=pings[0].recorded_at, out_at__lte=pings[-1].recorded_at,
        )
        return sorted(gap.out_at + (gap.in_at - gap.out_at) / 2 for gap in gaps)

    @staticmethod
    def _close_cluster(stops, cluster_start, cluster_last, idle_threshold):
        duration = cluster_last.recorded_at - cluster_start.recorded_at
        if duration >= idle_threshold:
            stops.append((cluster_start, cluster_last))

    @staticmethod
    def _write_points(route, runs, paths):
        """Alternating leg sequence: a travel leg for every gap, then each stop.

        Unlike the day's two bookend pings (which have no duration of their
        own), every travel leg between two stops gets its own started_at/
        ended_at/duration/distance so the timeline can render it as a
        distinct "Travelled X km, HH:MM:SS-HH:MM:SS" row, matching how the
        stop rows already carry a start/end/duration/address. The distance
        is measured along the route driven, not as the crow flies between
        the leg's two ends, so a loop or a detour is not lost.
        """
        points = []
        sequence = 0

        def add_travel_leg(start_ping, end_ping, path):
            nonlocal sequence
            if end_ping.recorded_at <= start_ping.recorded_at:
                return
            sequence += 1
            points.append(EmployeeRoutePoint(
                route=route, sequence=sequence, point_type="travel",
                latitude=end_ping.latitude, longitude=end_ping.longitude,
                started_at=start_ping.recorded_at, ended_at=end_ping.recorded_at,
                duration=end_ping.recorded_at - start_ping.recorded_at,
                distance_from_previous_km=round(path_km(path, start_ping, end_ping), 2),
            ))

        for (pings, stops), path in zip(runs, paths):
            previous_ping, last = pings[0], pings[-1]
            for stop_start, stop_end in stops:
                add_travel_leg(previous_ping, stop_start, path)
                sequence += 1
                points.append(EmployeeRoutePoint(
                    route=route, sequence=sequence, point_type="stop",
                    latitude=stop_start.latitude, longitude=stop_start.longitude,
                    address=stop_start.address,
                    started_at=stop_start.recorded_at, ended_at=stop_end.recorded_at,
                    duration=stop_end.recorded_at - stop_start.recorded_at,
                ))
                previous_ping = stop_end

            if last is not previous_ping:
                add_travel_leg(previous_ping, last, path)
        EmployeeRoutePoint.objects.bulk_create(points)
