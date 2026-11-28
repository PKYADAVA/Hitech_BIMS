"""Enter a worked example of the Layer module, in hierarchy, through the real
workflow - so a person can open each screen and see how it behaves.

    python manage.py seed_layer_demo

Order mirrors how the business runs: branch -> farm -> sheds -> breed ->
production standard -> flock -> chick receipt -> placement -> posted bird counts. Documents
are drafted, submitted, posted and cancelled with the same service the screens
use, so every figure on the dashboard and reports is derived from posted
documents rather than written directly.

Safe to run twice: every section skips what already exists. Refuses to run
outside DEBUG unless --force is given: this is teaching data, not production
data. Creates its own Layer branches, and reuses existing warehouses, supplier,
hatchery and employee masters without ever creating any - creating a supplier
would also create accounting ledgers.

Each later Layer phase extends this command with its own entries. Phase 4 reuses an
existing customer and cash/bank account; it never creates either.
"""
from datetime import date, timedelta
from decimal import Decimal

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.core.management.base import BaseCommand, CommandError
from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from layer import workflow
from layer.models import (LayerBranch, LayerBreed, LayerChickReceipt, LayerCollectionRound,
                          LayerDailyRecord, LayerEggCollection, LayerEggGrade, LayerEggGrading,
                          LayerEggGradingLine, LayerEggInspection, LayerEggPacking, LayerPackUnit,
                          LayerFarm, LayerFeedConsumption, LayerFlock, LayerHealthEvent,
                          LayerPlacement, LayerProductionStandard, LayerProductionStandardLine,
                          LayerShed, LayerStockSettings, LayerVaccinationSchedule,
                          LayerWeightRecord)

DEMO_FLOCK = "F-2026-01"

# Illustrative weekly figures in the shape of a breeder guide. They exist so the
# screen has something to show; replace them with the real guide's numbers.
# age_weeks, hen_day_pct, hen_housed_eggs, egg_weight_g, body_weight_g, feed_g, cum_mortality_pct
STANDARD_ROWS = [
    (16, None, None, None, 1280, 78, 0.4),
    (17, None, None, None, 1370, 82, 0.5),
    (18, 6.0, 0.4, 44.0, 1450, 88, 0.6),
    (19, 26.0, 2.2, 46.0, 1520, 94, 0.7),
    (20, 52.0, 5.9, 48.0, 1580, 99, 0.8),
    (21, 76.0, 11.2, 50.0, 1630, 103, 0.9),
    (22, 89.0, 17.4, 52.0, 1670, 106, 1.0),
    (24, 94.0, 31.0, 55.0, 1720, 108, 1.2),
    (28, 95.0, 58.0, 58.5, 1770, 110, 1.6),
    (32, 94.0, 84.0, 60.0, 1790, 110, 2.0),
]


