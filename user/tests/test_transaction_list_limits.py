"""Every transaction list and report, against one record of each kind.

Site B gets a record of every kind that can belong to a place, each text box on
it holding a tag found nowhere else: ZqF.. for one filed on B's farm, ZqW.. for
one in B's store, ZqB.. for one under B's branch alone.  A tag on a page shown
to someone limited to site A means that page lists another site's record.

A new kind of record belongs in SEEDS, and a new list belongs in PAGES.
"""
import datetime
import re

from django.apps import apps
from django.core.cache import cache
from django.db import models
from django.urls import reverse
from django.utils import timezone

from user.models import GroupAccessProfile
from user.services.record_reach import reach, records_in_reach
from user.tests.test_record_reach import ReachTestCase

KIND = {"broiler.BroilerFarm": "farm", "broiler.BroilerBatch": "batch",
        "broiler.Branch": "branch", "inventory.Warehouse": "store"}

#: model that is seeded -> children made under it (the child may hold the place)
SEEDS = {
    "broiler.DailyEntry": [], "broiler.MedicineVaccineEntry": [],
    "broiler.BirdSale": [], "broiler.BirdSaleReceipt": [],
    "broiler.BroilerDisease": [], "broiler.GrowingChargeScheme": [],
    "broiler.GrowingChargeSettlement": [], "broiler.FarmLocationCapture": [],
    "broiler.FarmerFarmSetupRequest": [], "broiler.BatchOtherEntry": [],
    "broiler.FarmRoute": ["broiler.FarmRouteStop"],
    "broiler.FarmerGCPayment": ["broiler.FarmerGCPaymentLine"],
    "hatchery.EggPurchase": ["hatchery.EggPurchaseItem"], "hatchery.EggGrading": [],
    "hatchery.DeliveryChallan": ["hatchery.DeliveryChallanItem"],
    "hatchery.ChickSale": ["hatchery.ChickSaleItem"], "hatchery.ChickSaleReceipt": [],
    "inventory.StockTransfer": [], "inventory.MedicineTransfer": [],
    "inventory.InventoryAdjustment": ["inventory.InventoryAdjustmentItem"],
    "inventory.StockIssue": ["inventory.StockIssueItem"],
    "inventory.StockReceive": ["inventory.StockReceiveItem"],
    "hr.EmployeePayment": ["hr.EmployeePaymentLine"], "hr.EmployeeAdvance": [],
    "sales.SalesInvoice": ["sales.SalesInvoiceItem"], "sales.SalesReceipt": [],
    "sales.CustomerDebitNote": [], "sales.CustomerCreditNote": [],
    "purchase.GeneralPurchase": ["purchase.GeneralPurchaseItem"],
    "purchase.ChicksPurchase": ["purchase.ChicksPurchaseItem"],
    "purchase.SupplierPayment": ["purchase.SupplierPaymentLine"],
    "purchase.DebitNote": [], "purchase.CreditNote": [],
    "account.PettyExpense": [], "account.Voucher": ["account.VoucherLine"],
}


class Seeder:
    def __init__(self, site):
        self.site = site          # {"farm": obj, "batch": obj, "branch": obj, "store": obj}
        self.shared = {}
        self.serial = 0

    def build(self, model, tag, variant, parent=None, depth=0):
        values = {}
        for field in model._meta.concrete_fields:
            if field.primary_key:
                continue
            if field.is_relation:
                target = field.related_model
                label = target._meta.label
                if label in KIND:
                    kind = KIND[label]
                    fits = {"F": ("farm", "batch", "branch"), "W": ("store",),
                            "B": ("branch",)}[variant]
                    if kind in fits:
                        values[field.name] = self.site["B"][kind]
                    elif not field.null:
                        values[field.name] = self.site["A"][kind]
                elif parent is not None and isinstance(parent, target):
                    values[field.name] = parent
                elif not field.null or label in ("sales.Customer", "purchase.Supplier",
                                                 "broiler.Farmer", "hr.Employee"):
                    values[field.name] = self.related(target, depth)
                continue
            if isinstance(field, (models.DateTimeField,)):
                values[field.name] = timezone.now()
            elif isinstance(field, models.DateField):
                values[field.name] = datetime.date.today()
            elif isinstance(field, models.TimeField):
                values[field.name] = datetime.time(9, 0)
            elif field.choices:
                options = [c[0] for c in field.flatchoices]
                wanted = {"F": "farm", "W": "warehouse", "B": "warehouse"}[variant]
                if "location_type" in field.name:
                    values[field.name] = wanted if wanted in options else options[0]
                elif not field.has_default():
                    values[field.name] = options[0]
            elif isinstance(field, models.BooleanField):
                if not field.has_default():
                    values[field.name] = False
            elif isinstance(field, (models.FileField, models.JSONField)):
                continue
            elif isinstance(field, (models.CharField, models.TextField)):
                limit = field.max_length or 200
                if field.unique:
                    self.serial += 1
                    values[field.name] = ("%s%d" % (tag, self.serial))[:limit]
                elif limit >= len(tag):
                    values[field.name] = tag
            elif isinstance(field, (models.IntegerField, models.DecimalField,
                                    models.FloatField)):
                if not field.has_default() or field.default in (0, 0.0):
                    values[field.name] = 1
        obj = model(**values)
        model._default_manager.bulk_create([obj])
        return obj

    def related(self, model, depth):
        """A record something requires, shared by everything that needs one."""
        label = model._meta.label
        if label not in self.shared:
            found = model._default_manager.first()
            if found is None:
                if depth > 4:
                    raise ValueError("too deep at %s" % label)
                found = self.build(model, "Shared", "W", depth=depth + 1)
            self.shared[label] = found
        return self.shared[label]

    def seed(self):
        tags = {}
        number = 0
        for label, children in SEEDS.items():
            model = apps.get_model(label)
            kinds = set()
            for each in [model] + [apps.get_model(c) for c in children]:
                for field in each._meta.concrete_fields:
                    if field.is_relation and field.related_model._meta.label in KIND:
                        kinds.add(KIND[field.related_model._meta.label])
            variants = []
            if kinds & {"farm", "batch"}:
                variants.append("F")
            if "store" in kinds:
                variants.append("W")
            if kinds == {"branch"}:
                variants.append("B")
            for variant in variants:
                number += 1
                tag = "Zq%s%02d" % (variant, number)
                head = self.build(model, tag, variant)
                for child in children:
                    self.build(apps.get_model(child), tag, variant, parent=head)
                tags[tag] = label
        return tags


