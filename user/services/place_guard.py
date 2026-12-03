"""Nobody limited to some places may put a record outside them.

The other half of ``record_reach``.  That decides which records a user may open
and change; this stops a save from creating a record in a place they are not
allowed, or from moving one of theirs there.

Checking each save where it is made would mean finding every one, on the web and
on the phone, and every one added later.  So the records are watched instead:
while a limited user's request runs, what each record named before it was
touched is noted, and when the request ends it is compared with what the record
names now.  Only places **added** by the request count.  That matters because a
save also rewrites running figures on later records, some of them another
branch's; those name the same places before and after.

``user.middleware.PlaceGuardMiddleware`` runs each such request inside one
transaction and undoes all of it when :meth:`Watch.refused` says so.

Not covered: writes that send no save signal (``bulk_create`` of a record that
itself names a place, ``queryset.update``).  Lines made in bulk are seen
through the record they belong to, which is saved with them.
"""
import contextlib
import contextvars

from django.apps import apps
from django.db.models.signals import post_save, pre_delete, pre_save

from .record_reach import _KIND, RECORDS, _own_places, limits_for

#: Records that name a place but have no address of their own in RECORDS.
ALSO_WATCHED = ("broiler.BatchOtherEntry",)

_current = contextvars.ContextVar("place_watch", default=None)


def _holders():
    """``{model: line accessors}`` for every record whose places are checked."""
    labels = list(RECORDS) + [l for l in ALSO_WATCHED if l not in RECORDS]
    return {apps.get_model(label): tuple(RECORDS.get(label, {}).get("lines", ()))
            for label in labels}


def places_held(record, lines):
    """The places a record, and its lines, are filed under.  Unlike
    ``places_of``, a farm or batch counts as where it is filed (its branch or
    farm), not as itself: that is what moving it changes."""
    found = _own_places(record)
    for accessor in lines:
        for line in getattr(record, accessor).all():
            found |= _own_places(line)
    return found


def _filed_under(farm):
    """What a Line or Branch limit reads off a farm."""
    return (farm.branch_id, (farm.line or "").strip().lower())


class Watch:
    """What one request has touched, as it stood before."""

    def __init__(self, holders):
        self.holders = holders
        self.before = {}          # (model, pk) -> places before the request
        self.farms = {}           # pk -> (branch, line) before, None when new

    def note(self, model, pk):
        """Remember how a saved record stands, the first time it is touched."""
        if pk is None or (model, pk) in self.before:
            return
        record = model._default_manager.filter(pk=pk).first()
        if record is None:
            return
        self.before[(model, pk)] = places_held(record, self.holders[model])
        if model._meta.label == "broiler.BroilerFarm":
            self.farms[pk] = _filed_under(record)

    def created(self, model, pk):
        if (model, pk) not in self.before:
            self.before[(model, pk)] = set()
            if model._meta.label == "broiler.BroilerFarm":
                self.farms[pk] = None

    def refused(self, user):
        """Whether the request left a record somewhere ``user`` may not put it."""
        limits = limits_for(user)
        if limits is None:
            return False
        for (model, pk), before in self.before.items():
            record = model._default_manager.filter(pk=pk).first()
            if record is None:
                continue                  # deleted: nothing was put anywhere
            for kind, place in places_held(record, self.holders[model]) - before:
                if limits[kind] is not None and place not in limits[kind]:
                    return True
            # A farm's line is text and no place above, so a farm that was
            # made or refiled has to be one the user can still reach.
            if (pk in self.farms and model._meta.label == "broiler.BroilerFarm"
                    and limits["farm"] is not None
                    and _filed_under(record) != self.farms[pk]
                    and pk not in limits["farm"]):
                return True
        return False


def _line_owners(holders):
    """``{line model: [(holder model, name of the line's link to it)]}``."""
    owners = {}
    for model, lines in holders.items():
        for accessor in lines:
            relation = model._meta.get_field(accessor)
            owners.setdefault(relation.related_model, []).append(
                (model, relation.field.attname))
    return owners


def _place_fields(model, links=()):
    """The fields whose change can put a record somewhere else."""
    names = set(links)
    for field in model._meta.concrete_fields:
        if field.is_relation and field.related_model._meta.label in _KIND:
            names.update((field.name, field.attname))
    if model._meta.label == "broiler.BroilerFarm":
        names.add("line")
    return names


def _note_owner(sender, instance):
    watch = _current.get()
    if watch is None:
        return
    for model, attname in _OWNERS.get(sender, ()):
        watch.note(model, getattr(instance, attname))


def _before_save(sender, instance, raw=False, **kwargs):
    watch = _current.get()
    if watch is None or raw:
        return
    # Re-writing a running figure on a hundred later records moves none of
    # them, and is not worth a query each.
    update_fields = kwargs.get("update_fields")
    if update_fields is not None and not _PLACE_FIELDS[sender] & set(update_fields):
        return
    _note_owner(sender, instance)
    if sender in watch.holders and not instance._state.adding:
        watch.note(sender, instance.pk)


def _after_save(sender, instance, created=False, raw=False, **kwargs):
    watch = _current.get()
    if watch is not None and not raw and created and sender in watch.holders:
        watch.created(sender, instance.pk)


def _before_delete(sender, instance, **kwargs):
    # A record's lines are often deleted and made again on an edit, so the
    # record is noted while they are still there.
    _note_owner(sender, instance)


_OWNERS = {}
_HOLDERS = {}
_PLACE_FIELDS = {}


def connect():
    """Listen to the models concerned.  Called once, when the app is ready."""
    _HOLDERS.update(_holders())
    _OWNERS.update(_line_owners(_HOLDERS))
    for model in set(_HOLDERS) | set(_OWNERS):
        links = []
        for _holder, attname in _OWNERS.get(model, ()):
            links += [attname, attname[:-3]]          # "issue_id" and "issue"
        _PLACE_FIELDS[model] = _place_fields(model, links)
        uid = "place_guard:%s" % model._meta.label
        pre_save.connect(_before_save, sender=model, dispatch_uid=uid)
        post_save.connect(_after_save, sender=model, dispatch_uid=uid)
    for model in _OWNERS:
        pre_delete.connect(_before_delete, sender=model,
                           dispatch_uid="place_guard:%s" % model._meta.label)


@contextlib.contextmanager
def watching():
    watch = Watch(_HOLDERS)
    token = _current.set(watch)
    try:
        yield watch
    finally:
        _current.reset(token)
