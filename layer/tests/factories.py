"""Realistic layer-farm fixtures shared by the Layer tests."""
from datetime import date
from decimal import Decimal
from itertools import count

from django.contrib.auth.models import Group, User

from layer import workflow
from layer.models import (LayerBranch, LayerBreed, LayerChickReceipt, LayerFarm, LayerFlock,
                          LayerPlacement, LayerShed)
from purchase.models import Supplier

_n = count(1)


def superuser(name="boss"):
    return User.objects.create_superuser(name, f"{name}@example.com", "pw")


def plain_user(name="clerk", groups=()):
    u = User.objects.create_user(name, f"{name}@example.com", "pw")
    for g in groups:
        u.groups.add(g)
    return u


def phone_login(client, user):
    """Sign a test client in the way the phone does: a token, no session.  A request carrying one is served
    as the phone, so Mobile Access decides it (see user.services.phone_mode)."""
    from rest_framework_simplejwt.tokens import AccessToken

    client.logout()
    client.defaults["HTTP_AUTHORIZATION"] = "Bearer %s" % AccessToken.for_user(user)


def make_branch(name=None):
    """A Layer branch with a name no other call has used (branch names are unique)."""
    return LayerBranch.objects.create(name=name or f"Akbarpur Layer Branch {next(_n)}")


def make_world(capacity=5000, branch=None):
    """One farm, two sheds, a breed and a flock - 20,000-bird scale."""
    branch = branch or make_branch()
    farm = LayerFarm.objects.create(name=f"Sunrise Layer Farm {next(_n)}", branch=branch)
    shed_a = LayerShed.objects.create(farm=farm, name="Shed A", capacity=capacity, shed_type="brooder")
    shed_b = LayerShed.objects.create(farm=farm, name="Shed B", capacity=capacity, shed_type="brooder")
    breed = LayerBreed.objects.create(name=f"Hy-Line W-36 {next(_n)}", strain="W-36")
    flock = LayerFlock.objects.create(name=f"F-2026-{next(_n):02d}", farm=farm, breed=breed)
    supplier = Supplier.objects.create(name="Venkateswara Hatcheries")
    return dict(branch=branch, farm=farm, shed_a=shed_a, shed_b=shed_b, breed=breed,
                flock=flock, supplier=supplier)


def make_receipt(world, qty=10000, free=100, dead=50, rate="38.50", on=date(2026, 3, 1), **kw):
    return LayerChickReceipt.objects.create(
        date=on, flock=world["flock"], supplier=world["supplier"], qty_received=qty,
        free_qty=free, initial_mortality=dead, rate=rate, hatch_date=date(2026, 2, 28), **kw)


def make_placement(world, receipt, shed, qty, on=date(2026, 3, 2)):
    return LayerPlacement.objects.create(
        date=on, flock=world["flock"], kind="receipt", receipt=receipt, shed=shed, quantity=qty)


def post(doc, user):
    """Take a draft all the way to Posted as an admin would."""
    doc = workflow.transition(doc, "submit", user)
    return workflow.transition(doc, "post", user)


def make_stock_world(world, feed_kg=1000, rate="40", vaccine_units=50, **_):
    """Give the farm a feed store with stock, a feed item, a vaccine and a medicine,
    and point Layer's stock accounts at a real chart-of-account row."""
    from account.models import AccountType, ChartOfAccount, CompanyProfile
    from inventory.models import Item, ItemCategory, StockReceive, StockReceiveItem, Warehouse
    from layer.models import LayerStockSettings

    n = next(_n)
    atype = AccountType.objects.create(name=f"Layer test expense {n}", code=f"LT{n}",
                                       code_range_start=500000 + n * 1000,
                                       code_range_end=500999 + n * 1000, report="PL")
    account = ChartOfAccount.objects.create(company=CompanyProfile.get_solo(), code=f"5{n:05d}",
                                            description=f"Layer test account {n}", account_type=atype)
    store = Warehouse.objects.create(name=f"Layer Feed Store {n}")
    farm = world["farm"]
    farm.feed_store = store
    farm.save()
    feed_cat = ItemCategory.objects.create(name=f"Layer Feed {n}")
    med_cat = ItemCategory.objects.create(name=f"Layer Medicine {n}")
    feed = Item.objects.create(item_code=f"LF-{n}", description="Layer Grower Feed", category=feed_cat,
                               valuation_method="Weighted Average", standard_cost_per_unit=Decimal("40"))
    vaccine = Item.objects.create(item_code=f"LV-{n}", description="Lasota Vaccine", category=med_cat,
                                  valuation_method="Weighted Average", standard_cost_per_unit=Decimal("4"))
    medicine = Item.objects.create(item_code=f"LM-{n}", description="Respiratory Tonic", category=med_cat,
                                   valuation_method="Weighted Average", standard_cost_per_unit=Decimal("240"))
    receive = StockReceive.objects.create(date=date(2026, 1, 1), chart_of_account=account)
    # Decimals, not strings: the inventory line multiplies quantity by rate itself.
    for item, qty, r in ((feed, feed_kg, rate), (vaccine, vaccine_units, "4"), (medicine, 10, "240")):
        StockReceiveItem.objects.create(receive=receive, item=item, quantity=Decimal(str(qty)),
                                        rate=Decimal(str(r)),
                                        location_type="warehouse", warehouse=store)
    settings_row = LayerStockSettings.get_solo()
    settings_row.feed_account = settings_row.medicine_account = account
    settings_row.save()
    return dict(store=store, feed=feed, vaccine=vaccine, medicine=medicine, account=account)


