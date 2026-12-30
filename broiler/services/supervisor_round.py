"""A supervisor's suggested round for today.

The planner already knows how to order a set of farms into a round. What it has
never done is choose the farms: somebody opens it, presses Auto-Suggest, and
gets the fifteen most overdue farms wherever they are, which can be 150 km
apart and cannot be visited in one day.

This module does the choosing, for the phone. It fills a day the way a
supervisor would: the farm nobody has looked at longest first, then the farms
that are worth adding because they are close to where the day is already going,
until the round is as long as a working day allows. The choosing is done on
straight-line figures, which cost nothing, and the road service is asked once,
about the farms that were chosen. A suggestion that cost a routing call for every
farm considered would use a day's allowance on a handful of supervisors.

Nothing here writes. A suggestion becomes a :class:`~broiler.models.FarmRoute`
only when the supervisor accepts it.
"""
from __future__ import annotations

import logging

from django.conf import settings
from django.utils import timezone

from broiler.models import BroilerFarm
from broiler.services import routing_control as control
from broiler.services.route_planner import (PlannerError, farm_point, overdue_weights,
                                            plan_route, save_route, split_by_gps)
from broiler.services.routing import RoutingError, _nearest_neighbour, _two_opt, fingerprint
from tracking.services.geo import haversine_km

logger = logging.getLogger(__name__)

#: A farm with no visit on record is the one nobody has been to, but it is
#: usually a flock that was only just placed. This many days stands in for it:
#: urgent, without one new farm outranking a farm that has been waiting for six
#: weeks.
NEVER_VISITED_DAYS = 30

#: What a farm's own priority flag multiplies its waiting time by.
PRIORITY_FACTOR = {"critical": 3.0, "high": 2.0, "normal": 1.0}

#: Straight-line distance that counts as "the same part of the district". A
#: farm this far from the nearest chosen farm is worth half as much to add as
#: one next door; it is how the choosing prefers a cluster to a scatter.
NEARNESS_KM = 25.0

#: The road is measured after the choosing, and may come out longer than the
#: ruler said. This many times over the day's limit is accepted before the
#: least urgent farm is dropped and the round measured again.
SLACK = 1.10
MAX_REPLANS = 2

#: How long a measured round is kept. The same supervisor opening the screen
#: five times in a morning, and then accepting, is one routing bill, not six:
#: the free plan allows a few hundred table requests a day for everyone.
PLAN_CACHE_SECONDS = 4 * 3600

DEFAULTS = {"ENABLED": True, "MAX_FARMS": 6, "MAX_KM": 200, "ROAD_FACTOR": 1.35}


def limits() -> dict:
    conf = {**DEFAULTS, **(getattr(settings, "SUPERVISOR_ROUND", {}) or {})}
    return {
        "enabled": bool(conf["ENABLED"]),
        "max_farms": max(1, int(conf["MAX_FARMS"])),
        "max_km": max(1, float(conf["MAX_KM"])),
        "road_factor": max(1.0, float(conf["ROAD_FACTOR"])),
    }


def candidate_farms(supervisor):
    """The supervisor's farms that have birds in them.

    A farm with no flock has nothing to look at, so it is never suggested; the
    web planner's Auto-Suggest applies the same rule.
    """
    return (BroilerFarm.objects
            .filter(supervisor=supervisor,
                    broiler_batches__end_date__isnull=True,
                    broiler_batches__is_closed=False)
            .select_related("branch", "supervisor")
            .distinct())


def _reason(farm, seen, days, today):
    parts = []
    if seen is None:
        parts.append("never visited")
    elif days == 0:
        parts.append("visited today")
    else:
        parts.append(f"last visited {days} day{'s' if days != 1 else ''} ago")
    if farm.visit_priority in ("critical", "high"):
        parts.append(f"{farm.get_visit_priority_display().lower()} priority")
    return ", ".join(parts)


def rank(farms, today=None):
    """Every routable farm with how urgent it is, most urgent first."""
    today = today or timezone.localdate()
    _weights, last = overdue_weights(farms, as_of=today)
    ranked = []
    for farm in farms:
        seen = last.get(farm.id)
        days = (today - seen).days if seen else NEVER_VISITED_DAYS
        score = days * PRIORITY_FACTOR.get(farm.visit_priority, 1.0)
        ranked.append({"farm": farm, "point": farm_point(farm), "score": score,
                       "seen": seen,
                       "days": days, "reason": _reason(farm, seen, days, today)})
    ranked.sort(key=lambda r: (-r["score"], r["farm"].farm_name, r["farm"].id))
    return ranked


