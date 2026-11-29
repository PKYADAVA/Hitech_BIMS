"""The daily WhatsApp summary of the layer farms.

Built from posted documents through the same services the Layer reports use, so the message and the
reports cannot disagree. It is sent through the ERP's one WhatsApp service (retry, logging, the master
switch and the mock mode all apply) to the numbers in ``LayerSummarySettings``.

Two ways to send. With an active WhatsApp template (key ``layer.daily_summary`` unless changed) its
numbered slots are filled from ``context`` - WhatsApp templates take single-line values, so each figure
is a slot of its own. With no template the whole text is sent as a plain message, which WhatsApp only
delivers inside the 24 hours after the person last wrote to you.
"""
from __future__ import annotations

import logging
from datetime import timedelta
from decimal import Decimal

from django.db.models import Sum
from django.utils import timezone

from layer import formats
from layer.models import (LayerDailyRecord, LayerEggSale, LayerFeedConsumption, LayerFlock, LayerSummarySettings,
                          WorkflowDocument)
from layer.services import eggs, rearing

logger = logging.getLogger(__name__)

#: The variables a template may use for its {{1}}, {{2}}... slots, in the order the starter template
#: (``seed_layer_whatsapp_template``) maps them.
VARIABLES = ["Date", "Flocks", "LiveBirds", "Deaths", "HenDay", "EggsCollected", "EggsSold", "SalesAmount"]

#: Do not retry a failed send more often than this.
RETRY_AFTER = timedelta(minutes=60)


def _num(value):
    return formats.number(int(value))


def _pct(value):
    return "-" if value is None else f"{value}%"


def build(day):
    """The day's figures: ``{"day", "flocks": [per flock], "totals": {...}, "context": {...}, "text": str}``."""
    flocks = []
    laying_eggs = laying_birds = Decimal("0")
    for flock in LayerFlock.objects.filter(status=LayerFlock.ACTIVE).select_related("farm", "breed").order_by("farm__name", "name"):
        live = flock.live_birds(as_of=day)
        deaths = (LayerDailyRecord.objects.filter(flock=flock, date=day, status=WorkflowDocument.POSTED)
                  .aggregate(t=Sum("mortality"))["t"] or 0)
        deaths += (rearing.transit_moves().filter(flock=flock, date=day)
                   .aggregate(t=Sum("dead_in_transit"))["t"] or 0)
        laid = eggs.egg_counts(eggs._collections(flock, day=day))["total"]
        hen_day = eggs.hen_day_pct(flock, day) if laid else None
        if laid:
            from layer.models import LayerShed
            sheds = LayerShed.objects.filter(pk__in=flock.ledger.values_list("shed_id", flat=True))
            laying_eggs += laid
            laying_birds += sum(eggs.average_birds(flock, s, day) for s in sheds)
        kg = (LayerFeedConsumption.objects.filter(flock=flock, date=day, status=WorkflowDocument.POSTED)
              .aggregate(t=Sum("quantity_kg"))["t"])
        flocks.append({
            "flock": flock.name, "farm": flock.farm_label(), "live": live, "deaths": deaths, "eggs": laid,
            "hen_day": hen_day,
            "feed_g": (kg * 1000 / live).quantize(Decimal("0.1")) if kg and live else None})

    sales = LayerEggSale.objects.filter(date=day, status=WorkflowDocument.POSTED)
    sold = sales.aggregate(n=Sum("total_eggs"), amount=Sum("total_amount"))
    totals = {
        "flocks": len(flocks), "live": sum(f["live"] for f in flocks), "deaths": sum(f["deaths"] for f in flocks),
        "eggs": sum(f["eggs"] for f in flocks),
        "hen_day": ((laying_eggs * 100 / laying_birds).quantize(Decimal("0.1")) if laying_birds else None),
        "sold": sold["n"] or 0, "amount": sold["amount"] or Decimal("0")}

    context = {
        "Date": f"{day:%d %b %Y}", "Flocks": str(totals["flocks"]), "LiveBirds": _num(totals["live"]),
        "Deaths": _num(totals["deaths"]), "HenDay": _pct(totals["hen_day"]),
        "EggsCollected": _num(totals["eggs"]), "EggsSold": _num(totals["sold"]),
        "SalesAmount": f"Rs {formats.whole(totals['amount'])}"}
    lines = [f"Layer summary - {context['Date']}",
             f"Live birds {context['LiveBirds']} | deaths {context['Deaths']} | hen-day {context['HenDay']}",
             f"Eggs collected {context['EggsCollected']} | eggs sold {context['EggsSold']} ({context['SalesAmount']})"]
    for f in flocks:
        part = f"{formats.number(f['live'])} birds, {f['deaths']} dead"
        if f["eggs"]:
            part += f", {formats.number(f['eggs'])} eggs, hen-day {_pct(f['hen_day'])}"
        if f["feed_g"] is not None:
            part += f", feed {f['feed_g']} g/bird"
        lines.append(f"- {f['flock']} ({f['farm']}): {part}")
    text = "\n".join(lines)
    context["Summary"] = " | ".join(line.lstrip("- ") for line in lines[1:3])
    return {"day": day, "flocks": flocks, "totals": totals, "context": context, "text": text}