def housed_world(**kw):
    """A world with 6,000 birds posted into Shed A on 2 March 2026, plus stock."""
    world = make_world(capacity=kw.pop("capacity", 8000))
    admin = superuser(f"boss{next(_n)}")
    receipt = post(make_receipt(world), admin)
    post(make_placement(world, receipt, world["shed_a"], 6000), admin)
    world.update(make_stock_world(world, **kw))
    world["admin"] = admin
    return world


def make_egg_world(world):
    """Add an egg store, the egg items and grades, rounds and pack units, and point the
    stock settings at them. Call after ``housed_world`` (it needs the stock account)."""
    from inventory.models import Item, ItemCategory, Warehouse
    from layer.models import (LayerCollectionRound, LayerEggGrade, LayerPackUnit,
                              LayerStockSettings)

    n = next(_n)
    egg_store = Warehouse.objects.create(name=f"Layer Egg Store {n}")
    farm = world["farm"]
    farm.egg_store = egg_store
    farm.save()
    cat = ItemCategory.objects.create(name=f"Table Eggs {n}")
    mk = lambda code, desc, cost=4: Item.objects.create(
        item_code=f"{code}-{n}", description=desc, category=cat, valuation_method="Weighted Average",
        standard_cost_per_unit=Decimal(str(cost)))
    ungraded = mk("EU", "Table Egg - Ungraded")
    grades = {}
    for i, (code, name, lo, hi) in enumerate((("S", "Small", 0, 46), ("M", "Medium", 46, 53), ("L", "Large", 53, None)),
                                             start=1):
        grades[code] = LayerEggGrade.objects.create(
            code=f"{code}{n}", name=name, min_weight_g=lo, max_weight_g=hi, item=mk(f"E{code}", f"Table Egg - {name}"),
            sort_order=i)
    pad = mk("PAD", "Egg Tray Pad", 6)
    from inventory.models import StockReceive, StockReceiveItem
    rec = StockReceive.objects.create(date=date(2026, 1, 1), chart_of_account=world["account"])
    StockReceiveItem.objects.create(receive=rec, item=pad, quantity=Decimal("500"), rate=Decimal("6"),
                                    location_type="warehouse", warehouse=egg_store)
    morning = LayerCollectionRound.objects.create(name=f"Morning {n}", sort_order=1)
    evening = LayerCollectionRound.objects.create(name=f"Evening {n}", sort_order=2)
    tray = LayerPackUnit.objects.create(name=f"Tray {n}", eggs_per_unit=30)
    crate = LayerPackUnit.objects.create(name=f"Crate {n}", eggs_per_unit=360)
    cfg = LayerStockSettings.get_solo()
    cfg.ungraded_egg_item, cfg.egg_account, cfg.packing_account = ungraded, world["account"], world["account"]
    cfg.save()
    world.update(egg_store=egg_store, ungraded=ungraded, grades=grades, pad=pad, morning=morning,
                 evening=evening, tray=tray, crate=crate)
    return world


def egg_world(**kw):
    """Housed flock (6,000 birds from 2 March 2026) with the full egg setup."""
    return make_egg_world(housed_world(**kw))


# --------------------------------------------------------------------------
# Phase 4: commercial
# --------------------------------------------------------------------------
def make_customer(name=None):
    from sales.models import Customer
    n = next(_n)
    return Customer.objects.create(name=name or f"Egg Trader {n}", address="Market Road", mobile=f"98{n:08d}")


def make_chart():
    """Generate the poultry chart of accounts (it carries Accounts Receivable, Sales and
    Sales Returns by system role) and a financial year that covers the test dates."""
    import datetime
    from account.coa_seed import seed_coa_templates
    from account.models import CoATemplate, CompanyProfile, FinancialYear
    from account.services import CoAGeneratorService
    seed_coa_templates()
    company = CompanyProfile.get_solo()
    FinancialYear.objects.get_or_create(
        start_date=datetime.date(2026, 4, 1), end_date=datetime.date(2027, 3, 31), defaults={"is_active": True})
    CoAGeneratorService(company, CoATemplate.objects.get(industry="Poultry"), user=superuser(f"coa{next(_n)}"),
                        options=None).generate()
    return company


def sales_world(**kw):
    """An egg world with 3,100 gradeable eggs collected and graded into S 300 / M 1,500 /
    L 1,300, a customer, and general rates of 3 / 5 / 6 per egg."""
    from layer.models import (LayerDailyRecord, LayerEggCollection, LayerEggGrading, LayerEggGradingLine,
                              LayerEggRate)
    w = egg_world(**kw)
    admin = w["admin"]
    d = date(2026, 3, 10)
    post(LayerDailyRecord.objects.create(date=d, flock=w["flock"], shed=w["shed_a"], mortality=0, culls=0), admin)
    post(LayerEggCollection.objects.create(date=d, flock=w["flock"], shed=w["shed_a"], round=w["morning"],
                                           good=3000, dirty=100), admin)
    g = LayerEggGrading.objects.create(date=d, farm=w["farm"], ungraded_used=3100)
    for code, qty in (("S", 300), ("M", 1500), ("L", 1300)):
        LayerEggGradingLine.objects.create(grading=g, grade=w["grades"][code], quantity=qty)
    post(g, admin)
    for code, rate in (("S", "3"), ("M", "5"), ("L", "6")):
        LayerEggRate.objects.create(grade=w["grades"][code], effective_from=date(2026, 1, 1),
                                    rate_per_egg=Decimal(rate))
    w["customer"] = make_customer()
    return w