def estimate_km(office, points, road_factor):
    """About how far a round through ``points`` drives, from the ruler.

    Good enough to decide whether another farm still fits the day. It is never
    shown to anybody as a distance.
    """
    if not points:
        return 0.0
    pins = [office] + list(points)
    matrix = [[haversine_km(a[0], a[1], b[0], b[1]) for b in pins] for a in pins]
    order = _two_opt(_nearest_neighbour(matrix), matrix)
    order = order + [0]
    return road_factor * sum(matrix[order[i]][order[i + 1]] for i in range(len(order) - 1))


def choose(office, ranked, *, max_farms, max_km, road_factor):
    """Fill the day: the most urgent farm, then what fits around it.

    The most urgent farm is always taken, even when it alone is further than a
    day's limit; leaving the farm nobody has seen for a month out of the plan
    because it is far away would be the wrong way round. After it, each farm is
    scored by its urgency over its distance from the nearest farm already
    chosen, and added if the round still fits.
    """
    if not ranked:
        return []
    chosen = [ranked[0]]
    pool = ranked[1:]
    while pool and len(chosen) < max_farms:
        def pull(item):
            near = min(haversine_km(item["point"][0], item["point"][1],
                                    c["point"][0], c["point"][1]) for c in chosen)
            return item["score"] / (1.0 + near / NEARNESS_KM)

        for item in sorted(pool, key=lambda r: (-pull(r), r["farm"].id)):
            trial = [c["point"] for c in chosen] + [item["point"]]
            if estimate_km(office, trial, road_factor) <= max_km:
                chosen.append(item)
                pool.remove(item)
                break
        else:
            break
    return chosen


def _plan(start, farms, today, service):
    """``plan_route`` for these farms, kept for a few hours when the roads answered.

    An estimate is never kept, so the next look tries the roads again.
    """
    pins = [f"{f.id}:{farm_point(f)[0]:.5f},{farm_point(f)[1]:.5f}"
            for f in sorted(farms, key=lambda f: f.id)]
    key = control.cache_key("supervisor-round", fingerprint(), today.isoformat(),
                            f"{start[1]:.5f},{start[2]:.5f}", *pins)
    hit = control.cache_get(key)
    if isinstance(hit, dict) and hit.get("stops"):
        return hit
    plan = plan_route(start=start, farms=farms, mode="supervisor", roundtrip=True,
                      service=service)
    if not plan["estimated"]:
        control.cache_set(key, plan, PLAN_CACHE_SECONDS)
    return plan


#: What the round starts from when the branch has no pin: the middle of the farms.
CENTRE_LABEL = "Centre of your farms"
CENTRE_NOTE = ("This branch has no pinned location, so the round starts and ends at the "
               "middle of your farms. The drive from the branch to the first farm and "
               "back is not counted. Ask the office to pin the branch for the full figure.")


def _centre_of(farms):
    """The middle of these farms' pins, as a start point, when the branch has none."""
    points = [farm_point(f) for f in farms]
    return (CENTRE_LABEL,
            sum(p[0] for p in points) / len(points),
            sum(p[1] for p in points) / len(points))


def _start_for(supervisor):
    branch = supervisor.branch if supervisor.branch_id else None
    if branch and branch.latitude is not None and branch.longitude is not None:
        return (branch.branch_name, float(branch.latitude), float(branch.longitude))
    return None


#: The places a round can start from, by the key the phone sends.
START_BRANCH, START_CENTRE, START_HERE = "branch", "centre", "here"
HERE_LABEL = "Your location"
CENTRE_CHOSEN_NOTE = ("This round starts and ends at the middle of your farms, not at the "
                      "branch. The drive from the branch to the first farm and back is "
                      "not counted.")
HERE_NOTE = ("This round starts and ends where this phone is now. The drive from the "
             "branch is not counted.")


def clean_here(here):
    """``(lat, lng)`` as floats when it is a real place on the map, else None."""
    try:
        lat, lng = float(here[0]), float(here[1])
    except (TypeError, ValueError, IndexError):
        return None
    if not (-90 <= lat <= 90 and -180 <= lng <= 180) or (lat == 0 and lng == 0):
        return None
    return (lat, lng)


def resolve_start(supervisor, routable, choice=None, here=None):
    """``(start, key, note)``: where the round starts, which choice that is, and what to say.

    The branch is the default. A branch with no pin falls back to the middle of
    the farms, and the note says so. A choice that cannot be honoured (the phone
    gave no usable position) falls back to the default rather than failing.
    """
    pinned = _start_for(supervisor)
    here = clean_here(here) if here else None
    if choice == START_HERE and here:
        return (HERE_LABEL, here[0], here[1]), START_HERE, HERE_NOTE
    if pinned is None:
        return _centre_of(routable), START_CENTRE, CENTRE_NOTE
    if choice == START_CENTRE:
        return _centre_of(routable), START_CENTRE, CENTRE_CHOSEN_NOTE
    return pinned, START_BRANCH, ""