class Command(BaseCommand):
    help = "Enter an example Layer hierarchy (breed -> farm -> flock -> placement) for demonstration."

    def add_arguments(self, parser):
        parser.add_argument("--force", action="store_true", help="Run even when DEBUG is off.")

    def handle(self, *args, **opts):
        if not settings.DEBUG and not opts["force"]:
            raise CommandError("Refusing to enter demo data with DEBUG off. Use --force to override.")
        admin = get_user_model().objects.filter(is_superuser=True).order_by("id").first()
        if admin is None:
            raise CommandError("No superuser exists to act as the demo user.")
        masters = self._masters()
        with transaction.atomic():
            if LayerFlock.objects.filter(name=DEMO_FLOCK).exists():
                self.stdout.write(self.style.WARNING(
                    f"Flock {DEMO_FLOCK} already exists - the first unit is already entered."))
            else:
                self._enter(admin, masters)
            self._second_branch(admin, masters)
            self._rearing(admin, masters)
            self._laying(admin, masters)
            self._commercial(admin, masters)
            self._costing(admin, masters)
            self._extras(admin, masters)
            self._farm_details(admin, masters)
            self._shed_details(admin)
            self._cross_farm(admin)
            self._dispatch_and_mix(admin)

    # ------------------------------------------------------------------
    def _masters(self):
        """Existing shared masters; the command never creates them."""
        from hatchery_master.models import Hatchery
        from hr.models import Employee
        from inventory.models import Warehouse
        from purchase.models import Supplier

        supplier = Supplier.objects.exclude(name__isnull=True).order_by("id").first()
        if supplier is None:
            raise CommandError("Needs at least one Supplier to exist already.")
        return dict(
            supplier=supplier, hatchery=Hatchery.objects.first(),
            supervisor=Employee.objects.filter(full_name__icontains="Rajesh").first() or Employee.objects.first(),
            feed_store=Warehouse.objects.filter(name__icontains="Akbarpur Warehouse").first(),
            egg_store=Warehouse.objects.filter(name__icontains="Main Warehouse").first())

    def _say(self, text):
        self.stdout.write(f"  {text}")

    def _enter(self, admin, m):
        say = self._say
        out = self.stdout.write
        out(self.style.MIGRATE_HEADING("1. Masters: unit -> farm -> sheds, breeds, standard"))

        branch, _ = LayerBranch.objects.get_or_create(
            name="Akbarpur Layer Unit", defaults=dict(
                address="Akbarpur, Ambedkar Nagar", latitude=26.4310, longitude=82.5370,
                manager=m["supervisor"], created_by=admin, modified_by=admin))
        say(f"Unit {branch.code} {branch.name} - the top of the hierarchy")

        hyline, _ = LayerBreed.objects.get_or_create(
            name="Hy-Line W-36", defaults=dict(strain="W-36", egg_colour="white", created_by=admin))
        lohmann, _ = LayerBreed.objects.get_or_create(
            name="Lohmann Brown", defaults=dict(strain="Classic", egg_colour="brown", created_by=admin))
        say(f"Breeds: {hyline.code} {hyline.name} (white eggs), {lohmann.code} {lohmann.name} (brown eggs)")

        std = LayerProductionStandard.objects.create(
            breed=hyline, name="Illustrative benchmark - replace with the breeder guide",
            effective_from=date(2026, 1, 1), created_by=admin, modified_by=admin)
        LayerProductionStandardLine.objects.bulk_create([
            LayerProductionStandardLine(standard=std, age_weeks=r[0], hen_day_pct=r[1], hen_housed_eggs=r[2],
                                        egg_weight_g=r[3], body_weight_g=r[4], feed_g_per_bird_day=r[5],
                                        cum_mortality_pct=r[6]) for r in STANDARD_ROWS])
        std.status = LayerProductionStandard.ACTIVE
        std.save()
        draft = LayerProductionStandard.objects.create(
            breed=hyline, name="Next revision (draft)", created_by=admin, modified_by=admin)
        say(f"Production standard {std} is Active with {len(STANDARD_ROWS)} weekly rows; "
            f"{draft} is a Draft that can still be edited")

        farm = LayerFarm.objects.create(
            name="Sunrise Layer Farm", branch=branch, address="Village Rampur, Akbarpur",
            latitude=26.4300, longitude=82.5400, supervisor=m["supervisor"],
            feed_store=m["feed_store"], egg_store=m["egg_store"], created_by=admin, modified_by=admin)
        say(f"Farm {farm.code} {farm.name} under {branch.name}")

        def shed(name, kind, housing, length, width, capacity):
            s = LayerShed.objects.create(farm=farm, name=name, shed_type=kind, housing=housing,
                                         length_ft=length, width_ft=width, capacity=capacity,
                                         created_by=admin, modified_by=admin)
            say(f"Shed {s.code} {name}: {kind}, {housing}, {s.area_sqft} sq ft, capacity {capacity:,}")
            return s

        brooder = shed("Brooder 1", "brooder", "floor", 200, 40, 12000)
        grower = shed("Grower 1", "grower", "floor", 200, 40, 12000)
        layer1 = shed("Layer House 1", "layer", "cage", 300, 45, 20000)
        layer2 = shed("Layer House 2", "layer", "cage", 300, 45, 20000)

        out(self.style.MIGRATE_HEADING("2. Flock F-2026-01: procurement"))
        flock = LayerFlock.objects.create(
            name=DEMO_FLOCK, farm=farm, breed=hyline, hatch_date=date(2026, 9, 14),
            hatchery=m["hatchery"], created_by=admin, modified_by=admin,
            remarks="Demo flock: a Hy-Line W-36 flock bought in two lots.")
        say(f"Flock {flock.code} {flock.name}, hatched 14-Sep-2026 - status {flock.get_status_display()} "
            "(no birds on the farm yet)")

        def receipt(on, qty, free, dead, rate, invoice):
            r = LayerChickReceipt.objects.create(
                date=on, flock=flock, supplier=m["supplier"], hatchery=m["hatchery"],
                hatch_date=date(2026, 9, 14), qty_received=qty, free_qty=free, initial_mortality=dead,
                rate=rate, invoice_no=invoice, created_by=admin, modified_by=admin)
            return r

        r1 = receipt(date(2026, 9, 15), 10000, 100, 50, "38.50", "VH/2026/0481")
        r2 = receipt(date(2026, 9, 20), 5000, 50, 20, "39.00", "VH/2026/0502")
        for r in (r1, r2):
            workflow.transition(r, "submit", admin)
            r = workflow.transition(r, "post", admin)
            say(f"Receipt {r.receipt_no}: {r.qty_received:,} + {r.free_qty} free - {r.initial_mortality} dead "
                f"= {r.net_birds:,} live birds, value Rs {r.amount:,.2f} - Posted")
        r1.refresh_from_db(), r2.refresh_from_db()

        out(self.style.MIGRATE_HEADING("3. Placement into sheds"))

        def place(on, receipt_, shed_, qty, flock_=flock, kind="receipt"):
            return LayerPlacement.objects.create(
                date=on, flock=flock_, kind=kind, receipt=receipt_, shed=shed_, quantity=qty,
                created_by=admin, modified_by=admin)

        def post(p):
            workflow.transition(p, "submit", admin)
            return workflow.transition(p, "post", admin)

        p1 = post(place(date(2026, 9, 15), r1, brooder, 6000))
        say(f"{p1.placement_no}: 6,000 of {r1.receipt_no} into {brooder.name} - Posted (partial placement)")
        p2 = post(place(date(2026, 9, 16), r1, grower, 4050))
        say(f"{p2.placement_no}: remaining 4,050 of {r1.receipt_no} into {grower.name} - Posted "
            "(one receipt split across two sheds)")
        p3 = post(place(date(2026, 9, 21), r2, brooder, 3000))
        say(f"{p3.placement_no}: 3,000 of {r2.receipt_no} into {brooder.name} - Posted")

        wrong = post(place(date(2026, 9, 22), r2, layer2, 300))
        workflow.transition(wrong, "cancel", admin, reason="Entered against the wrong shed")
        say(f"{wrong.placement_no}: 300 birds into {layer2.name} - Posted, then Cancelled "
            "(the ledger shows +300 and a reversing -300, nothing is erased)")

        d1 = place(date(2026, 11, 24), r2, brooder, 1000)
        say(f"{d1.placement_no}: 1,000 into {brooder.name} - left as Draft (still editable)")
        s1 = place(date(2026, 11, 24), r2, grower, 500)
        workflow.transition(s1, "submit", admin)
        say(f"{s1.placement_no}: 500 into {grower.name} - Submitted, waiting for someone to post it")

        out(self.style.MIGRATE_HEADING("4. Opening-balance flock (birds already on the farm)"))
        ob = LayerFlock.objects.create(
            name="F-2025-OB", farm=farm, breed=lohmann, hatch_date=date(2025, 3, 10), is_opening_balance=True,
            created_by=admin, modified_by=admin, remarks="Demo flock carried over from before go-live.")
        pob = post(place(date(2026, 4, 1), None, layer1, 8000, flock_=ob, kind="opening"))
        say(f"Flock {ob.code} {ob.name}: {pob.placement_no} opening balance of 8,000 in {layer1.name} - Posted")

        out(self.style.MIGRATE_HEADING("5. A flock still being planned"))
        planned = LayerFlock.objects.create(
            name="F-2026-02", farm=farm, breed=lohmann, created_by=admin, modified_by=admin,
            remarks="Demo flock: chicks ordered, none received yet.")
        LayerChickReceipt.objects.create(
            date=date(2026, 12, 5), flock=planned, supplier=m["supplier"], qty_received=12000, free_qty=120,
            rate="40.00", created_by=admin, modified_by=admin)
        say(f"Flock {planned.code} {planned.name}: a Draft receipt for 12,000 chicks, status "
            f"{planned.get_status_display()}")

        out(self.style.SUCCESS("\nDone. Where to look (Layer menu in the top bar):"))
        for line in (
            "Dashboard            farm and shed bird counts, capacity use, documents waiting for action",
            "Flock > Flock Master F-2026-01 live birds = 13,050; open it for the shed split and bird ledger",
            "Flock > Chick Receipt  two posted receipts, one draft; open one to see 'left to place'",
            "Flock > Placement    Posted, Draft, Submitted and Cancelled examples side by side",
            "Reports              Bird Population should total 21,050 (13,050 + 8,000)",
            "Master > Production Standard  one Active version, one editable Draft",
        ):
            say(line)

    def _second_branch(self, admin, m):
        """A second branch with its own farm and sheds and no flock yet, so the
        branch -> farm -> shed hierarchy is visibly more than one line."""
        out, say = self.stdout.write, self._say
        branch, created = LayerBranch.objects.get_or_create(
            name="Gorakhpur Layer Unit", defaults=dict(
                address="Gorakhpur", latitude=26.7606, longitude=83.3732,
                created_by=admin, modified_by=admin))
        if not created:
            return
        out(self.style.MIGRATE_HEADING("6. A second unit, ready for its first flock"))
        say(f"Unit {branch.code} {branch.name}")
        farm = LayerFarm.objects.create(
            name="Green Valley Layer Farm", branch=branch, address="Near Kusmhi forest, Gorakhpur",
            feed_store=m["feed_store"], egg_store=m["egg_store"], created_by=admin, modified_by=admin)
        say(f"Farm {farm.code} {farm.name} under {branch.name}")
        for name, kind, housing, cap in (("Brooder A", "brooder", "floor", 10000),
                                         ("Layer House A", "layer", "cage", 15000)):
            s = LayerShed.objects.create(farm=farm, name=name, shed_type=kind, housing=housing,
                                         length_ft=250, width_ft=40, capacity=cap,
                                         created_by=admin, modified_by=admin)
            say(f"Shed {s.code} {name}: {kind}, {housing}, capacity {cap:,}")


# ----------------------------------------------------------------------------
# Phase 2: rearing
# ----------------------------------------------------------------------------
# Illustrative weekly figures for weeks 1-15; weeks 16+ come from STANDARD_ROWS.
BODY_G = [70, 130, 200, 275, 355, 440, 520, 600, 685, 770, 850, 930, 1010, 1090, 1180]
FEED_G = [12, 18, 23, 28, 33, 38, 43, 47, 51, 55, 59, 63, 67, 71, 75]
LIGHT_H = {1: 22, 2: 20, 3: 18, 4: 16, 5: 14, 6: 12, 7: 11, 16: 10, 17: 11, 18: 12, 19: 12.5,
           20: 13, 21: 13.5, 22: 14, 24: 15, 28: 16, 32: 16}

# Deterministic daily figures for 11-24 Nov 2026 (brooder, grower).
DEAD = {"Brooder 1": [6, 4, 5, 7, 3, 5, 4, 6, 5, 4, 3, 5, 4, 2], "Grower 1": [3, 2, 2, 4, 1, 3, 2, 2, 3, 1, 2, 2, 1, 1]}
CULL = {"Brooder 1": [1, 0, 2, 0, 1, 0, 0, 1, 0, 2, 0, 1, 0, 0], "Grower 1": [0, 1, 0, 0, 1, 0, 0, 0, 1, 0, 0, 0, 0, 1]}
FEED_RATE = [54, 55, 56, 55, 57, 58, 55, 54, 56, 55, 57, 55, 56, 55]
WEIGHTS = {"Brooder 1": [(date(2026, 11, 9), 594, 79.5), (date(2026, 11, 16), 676, 80.8), (date(2026, 11, 23), 751, 81.9)],
           "Grower 1": [(date(2026, 11, 9), 606, 84.1), (date(2026, 11, 16), 693, 85.0), (date(2026, 11, 23), 782, 85.6)]}

