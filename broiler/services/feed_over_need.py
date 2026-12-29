"""Feed sent to a farm beyond what the farm still needs.

Stock Transfer lets any quantity go to a farm. This answers, for one feed on one
farm, how much the farm still needed before this load, so the page can warn
while the load is typed and an alert can be raised once it is saved.

The need is the one the Daily Entry feed card already shows: what the live
flocks on the farm still have to eat of that feed (this batch's To Feed plus
the sibling batches'), less what is already in the farm store. Nothing here
blocks a save. A margin over the need is tolerated; anything past it is
reported.
"""
import logging
from decimal import Decimal

logger = logging.getLogger(__name__)

ZERO = Decimal("0")
#: The margin used when no "Feed Sent Above Need" alert rule is switched on.
DEFAULT_MARGIN_PERCENT = Decimal("5")
RULE_KEY = "feed.sent_above_need"


def margin_percent():
    """The margin the active alert rule allows, else the default."""
    from alerthub.models import AlertRule

    values = [r.threshold for r in AlertRule.objects.filter(rule_key=RULE_KEY, is_active=True)
              if r.threshold is not None]
    return min(values) if values else DEFAULT_MARGIN_PERCENT


def feed_lines(farm_id, on_date, batch_id=None):
    """What the farm's feed programme says about each feed, by item id.

    One heavy lookup (about two hundred queries) answers for every feed on the
    farm, so callers that judge several feeds ask once and pick from it.
    """
    from broiler.views import daily_entry_lookup_payload

    payload = daily_entry_lookup_payload(farm_id, on_date.isoformat(), batch_id)
    out = {}
    for line in payload.get("feed_plan") or []:
        out[line["item"]] = {
            "name": line.get("name") or "",
            "farm_to_feed": Decimal(line["to_feed_kg"]) + Decimal(line.get("sibling_to_feed_kg") or "0"),
            "balance": Decimal(line["balance_kg"]),
            # What the figures window shows beside the need.
            "required": Decimal(line["required_kg"]),
            "consumed": Decimal(line["fed_kg"]),
            "to_feed": Decimal(line["to_feed_kg"]),
            "carry_in": Decimal(line.get("carry_in_kg") or "0"),
            "other_batches": Decimal(line.get("sibling_to_feed_kg") or "0"),
        }
    return out


def need_before(farm_id, item_id, on_date, batch_id=None, already_sent=ZERO, lines=None):
    """What the farm still needed of this feed before ``already_sent`` arrived.

    ``already_sent`` is stock in the farm store that the lookup counts but the
    caller wants left out: a load that is saved (so it is in the balance) or
    earlier rows of the same unsaved form. ``lines`` is a result of
    :func:`feed_lines` to reuse instead of asking again.

    Returns None when the feed is not one the farm's live batches are on a
    programme for (nothing to compare against), else a dict of kilograms.
    """
    if lines is None:
        lines = feed_lines(farm_id, on_date, batch_id)
    line = lines.get(item_id)
    if line is None:
        return None
    balance = line["balance"] - Decimal(already_sent)
    return {
        "farm_to_feed": line["farm_to_feed"],
        "balance": balance,
        "need": max(ZERO, line["farm_to_feed"] - balance),
        "name": line["name"],
        "required": line["required"], "consumed": line["consumed"],
        "to_feed": line["to_feed"], "carry_in": line["carry_in"],
        "other_batches": line["other_batches"],
    }


def bag_kg(item_id):
    """Kilograms in one bag of this item, or 0 when the item does not say."""
    from inventory.models import Item

    value = Item.objects.filter(pk=item_id).values_list("kg_per_bag", flat=True).first()
    return Decimal(value) if value else ZERO


def judge(need, quantity, margin=None, bag=ZERO):
    """Where ``quantity`` stands against ``need`` and the margin.

    Feed moves in whole bags, so a load rounded up to the next bag is not a
    mistake. The room allowed is the larger of the margin and one bag.
    """
    margin = margin_percent() if margin is None else Decimal(margin)
    need, quantity, bag = Decimal(need), Decimal(quantity), Decimal(bag)
    room = max(need * margin / Decimal("100"), bag)
    allowed = need + room
    over = max(ZERO, quantity - need)
    return {
        "need": need, "quantity": quantity, "margin_percent": margin,
        "bag_kg": bag, "room": room, "allowed": allowed, "over": over,
        "over_percent": (over / need * Decimal("100")) if need > 0 else (Decimal("100") if over > 0 else ZERO),
        "above_need": over > 0,
        "beyond_margin": quantity > allowed,
    }