def start_options(supervisor, *, allow_here=True):
    """What the supervisor may pick from, in the order shown."""
    options = []
    pinned = _start_for(supervisor)
    if pinned:
        options.append({"key": START_BRANCH, "label": f"Branch · {pinned[0]}"})
    options.append({"key": START_CENTRE, "label": "Middle of my farms"})
    if allow_here:
        options.append({"key": START_HERE, "label": "Where I am now"})
    return options


def suggest_round(supervisor, *, today=None, service=None, start_choice=None, here=None):
    """The suggestion for ``supervisor``: ``{"plan", "farms", "message", ...}``.

    ``plan`` is None, with a ``message`` fit to show, whenever there is nothing
    useful to suggest — no start point, no farms with birds, no farm with a
    pin, or a routing service that cannot be reached and may not be estimated.
    """
    conf = limits()
    base = {"plan": None, "farms": [], "left_out": 0, "gps_missing": 0,
            "max_farms": conf["max_farms"], "max_km": conf["max_km"], "message": ""}
    if not conf["enabled"]:
        base["message"] = "Suggested rounds are switched off."
        return base

    today = today or timezone.localdate()
    farms = list(candidate_farms(supervisor))
    routable, missing = split_by_gps(farms)
    base["gps_missing"] = len(missing)
    if not routable:
        base["message"] = ("None of your farms with birds has a location on the map yet."
                           if farms else "None of your farms has birds in it right now.")
        return base

    # The branch is where a supervisor starts and finishes the day. A branch with
    # no pin used to mean no round at all; the middle of the farms stands in for
    # it instead, and the round says so.
    start, start_key, start_note = resolve_start(supervisor, routable, start_choice, here)

    ranked = rank(routable, today)
    chosen = choose((start[1], start[2]), ranked, max_farms=conf["max_farms"],
                    max_km=conf["max_km"], road_factor=conf["road_factor"])

    plan = None
    for attempt in range(MAX_REPLANS + 1):
        try:
            plan = _plan(start, [c["farm"] for c in chosen], today, service)
        except (PlannerError, RoutingError) as exc:
            base["message"] = str(exc)
            return base
        if (plan["distance_km"] <= conf["max_km"] * SLACK or len(chosen) == 1
                or attempt == MAX_REPLANS):
            break
        # The road is longer than the ruler said. Drop the farm that matters
        # least (never the most urgent one) rather than hand a supervisor a
        # day that cannot be driven.
        chosen.remove(min(chosen[1:], key=lambda c: c["score"]))

    plan["start"] = {"label": start[0], "latitude": start[1], "longitude": start[2]}
    plan["start_derived"] = start_key != START_BRANCH
    plan["start_note"] = start_note
    plan["start_choice"] = start_key
    by_id = {c["farm"].id: c for c in chosen}
    farm_rows = []
    for stop in plan["stops"]:
        if stop["kind"] != "farm":
            continue
        c = by_id[stop["farm_id"]]
        farm_rows.append({"farm_id": c["farm"].id, "name": c["farm"].farm_name,
                          "code": c["farm"].farm_code or "", "reason": c["reason"],
                          "days_since_visit": c["days"] if c["seen"] else None,
                          "sequence": stop["sequence"],
                          "leg_distance_km": stop["leg_distance_km"],
                          "leg_minutes": stop["leg_minutes"]})
    base.update({"plan": plan, "farms": farm_rows,
                 "left_out": max(0, len(routable) - len(chosen))})
    return base


def accept_round(supervisor, farm_ids, *, user=None, today=None, service=None,
                 start_choice=None, here=None):
    """Save the round for ``farm_ids`` as today's route for ``supervisor``.

    The farms are measured again here rather than taking the phone's word for
    the figures, and only the supervisor's own farms with a pin are accepted, so
    a hand-made request cannot put somebody else's farm on a round.
    Returns the saved route, or raises PlannerError with a message to show.
    """
    conf = limits()
    wanted = [int(i) for i in dict.fromkeys(farm_ids or [])]
    if not wanted:
        raise PlannerError("Choose at least one farm for the round.")
    if len(wanted) > conf["max_farms"]:
        raise PlannerError(f"A suggested round holds {conf['max_farms']} farms at most.")
    farms = list(candidate_farms(supervisor).filter(id__in=wanted))
    routable, _missing = split_by_gps(farms)
    if len(routable) != len(wanted):
        raise PlannerError("Some of those farms are no longer on your list. "
                           "Open the suggestion again.")
    start, _key, _note = resolve_start(supervisor, routable, start_choice, here)
    day = today or timezone.localdate()
    plan = _plan(start, routable, day, service)
    return save_route(plan, name="Suggested round", date=day,
                      branch=supervisor.branch, supervisor=supervisor, mode="supervisor",
                      start=start, roundtrip=True, created_by=user)
