"""Plain-English narration for Layer documents.

Built from whatever structured fields the document has, never left blank, and
silent about anything empty - the same principles as the accounting narration
engine. A user may overwrite the sentence; ``narration_source`` is then MANUAL
and it stops being regenerated.
"""


def _n(value):
    return f"{int(value):,}"


def chick_receipt_narration(receipt):
    lead = f"Received {_n(receipt.qty_received or 0)} day-old chicks"
    if receipt.free_qty:
        lead += f" (+{_n(receipt.free_qty)} free)"
    if receipt.flock_id:
        flock = receipt.flock
        lead += f" for flock {flock.name} ({flock.breed.name})"
    parts = [lead]
    if receipt.supplier_id and receipt.supplier.name:
        parts.append(f"from {receipt.supplier.name}")
    if receipt.date:
        parts.append(f"on {receipt.date:%d-%b-%Y}")
    text = " ".join(parts)
    extras = []
    if receipt.hatch_date:
        extras.append(f"hatched {receipt.hatch_date:%d-%b-%Y}")
    if receipt.initial_mortality:
        extras.append(f"{_n(receipt.initial_mortality)} dead on arrival")
    if receipt.amount:
        extras.append(f"value Rs {receipt.amount:,.2f}")
    if receipt.invoice_no:
        extras.append(f"invoice {receipt.invoice_no}")
    return text + (" - " + ", ".join(extras) if extras else "") + "."


def placement_narration(placement):
    if placement.kind == placement.OPENING:
        text = f"Opening balance of {_n(placement.quantity or 0)} birds"
    else:
        text = f"Placed {_n(placement.quantity or 0)} birds"
    if placement.flock_id:
        text += f" of flock {placement.flock.name}"
    if placement.shed_id:
        text += f" in {placement.shed.name}, {placement.shed.farm.name}"
    if placement.date:
        text += f" on {placement.date:%d-%b-%Y}"
    if placement.receipt_id:
        text += f" from receipt {placement.receipt.receipt_no}"
    return text + "."