def figures_text(found, quantity):
    """The figures behind a verdict, in one line, for the alert."""
    two = Decimal("0.01")
    on_farm = found["balance"]                           # the farm's store before this load
    text = (f"Required {found['required'].quantize(two)} · Consumed {found['consumed'].quantize(two)} · "
            f"On the farm {on_farm.quantize(two)} · Still to feed {found['to_feed'].quantize(two)}")
    if found["carry_in"] > 0:
        text += f" (after {found['carry_in'].quantize(two)} over-fed earlier was taken off)"
    return text + f" · Other batches still need {found['other_batches'].quantize(two)}"


def check_saved_transfer(transfer, cache=None, also_in_store=ZERO):
    """The judgement for a saved transfer, or None when it is not feed to a farm.

    ``also_in_store`` is feed saved in the same go after this transfer, which the
    farm's balance already holds. It is left out too, so each row is judged
    against what the farm still needed when its turn came, as the page does."""
    from inventory.item_families import feed_items

    if (transfer.to_location_type != "farm" or not transfer.to_farm_id
            or transfer.quantity <= 0
            or not feed_items().filter(pk=transfer.item_id).exists()):
        return None
    # The saved load is already in the farm's balance, so take it back out.
    key = (transfer.to_farm_id, transfer.date, transfer.to_batch_id)
    if cache is not None and key not in cache:
        cache[key] = feed_lines(*key)
    found = need_before(transfer.to_farm_id, transfer.item_id, transfer.date,
                        transfer.to_batch_id, already_sent=transfer.quantity + Decimal(also_in_store),
                        lines=None if cache is None else cache[key])
    if found is None:
        return None
    return {"need": found["need"], "quantity": transfer.quantity, "name": found["name"],
            "bag": bag_kg(transfer.item_id), "figures": figures_text(found, transfer.quantity)}


def raise_over_need_alerts(transfer_ids):
    """Raise one alert for each saved transfer that went past the margin.

    Never raises: this runs after a save and must not undo or fail it.
    """
    try:
        from alerthub.engine import raise_alert
        from alerthub.models import AlertRule
        from inventory.models import StockTransfer

        rules = list(AlertRule.objects.filter(rule_key=RULE_KEY, is_active=True))
        if not rules:
            return
        cache = {}      # one heavy lookup per farm, day and batch, however many feeds
        batch = list(StockTransfer.objects.filter(pk__in=transfer_ids).select_related(
            "item", "to_farm", "to_farm__branch", "to_batch").order_by("pk"))
        for transfer in batch:
            # Rows saved together are judged in order: a later row of the same
            # feed to the same farm is in the store already, but it was not
            # there when this row's turn came.
            later = sum((t.quantity for t in batch
                         if t.pk > transfer.pk and t.item_id == transfer.item_id
                         and t.to_farm_id == transfer.to_farm_id and t.date <= transfer.date), ZERO)
            found = check_saved_transfer(transfer, cache, also_in_store=later)
            if not found:
                continue
            farm = transfer.to_farm
            for rule in rules:
                # Each rule judges by its own margin.
                verdict = judge(found["need"], found["quantity"],
                                margin=rule.threshold if rule.threshold is not None else None,
                                bag=found["bag"])
                if not verdict["beyond_margin"]:
                    continue
                raise_alert(
                    rule,
                    title="Feed Sent Above Need",
                    message=(f"{transfer.quantity:.2f} kg of {found['name'] or transfer.item.description} "
                             f"was sent to {farm.farm_name} on {transfer.trnum}; the farm needed "
                             f"{verdict['need']:.2f} kg. That is {verdict['over']:.2f} kg "
                             f"({verdict['over_percent']:.1f}%) over.\n{found['figures']}"),
                    dedupe_key=f"{rule.pk}:feed_over_need:{transfer.pk}",
                    branch=farm.branch, farm=farm,
                    object_label="inventory.StockTransfer", object_id=transfer.pk,
                    object_display=transfer.trnum, voucher_no=transfer.trnum,
                    action_url="/stock-transfer/",
                    measured_value=verdict["over_percent"].quantize(Decimal("0.01")),
                    threshold_value=rule.threshold,
                    metadata={"item": transfer.item_id, "sent_kg": str(transfer.quantity),
                              "need_kg": str(verdict["need"].quantize(Decimal("0.01"))),
                              "over_kg": str(verdict["over"].quantize(Decimal("0.01")))},
                )
    except Exception:
        logger.exception("feed_over_need: could not raise the alert")
