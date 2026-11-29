"""Screens the phone draws from blocks: the Layer dashboard and a flock's page.

The app knows only the block kinds in ``BLOCK_TYPES`` and where a tap may lead (``page``, ``form``,
``list``, ``detail``, ``report``). What is on a screen, in what order and in what words is decided here,
so it changes without a new app. The figures come from ``layer.services.overview``, which the web pages
use too. A tap is offered only where ``perms`` says the user may follow it.

``perms(tab)`` returns ``{view, add, edit, delete}`` for the phone (web matrix and Mobile Access).
"""
from decimal import Decimal

from layer import formats
from layer.formats import number as grouped
from layer.models import LayerFlock
from layer.scoping import scope
from layer.services import overview

BLOCK_TYPES = ("figures", "facts", "list", "note", "actions")
LIST_LIMIT = 50

#: Offered on a running flock's page, in this order, to whoever may add them.
FLOCK_ENTRIES = (("daily_record", "Daily record"), ("egg_collection", "Egg collection"),
                 ("feed_consumption", "Feed"), ("weight_record", "Weight"), ("health_event", "Vaccine / medicine"))


def _text(value):
    if value is None or value == "":
        return "-"
    if isinstance(value, Decimal) and value == value.to_integral_value():
        value = int(value)                           # stock counts arrive as 62006.00
    return str(grouped(value))


def _day(value):
    return f"{value:%d-%b-%Y}" if value else "-"


def _money(value):
    return formats.money(value)


def figures(title, pairs):
    """``pairs``: (label, value) or (label, value, tone); tone is "good", "warn" or "bad"."""
    return {"type": "figures", "title": title,
            "items": [{"label": p[0], "value": _text(p[1]), "tone": p[2] if len(p) > 2 else ""} for p in pairs]}


def facts(title, pairs):
    return {"type": "facts", "title": title, "rows": [[label, _text(value)] for label, value in pairs]}


def listing(title, rows, empty="Nothing here."):
    out = {"type": "list", "title": title, "rows": rows[:LIST_LIMIT], "empty": empty}
    if len(rows) > LIST_LIMIT:
        out["more"] = f"{len(rows) - LIST_LIMIT} more are on the website."
    return out


def row(title, subtitle="", badge="", tone="", go=None):
    out = {"title": title, "subtitle": subtitle, "badge": badge, "tone": tone}
    if go:
        out["go"] = go
    return out


def note(text, tone="warn"):
    return {"type": "note", "text": text, "tone": tone}


def flock_target(flock):
    return {"screen": "page", "path": f"layer/pages/flock/{flock.pk}", "title": flock.name}


# ==========================================================================
# dashboard
# ==========================================================================
def dashboard_page(user, perms, day=None):
    data = overview.dashboard(user, day)
    day, past = data["day"], data["past"]
    may_open_flocks = perms("layer_flock_list")["view"]
    waiting = [(label, n, "warn" if n else "") for label, n in data["pending"].items()]
    rearing_tones = {"Vaccinations overdue": "bad", "Flocks on egg withdrawal": "warn"}
    flocks = []
    for flock in data["flocks"].order_by("farm__name", "name"):
        weeks = flock.age_weeks(day)
        flocks.append(row(flock.name, f"{flock.farm_label()} · " + (f"week {weeks}" if weeks is not None else "age unknown"),
                          grouped(flock.live_birds(as_of=day if past else None)), go=flock_target(flock) if may_open_flocks else None))
    sheds = []
    for r in data["shed_rows"]:
        shed = r["shed"]
        size = f"{grouped(r['birds'])} / {grouped(shed.capacity)}" if shed.capacity else grouped(r['birds'])
        sheds.append(row(f"{shed.farm.name} / {shed.name}", r["flocks"] or "No flock", size,
                         "bad" if r["util"] is not None and r["util"] > 100 else ""))
    flock_title = "Flocks with birds" if past else "Active flocks"
    blocks = [note(f"Figures for {_day(day)}. Entries awaiting action are those waiting now.", "")] if past else []
    blocks += [
        figures("", [(flock_title, data["active_flocks"]), ("Live birds", data["live_birds"])]),
        figures(_day(day) if past else "Today",
                [(label, n, rearing_tones.get(label, "") if n else "") for label, n in data["rearing_cards"].items()]),
        figures("Eggs", list(data["laying_cards"].items())),
        figures("Awaiting action now" if past else "Awaiting action", waiting),
        listing(flock_title, flocks, "No flocks had birds that day." if past else "No active flocks."),
        listing("Farms", [row(r["farm"].name, f"{r['farm'].branch.name} · {r['sheds']} shed(s)"
                              + ("" if r["farm"].is_active else " · inactive farm"), grouped(r['birds']))
                          for r in data["farm_rows"]], "No layer farms yet."),
        listing("Sheds", sheds, "No sheds yet.")]
    # "date" asks the app to draw a date box; the day picked comes back as that query parameter.
    return {"title": "Layer dashboard", "blocks": blocks,
            "date": {"param": "date", "value": day.isoformat(), "today": data["today"].isoformat()}}


