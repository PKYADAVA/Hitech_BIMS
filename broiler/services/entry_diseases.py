"""The disease(s) recorded on a Daily Entry.

An entry names the diseases seen that day as free text *and* picks from the
Disease master, in any mix: the stored value is one comma-separated string of
names ("Coccidiosis, Newcastle"). The website sheets, the phone and the
register all read and write that one shape, so it is cleaned in one place.
"""
from __future__ import annotations

from typing import Iterable, Union

#: One disease name is short; the column holds several of them.
MAX_LENGTH = 500


def clean_diseases(value: Union[str, Iterable[str], None]) -> str:
    """The diseases as one tidy string: trimmed, no blanks, no repeats.

    Accepts a list (a multi-select) or a string with commas, semicolons or
    new lines between names. Repeats are judged without regard to case, and the
    first spelling wins. Anything past MAX_LENGTH is cut at a whole name.
    """
    if value is None:
        return ""
    if isinstance(value, str):
        parts = value.replace(";", ",").replace("\n", ",").split(",")
    else:
        parts = []
        for item in value:
            parts.extend(str(item or "").replace(";", ",").replace("\n", ",").split(","))
    seen, names = set(), []
    for part in parts:
        name = " ".join(part.split())
        if name and name.lower() not in seen:
            seen.add(name.lower())
            names.append(name)
    out = ""
    for name in names:
        joined = f"{out}, {name}" if out else name
        if len(joined) > MAX_LENGTH:
            break
        out = joined
    return out


def disease_details() -> list[dict]:
    """The Disease master for the pick list, alphabetically, one entry per name.

    ``[{"name", "symptoms", "diagnosis"}]`` — the symptoms and diagnosis are
    shown beside a picked name so whoever is filling in the day can check it is
    the disease they mean. The first record of a repeated name wins.
    """
    from django.db.models.functions import Lower

    from broiler.models import BroilerDisease

    seen, out = set(), []
    # Lower-cased so a repeat that differs only in case sorts beside the first
    # and loses to it (the older record), whatever the database's collation.
    rows = BroilerDisease.objects.order_by(Lower("disease_name"), "id").values_list(
        "disease_name", "symptoms", "diagnosis")
    for name, symptoms, diagnosis in rows:
        name = " ".join((name or "").split())
        if name and name.lower() not in seen:
            seen.add(name.lower())
            out.append({"name": name, "symptoms": (symptoms or "").strip(),
                        "diagnosis": (diagnosis or "").strip()})
    return out


def disease_choices() -> list[str]:
    """Names offered in the pick list: the Disease master, alphabetically."""
    return [d["name"] for d in disease_details()]
