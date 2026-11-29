"""What a Daily Entry may and may not record.

One place for the rules, because an entry can arrive four ways -- the two web
entry pages, an approved change request, and the phone -- and a rule kept on one
of them is a rule the others walk past. ``DailyEntry.clean`` calls
``entry_errors`` for the web and approval routes; ``DailyEntrySerializer`` calls
it for the phone.

A rule only speaks up when the save touches what it checks. Records saved before
these rules existed stay editable: correcting the remarks on one half of an old
duplicate is not refused for being a duplicate.
"""
from datetime import timedelta
from decimal import Decimal

from django.core.exceptions import ValidationError
from django.db.models import Q, Sum
from django.utils import timezone

from Hitech_BIMS.entry_dates import reject_future_date

ZERO = Decimal("0")


def _day(value):
    return value.strftime("%d-%m-%Y")


def _kg(value):
    return "%.2f" % value


def batch_is_closed(batch):
    """A settled flock's figures are what was paid out on."""
    return bool(batch and (batch.end_date is not None or batch.is_closed))


def saved_version(entry):
    """The row as it stands in the database, or None for a new one."""
    if not entry.pk:
        return None
    return (type(entry).objects.select_related("batch")
            .filter(pk=entry.pk).first())


def _slots(entry):
    return [(entry.feed_1_id, Decimal(str(entry.feed_1_qty or 0))),
            (entry.feed_2_id, Decimal(str(entry.feed_2_qty or 0)))]


def _fed_by_item(entry):
    fed = {}
    for item_id, qty in _slots(entry):
        if item_id and qty > 0:
            fed[item_id] = fed.get(item_id, ZERO) + qty
    return fed


def _figure_errors(entry):
    errors = []
    for label, value in (("Mortality", entry.mortality), ("Culls", entry.culls),
                         ("Feed 1 Kgs", entry.feed_1_qty),
                         ("Feed 2 Kgs", entry.feed_2_qty),
                         ("Avg. Weight", entry.avg_weight_gms)):
        if value is not None and Decimal(str(value)) < 0:
            errors.append("%s cannot be negative." % label)
    for number, (item_id, qty) in enumerate(_slots(entry), start=1):
        if qty > 0 and not item_id:
            errors.append("Feed %d has Kgs but no feed item. Choose the feed, "
                          "or set the Kgs to 0." % number)
    return errors


def _closed_errors(entry, old):
    if old is not None and batch_is_closed(old.batch):
        return ["This entry's batch is closed and cannot be edited."]
    moved = old is None or old.batch_id != entry.batch_id
    if moved and batch_is_closed(entry.batch):
        return ["Batch %s is closed, so entries cannot be added to it."
                % entry.batch.batch_name]
    return []


def _date_errors(entry, old):
    from broiler.views import _placement_date

    if old is not None and (old.date, old.batch_id) == (entry.date, entry.batch_id):
        return []
    try:
        reject_future_date(entry.date)
    except ValidationError as error:
        return list(error.messages)
    placed_on = _placement_date(entry.batch)
    if placed_on and entry.date < placed_on:
        return ["The date %s is before this batch was placed (%s)."
                % (_day(entry.date), _day(placed_on))]
    return []


def _duplicate_errors(entry, old):
    """One flock, one entry a day: a second one counts its deaths and feed twice."""
    key = (entry.farm_id, entry.batch_id, entry.date)
    if old is not None and (old.farm_id, old.batch_id, old.date) == key:
        return []
    clash = (type(entry).objects
             .filter(farm_id=entry.farm_id, batch_id=entry.batch_id, date=entry.date)
             .exclude(pk=entry.pk).first())
    if clash is None:
        return []
    who = "Batch %s" % entry.batch.batch_name if entry.batch_id else "This farm"
    return ["%s already has an entry for %s (%s). Edit that entry instead."
            % (who, _day(entry.date), clash.entry_no)]


def _bird_errors(entry, old):
    """More birds cannot die or be culled than are there."""
    from broiler.views import _flock_counts

    lost = int(entry.mortality or 0) + int(entry.culls or 0)
    if lost <= 0 or not entry.batch_id:
        return []
    if old is not None and (old.date, old.batch_id) == (entry.date, entry.batch_id) \
            and lost <= old.mortality + old.culls:
        return []
    # The whole flock's losses, leaving out the row being saved.
    others = (type(entry).objects.filter(batch_id=entry.batch_id)
              .exclude(pk=entry.pk))
    same_day = others.filter(date=entry.date).aggregate(
        m=Sum("mortality"), c=Sum("culls"))
    whole = others.aggregate(m=Sum("mortality"), c=Sum("culls"))
    placed = _flock_counts(entry.batch)["placed"]
    if not placed:
        return []       # no chick placement on record, so the count is unknown

    # The figure the entry screens show as Opening Birds: placed by this date,
    # less losses and sales before it.
    before = others.filter(date__lt=entry.date).aggregate(
        m=Sum("mortality"), c=Sum("culls"))
    counts = _flock_counts(entry.batch, as_of=entry.date,
                           losses_to=entry.date - timedelta(days=1))
    sold = counts["sold"]
    opening = max(counts["placed"] - (before["m"] or 0) - (before["c"] or 0) - sold, 0)
    opening = max(opening - (same_day["m"] or 0) - (same_day["c"] or 0), 0)
    if lost > opening:
        return ["Mortality and culls come to %d, but only %d birds are alive on %s."
                % (lost, opening, _day(entry.date))]
    # A backdated loss must also leave room for the ones already booked after it.
    # Sales are left out here: a lifting can count more birds than were placed.
    room = placed - (whole["m"] or 0) - (whole["c"] or 0)
    if lost > room:
        return ["Mortality and culls come to %d, but the other entries of this batch "
                "leave only %d of its %d birds." % (lost, max(room, 0), placed)]
    return []


