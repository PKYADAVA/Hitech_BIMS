"""What stock entry may be booked against: a batch that is still running.

A closed batch is settled, so stock booked against it is stock nobody is
counting. Shared by the inventory entry screens, Chicks Placement and the phone,
so that they offer the same farms and the same batches.
"""
from django.db.models import Q

from broiler.models import BroilerBatch, BroilerFarm

#: A settlement writes both marks; either one alone means closed.
OPEN_BATCH = Q(end_date__isnull=True, is_closed=False)


def farm_ids_with_open_batch():
    return BroilerBatch.objects.filter(OPEN_BATCH).values_list("broiler_farm_id", flat=True)


def entry_farms(user, keep=()):
    """The farms an entry form offers: those with a batch running.

    ``keep`` is the farms a record being edited already names. They stay on
    offer, or editing the record would drop them.
    """
    from user.services.scoping import farms_for

    wanted = Q(id__in=farm_ids_with_open_batch()) | Q(id__in=[i for i in keep if i])
    return farms_for(user, BroilerFarm.objects.filter(wanted).order_by("farm_name"))


def batch_choices(farm_id, keep=""):
    """A farm's open batches, newest first, plus any named in ``keep`` -- the
    ids a record being edited was saved with, separated by commas."""
    farm_id = str(farm_id or "").strip()
    if not farm_id.isdigit():
        return []
    kept = [part.strip() for part in str(keep or "").split(",") if part.strip().isdigit()]
    batches = (BroilerBatch.objects
               .filter(OPEN_BATCH | Q(id__in=kept), broiler_farm_id=farm_id)
               .order_by("-start_date", "-id"))
    return [{"id": b.id, "batch_name": b.batch_name,
             "is_active": b.end_date is None and not b.is_closed}
            for b in batches]
