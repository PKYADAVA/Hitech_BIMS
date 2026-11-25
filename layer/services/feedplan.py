"""Feed plan against what was fed, by week of the flock's age.

The schedule (``LayerFeedSchedule``) says which feed and how many grams per bird per day to
give at each age; the posted feed documents say what was given. Both are read as they stand,
so correcting a feed document changes the next look.
"""
from collections import defaultdict
from decimal import Decimal

from layer.models import LayerFeedConsumption, LayerFeedSchedule, WorkflowDocument

ZERO = Decimal("0")


def plan_vs_actual(flock):
    """One row per week of age in which the flock was fed: the planned feed and grams, the feed
    actually given, grams per bird per day, kg, and how far from the plan (a percentage of it).
    Grams per bird per day is kg fed over the bird-days those feeds covered (each document's
    birds in its shed), so a week with fewer feeds is not understated."""
    weeks = defaultdict(lambda: {"kg": ZERO, "bird_days": 0, "items": set(), "docs": 0})
    for d in LayerFeedConsumption.objects.filter(flock=flock, status=WorkflowDocument.POSTED).select_related("item"):
        week = flock.age_weeks(d.date)
        if week is None:
            continue
        w = weeks[week]
        w["kg"] += d.quantity_kg
        w["bird_days"] += d.birds_in_shed()
        w["items"].add(d.item.description or d.item.item_code)
        w["docs"] += 1
    rows = []
    for week in sorted(weeks):
        w = weeks[week]
        plan = LayerFeedSchedule.for_age(flock.breed, week)
        actual = (w["kg"] * 1000 / w["bird_days"]).quantize(Decimal("0.1")) if w["bird_days"] else None
        planned = plan.grams_per_bird_day if plan else None
        variance = ((actual - planned) * 100 / planned).quantize(Decimal("0.1")) if actual is not None and planned else None
        rows.append({"week": week, "plan": plan, "planned_g": planned,
                     "planned_item": (plan.item.description or plan.item.item_code) if plan else None,
                     "fed_items": ", ".join(sorted(w["items"])), "actual_g": actual, "kg": w["kg"],
                     "variance_pct": variance, "docs": w["docs"],
                     "item_differs": bool(plan and w["items"] and (plan.item.description or plan.item.item_code) not in w["items"])})
    return rows