def _later_feed_errors(entry, old):
    """Feed booked on an earlier day must not leave a later day short.

    ``DailyEntry.feed_shortfalls`` weighs a row against the store as of its own
    date. A row slipped in behind saved ones fits there and still takes the
    feed those later rows already ate.
    """
    from inventory.models import Item
    from inventory.services.item_summary import farm_receipts_balance

    today = timezone.localdate()
    errors = []
    for item_id, qty in _fed_by_item(entry).items():
        if (old is not None and old.farm_id == entry.farm_id
                and old.date <= entry.date
                and qty <= _fed_by_item(old).get(item_id, ZERO)):
            continue            # takes no more than this row already did
        rows = list(type(entry).objects.filter(farm_id=entry.farm_id)
                    .filter(Q(feed_1_id=item_id) | Q(feed_2_id=item_id))
                    .exclude(pk=entry.pk)
                    .values_list("date", "feed_1_id", "feed_1_qty",
                                 "feed_2_id", "feed_2_qty"))
        later = {row[0] for row in rows if row[0] > entry.date}
        if not later:
            continue
        later.add(max(today, max(later)))
        for day in sorted(later):
            used = ZERO
            for date, one, one_qty, two, two_qty in rows:
                if date <= day:
                    used += (one_qty or 0) if one == item_id else 0
                    used += (two_qty or 0) if two == item_id else 0
            spare = Decimal(str(farm_receipts_balance(entry.farm_id, item_id, day))) - used
            if qty > spare:
                item = Item.objects.filter(pk=item_id).first()
                errors.append(
                    "%s: feeding %s kg on %s would leave the farm short later. "
                    "Only %s kg is spare by %s, after the entries already saved."
                    % (item, _kg(qty), _day(entry.date), _kg(max(spare, ZERO)), _day(day)))
                break
    return errors


def entry_errors(entry, old=None, later_feed=True):
    """Every reason this entry may not be saved, as sentences to show.

    ``old`` is the saved row when ``entry`` is an edit of it. ``later_feed`` is
    off when the row is already short on its own date -- saying so twice helps
    nobody.
    """
    if not entry.farm_id or not entry.date:
        return []               # the field checks report these
    closed = _closed_errors(entry, old)
    if closed:
        return closed
    errors = _figure_errors(entry)
    if errors:
        return errors
    errors = _date_errors(entry, old) + _duplicate_errors(entry, old)
    if errors:
        return errors
    errors = _bird_errors(entry, old)
    if later_feed:
        errors += _later_feed_errors(entry, old)
    return errors


def delete_refusal(entry):
    """Why this single entry may not be deleted, or None."""
    if batch_is_closed(entry.batch):
        return "This entry's batch is closed and cannot be deleted."
    # Removing an older row would leave every later row's stored stock chained
    # off a balance that no longer exists, so entries go newest-first.
    group = ({"batch_id": entry.batch_id} if entry.batch_id
             else {"farm_id": entry.farm_id, "batch_id": None})
    newer = (type(entry).objects.filter(**group).exclude(id=entry.id)
             .filter(Q(date__gt=entry.date) | (Q(date=entry.date) & Q(id__gt=entry.id)))
             .exists())
    if newer:
        return ("Only the most recent entry in this batch can be deleted. "
                "Delete newer entries first.")
    return None


def feed_chains(entries):
    """The ``(farm, item)`` stock chains these entries are part of."""
    return {(entry.farm_id, item_id) for entry in entries
            for item_id in (entry.feed_1_id, entry.feed_2_id) if item_id}


def recompute_chains(chains):
    from broiler.views import _recompute_stock_chain

    for farm_id, item_id in chains:
        _recompute_stock_chain(farm_id, item_id)


def delete_entries(entries):
    """Delete rows and restate the stock of what is left on those farms."""
    entries = list(entries)
    chains = feed_chains(entries)
    for entry in entries:
        entry.delete()
    recompute_chains(chains)