# name, age in days, route, product keyword, withdrawal days
SCHEDULE = [
    ("Marek's disease (HVT)", 0, "injection", None, 0),
    ("Newcastle + IB (Lasota)", 7, "water", "lasota", 0),
    ("Gumboro (IBD)", 14, "water", "gumboro", 0),
    ("Gumboro booster", 21, "water", "gumboro", 0),
    ("Newcastle booster (Lasota)", 28, "water", "lasota", 0),
    ("Fowl pox", 56, "wing_web", None, 0),
    ("Newcastle (R2B) booster", 70, "water", "lasota", 0),
    ("Avian encephalomyelitis (AE)", 77, "wing_web", None, 0),
]
GIVEN = [("Newcastle + IB (Lasota)", date(2026, 9, 21)), ("Gumboro (IBD)", date(2026, 9, 28)),
         ("Gumboro booster", date(2026, 10, 5)), ("Newcastle booster (Lasota)", date(2026, 10, 12))]


def _rearing(self, admin, m):
    out, say = self.stdout.write, self._say
    flock = LayerFlock.objects.filter(name=DEMO_FLOCK).first()
    if flock is None or LayerDailyRecord.objects.exists():
        if flock is not None:
            out(self.style.WARNING("Rearing records already exist - nothing to add for Phase 2."))
        return
    farm = flock.farm
    sheds = {sh.name: sh for sh in farm.sheds.all()}
    if not {"Brooder 1", "Grower 1"} <= sheds.keys():
        out(self.style.WARNING("Demo sheds not found - skipping Phase 2 rearing data."))
        return
    from account.models import ChartOfAccount
    from inventory.models import Item, StockReceive, StockReceiveItem

    def item(*words):
        """An exact description match first ('Starter Feed'), then a looser one."""
        for lookup in ("description__iexact", "description__icontains"):
            for w in words:
                found = Item.objects.filter(**{lookup: w}, is_active=True).order_by("id").first()
                if found:
                    return found
        return None

    def account(*words):
        for w in words:
            found = ChartOfAccount.objects.filter(is_postable=True, description__icontains=w).order_by("code").first()
            if found:
                return found
        return None

    feed, lasota, gumboro, uronex = item("starter feed", "starter"), item("lasota"), item("gumboro"), item("uronex")
    feed_acct = account("feed purchases", "feed")
    med_acct = account("vaccination", "medicine")
    store = farm.feed_store
    stock_ready = all([feed, lasota, gumboro, uronex, feed_acct, med_acct, store])

    out(self.style.MIGRATE_HEADING("7. Rearing (Phase 2): standard, vaccination schedule, daily records"))

    # -- the revised standard: weeks 1-32 with lighting and readiness thresholds
    std = (LayerProductionStandard.objects.filter(breed=flock.breed, status="draft")
           .order_by("version").first())
    if std is not None and not std.lines.exists():
        later = {r[0]: r for r in STANDARD_ROWS}
        rows = []
        for w in range(1, 16):
            rows.append((w, None, None, None, BODY_G[w - 1], FEED_G[w - 1], round(0.027 * w, 2), LIGHT_H.get(w, 10)))
        for w, r in sorted(later.items()):
            rows.append(r + (LIGHT_H.get(w, 16),))
        LayerProductionStandardLine.objects.bulk_create([
            LayerProductionStandardLine(
                standard=std, age_weeks=r[0], hen_day_pct=r[1], hen_housed_eggs=r[2], egg_weight_g=r[3],
                body_weight_g=r[4], feed_g_per_bird_day=r[5], cum_mortality_pct=r[6], lighting_hours=r[7])
            for r in rows])
        LayerProductionStandard.objects.filter(breed=flock.breed, status="active").update(status="retired")
        std.name = "Hy-Line W-36 guide, rearing weeks added (illustrative)"
        std.effective_from = date(2026, 9, 1)
        std.status = "active"
        std.activated_at = timezone.now()
        std.save()
        say(f"Standard {std} activated from 1-Sep-2026 with {len(rows)} weeks incl. lighting hours; "
            "the older version is Retired but still answers for earlier dates")

    # -- vaccination schedule (master)
    products = {"lasota": lasota, "gumboro": gumboro}
    for name, age, route, key, wd in SCHEDULE:
        LayerVaccinationSchedule.objects.get_or_create(
            name=name, age_days=age, breed=None,
            defaults=dict(route=route, item=products.get(key), withdrawal_days=wd,
                          created_by=admin, modified_by=admin))
    say(f"Vaccination schedule: {len(SCHEDULE)} entries, from Marek's at day-old to AE at day 77")

    if not stock_ready:
        out(self.style.WARNING(
            "  No feed/vaccine items, accounts or farm feed store found - entered the records that need no stock "
            "(daily records, weights) and skipped feed and vaccination events."))
    else:
        settings_row = LayerStockSettings.get_solo()
        settings_row.feed_account, settings_row.medicine_account = feed_acct, med_acct
        settings_row.save()
        say(f"Stock accounts: feed -> {feed_acct.code} {feed_acct.description}; "
            f"medicine -> {med_acct.code} {med_acct.description}")
        receive = StockReceive.objects.create(date=date(2026, 9, 10), chart_of_account=account("feed") or feed_acct,
                                              created_by=admin)
        for it, qty, rate in ((feed, 14000, feed.standard_cost_per_unit), (lasota, 200, lasota.standard_cost_per_unit),
                              (gumboro, 200, gumboro.standard_cost_per_unit),
                              (uronex, 20, uronex.standard_cost_per_unit)):
            StockReceiveItem.objects.create(receive=receive, item=it, quantity=qty, rate=rate,
                                            location_type="warehouse", warehouse=store,
                                            remarks="Layer demo: opening store stock")
        say(f"Opening stock received into {store.name} ({receive.trnum}): 14,000 kg {feed.description}, "
            "200 each of the two vaccines, 20 Uronex")

    def post(doc):
        workflow.transition(doc, "submit", admin)
        return workflow.transition(doc, "post", admin)

    # -- 14 days of daily records and feed
    start = date(2026, 11, 11)
    posted_records = posted_feed = 0
    for i in range(14):
        day = start + timedelta(days=i)
        for shed_name in ("Brooder 1", "Grower 1"):
            shed = sheds[shed_name]
            birds = flock.ledger.filter(shed=shed, date__lte=day).aggregate(t=Sum("quantity"))["t"] or 0
            rec = LayerDailyRecord.objects.create(
                date=day, flock=flock, shed=shed, mortality=DEAD[shed_name][i], culls=CULL[shed_name][i],
                water_litres=Decimal(birds) * Decimal("0.21") + (i % 3) * 20,
                temp_min_c=Decimal("21.5") + (i % 4) * Decimal("0.5"), temp_max_c=Decimal("27.0") + (i % 3),
                humidity_pct=Decimal("58") + (i * 7) % 11, lighting_hours=Decimal("11") if i == 5 else Decimal("10"),
                supervisor=m["supervisor"], created_by=admin, modified_by=admin)
            post(rec)
            posted_records += 1
            if stock_ready:
                kg = (Decimal(birds) * FEED_RATE[i] / 1000).quantize(Decimal("0.01"))
                post(LayerFeedConsumption.objects.create(
                    date=day, flock=flock, shed=shed, item=feed, quantity_kg=kg,
                    created_by=admin, modified_by=admin))
                posted_feed += 1
    say(f"{posted_records} Daily Records posted (11-24 Nov, both sheds): mortality, culling, water, climate, lighting")
    if stock_ready:
        say(f"{posted_feed} Feed Consumption documents posted - each created a Stock Issue from {store.name}")

    # -- weights
    n = 0
    for shed_name, rows in WEIGHTS.items():
        for day, avg, uni in rows:
            post(LayerWeightRecord.objects.create(
                date=day, flock=flock, shed=sheds[shed_name], sample_size=100, avg_weight_g=avg,
                min_weight_g=avg - 120, max_weight_g=avg + 130, uniformity_pct=uni,
                created_by=admin, modified_by=admin))
            n += 1
    say(f"{n} Weight Records posted (weeks 8-10): Brooder 1 runs just under standard with uniformity near 80%")

    # -- health events
    if stock_ready:
        sched = {sc.name: sc for sc in LayerVaccinationSchedule.objects.filter(breed__isnull=True)}
        events = 0
        for name, day in GIVEN:
            for shed_name in ("Brooder 1", "Grower 1"):
                shed = sheds[shed_name]
                held = flock.ledger.filter(shed=shed, date__lte=day)
                birds = sum(r.quantity for r in held)
                sc = sched[name]
                post(LayerHealthEvent.objects.create(
                    date=day, flock=flock, shed=shed, kind="vaccination", schedule=sc, item=sc.item,
                    quantity=Decimal(max(1, birds // 1000)), birds_treated=birds, route=sc.route,
                    veterinarian="Dr. S. Mishra", withdrawal_days=sc.withdrawal_days,
                    created_by=admin, modified_by=admin))
                events += 1
        post(LayerHealthEvent.objects.create(
            date=date(2026, 11, 22), flock=flock, shed=sheds["Brooder 1"], kind="medicine", item=uronex,
            quantity=Decimal("3"), birds_treated=8000, route="water", reason="Mild respiratory signs",
            veterinarian="Dr. S. Mishra", withdrawal_days=7, created_by=admin, modified_by=admin))
        say(f"{events} scheduled vaccinations posted for both sheds, plus one medicine event "
            "with a 7-day egg withdrawal (until 29-Nov-2026)")

    out(self.style.SUCCESS("\nPhase 2: where to look"))
    for line in (
        "Flock > Flock Master > F-2026-01   Rearing panel: stage, mortality, feed g/bird, weight vs standard, readiness, vaccinations due",
        "Rearing > Daily Record             28 posted records; open one for opening/closing birds",
        "Rearing > Feed Consumption         each posted entry shows the Stock Issue it created",
        "Rearing > Weight Monitoring        open one to see the standard it is judged against",
        "Rearing > Vaccination & Medicine   scheduled vaccinations and a medicine event with egg withdrawal",
        "Reports                            Mortality, Feed, Weight vs Standard, Vaccinations Due (Fowl pox overdue)",
        "Master > Vaccination Schedule      the schedule that drives the due lists",
    ):
        say(line)


Command._rearing = _rearing


# ----------------------------------------------------------------------------
# Phase 3: egg production
# ----------------------------------------------------------------------------
LAYING_FLOCK = "F-2025-OB"
# (age in weeks, hen-day %, eggs per hen housed, egg weight g): illustrative guide anchors
LAYING_ANCHORS = [(20, 50, 3.5, 50), (22, 86, 13, 54), (24, 93, 26, 57), (28, 94, 52, 60), (32, 93, 78, 62),
                  (40, 91, 136, 64), (50, 87, 205, 65.5), (60, 82, 270, 67), (70, 76, 330, 68),
                  (80, 70, 385, 69), (90, 64, 435, 70)]
HEN_DAY_TARGET = [72.4, 71.8, 73.1, 72.6, 70.9, 71.5, 72.2, 73.0, 72.8, 71.1, 72.0, 72.5, 71.6, 72.3]
# share of a round's eggs falling in each class (good takes the remainder)
CLASS_SHARE = {"dirty": 3.4, "floor": 1.1, "double_yolk": 0.2, "cracked": 1.3, "broken": 0.7,
               "soft_shell": 0.4, "abnormal": 0.15, "rejected": 0.15}
GRADE_SHARE = [("S", 8), ("M", 34), ("XL", 12)]          # L takes the remainder
EGG_GRADES = [("S", "Small", 0, 46), ("M", "Medium", 46, 53), ("L", "Large", 53, 60), ("XL", "Extra Large", 60, None)]


def _interpolate(anchors):
    out = {}
    for (w0, *v0), (w1, *v1) in zip(anchors, anchors[1:]):
        for w in range(w0, w1):
            t = (w - w0) / (w1 - w0)
            out[w] = [round(a + (b - a) * t, 1) for a, b in zip(v0, v1)]
    out[anchors[-1][0]] = list(anchors[-1][1:])
    return out


def _laying(self, admin, m):
    out, say = self.stdout.write, self._say
    flock = LayerFlock.objects.filter(name=LAYING_FLOCK).first()
    if flock is not None and flock.is_opening_balance and not flock.opening_eggs_laid:
        # a flock carried over from before go-live has laid eggs the system never saw
        flock.opening_eggs_laid = 3_300_000                  # about 412 eggs per hen housed
        flock.save()
    if flock is None or LayerEggCollection.objects.exists():
        if flock is not None:
            out(self.style.WARNING("Egg records already exist - nothing to add for Phase 3."))
        return
    farm = flock.farm
    shed = farm.sheds.filter(name="Layer House 1").first()
    store = farm.egg_store
    if shed is None or store is None:
        out(self.style.WARNING("Needs Layer House 1 and a farm egg store - skipping Phase 3 egg data."))
        return
    from account.models import ChartOfAccount
    from inventory.models import Item, ItemCategory, StockReceive, StockReceiveItem

    def account(*words):
        for w in words:
            found = ChartOfAccount.objects.filter(is_postable=True, description__icontains=w).order_by("code").first()
            if found:
                return found
        return None

    egg_acct = account("egg", "finished goods", "inventory", "feed")
    pack_acct = account("packing", "feed purchases", "feed")
    if egg_acct is None or pack_acct is None:
        out(self.style.WARNING("No account found for egg stock - skipping Phase 3 egg data."))
        return

    out(self.style.MIGRATE_HEADING("8. Egg production (Phase 3): masters, collection, grading, inspection, packing"))

    # -- inventory items: eggs are inventory, so each grade is an item (Layer owns these masters)
    cat, _ = ItemCategory.objects.get_or_create(name="Table Eggs")
    pack_cat, _ = ItemCategory.objects.get_or_create(name="Packing Material")

    def make_item(code, desc, category, cost):
        found = Item.objects.filter(item_code=code).first()
        return found or Item.objects.create(item_code=code, description=desc, category=category,
                                            valuation_method="Weighted Average",
                                            standard_cost_per_unit=Decimal(str(cost)))

    ungraded = make_item("EGG-UNG", "Table Egg - Ungraded", cat, 4)
    grade_items = {code: make_item(f"EGG-{code}", f"Table Egg - {name}", cat, 4) for code, name, _lo, _hi in EGG_GRADES}
    tray_pad = make_item("PK-TRAY", "Egg Tray Pad (30)", pack_cat, 6)

    # -- masters
    for name, start, order in (("Morning", "06:30", 1), ("Evening", "16:30", 2)):
        h, mi = start.split(":")
        from datetime import time
        LayerCollectionRound.objects.get_or_create(name=name, defaults=dict(
            start_time=time(int(h), int(mi)), sort_order=order, created_by=admin, modified_by=admin))
    grades = {}
    for i, (code, name, lo, hi) in enumerate(EGG_GRADES, start=1):
        grades[code], _ = LayerEggGrade.objects.get_or_create(code=code, defaults=dict(
            name=name, min_weight_g=lo, max_weight_g=hi, item=grade_items[code], sort_order=i,
            created_by=admin, modified_by=admin))
    for name, eggs in (("Tray", 30), ("Carton", 180), ("Crate", 360)):
        LayerPackUnit.objects.get_or_create(name=name, defaults=dict(
            eggs_per_unit=eggs, created_by=admin, modified_by=admin))
    from layer.models import LayerStockSettings
    cfg = LayerStockSettings.get_solo()
    cfg.ungraded_egg_item, cfg.egg_account, cfg.packing_account = ungraded, egg_acct, pack_acct
    cfg.save()
    say("Collection rounds: Morning 06:30, Evening 16:30")
    say("Egg grades by weight: S under 46 g, M 46-53 g, L 53-60 g, XL 60 g and above - each is its own inventory item")
    say("Pack units: Tray 30 eggs, Carton 180, Crate 360")
    say(f"Stock settings: ungraded item {ungraded.item_code}, egg account {egg_acct.code} {egg_acct.description}, "
        f"packing account {pack_acct.code}; inspection limit {cfg.max_defect_pct}% defects")

    # -- production standard for the laying breed
    breed = flock.breed
    if not LayerProductionStandard.objects.filter(breed=breed).exists():
        std = LayerProductionStandard.objects.create(
            breed=breed, name="Lohmann Brown guide (illustrative)", effective_from=date(2025, 1, 1),
            created_by=admin, modified_by=admin)
        weekly = _interpolate(LAYING_ANCHORS)
        LayerProductionStandardLine.objects.bulk_create([
            LayerProductionStandardLine(standard=std, age_weeks=w, hen_day_pct=v[0], hen_housed_eggs=v[1],
                                        egg_weight_g=v[2]) for w, v in sorted(weekly.items())])
        std.status = "active"
        std.activated_at = timezone.now()
        std.save()
        say(f"Standard {std} activated: weeks {min(weekly)}-{max(weekly)} with hen-day, eggs per hen housed and egg weight")

    # -- packing material stock in the egg store
    receive = StockReceive.objects.create(date=date(2026, 9, 10), chart_of_account=egg_acct, created_by=admin)
    StockReceiveItem.objects.create(receive=receive, item=tray_pad, quantity=Decimal("2000"),
                                    rate=tray_pad.standard_cost_per_unit, location_type="warehouse",
                                    warehouse=store, remarks="Layer demo: packing material")
    say(f"Packing material received into {store.name}: 2,000 egg tray pads")

    def post(doc):
        workflow.transition(doc, "submit", admin)
        return workflow.transition(doc, "post", admin)

    rounds = list(LayerCollectionRound.objects.filter(is_active=True).order_by("sort_order"))
    start = date(2026, 11, 11)
    laid_total = used_total = 0
    for i in range(14):
        day = start + timedelta(days=i)
        # the daily record carries the population and takes the day's losses off the shed
        post(LayerDailyRecord.objects.create(
            date=day, flock=flock, shed=shed, mortality=1 + (i % 2), culls=1 if i in (3, 9) else 0,
            water_litres=Decimal("1480") + i * 6, temp_min_c=Decimal("22.0"), temp_max_c=Decimal("28.5"),
            humidity_pct=Decimal("61"), lighting_hours=Decimal("16"), supervisor=m["supervisor"],
            created_by=admin, modified_by=admin))
        avg = (Decimal(flock.ledger.filter(shed=shed, date__lt=day).aggregate(t=Sum("quantity"))["t"] or 0)
               + Decimal(flock.ledger.filter(shed=shed, date__lte=day).aggregate(t=Sum("quantity"))["t"] or 0)) / 2
        day_eggs = int(avg * Decimal(str(HEN_DAY_TARGET[i])) / 100)
        gradeable_day = 0
        for r_index, rnd in enumerate(rounds):
            n = int(day_eggs * (Decimal("0.6") if r_index == 0 else Decimal("0.4"))) if r_index < 2 else 0
            counts = {k: int(Decimal(n) * Decimal(str(v)) / 100) for k, v in CLASS_SHARE.items()}
            counts["good"] = n - sum(counts.values())
            coll = post(LayerEggCollection.objects.create(
                date=day, flock=flock, shed=shed, round=rnd, supervisor=m["supervisor"],
                created_by=admin, modified_by=admin, **counts))
            gradeable_day += coll.gradeable
            laid_total += coll.total
        # grade the day's eggs: every egg is accounted for, the remainder falling to grade L
        wastage = int(gradeable_day * 0.005)
        pool = gradeable_day - wastage
        split = {c: int(pool * p / 100) for c, p in GRADE_SHARE}
        split["L"] = pool - sum(split.values())
        grading = LayerEggGrading.objects.create(date=day, farm=farm, ungraded_used=gradeable_day,
                                                 wastage=wastage, created_by=admin, modified_by=admin)
        LayerEggGradingLine.objects.bulk_create([
            LayerEggGradingLine(grading=grading, grade=grades[c], quantity=q) for c, q in split.items() if q])
        grading.save()
        post(grading)
        used_total += gradeable_day
    say(f"14 days entered for {flock.name} in {shed.name}: a Daily Record, two collection rounds and one grading a day; "
        f"{laid_total:,} eggs laid, {used_total:,} sent for grading")

    for day, sample, cracked, dirty, blood, weak, weight in (
            (date(2026, 11, 12), 200, 3, 4, 1, 1, "61.2"), (date(2026, 11, 18), 200, 9, 6, 0, 3, "60.8"),
            (date(2026, 11, 23), 200, 2, 5, 0, 1, "61.0")):
        post(LayerEggInspection.objects.create(
            date=day, flock=flock, shed=shed, sample_size=sample, cracked=cracked, dirty=dirty,
            blood_spots=blood, weak_shell=weak, avg_egg_weight_g=Decimal(weight), created_by=admin, modified_by=admin))
    say("3 Egg Inspections posted: two pass and one (18-Nov, 9% defects) fails the 5% limit")

    tray, crate = LayerPackUnit.objects.get(name="Tray"), LayerPackUnit.objects.get(name="Crate")
    for day, grade, unit, packs, pads in ((date(2026, 11, 14), "L", tray, 40, 40), (date(2026, 11, 20), "M", tray, 25, 25),
                                          (date(2026, 11, 24), "L", crate, 3, None)):
        post(LayerEggPacking.objects.create(
            date=day, farm=farm, grade=grades[grade], pack_unit=unit, packs=packs,
            material_item=tray_pad if pads else None, material_qty=Decimal(pads) if pads else None,
            created_by=admin, modified_by=admin))
    say("3 Egg Packing documents posted (trays and a crate run), two of them issuing packing material")

    out(self.style.SUCCESS("\nPhase 3: where to look"))
    for line in (
        "Flock > Flock Master > F-2025-OB   Laying panel: eggs, hen-day vs standard, eggs per hen housed, wastage",
        "Egg Production > Egg Collection    28 posted rounds; open one for the class breakdown",
        "Egg Production > Egg Grading       14 gradings; open one to see graded + wasted = used, and the stock documents",
        "Egg Production > Egg Inspection    one failing sample",
        "Egg Production > Egg Packing       trays/crates packed, with packing material issued",
        "Reports > Egg Production (Hen-Day) and Daily Flock Reconciliation",
        "Reports > Egg Stock                grade-wise, store-wise, read straight from Inventory",
        "Master > Egg Grade / Pack Unit / Collection Round",
    ):
        say(line)


Command._laying = _laying



def _commercial(self, admin, m):
    """Phase 4: egg rates, egg sales, a return, a customer receipt and a spent-hen sale."""
    from account.services.bank_cash import bank_cash_accounts
    from layer.models import (LayerBirdSale, LayerCustomerReceipt, LayerEggRate, LayerEggSale, LayerEggSaleLine,
                              LayerEggSaleReturn, LayerEggSaleReturnLine)
    from sales.models import Customer

    out, say = self.stdout.write, self._say
    flock = LayerFlock.objects.filter(name=LAYING_FLOCK).first()
    grades = {g.code: g for g in LayerEggGrade.objects.filter(is_active=True)}
    if flock is None or not grades or not LayerEggGrading.objects.filter(status="posted").exists():
        return
    if LayerEggSale.objects.exists():
        out(self.style.WARNING("Egg sales already exist - nothing to add for Phase 4."))
        return
    customer = (Customer.objects.filter(name__icontains="sample").first()
                or Customer.objects.order_by("id").first())
    bank = bank_cash_accounts().filter(description__icontains="bank").first() or bank_cash_accounts().first()
    farm = flock.farm
    shed = farm.sheds.filter(name="Layer House 1").first()
    if customer is None or bank is None or shed is None:
        out(self.style.WARNING("Needs an existing customer, a cash/bank account and Layer House 1 - skipping Phase 4."))
        return

    def post(doc):
        workflow.transition(doc, "submit", admin)
        return workflow.transition(doc, "post", admin)

    out(self.style.MIGRATE_HEADING("9. Commercial (Phase 4): rates, egg sales, return, receipt, spent hens"))
    for code, rate in (("S", "3.20"), ("M", "5.10"), ("L", "5.80"), ("XL", "6.40")):
        if code in grades:
            LayerEggRate.objects.get_or_create(grade=grades[code], customer=None, effective_from=date(2026, 11, 1),
                                               defaults=dict(rate_per_egg=Decimal(rate), created_by=admin,
                                                             modified_by=admin))
    if "L" in grades:
        LayerEggRate.objects.get_or_create(grade=grades["L"], customer=customer, effective_from=date(2026, 11, 10),
                                           defaults=dict(rate_per_egg=Decimal("5.60"), created_by=admin,
                                                         modified_by=admin))
    say("Egg rates from 1-Nov: S 3.20, M 5.10, L 5.80, XL 6.40 per egg; "
        f"{customer.name} has its own L rate of 5.60 from 10-Nov")

    sales = []
    for day, qty in ((date(2026, 11, 16), {"L": 3000, "M": 2000}),
                     (date(2026, 11, 20), {"M": 2500, "L": 3000, "S": 800}),
                     (date(2026, 11, 24), {"L": 2000})):
        sale = LayerEggSale.objects.create(date=day, farm=farm, customer=customer, vehicle="UP 32 AT 4471",
                                           driver="Ramesh", created_by=admin, modified_by=admin)
        for code, n in qty.items():
            if code in grades:
                LayerEggSaleLine.objects.create(sale=sale, grade=grades[code], quantity=n,
                                                rate=LayerEggRate.rate_for(grades[code], customer, day))
        sale.recalculate()
        sale.save()
        try:
            sales.append(post(sale))
        except Exception as exc:                                  # not enough graded stock on that day
            out(self.style.WARNING(f"  {sale.sale_no} left as submitted: {exc}"))
    posted = [x for x in sales if x.status == "posted"]
    say(f"{len(posted)} Egg Sales posted to {customer.name}: "
        + ", ".join(f"{x.sale_no} {x.total_eggs:,} eggs = {x.total_amount:,.2f}" for x in posted))

    if posted and "L" in grades:
        ret = LayerEggSaleReturn.objects.create(date=date(2026, 11, 22), sale=posted[0], reason="Cracked in transit",
                                                created_by=admin, modified_by=admin)
        LayerEggSaleReturnLine.objects.create(sale_return=ret, grade=grades["L"], quantity=200)
        ret.recalculate()
        ret.save()
        post(ret)
        say(f"Egg Sale Return {ret.return_no}: 200 grade L back against {posted[0].sale_no}, credit {ret.total_amount:,.2f}")

    receipt = post(LayerCustomerReceipt.objects.create(
        date=date(2026, 11, 23), farm=farm, customer=customer, amount=Decimal("50000"), mode="Bank Transfer",
        account=bank, reference="UTR-DEMO-0001", created_by=admin, modified_by=admin))
    say(f"Customer Receipt {receipt.receipt_no}: 50,000.00 by bank transfer into {bank.description}")

    hens = post(LayerBirdSale.objects.create(
        date=date(2026, 11, 24), flock=flock, shed=shed, customer=customer, birds=150, weight_kg=Decimal("255"),
        rate_basis="bird", rate=Decimal("95"), vehicle="UP 32 AT 4471", created_by=admin, modified_by=admin))
    say(f"Spent Hen Sale {hens.sale_no}: 150 birds at 95.00 = {hens.amount:,.2f}; live birds now {flock.live_birds():,}")
    say("Ledger posting is left OFF (Layer > Access & Workflow Settings > Ledger posting) so nothing reaches the books until you choose")

    out(self.style.SUCCESS("\nPhase 4: where to look"))
    for line in (
        "Master > Egg Rate                  general rates plus one customer rate",
        "Sales > Egg Sale                   open one: lines, rates, the stock issue it created, any returns",
        "Sales > Egg Sale Return / Customer Receipt / Spent Hen Sale",
        "Reports > Layer Sales Register     sales net of returns",
        "Reports > Layer Customer Outstanding   sales + spent hens - returns - receipts",
        "Reports > Egg Stock                graded stock now lower by what was sold",
    ):
        say(line)


Command._commercial = _commercial



def _costing(self, admin, m):
    """Phase 5: expense categories and direct expenses, so the cost ledger, cost per egg
    and profit have all four heads (chicks, feed, medicine, other) to show."""
    from layer.models import LayerExpenseCategory, LayerFlockExpense
    from layer.services import costing

    out, say = self.stdout.write, self._say
    laying = LayerFlock.objects.filter(name=LAYING_FLOCK).first()
    rearing = LayerFlock.objects.filter(name=DEMO_FLOCK).first()
    if laying is None:
        return
    has_feed = LayerFeedConsumption.objects.filter(flock=laying).exists()
    has_expenses = LayerFlockExpense.objects.exists()
    if has_feed and has_expenses:
        out(self.style.WARNING("Feed for the laying flock and flock expenses already exist - nothing to add for Phase 5."))
        return
    out(self.style.MIGRATE_HEADING("10. Costing (Phase 5): laying-flock feed, expense categories and direct expenses"))

    def post(doc):
        workflow.transition(doc, "submit", admin)
        return workflow.transition(doc, "post", admin)

    if not has_feed:
        from inventory.models import Item, ItemCategory, StockReceive, StockReceiveItem
        shed = laying.farm.sheds.filter(name="Layer House 1").first()
        store = laying.farm.feed_store
        cfg = LayerStockSettings.get_solo()
        if shed is not None and store is not None and cfg.feed_account_id:
            cat = ItemCategory.objects.filter(name__icontains="feed").first() or ItemCategory.objects.get_or_create(
                name="Layer Feed")[0]
            mash = Item.objects.filter(item_code="LAYER-MASH").first() or Item.objects.create(
                item_code="LAYER-MASH", description="Layer Mash (laying hens)", category=cat,
                valuation_method="Weighted Average", standard_cost_per_unit=Decimal("36"))
            receive = StockReceive.objects.create(date=date(2026, 11, 1), chart_of_account=cfg.feed_account,
                                                  created_by=admin)
            StockReceiveItem.objects.create(receive=receive, item=mash, quantity=Decimal("14000"),
                                            rate=Decimal("36"), location_type="warehouse", warehouse=store,
                                            remarks="Layer demo: layer mash received")
            kg_total = Decimal("0")
            for i in range(14):
                day = date(2026, 11, 11) + timedelta(days=i)
                birds = Decimal(laying.ledger.filter(shed=shed, date__lte=day).aggregate(t=Sum("quantity"))["t"] or 0)
                kg = (birds * Decimal("0.112")).quantize(Decimal("1"))
                post(LayerFeedConsumption.objects.create(
                    date=day, flock=laying, shed=shed, item=mash, quantity_kg=kg, created_by=admin, modified_by=admin))
                kg_total += kg
            say(f"Layer Mash: 14,000 kg received into {store.name} at 36.00; {laying.name} fed daily for 14 days "
                f"({kg_total:,} kg, about 112 g a bird)")
        else:
            out(self.style.WARNING("Needs Layer House 1, a feed store and the feed account - skipped laying-flock feed."))
    if has_expenses:
        return
    cats = {}
    for name in ("Labour", "Electricity", "Litter", "Transport", "Repairs & maintenance"):
        cats[name], _ = LayerExpenseCategory.objects.get_or_create(
            name=name, defaults=dict(created_by=admin, modified_by=admin))
    say("Expense categories: " + ", ".join(cats))

    entries = [
        (laying, "Labour", date(2026, 11, 14), "18000", "Attendants - week 46"),
        (laying, "Labour", date(2026, 11, 21), "18000", "Attendants - week 47"),
        (laying, "Electricity", date(2026, 11, 20), "6400", "UPPCL bill Oct-Nov"),
        (laying, "Transport", date(2026, 11, 23), "2500", "Egg crates to market"),
        (laying, "Repairs & maintenance", date(2026, 11, 18), "3800", "Cage latch and water line repair"),
    ]
    if rearing is not None:
        entries += [(rearing, "Litter", date(2026, 11, 10), "3200", "Rice husk, 40 bags"),
                    (rearing, "Labour", date(2026, 11, 15), "9000", "Brooder attendant - November")]
    for flock, cat, day, amount, payee in entries:
        post(LayerFlockExpense.objects.create(date=day, flock=flock, category=cats[cat], amount=Decimal(amount),
                                              payee=payee, created_by=admin, modified_by=admin))
    say(f"{len(entries)} Flock Expenses posted across the two flocks")
    for flock in (laying, rearing):
        if flock is None:
            continue
        r = costing.summary(flock)
        k = r["by_kind"]
        say(f"{flock.name}: cost {r['cost']:,.2f} (chicks {k['Chicks']:,.2f}, feed {k['Feed']:,.2f}, "
            f"medicine {k['Medicine']:,.2f}, other {k['Other']:,.2f}); revenue {r['revenue']:,.2f}; "
            f"cost per egg {r['cost_per_egg'] if r['cost_per_egg'] is not None else '-'}")

    out(self.style.SUCCESS("\nPhase 5: where to look"))
    for line in (
        "Flock > Flock Master > F-2025-OB   Costing and profit panel: cost by head, cost per egg and dozen, revenue, profit",
        "Flock > Flock Expense              labour, electricity, litter, transport, repairs",
        "Reports > Flock Cost Ledger        pick a flock: every cost with a running total",
        "Reports > Flock Cost & Profitability   one line per flock; egg revenue is an allocation",
        "Reports > Weekly Cost per Egg      pick F-2025-OB: eggs, feed and cost per egg by week",
    ):
        say(line)


Command._costing = _costing



def _extras(self, admin, m):
    """Movements and counts, sales orders with tax and freight, budgets, feed schedule, equipment."""
    from inventory.models import Item, warehouse_item_stock
    from layer.models import (LayerBirdTransfer, LayerEggRate, LayerEggSale, LayerEggSaleLine, LayerEquipment,
                              LayerFeedSchedule, LayerFlockBudget, LayerSalesOrder, LayerSalesOrderLine,
                              LayerStockVerification, LayerStockVerificationLine)
    from sales.models import Customer

    out, say = self.stdout.write, self._say
    laying = LayerFlock.objects.filter(name=LAYING_FLOCK).first()
    rearing = LayerFlock.objects.filter(name=DEMO_FLOCK).first()
    if laying is None or rearing is None:
        return
    if LayerFlockBudget.objects.exists() or LayerBirdTransfer.objects.exists():
        out(self.style.WARNING("Transfers, budgets and schedules already exist - nothing to add."))
        return
    farm = laying.farm

    def post(doc):
        workflow.transition(doc, "submit", admin)
        return workflow.transition(doc, "post", admin)

    out(self.style.MIGRATE_HEADING("11. Movements, orders, budgets, feed schedule and equipment"))

    # -- bird transfer: ease the brooder by moving part of the young flock to the grower shed
    brooder, grower = farm.sheds.filter(name="Brooder 1").first(), farm.sheds.filter(name="Grower 1").first()
    if brooder and grower:
        t = post(LayerBirdTransfer.objects.create(
            date=date(2026, 11, 24), flock=rearing, from_shed=brooder, to_shed=grower, quantity=3000,
            reason="Moved to the grower shed to relieve the brooder", created_by=admin, modified_by=admin))
        say(f"Bird Transfer {t.transfer_no}: 3,000 birds of {rearing.name} from {brooder.name} to {grower.name}; "
            f"the flock still has {rearing.live_birds():,} birds")

    # -- physical stock count of the egg store and the layer mash
    grades = {g.code: g for g in LayerEggGrade.objects.filter(is_active=True)}
    store, feed_store = farm.egg_store, farm.feed_store
    day = date(2026, 11, 25)
    counts = {}
    if store and "L" in grades:
        counts[grades["L"].item] = warehouse_item_stock(grades["L"].item_id, store.pk, as_of_date=day) - Decimal("40")
    mash = Item.objects.filter(item_code="LAYER-MASH").first()
    if mash and feed_store:
        counts[mash] = warehouse_item_stock(mash.pk, feed_store.pk, as_of_date=day) - Decimal("25")
    if counts:
        v = LayerStockVerification.objects.create(date=day, farm=farm, created_by=admin, modified_by=admin)
        for item, qty in counts.items():
            LayerStockVerificationLine.objects.create(verification=v, item=item, counted_qty=qty)
        v = post(v)
        say(f"Stock Verification {v.verification_no}: egg store and feed store counted; net difference "
            f"{v.difference_total:+,.3f} written off (40 grade-L eggs and 25 kg of mash short)")
    say("Egg Transfer: not entered - both demo farms share one egg store, so there is nothing to move "
        "(the screen refuses it with that message)")

    # -- a sales order, part supplied by a sale that carries tax and billed freight
    customer = Customer.objects.filter(name__icontains="sample").first() or Customer.objects.order_by("id").first()
    if customer is not None and {"M", "L"} <= set(grades):
        order = LayerSalesOrder.objects.create(
            date=date(2026, 11, 22), farm=farm, customer=customer, delivery_date=date(2026, 11, 27),
            created_by=admin, modified_by=admin)
        for code, qty in (("M", 3000), ("L", 2000)):
            LayerSalesOrderLine.objects.create(order=order, grade=grades[code], quantity=qty,
                                               rate=LayerEggRate.rate_for(grades[code], customer, date(2026, 11, 22)))
        order.recalculate()
        order.save()
        order = post(order)
        sale = LayerEggSale.objects.create(
            date=date(2026, 11, 25), farm=farm, customer=customer, order=order, vehicle="UP 32 AT 4471",
            driver="Ramesh", freight_type="include_in_bill", freight_amount=Decimal("600"),
            created_by=admin, modified_by=admin)
        for code, qty in (("M", 2000), ("L", 1000)):
            LayerEggSaleLine.objects.create(sale=sale, grade=grades[code], quantity=qty, tax_percent=Decimal("5"),
                                            rate=LayerEggRate.rate_for(grades[code], customer, date(2026, 11, 25)))
        sale.recalculate()
        sale.save()
        sale = post(sale)
        left = {r["grade"].code: r["balance"] for r in order.balance_rows()}
        say(f"Sales Order {order.order_no}: {order.total_eggs:,} eggs for {customer.name}; Egg Sale {sale.sale_no} "
            f"supplied {sale.total_eggs:,} with 5% tax and 600 freight billed (total {sale.total_amount:,.2f}); "
            f"still to supply: {left}")
        say(f"Open the sale and use Delivery challan to print {sale.sale_no}'s challan")

    # -- budgets
    LayerFlockBudget.objects.create(flock=laying, chicks=Decimal("0"), feed=Decimal("1000000"), medicine=Decimal("20000"),
                                    other=Decimal("150000"), eggs=150000, revenue=Decimal("1100000"),
                                    remarks="Illustrative budget for the demo window", created_by=admin, modified_by=admin)
    LayerFlockBudget.objects.create(flock=rearing, chicks=Decimal("600000"), feed=Decimal("700000"),
                                    medicine=Decimal("15000"), other=Decimal("30000"), eggs=0, revenue=Decimal("0"),
                                    remarks="Rearing budget", created_by=admin, modified_by=admin)
    say("Flock Budgets entered for both flocks: Reports > Budget vs Actual")

    # -- feed schedule (rearing flock is deliberately on pre-starter throughout, so the plan report has something to say)
    feed_items = {i.item_code: i for i in Item.objects.filter(item_code__in=["ITM-0001", "ITM-0002", "ITM-0003", "LAYER-MASH"])}
    plan = [("Pre-starter", None, 0, 2, "ITM-0001", "25", "21.0", 2950), ("Starter", None, 3, 8, "ITM-0002", "55", "19.0", 2900),
            ("Grower", None, 9, 16, "ITM-0003", "85", "16.0", 2750), ("Layer", laying.breed, 17, 100, "LAYER-MASH", "112", "17.5", 2750)]
    made = 0
    for name, breed, frm, to, code, grams, protein, kcal in plan:
        if code in feed_items:
            LayerFeedSchedule.objects.create(name=name, breed=breed, from_week=frm, to_week=to, item=feed_items[code],
                                             grams_per_bird_day=Decimal(grams), protein_pct=Decimal(protein),
                                             energy_kcal=kcal, created_by=admin, modified_by=admin)
            made += 1
    say(f"Feed Schedule: {made} lines by age (pre-starter, starter, grower, layer): Reports > Feed Plan vs Actual")

    # -- equipment register
    ll1, bro = farm.sheds.filter(name="Layer House 1").first(), farm.sheds.filter(name="Brooder 1").first()
    for name, kind, shed, serial, installed, status in (
            ("Tunnel fan 1", "fan", ll1, "TF-100", date(2025, 6, 10), "working"),
            ("Tunnel fan 2", "fan", ll1, "TF-101", date(2025, 6, 10), "needs_repair"),
            ("Egg belt line A", "egg_belt", ll1, "EB-A", date(2025, 6, 12), "working"),
            ("Nipple drinker line", "drinker", bro, "", date(2026, 7, 1), "working"),
            ("Generator 62 kVA", "generator", None, "GEN-62-9981", date(2024, 11, 3), "working")):
        LayerEquipment.objects.create(name=name, equipment_type=kind, farm=farm, shed=shed, serial_no=serial,
                                      installed_on=installed, status=status, created_by=admin, modified_by=admin)
    say("Equipment register: 5 items on Sunrise Layer Farm, one fan needing repair")

    out(self.style.SUCCESS("\nWhere to look"))
    for line in (
        "Flock > Bird Transfer / Sales > Sales Order / Egg Production > Stock Verification",
        "Flock > Flock Master > F-2026-01   the two sheds' counts changed, the flock total did not",
        "Sales > Sales Order                 ordered, supplied and still to supply, and a button to make the sale",
        "Master > Flock Budget / Feed Schedule / Equipment",
        "Reports > Budget vs Actual, Feed Plan vs Actual; every report and document has a PDF button",
    ):
        say(line)


Command._extras = _extras


def _farm_details(self, admin, m):
    """The Farm Master's own details (place, type, people, infrastructure) for the two demo farms.

    Fills only what is still blank, so it is safe to run on data entered by an earlier version of this
    command and never overwrites something a person has since typed."""
    from decimal import Decimal

    from hr.models import Employee

    out = self.stdout.write
    people = list(Employee.objects.order_by("id")[:2])
    manager = next((e for e in people if e != m["supervisor"]), m["supervisor"])
    details = {
        "Sunrise Layer Farm": dict(
            farm_type="own", category="mixed", state="Uttar Pradesh", district="Ambedkar Nagar", manager=manager,
            total_area_acres=Decimal("6.50"), water_source="borewell", biosecurity_class="high",
            electricity_details="Grid 63 kVA + 62 kVA generator",
            remarks="Rearing and laying houses on one site; gate disinfection and a footbath at every shed."),
        "Green Valley Layer Farm": dict(
            farm_type="leased", category="laying", state="Uttar Pradesh", district="Gorakhpur", manager=manager,
            total_area_acres=Decimal("4.00"), water_source="municipal", biosecurity_class="medium",
            electricity_details="Grid 40 kVA", latitude=26.7606, longitude=83.3732,
            remarks="Leased for five years; renewal due in the lease document."),
    }
    changed = 0
    for name, values in details.items():
        farm = LayerFarm.objects.filter(name=name).first()
        if farm is None:
            continue
        never_filled = not farm.state and not farm.district        # the details were never entered
        blank = {}
        for k, v in values.items():
            if k in ("farm_type", "category", "biosecurity_class"):
                if never_filled:                                  # these always hold a default, so judge by the rest
                    blank[k] = v
            elif getattr(farm, k) in ("", None):
                blank[k] = v
        if blank:
            for k, v in blank.items():
                setattr(farm, k, v)
            farm.modified_by = admin
            farm.save()
            changed += 1
    if changed:
        self._say(f"Farm details filled in for {changed} demo farm(s): type, state and district, manager, area, "
                  "water, electricity, biosecurity, remarks")


Command._farm_details = _farm_details


def _shed_details(self, admin):
    """Feeders, drinkers and egg collection for the demo farms' sheds.

    A shed that has any of them already is left alone, so nothing a person typed is overwritten."""
    fittings = {
        "brooder": dict(feeder_type="pan", feeder_count=240, drinker_type="bell", drinker_count=160),
        "grower": dict(feeder_type="chain", feeder_count=6, drinker_type="nipple", drinker_count=1200),
        "layer": dict(feeder_type="chain", feeder_count=8, drinker_type="nipple", drinker_count=4000,
                      egg_collection_system="belt"),
    }
    changed = 0
    sheds = LayerShed.objects.filter(farm__name__in=("Sunrise Layer Farm", "Green Valley Layer Farm"),
                                     feeder_type="", drinker_type="", egg_collection_system="",
                                     feeder_count__isnull=True, drinker_count__isnull=True)
    for shed in sheds:
        values = fittings.get(shed.shed_type)
        if not values:
            continue
        for name, value in values.items():
            setattr(shed, name, value)
        shed.modified_by = admin
        shed.save()
        changed += 1
    if changed:
        self._say(f"Feeders, drinkers and egg collection filled in for {changed} demo shed(s)")


Command._shed_details = _shed_details


def _cross_farm(self, admin):
    """Part of the laying flock moved to the second farm, so one flock is seen on two farms.

    Nothing is added if any move between farms exists, or if the flock or the receiving shed is missing."""
    from layer.models import LayerBirdTransfer
    from layer.services import flock as flock_svc

    if any(t.crossing for t in LayerBirdTransfer.objects.select_related("from_shed", "to_shed")):
        return
    flock = LayerFlock.objects.filter(name=LAYING_FLOCK, status=LayerFlock.ACTIVE).first()
    target = LayerShed.objects.filter(farm__name="Green Valley Layer Farm", name="Layer House A").first()
    if flock is None or target is None or not target.farm.is_active:     # nothing is sent to an inactive farm
        return
    held = [a for a in flock_svc.flock_allocations(flock)
            if a["shed"].farm_id != target.farm_id and a["birds"] >= 1000]
    if not held or flock_svc.shed_birds(target.pk) + 600 > (target.capacity or 10 ** 9):
        return
    source = max(held, key=lambda a: a["birds"])["shed"]
    day = date(2026, 11, 26)
    if day > timezone.localdate():
        return
    self.stdout.write(self.style.MIGRATE_HEADING("12. Part of a flock moved to a second farm"))
    move = LayerBirdTransfer(date=day, flock=flock, from_shed=source, to_shed=target, quantity=600,
                             dead_in_transit=3, vehicle="UP 53 BT 2210", reason="Spare room at Gorakhpur",
                             created_by=admin, modified_by=admin)
    move.full_clean()
    move.save()
    workflow.transition(move, "submit", admin)
    move = workflow.transition(move, "post", admin)
    self._say(f"Bird Transfer {move.transfer_no}: 600 birds of {flock.name} from {source} to {target}; "
              f"3 died on the way. The flock is now on {flock.farm_label()}")


Command._cross_farm = _cross_farm


def _dispatch_and_mix(self, admin):
    """Two egg dispatches (one billed, with eggs returned and lost; one still waiting for its bill) and a move
    of birds into another flock left as a **draft**, so the demo flocks keep their figures until it is posted.

    Nothing is added if any dispatch or flock-to-flock move exists, or without egg stock and a customer."""
    from inventory.models import warehouse_item_stock
    from layer.forms import LayerEggDispatchForm, LayerEggSaleForm
    from layer.models import LayerBirdTransfer, LayerEggDispatch, LayerEggGrade
    from layer.services import flock as flock_svc
    from sales.models import Customer

    if LayerEggDispatch.objects.exists() or LayerBirdTransfer.objects.filter(to_flock__isnull=False).exists():
        return
    day = timezone.localdate()
    customer = Customer.objects.order_by("id").first()
    stocked = None
    for farm in LayerFarm.objects.filter(is_active=True, egg_store__isnull=False).order_by("id"):
        for grade in LayerEggGrade.objects.filter(is_active=True).select_related("item"):
            if warehouse_item_stock(grade.item_id, farm.egg_store_id) >= 300:
                stocked = stocked or (farm, grade)
    if customer is None or stocked is None:
        return
    farm, grade = stocked
    self.stdout.write(self.style.MIGRATE_HEADING("13. Egg dispatch, and birds moving between flocks"))

    def enter(form_class, data):
        form = form_class(data, user=admin)
        if not form.is_valid():
            return None
        doc = form.save(commit=False)
        doc.created_by = doc.modified_by = admin
        doc.full_clean()
        doc.save()
        form.save_related(doc)
        workflow.transition(doc, "submit", admin)
        return workflow.transition(doc, "post", admin)

    sent = []
    for eggs, vehicle in ((150, "UP 45 AB 1234"), (90, "UP 45 CD 5678")):
        try:
            with transaction.atomic():
                doc = enter(LayerEggDispatchForm, {"date": day, "farm": farm.pk, "customer": customer.pk,
                                                   f"qty_{grade.pk}": eggs, "vehicle": vehicle})
        except ValidationError as e:              # an egg-withdrawal hold today, for one
            self._say(f"Egg dispatch not entered: {' '.join(e.messages)}")
            return
        if doc is None:
            return
        sent.append(doc)
        self._say(f"Egg Dispatch {doc.dispatch_no}: {eggs} eggs of grade {grade.code} from {farm.name}")
    first = sent[0]
    bill = enter(LayerEggSaleForm, {"date": day, "farm": farm.pk, "customer": customer.pk, "dispatch": first.pk,
                                    f"qty_{grade.pk}": 140, f"rate_{grade.pk}": "5", f"back_{grade.pk}": 7,
                                    f"lost_{grade.pk}": 3})
    if bill is not None:
        self._say(f"Egg Sale {bill.sale_no} bills {first.dispatch_no}: 140 accepted, 7 returned to store, 3 lost. "
                  f"{sent[1].dispatch_no} is waiting for its bill")

    flocks = list(LayerFlock.objects.filter(status=LayerFlock.ACTIVE).order_by("id"))
    giving = next(((f, a) for f in flocks for a in flock_svc.flock_allocations(f)
                   if a["birds"] >= 200 and a["shed"].farm.is_active), None)
    other = next((f for f in flocks if giving and f.pk != giving[0].pk), None)
    if giving is None or other is None:
        return
    flock, held = giving
    move = LayerBirdTransfer(date=day, flock=flock, to_flock=other, from_shed=held["shed"], to_shed=held["shed"],
                             quantity=100, reason="Example only: mixing two flocks", created_by=admin,
                             modified_by=admin)
    move.full_clean()
    move.save()
    self._say(f"Bird Transfer {move.transfer_no} (draft, not posted): 100 birds of {flock.name} into {other.name}. "
              "Open it to see the mixing warning; posting it would move their cost too")


Command._dispatch_and_mix = _dispatch_and_mix
