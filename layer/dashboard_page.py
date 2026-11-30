"""How the web dashboard is arranged: what needs doing, the chosen day, then flocks and stock.

Arrangement and links only; every figure is ``layer.services.overview.dashboard``'s. A card links only where
the page it opens shows the same thing (for a past day, only pages that can show that day) and only for a
user who may open it.
"""
from urllib.parse import urlencode

from django.urls import reverse

from layer.register_totals import AWAITING
from user.access import user_can

#: the day's figure -> (the register behind it, the record type's tab)
DAY_REGISTERS = {
    "Dead": ("layer_daily_record_list", "layer_daily_record_list"),
    "Culled": ("layer_daily_record_list", "layer_daily_record_list"),
    "Feed": ("layer_feed_consumption_list", "layer_feed_consumption_list"),
    "Eggs": ("layer_egg_collection_list", "layer_egg_collection_list"),
    "For grading": ("layer_egg_collection_list", "layer_egg_collection_list"),
    "Wasted": ("layer_egg_collection_list", "layer_egg_collection_list"),
}


def sections(user, data):
    """``[{"title": ..., "cards": [{"label", "value", "url", "tone", "note"}]}]``"""
    day, past = data["day"], data["past"]

    def to(name, tab=None, **query):
        if not user_can(user, tab or name, "view"):
            return ""
        return reverse(name) + (f"?{urlencode(query)}" if query else "")

    def card(label, value, url="", tone="", note=""):
        return {"label": label, "value": value, "url": url, "tone": tone if value else "", "note": note}

    pending, rearing = data["pending"], dict(data["rearing_cards"])
    overdue, held = rearing.pop("Vaccinations overdue"), rearing.pop("Flocks on egg withdrawal")
    now = "Waiting now" if past else ""             # these two have no history: they are always today's
    needs = [
        card("Chick receipts awaiting action", pending["Chick receipts awaiting action"],
             to("layer_chick_receipt_list", status=AWAITING), "warn", now),
        card("Placements awaiting action", pending["Placements awaiting action"],
             to("layer_placement_list", status=AWAITING), "warn", now),
        card("Vaccinations overdue", overdue, "" if past else to("layer_vaccination_due_report"), "bad"),
        card("Flocks on egg withdrawal", held, "", "warn"),
    ]

    same_day = {"from": day.isoformat(), "to": day.isoformat(), "status": "posted"}
    on_the_day = []
    for label, value in list(rearing.items()) + list(data["laying_cards"].items()):
        if label == "Graded eggs in stock":
            continue
        kind = next((k for k in DAY_REGISTERS if label.startswith(k)), None)
        url = to(DAY_REGISTERS[kind][0], DAY_REGISTERS[kind][1], **same_day) if kind else ""
        note = ""
        if kind == "Dead" and data["dead_on_the_way"]:
            # the register behind this card lists daily records; these deaths are on bird transfers
            note = f"{data['dead_on_the_way']} of them died on the way between farms"
        on_the_day.append(card(label, value, url, note=note))

    standing = [
        card("Flocks with birds" if past else "Active flocks", data["active_flocks"],
             "" if past else to("layer_flock_list", status="active")),
        card("Live birds", data["live_birds"], to("layer_population_report", **({"as_of": day.isoformat()}
                                                                               if past else {}))),
        card("Graded eggs in stock", data["laying_cards"]["Graded eggs in stock"],
             "" if past else to("layer_egg_stock_report")),
    ]
    return [
        {"title": "Needs action", "cards": needs},
        {"title": f"{day:%d-%b-%Y}" if past else "Today", "cards": on_the_day},
        {"title": "Flocks and stock", "cards": standing},
    ]