PAGES = """
api_petty_expense_rows api_voucher_list bird_sale_receipt_api_list broiler_batch_report
broiler_disease_list change_request_api_list chick_sale_api_list
chick_sale_receipt_api_list chicks_purchase_api_list credit_note_api_list
customer_credit_note_api_list customer_debit_note_api_list customer_receipt_report
debit_note_api_list delivery_challan_api_list delivery_challan_report
egg_grading_api_list egg_purchase_api_list employee_advance_api_list
employee_payment_api_list farmer_farm_setup_request_api gc_realization_report
general_purchase_api_list growing_charge_list inventory_adjustment_report
inventory_issued_report inventory_received_report medicine_entry_api_list
purchase_report route_history stock_transfer_report
transfer_charge_stock_transfer_lookup tray_set_add
""".split()

#: Pages of that list on which nothing seeded here appears for anybody, so the
#: check below cannot tell whether they are narrowed.  Keep it empty if it can.
NOTHING_TO_SHOW = set()

#: limit -> the kinds of tag it must hide.
HIDDEN = {"branch": "FB", "farm": "F", "warehouse": "W"}


class TransactionListTests(ReachTestCase):
    def setUp(self):
        super().setUp()
        cache.clear()
        self.tags = Seeder(self.site).seed()

    def shown(self, name):
        """The tags on one page, however it is asked for."""
        wide = {"from_date": "2000-01-01", "to_date": "2100-01-01"}
        found = set()
        for headers, query in (({"HTTP_X_REQUESTED_WITH": "XMLHttpRequest"}, wide),
                               ({}, {}), ({}, dict(wide, submit="1"))):
            response = self.client.get(reverse(name), query, **headers)
            if response.status_code != 200:
                continue
            body = (b"".join(response.streaming_content) if response.streaming
                    else response.content).decode("utf-8", "replace")
            found |= set(re.findall(r"Zq[FWB]\d\d", body))
        return found

    def test_with_no_limit_the_pages_do_show_these_records(self):
        """Without this, a page that shows nothing would pass the checks below."""
        GroupAccessProfile.objects.filter(group=self.role).delete()
        empty = {name for name in PAGES if not self.shown(name)}
        self.assertEqual(empty, NOTHING_TO_SHOW)

    def test_the_list_filter_agrees_with_opening_each_record(self):
        for limit in HIDDEN:
            self.limit(limit)
            for label in SEEDS:
                with self.subTest(limit=limit, record=label):
                    everything = apps.get_model(label)._default_manager.all()
                    listed = records_in_reach(self.user, everything)
                    self.assertEqual(
                        sorted(listed.values_list("pk", flat=True)),
                        sorted(r.pk for r in everything if reach(self.user, r)[0]))

    def check(self, limit):
        self.limit(limit)
        leaked = {}
        for name in PAGES:
            others = sorted(self.tags.get(tag, tag) for tag in self.shown(name)
                            if tag[2] in HIDDEN[limit])
            if others:
                leaked[name] = others
        self.assertEqual(leaked, {})

    def test_a_branch_limit(self):
        self.check("branch")

    def test_a_farm_limit(self):
        self.check("farm")

    def test_a_warehouse_limit(self):
        self.check("warehouse")