# ==========================================================================
# one flock
# ==========================================================================
def _flock_actions(flock, perms, may_edit):
    items = []
    if flock.status == LayerFlock.ACTIVE:
        for key, label in FLOCK_ENTRIES:
            if perms(f"layer_{key}_list")["add"]:
                items.append({"label": label, "icon": "plus", "go": {
                    "screen": "form", "kind": "doc", "key": key, "initial": {"flock": flock.pk}}})
    if flock.status != LayerFlock.CLOSED and may_edit and perms("layer_flock_list")["edit"]:
        items.append({"label": "Edit flock", "icon": "pencil-outline", "go": {
            "screen": "form", "kind": "master", "key": "flock", "id": flock.pk}})
    return items


def _rearing_blocks(rearing):
    totals = rearing["mortality"]
    dead = grouped(totals['mortality']) + (f" ({totals['mortality_pct']}%)" if totals["mortality_pct"] is not None else "")
    weight = rearing["weight"]
    feed = rearing["feed_g_per_bird_day"]
    blocks = []
    if rearing["egg_sale_blocked_until"]:
        blocks.append(note(f"Eggs from this flock must not be sold until "
                           f"{_day(rearing['egg_sale_blocked_until'])} (medication withdrawal)."))
    title = "Rearing" + (f" · {rearing['stage']}" if rearing["stage"] else "")
    blocks.append(figures(title, [
        ("Dead (all)", dead), ("Culled (all)", totals["culls"]),
        ("Feed g/bird/day", feed), ("Latest weight (g)", weight.avg_weight_g if weight else None)]))
    tone = {"overdue": "bad", "due": "warn"}
    blocks.append(listing("Vaccinations due", [
        row(v["schedule"].name, f"{_day(v['due_date'])} · {v['schedule'].get_route_display()}"
            + (f" · {v['days_late']} days late" if v["days_late"] else ""),
            v["status"].capitalize(), tone.get(v["status"], "")) for v in rearing["vaccinations"]],
        "Nothing outstanding."))
    ready = rearing["readiness"]
    blocks.append(listing("Ready for a layer house?" + (" Yes" if ready["ready"] else " Not yet"), [
        row(c["label"], c["detail"], "OK" if c["ok"] else "No", "good" if c["ok"] else "warn")
        for c in ready["checks"]]))
    return blocks


def _document_rows(docs, number, perms, key, subtitle, badge):
    may_open = perms(f"layer_{key}_list")["view"]
    return [row(getattr(d, number), subtitle(d), badge(d),
                go={"screen": "detail", "key": key, "id": d.pk} if may_open else None) for d in docs]


def flock_page(user, flock, perms):
    data = overview.flock_overview(user, flock)
    blocks = [figures("", [("Live birds", data["live"]), ("Birds housed", data["housed"]),
                           ("Age (weeks)", data["age_weeks"]), ("Status", flock.get_status_display())])]
    may_edit = scope(user, LayerFlock.objects.filter(pk=flock.pk), change=True).exists()
    actions = _flock_actions(flock, perms, may_edit)
    if actions:
        blocks.append({"type": "actions", "items": actions})
    blocks.append(facts("About", [("Code", flock.code), ("Farm", flock.farm_label()), ("Breed", flock.breed.name),
                                  ("Hatch date", _day(flock.hatch_date)),
                                  ("Standard in force", str(data["standard"]) if data["standard"] else "None")]))
    if data["rearing"]:
        blocks += _rearing_blocks(data["rearing"])
    laying = data["laying"]
    if laying:
        blocks.append(figures(f"Laying · {_day(laying['date'])}", [
            ("Eggs laid", laying["eggs"]["total"]),
            ("Hen-day", f"{laying['hen_day']}%" if laying["hen_day"] is not None else None),
            ("Eggs per hen housed", laying["hen_housed"]["per_hen"]),
            ("Wasted", f"{laying['wastage_pct']}%" if laying["wastage_pct"] is not None else None)]))
    costing = data["costing"]
    if costing["cost"] or costing["revenue"]:
        blocks.append(facts("Costing and profit", [
            ("Total cost", _money(costing["cost"])), ("Cost per egg", costing["cost_per_egg"]),
            ("Revenue", _money(costing["revenue"])), ("Realised profit", _money(costing["profit"]))]))
    if data["shed_limited"]:
        blocks.append(note("Your access is limited to some sheds. The sheds, placements and movements below show "
                           "those only; the flock's totals cover all of its sheds.", ""))
    blocks.append(listing("Where the birds are", [
        row(a["shed"].name, a["shed"].farm.name, grouped(a['birds'])) for a in data["allocations"]],
        "No birds placed yet."))
    blocks.append(listing("Placements", _document_rows(
        data["placements"], "placement_no", perms, "placement",
        lambda p: f"{_day(p.date)} · {p.shed.name} · {p.get_status_display()}", lambda p: grouped(p.quantity)), "None."))
    blocks.append(listing("Chick receipts", _document_rows(
        data["receipts"], "receipt_no", perms, "chick_receipt",
        lambda r: f"{_day(r.date)} · {r.get_status_display()}", lambda r: grouped(r.net_birds)), "None."))
    blocks.append(listing("Recent bird movements", [
        row(f"{e.get_movement_type_display()}" + (" (reversal)" if e.is_reversal else ""),
            f"{_day(e.date)} · {e.shed.name}", f"{formats.signed(e.quantity)}") for e in data["ledger"]], "No movements."))
    return {"title": flock.name, "blocks": blocks}