def _log(result, mobile, name, template, message, day):
    """One WhatsappMessage row per attempt, like every other WhatsApp send in the ERP."""
    from notification.models import WhatsappMessage

    status = {"sent": "sent", "failed": "failed", "invalid": "invalid", "disabled": "disabled",
              "mocked": "mocked"}.get(result.status, "unknown")
    WhatsappMessage.objects.create(
        mobile=mobile, party_name=name, module="layer", document_no=f"SUM-{day:%Y%m%d}", template=template,
        template_name=template.template_name if template else "", message="" if template else message,
        status=status, wamid=result.message_id or "", provider_message_id=result.provider_message_id or "",
        gateway_response=result.provider_response, api_request={"template_key": template.key} if template else None,
        error_message=result.error or "")


def send(day=None, *, force=False, service=None):
    """Send the day's summary to every recipient. Returns ``{"sent", "failed", "skipped"}``.

    ``force`` sends even when the summary is switched off (the Send now button). A failure for one
    number never stops the others, and nothing here raises for a delivery problem.
    """
    from notification.models import WhatsappTemplate
    from notification.services.whatsapp_service import get_whatsapp_service

    cfg = LayerSummarySettings.get_solo()
    day = day or timezone.localdate()
    out = {"sent": 0, "failed": 0, "skipped": ""}
    if not cfg.enabled and not force:
        out["skipped"] = "The daily summary is switched off."
        return out
    people = cfg.recipient_list()
    if not people:
        out["skipped"] = "No recipients are set."
        return out

    data = build(day)
    template = WhatsappTemplate.objects.filter(key=cfg.template_key, is_active=True).first()
    service = service or get_whatsapp_service()
    for name, mobile in people:
        try:
            result = (service.send_template(cfg.template_key, mobile, data["context"]) if template
                      else service.send_text(mobile, data["text"]))
            _log(result, mobile, name, template, data["text"], day)
        except Exception:                                     # one bad number must not stop the rest
            logger.exception("layer summary: sending to %s failed", mobile)
            out["failed"] += 1
            continue
        out["sent" if result.success else "failed"] += 1
    cfg.last_attempt_at = timezone.now()
    if out["sent"]:
        cfg.last_sent_on = day
    cfg.save(update_fields=["last_attempt_at", "last_sent_on", "updated_at"])
    return out


def send_due(now=None, *, service=None):
    """Send today's summary if it is on, due, and not yet sent. Safe to call every few minutes.

    A failed attempt is retried after an hour rather than on every call, so a dead gateway does not
    mean a flood of attempts (or, if it comes back half-way, duplicates to those already reached).
    """
    cfg = LayerSummarySettings.get_solo()
    if not cfg.enabled:
        return None
    now = timezone.localtime(now or timezone.now())
    today = now.date()
    if cfg.last_sent_on == today or now.time() < cfg.send_at:
        return None
    if cfg.last_attempt_at and now - timezone.localtime(cfg.last_attempt_at) < RETRY_AFTER:
        return None
    return send(today, service=service)
