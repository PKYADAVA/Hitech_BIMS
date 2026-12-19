"""A day's route cut into what was recorded and what was not.

The map used to join every stored point to the next with one line, so a stretch
where the phone sent nothing was drawn as if it had been driven in a straight
line. This splits the same points where there is a hole in them, read only:
no point is changed, dropped or re-timed, and the stored polyline is untouched.

A hole is two consecutive points that are far apart in time *and* in space.
A phone that stands still sends nothing, so a long wait in one place is not a
hole and draws nothing anyway. Holes where Location was reported off are left
to the red line the page already draws for them; this marks only the rest, and
says no more than that nothing was recorded — never why.

Time between a Punch Out and the next Punch In is outside the shift. The route
is cut there and nothing is drawn or said about it: no evidence was expected.
"""
from datetime import timedelta
from statistics import median

from .geo import encode_polyline, haversine_km

#: No hole is declared for a silence shorter than this, whatever the phone's pace.
MIN_SILENCE = timedelta(minutes=10)
#: A silence this many times the day's usual spacing between points is a hole.
SILENCE_FACTOR = 3
#: Two points closer than this have nothing to join: a still phone, not a hole.
MIN_DISTANCE_KM = 0.3


def silence_limit(pings):
    """How long a silence has to be before it counts: the day's own pace, never under MIN_SILENCE."""
    spacing = [(b.recorded_at - a.recorded_at).total_seconds() for a, b in zip(pings, pings[1:])]
    usual = median(spacing) if spacing else 0
    return max(MIN_SILENCE, timedelta(seconds=usual * SILENCE_FACTOR))


def _within(before, after, spells):
    """True when any of the spells ((from, to), ``to`` None while open) touches the time between two points."""
    return any(start < after and (end is None or end > before) for start, end in spells)


def route_pieces(pings, off_spells=(), outside_spells=()):
    """``[{"type": "route", "polyline": …} | {"type": "unknown", …}, …]`` in time order.

    ``pings`` are oldest first and carry recorded_at, latitude and longitude.
    ``off_spells`` are (from, to) datetimes where Location was reported off
    (``to`` None while it still was). A stretch inside one of them cuts the
    drawn route but is not reported here: the red line covers it. The same goes
    for ``outside_spells``, the time between a Punch Out and the next Punch In.
    """
    if not pings:
        return []
    limit = silence_limit(pings)
    pieces, run = [], [pings[0]]

    def close():
        if len(run) > 1:
            pieces.append({"type": "route",
                           "polyline": encode_polyline((p.latitude, p.longitude) for p in run)})

    for last, nxt in zip(pings, pings[1:]):
        silent = nxt.recorded_at - last.recorded_at
        far = haversine_km(last.latitude, last.longitude, nxt.latitude, nxt.longitude)
        left_out = (_within(last.recorded_at, nxt.recorded_at, outside_spells)
                    or _within(last.recorded_at, nxt.recorded_at, off_spells))
        if left_out and silent > timedelta(0) and far > 0:
            close()
            run = [nxt]
        elif silent > limit and far > MIN_DISTANCE_KM:
            close()
            pieces.append({
                "type": "unknown",
                "from": last.recorded_at.isoformat(), "to": nxt.recorded_at.isoformat(),
                "before": [float(last.latitude), float(last.longitude)],
                "after": [float(nxt.latitude), float(nxt.longitude)],
            })
            run = [nxt]
        else:
            run.append(nxt)
    close()
    return pieces
