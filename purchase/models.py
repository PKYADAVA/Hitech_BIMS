import re
from decimal import Decimal

from django.db import models

from Hitech_BIMS.minting import mint_with_retry
from django.utils.timezone import now
from inventory.models import ItemCategory, Item
from Hitech_BIMS.storage_backends import private_media_storage


def _dec(value):
    """The value as a Decimal, whatever the attribute currently holds.

    A DecimalField declared ``default=0`` holds the plain int ``0`` until the
    row is read back from the database, so ``value / 100`` produces a float and
    the next Decimal operation raises TypeError. The forms always post
    Decimals, so this only bites a script, a shell session or a bulk import —
    which is exactly where a crash is least welcome.
    """
    if isinstance(value, Decimal):
        return value
    return Decimal(str(value or 0))



class Supplier(models.Model):

    class ContactType(models.TextChoices):
        SUPPLIER = "Supplier", "Supplier"
        CUSTOMER = "Customer", "Customer"
        BOTH = "Supplier & Customer", "Supplier & Customer"

    class PartyCategory(models.TextChoices):
        RETAILER = "Retailer", "Retailer"
        WHOLESALER = "Wholesaler", "Wholesaler"
        DISTRIBUTOR = "Distributor", "Distributor"
        FARMER = "Farmer", "Farmer"
        OTHER = "Other", "Other"

    class ToPayToReceive(models.TextChoices):
        TO_PAY = "To Pay", "To Pay"
        TO_RECEIVE = "To Receive", "To Receive"

    code = models.CharField(max_length=50, null=True, blank=True,
                            help_text="Short supplier code")
    name = models.CharField(max_length=255, null=True, blank=True)
    address = models.TextField(null=True, blank=True)
    place = models.CharField(max_length=100, null=True, blank=True)
    mobile = models.CharField(max_length=15, null=True, blank=True)
    mobile_2 = models.CharField(max_length=15, blank=True, null=True, help_text="Secondary mobile number")
    email = models.EmailField(blank=True, null=True, help_text="Email address")
    aadhar = models.CharField(max_length=20, blank=True, null=True, help_text="Aadhar number")
    contact_type = models.CharField(max_length=50, null=True, blank=True)
    # Values are managed through Picklist Master (Users > Picklists), so no
    # hardcoded choices here — they would reject any list entry an admin adds.
    # PartyCategory is kept as the seed for that picklist.
    party_category = models.CharField(
        max_length=50, blank=True, null=True, help_text="Party category"
    )
    pan = models.CharField(max_length=20, null=True, blank=True)
    supplier_group = models.CharField(max_length=100, null=True, blank=True)
    gstin = models.CharField(max_length=15, null=True, blank=True)
    state = models.CharField(max_length=50, null=True, blank=True)
    credit_term = models.IntegerField(null=True, blank=True)
    credit_limit = models.DecimalField(
        max_digits=10, decimal_places=2, default=0.00, help_text="Credit limit in currency"
    )
    note = models.TextField(null=True, blank=True)
    opening_balance = models.DecimalField(max_digits=12, decimal_places=2, blank=True, null=True, help_text="Opening balance")
    to_pay_to_receive = models.CharField(max_length=20, choices=ToPayToReceive.choices, blank=True, null=True)
    as_on_date = models.DateField(blank=True, null=True, help_text="Opening balance as-on date")
    country = models.CharField(max_length=100, blank=True, null=True)
    currency = models.CharField(max_length=10, blank=True, null=True)
    account_no = models.CharField(max_length=50, blank=True, null=True, help_text="Bank account number")
    ifsc_code = models.CharField(max_length=20, blank=True, null=True)
    bank_details = models.TextField(blank=True, null=True)
    terms = models.TextField(blank=True, null=True, help_text="Terms and conditions")
    agreement_start_date = models.DateField(blank=True, null=True)
    agreement_months = models.PositiveIntegerField(blank=True, null=True)
    agreement_copy = models.FileField(upload_to="supplier_documents/agreements/", storage=private_media_storage, blank=True, null=True)
    other_documents = models.FileField(upload_to="supplier_documents/other/", storage=private_media_storage, blank=True, null=True)

    class Meta:
        constraints = [
            # Partial, not a plain unique index: the code may legitimately be
            # blank, and Postgres treats '' as a value — a plain index would
            # let the first blank through and refuse every one after it. NULLs
            # never collide, so only the empty string needs excluding.
            #
            # The code is minted by next_code() and never taken from the form,
            # so a repeat can only mean two saves read the same maximum in the
            # same moment. A code identifying two partys identifies neither.
            models.UniqueConstraint(
                fields=["code"], condition=~models.Q(code=""),
                name="unique_supplier_code"),
        ]

    @classmethod
    def next_code(cls):
        prefix = "SUP-"
        serials = []
        for code in cls.objects.filter(code__startswith=prefix).values_list("code", flat=True):
            match = re.match(r"^SUP-(\d+)$", code or "")
            if match:
                serials.append(int(match.group(1)))
        return f"{prefix}{max(serials, default=0) + 1:04d}"

    @property
    def signed_opening_balance(self):
        """The opening balance as the supplier's ledger counts it: we owe them is positive,
        "To Receive" (they owe us) is negative."""
        amount = self.opening_balance or 0
        return -amount if "receiv" in (self.to_pay_to_receive or "").lower() else amount

    def save(self, *args, **kwargs):
        if self._state.adding and not self.code:
            # Minted, so it can be taken between reading the highest and
            # writing the row; the database settles the race.
            self.code = self.next_code()
            return mint_with_retry(
                lambda: super(Supplier, self).save(*args, **kwargs),
                lambda: setattr(self, "code", self.next_code()),
                label="supplier code")
        super().save(*args, **kwargs)

    def __str__(self):
        return self.name or "Unnamed Supplier"


class SupplierShippingAddress(models.Model):
    """Reusable delivery/dispatch address belonging to a supplier."""
    supplier = models.ForeignKey(Supplier, on_delete=models.CASCADE, related_name="shipping_addresses")
    label = models.CharField(max_length=100)
    address = models.TextField()
    contact_person = models.CharField(max_length=100, blank=True)
    mobile = models.CharField(max_length=15, blank=True)
    is_default = models.BooleanField(default=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-is_default", "label", "id"]
        constraints = [
            models.UniqueConstraint(fields=["supplier", "label"], name="unique_supplier_shipping_address_label"),
        ]

    def __str__(self):
        return f"{self.supplier} - {self.label}"

class TaxMaster(models.Model):
    tax_code = models.CharField(max_length=50, null=True, blank=True)
    description = models.TextField(null=True, blank=True)
    tax_percentage = models.FloatField(null=True, blank=True)
    rule = models.CharField(max_length=50, null=True, blank=True)
    coa = models.CharField(max_length=100, null=True, blank=True)

    def __str__(self):
        return self.tax_code or "Unnamed Tax Code"

class VendorGroup(models.Model):
    code = models.CharField(max_length=50, null=True, blank=True)
    description = models.TextField(null=True, blank=True)
    currency = models.CharField(max_length=50, null=True, blank=True)
    control_account = models.ForeignKey(
        'account.ChartOfAccount', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='vendor_group_control_accounts',
        help_text="Control account from the chart of accounts",
    )
    prepayment_account = models.ForeignKey(
        'account.ChartOfAccount', on_delete=models.SET_NULL, null=True, blank=True,
        related_name='vendor_group_prepayment_accounts',
        help_text="Prepayment account from the chart of accounts",
    )

    def __str__(self):
        return self.code or "Unnamed Vendor Group"


class CreditTerm(models.Model):
    term = models.CharField(verbose_name="Credit Term", max_length=50, unique=True)

    def __str__(self):
        return self.term

class GeneralPurchase(models.Model):
    """Header record for a general (non-egg) supplier purchase transaction —
    feed, medicine, consumables etc. — with GST/discount line items, freight,
    TDS, other charges and bag/batch tracking (Purchase > Transactions)."""

    PAYMENT_TERMS_CHOICES = [
        ("Cash", "Cash"), ("Credit", "Credit"),
        ("Cheque", "Cheque"), ("Bank Transfer", "Bank Transfer"),
    ]
    CALC_BASIS_CHOICES = [
        ("Sent Quantity", "Sent Quantity"), ("Received Quantity", "Received Quantity"),
    ]
    #: Three states, and only one of them touches the bill.
    #:
    #:  No Freight        nothing was charged; the amount and the account are
    #:                    dead, and no freight entry is generated.
    #:  Freight Included  the carriage is already inside the supplier's price.
    #:                    The amount is still captured, because landed cost
    #:                    needs to know how much of the price was carriage —
    #:                    but adding it to the invoice would charge it twice.
    #:  Freight Extra     the supplier billed it on top. It is added.
    FREIGHT_TYPE_CHOICES = [
        ("No Freight", "No Freight"),
        ("Freight Included", "Freight Included"),
        ("Freight Extra", "Freight Extra"),
    ]
    #: Which bill the freight lands on — a different question from how it is
    #: priced. The transporter is often not the supplier of the goods, and then
    #: the carriage is a liability to somebody else entirely. Only meaningful
    #: for "Freight Extra": carriage already inside the price arrives on the
    #: supplier's own invoice by definition.
    FREIGHT_SETTLEMENT_CHOICES = [
        ("In Purchase Bill", "Included in Purchase Bill"),
        ("Separate Bill", "Separate Freight Bill"),
    ]
    #: Whether the bill has been settled — not when it is due. "Pay In Bill"
    #: read as an instruction about timing, which is a different question from
    #: the one this field answers. The stored values are unchanged.
    PAYMENT_MODE_CHOICES = [("pay_later", "Credit / Pay Later"), ("pay_in_bill", "Paid")]
    OTHER_CHARGES_TYPE_CHOICES = [("Add", "Add"), ("Deduct", "Deduct")]
    ROUND_OFF_TYPE_CHOICES = [("Add", "Add"), ("Deduct", "Deduct")]
    BAG_TYPE_CHOICES = [("Jute Bag", "Jute Bag"), ("HDPE Bag", "HDPE Bag"), ("Loose", "Loose")]

    purchase_no = models.CharField(max_length=30, unique=True, editable=False, blank=True,
                                   help_text="Auto-generated transaction number, e.g. PIN-2627-0001")
    date = models.DateField(default=now)
    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT, related_name="general_purchases")
    bill_no = models.CharField(max_length=100, blank=True)
    dc_no = models.CharField(max_length=100, blank=True)
    vehicle_no = models.CharField(max_length=50, blank=True)
    driver_name = models.CharField(max_length=100, blank=True)
    driver_mobile = models.CharField(max_length=20, blank=True)
    #: Received, not sent. A bill is priced on what actually arrived — sent
    #: quantity is what was ordered, and pricing on it pays for a short
    #: delivery. Choosing Sent stays available for suppliers who bill that way.
    calculation_based_on = models.CharField(max_length=20, choices=CALC_BASIS_CHOICES,
                                            default="Received Quantity")
    payment_terms = models.CharField(max_length=20, choices=PAYMENT_TERMS_CHOICES, default="Cash")

    freight_type = models.CharField(max_length=20, choices=FREIGHT_TYPE_CHOICES,
                                    default="No Freight")
    payment_mode = models.CharField(max_length=15, choices=PAYMENT_MODE_CHOICES, default="pay_later")
    pay_account = models.ForeignKey("account.ChartOfAccount", on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name="general_purchase_pay_accounts")
    freight_account = models.ForeignKey("account.ChartOfAccount", on_delete=models.SET_NULL, null=True, blank=True,
                                        related_name="general_purchase_freight_accounts")
    freight_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    freight_settlement = models.CharField(max_length=20, choices=FREIGHT_SETTLEMENT_CHOICES,
                                          default="In Purchase Bill")
    #: Free text, not a party. Whoever the supplier put on the lorry that day
    #: — it is rarely the same firm twice and almost never one worth a master
    #: record of its own. What matters is that the separate freight bill can
    #: be told apart and attributed to a name somebody recognises.
    freight_transporter = models.CharField(max_length=150, blank=True)

    bag_type = models.CharField(max_length=20, choices=BAG_TYPE_CHOICES, blank=True)
    no_of_bags = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    batch_no = models.CharField(max_length=100, blank=True)
    expiry_date = models.DateField(null=True, blank=True)

    tds_code = models.CharField(max_length=50, blank=True)
    tds_applicable = models.BooleanField(default=False)
    tds_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)

    other_charges_account = models.ForeignKey("account.ChartOfAccount", on_delete=models.SET_NULL, null=True, blank=True,
                                               related_name="general_purchase_other_charges_accounts")
    other_charges_type = models.CharField(max_length=10, choices=OTHER_CHARGES_TYPE_CHOICES, default="Add")
    other_charges_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)

    round_off_type = models.CharField(max_length=10, choices=ROUND_OFF_TYPE_CHOICES, default="Add")
    round_off = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    net_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)

    remarks = models.TextField(blank=True)
    reference_document_1 = models.FileField(upload_to="purchase/references/%Y/%m/", storage=private_media_storage, blank=True, null=True)
    reference_document_2 = models.FileField(upload_to="purchase/references/%Y/%m/", storage=private_media_storage, blank=True, null=True)
    reference_document_3 = models.FileField(upload_to="purchase/references/%Y/%m/", storage=private_media_storage, blank=True, null=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-date", "-id"]

    def __str__(self):
        return self.purchase_no

    def save(self, *args, **kwargs):
        # "No Freight" means there is nothing to carry: the amount is cleared
        # and the account released, here rather than only in the browser. A
        # disabled input is a courtesy to the person typing, not a rule — the
        # save path takes whatever is posted to it, and a figure left behind
        # under a type that says there is no freight is one that lands in a
        # landed-cost or ledger read later with nothing on the page explaining
        # where it came from.
        if self.freight_type == "No Freight":
            self.freight_amount = 0
            self.freight_account = None
        # A separate freight bill only exists where freight is charged on top.
        # Carriage inside the quoted price arrives on the supplier's own
        # invoice by definition, and there is no bill at all without freight,
        # so neither can leave a transporter behind to be paid.
        if self.freight_type != "Freight Extra":
            self.freight_settlement = "In Purchase Bill"
        if self.freight_settlement != "Separate Bill":
            self.freight_transporter = ""

        is_new = self._state.adding
        super().save(*args, **kwargs)
        if is_new and not self.purchase_no:
            self.purchase_no = self._next_purchase_no(self.date)
            # Issued off the current highest, so another save can take it
            # between that read and this write. The database says so, and
            # the next number is issued — which is what would have happened
            # had the two saves arrived one after the other.
            mint_with_retry(
                lambda: super(GeneralPurchase, self).save(update_fields=["purchase_no"]),
                lambda: setattr(self, "purchase_no", self._next_purchase_no(self.date)),
                label="purchase number")

    @classmethod
    def _next_purchase_no(cls, on_date=None):
        current_date = on_date or now().date()
        start_year = current_date.year if current_date.month >= 4 else current_date.year - 1
        fy = f"{start_year % 100:02d}{(start_year + 1) % 100:02d}"
        prefix = f"PIN-{fy}-"
        max_num = 0
        for existing in cls.objects.filter(purchase_no__startswith=prefix).values_list("purchase_no", flat=True):
            match = re.match(rf"^{re.escape(prefix)}(\d+)$", existing or "")
            if match:
                max_num = max(max_num, int(match.group(1)))
        return f"{prefix}{max_num + 1:04d}"

    def gross_amount(self):
        return self.items.aggregate(total=models.Sum("amount"))["total"] or 0

    def total_quantity(self):
        field = "rcv_qty" if self.calculation_based_on == "Received Quantity" else "sent_qty"
        return self.items.aggregate(total=models.Sum(field))["total"] or 0

    def avg_rate(self):
        qty = self.total_quantity()
        return round(self.gross_amount() / qty, 2) if qty else 0

    def freight_on_this_bill(self):
        """Whether the freight belongs on *this* supplier's invoice.

        Two conditions, and both have to hold. It must be charged on top —
        carriage already inside the quoted price would otherwise be billed
        twice — and it must be settled on this bill rather than by a
        transporter who invoices separately, which is a liability to somebody
        else and not this supplier's money.
        """
        return (self.freight_type == "Freight Extra"
                and self.freight_settlement == "In Purchase Bill")

    def transporter_payable(self):
        """Freight owed to a transporter who bills it separately, or zero."""
        if self.freight_type == "Freight Extra" and self.freight_settlement == "Separate Bill":
            return self.freight_amount
        return 0

    def freight_included_amount(self):
        """Goods value plus whatever freight belongs on this bill."""
        base = self.gross_amount()
        return base + (self.freight_amount if self.freight_on_this_bill() else 0)

    def other_charges_signed(self):
        return -self.other_charges_amount if self.other_charges_type == "Deduct" else self.other_charges_amount

    def round_off_signed(self):
        return -self.round_off if self.round_off_type == "Deduct" else self.round_off

    def compute_net_amount(self):
        """Sets ``round_off``/``round_off_type`` to whatever nudges the
        pre-round total to the nearest whole rupee, then returns that total
        as the net amount — round off is auto, never user-entered."""
        tds = self.tds_amount if self.tds_applicable else 0
        pre_round = self.freight_included_amount() + self.other_charges_signed() - tds
        rounded = round(pre_round)
        diff = rounded - pre_round
        if diff < 0:
            self.round_off_type, self.round_off = "Deduct", -diff
        else:
            self.round_off_type, self.round_off = "Add", diff
        return rounded

    def item_names(self):
        return ", ".join(self.items.values_list("item__item_code", flat=True))


class GeneralPurchaseItem(models.Model):
    """One item row within a General Purchase."""
    purchase = models.ForeignKey(GeneralPurchase, on_delete=models.CASCADE, related_name="items")
    item = models.ForeignKey(Item, on_delete=models.PROTECT, related_name="general_purchase_items")
    unit = models.CharField(max_length=50, blank=True)
    sent_qty = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    rcv_qty = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    free_qty = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    rate = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    discount_percent = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    discount_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    #: Whether ``discount_amount`` is the whole line's rebate or one unit's.
    #:
    #: A supplier who allows two rupees off each of nine hundred bags states
    #: it per bag; the line wants 1,800. Entering it per line meant doing that
    #: multiplication by hand, and redoing it whenever the received quantity
    #: was corrected. "line" is the default, which is what every row saved
    #: before this field existed means.
    DISCOUNT_BASIS_LINE = "line"
    DISCOUNT_BASIS_UNIT = "unit"
    DISCOUNT_BASIS_CHOICES = [
        (DISCOUNT_BASIS_LINE, "₹ on the line"),
        (DISCOUNT_BASIS_UNIT, "₹ per unit"),
    ]
    discount_basis = models.CharField(
        max_length=4, choices=DISCOUNT_BASIS_CHOICES, default=DISCOUNT_BASIS_LINE,
        help_text="Whether the flat discount is for the whole line or per unit")
    gst_percent = models.DecimalField(max_digits=5, decimal_places=2, default=0)
    amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    # Where the goods landed. Exactly one of these two is set.
    #
    # Feed is bought two ways: into a warehouse, and reaching a farm later as a
    # Stock Transfer; or straight to the farm, off the lorry into the shed. Only
    # the first could be recorded — the row carried a Warehouse and nothing
    # else — so a direct delivery had to be booked against some warehouse, and
    # the Batch History report could only answer "purchases somewhere in this
    # branch" where it meant "purchases for this flock".
    farm_warehouse = models.ForeignKey("inventory.Warehouse", on_delete=models.PROTECT,
                                       null=True, blank=True,
                                       related_name="general_purchase_items",
                                       help_text="Destination when the goods go to a warehouse")
    farm = models.ForeignKey("broiler.BroilerFarm", on_delete=models.PROTECT,
                             null=True, blank=True,
                             related_name="general_purchase_items",
                             help_text="Destination when the goods go straight to a farm")
    batch = models.ForeignKey("broiler.BroilerBatch", on_delete=models.PROTECT,
                              null=True, blank=True,
                              related_name="general_purchase_items",
                              help_text="The flock the delivery is for, when it goes to a farm")

    class Meta:
        ordering = ["id"]
        constraints = [
            # One destination, never both and never neither. Enforced by the
            # database as well as the form: a row with both would be counted
            # twice by anything summing stock, and a row with neither is a
            # delivery that arrived nowhere.
            models.CheckConstraint(
                name="purchase_item_one_destination",
                check=(
                    models.Q(farm_warehouse__isnull=False, farm__isnull=True)
                    | models.Q(farm_warehouse__isnull=True, farm__isnull=False)
                ),
            ),
            # A batch only means something against the farm it is running on.
            models.CheckConstraint(
                name="purchase_item_batch_needs_farm",
                check=models.Q(batch__isnull=True) | models.Q(farm__isnull=False),
            ),
        ]

    def __str__(self):
        return f"{self.item} ({self.purchase.purchase_no})"

    @property
    def destination_name(self):
        """Where this row's goods went, whichever kind of place that was."""
        if self.farm_id:
            return self.farm.farm_name
        return self.farm_warehouse.name if self.farm_warehouse_id else ""

    def effective_qty(self):
        basis = self.purchase.calculation_based_on if self.purchase_id else "Received Quantity"
        return self.rcv_qty if basis == "Received Quantity" else self.sent_qty

    def flat_discount(self):
        """The flat discount this line actually gives up.

        Per unit it scales with the quantity, so correcting a received
        quantity carries the rebate with it rather than leaving a figure
        somebody worked out against the old one.
        """
        flat = _dec(self.discount_amount)
        if self.discount_basis == self.DISCOUNT_BASIS_UNIT:
            return flat * _dec(self.effective_qty())
        return flat

    def save(self, *args, **kwargs):
        qty = _dec(self.effective_qty())
        subtotal = ((qty * _dec(self.rate)) * (1 - _dec(self.discount_percent) / 100)
                    - self.flat_discount())
        self.amount = subtotal * (1 + _dec(self.gst_percent) / 100)
        super().save(*args, **kwargs)




class ChicksPurchase(models.Model):
    """Header for a day-old chicks purchase from a hatchery — one item per
    transaction, received in one or more batch rows with their own
    mortality/shortage/weak-chick reconciliation (Purchase > Transactions)."""

    #: Three states, and only one of them touches the bill.
    #:
    #:  No Freight        nothing was charged; the amount and the account are
    #:                    dead, and no freight entry is generated.
    #:  Freight Included  the carriage is already inside the supplier's price.
    #:                    The amount is still captured, because landed cost
    #:                    needs to know how much of the price was carriage —
    #:                    but adding it to the invoice would charge it twice.
    #:  Freight Extra     the supplier billed it on top. It is added.
    FREIGHT_TYPE_CHOICES = [
        ("No Freight", "No Freight"),
        ("Freight Included", "Freight Included"),
        ("Freight Extra", "Freight Extra"),
    ]
    #: Which bill the freight lands on — a different question from how it is
    #: priced. The transporter is often not the supplier of the goods, and then
    #: the carriage is a liability to somebody else entirely. Only meaningful
    #: for "Freight Extra": carriage already inside the price arrives on the
    #: supplier's own invoice by definition.
    FREIGHT_SETTLEMENT_CHOICES = [
        ("In Purchase Bill", "Included in Purchase Bill"),
        ("Separate Bill", "Separate Freight Bill"),
    ]
    #: Whether the bill has been settled — not when it is due. "Pay In Bill"
    #: read as an instruction about timing, which is a different question from
    #: the one this field answers. The stored values are unchanged.
    PAYMENT_MODE_CHOICES = [("pay_later", "Credit / Pay Later"), ("pay_in_bill", "Paid")]
    OTHER_CHARGES_TYPE_CHOICES = [("Add", "Add"), ("Deduct", "Deduct")]
    ROUND_OFF_TYPE_CHOICES = [("Add", "Add"), ("Deduct", "Deduct")]
    BAG_TYPE_CHOICES = [("Jute Bag", "Jute Bag"), ("HDPE Bag", "HDPE Bag"), ("Loose", "Loose")]

    purchase_no = models.CharField(max_length=30, unique=True, editable=False, blank=True,
                                   help_text="Auto-generated transaction number, e.g. CPR-2627-0001")
    date = models.DateField(default=now)
    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT, related_name="chicks_purchases")
    hatchery = models.ForeignKey("hatchery_master.Hatchery", on_delete=models.SET_NULL, null=True, blank=True,
                                 related_name="chicks_purchases")
    item = models.ForeignKey(Item, on_delete=models.PROTECT, related_name="chicks_purchases")
    bill_no = models.CharField(max_length=100, blank=True)
    dc_no = models.CharField(max_length=100, blank=True)
    vehicle_no = models.CharField(max_length=50, blank=True)
    driver_name = models.CharField(max_length=100, blank=True)

    freight_type = models.CharField(max_length=20, choices=FREIGHT_TYPE_CHOICES,
                                    default="No Freight")
    payment_mode = models.CharField(max_length=15, choices=PAYMENT_MODE_CHOICES, default="pay_later")
    pay_account = models.ForeignKey("account.ChartOfAccount", on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name="chicks_purchase_pay_accounts")
    freight_account = models.ForeignKey("account.ChartOfAccount", on_delete=models.SET_NULL, null=True, blank=True,
                                        related_name="chicks_purchase_freight_accounts")
    freight_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    freight_settlement = models.CharField(max_length=20, choices=FREIGHT_SETTLEMENT_CHOICES,
                                          default="In Purchase Bill")
    #: Free text, not a party. Whoever the supplier put on the lorry that day
    #: — it is rarely the same firm twice and almost never one worth a master
    #: record of its own. What matters is that the separate freight bill can
    #: be told apart and attributed to a name somebody recognises.
    freight_transporter = models.CharField(max_length=150, blank=True)

    bag_type = models.CharField(max_length=20, choices=BAG_TYPE_CHOICES, blank=True)
    no_of_bags = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    batch_no = models.CharField(max_length=100, blank=True)
    expiry_date = models.DateField(null=True, blank=True)

    tds_code = models.CharField(max_length=50, blank=True)
    tds_applicable = models.BooleanField(default=False)
    tds_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)

    other_charges_account = models.ForeignKey("account.ChartOfAccount", on_delete=models.SET_NULL, null=True, blank=True,
                                               related_name="chicks_purchase_other_charges_accounts")
    other_charges_type = models.CharField(max_length=10, choices=OTHER_CHARGES_TYPE_CHOICES, default="Add")
    other_charges_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0)

    round_off_type = models.CharField(max_length=10, choices=ROUND_OFF_TYPE_CHOICES, default="Add")
    round_off = models.DecimalField(max_digits=10, decimal_places=2, default=0)
    net_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)

    remarks = models.TextField(blank=True)
    reference_document_1 = models.FileField(upload_to="purchase/references/%Y/%m/", storage=private_media_storage, blank=True, null=True)
    reference_document_2 = models.FileField(upload_to="purchase/references/%Y/%m/", storage=private_media_storage, blank=True, null=True)
    reference_document_3 = models.FileField(upload_to="purchase/references/%Y/%m/", storage=private_media_storage, blank=True, null=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-date", "-id"]

    def __str__(self):
        return self.purchase_no

    def save(self, *args, **kwargs):
        # "No Freight" means there is nothing to carry: the amount is cleared
        # and the account released, here rather than only in the browser. A
        # disabled input is a courtesy to the person typing, not a rule — the
        # save path takes whatever is posted to it, and a figure left behind
        # under a type that says there is no freight is one that lands in a
        # landed-cost or ledger read later with nothing on the page explaining
        # where it came from.
        if self.freight_type == "No Freight":
            self.freight_amount = 0
            self.freight_account = None
        # A separate freight bill only exists where freight is charged on top.
        # Carriage inside the quoted price arrives on the supplier's own
        # invoice by definition, and there is no bill at all without freight,
        # so neither can leave a transporter behind to be paid.
        if self.freight_type != "Freight Extra":
            self.freight_settlement = "In Purchase Bill"
        if self.freight_settlement != "Separate Bill":
            self.freight_transporter = ""

        is_new = self._state.adding
        super().save(*args, **kwargs)
        if is_new and not self.purchase_no:
            self.purchase_no = self._next_purchase_no(self.date)
            # Issued off the current highest, so another save can take it
            # between that read and this write. The database says so, and
            # the next number is issued — which is what would have happened
            # had the two saves arrived one after the other.
            mint_with_retry(
                lambda: super(ChicksPurchase, self).save(update_fields=["purchase_no"]),
                lambda: setattr(self, "purchase_no", self._next_purchase_no(self.date)),
                label="purchase number")

    @classmethod
    def _next_purchase_no(cls, on_date=None):
        current_date = on_date or now().date()
        start_year = current_date.year if current_date.month >= 4 else current_date.year - 1
        fy = f"{start_year % 100:02d}{(start_year + 1) % 100:02d}"
        prefix = f"CPR-{fy}-"
        max_num = 0
        for existing in cls.objects.filter(purchase_no__startswith=prefix).values_list("purchase_no", flat=True):
            match = re.match(rf"^{re.escape(prefix)}(\d+)$", existing or "")
            if match:
                max_num = max(max_num, int(match.group(1)))
        return f"{prefix}{max_num + 1:04d}"

    def gross_amount(self):
        return self.items.aggregate(total=models.Sum("amount"))["total"] or 0

    def total_quantity(self):
        return self.items.aggregate(total=models.Sum("total_qty"))["total"] or 0

    def avg_rate(self):
        qty = self.total_quantity()
        return round(self.gross_amount() / qty, 2) if qty else 0

    def freight_on_this_bill(self):
        """Whether the freight belongs on *this* supplier's invoice.

        Two conditions, and both have to hold. It must be charged on top —
        carriage already inside the quoted price would otherwise be billed
        twice — and it must be settled on this bill rather than by a
        transporter who invoices separately, which is a liability to somebody
        else and not this supplier's money.
        """
        return (self.freight_type == "Freight Extra"
                and self.freight_settlement == "In Purchase Bill")

    def transporter_payable(self):
        """Freight owed to a transporter who bills it separately, or zero."""
        if self.freight_type == "Freight Extra" and self.freight_settlement == "Separate Bill":
            return self.freight_amount
        return 0

    def freight_included_amount(self):
        """Goods value plus whatever freight belongs on this bill."""
        base = self.gross_amount()
        return base + (self.freight_amount if self.freight_on_this_bill() else 0)

    def other_charges_signed(self):
        return -self.other_charges_amount if self.other_charges_type == "Deduct" else self.other_charges_amount

    def round_off_signed(self):
        return -self.round_off if self.round_off_type == "Deduct" else self.round_off

    def compute_net_amount(self):
        """Sets ``round_off``/``round_off_type`` to whatever nudges the
        pre-round total to the nearest whole rupee, then returns that total
        as the net amount — round off is auto, never user-entered."""
        tds = self.tds_amount if self.tds_applicable else 0
        pre_round = self.freight_included_amount() + self.other_charges_signed() - tds
        rounded = round(pre_round)
        diff = rounded - pre_round
        if diff < 0:
            self.round_off_type, self.round_off = "Deduct", -diff
        else:
            self.round_off_type, self.round_off = "Add", diff
        return rounded


class ChicksPurchaseItem(models.Model):
    """One batch/lot row within a Chicks Purchase — the header carries a
    single Item; each row reconciles that batch's sent vs received chicks.

    A single Free % runs the whole line::

        gross        = Sent Qty x (1 + Free%/100)      # sent plus its free
        after losses = gross - Mortality - Shortage - Weaks + Excess Qty
        Received Qty = after losses / (1 + Free%/100)  # the chargeable count
        Free Qty     = Received Qty x Free%/100
        Total Qty    = Received Qty + Free Qty         # what physically arrived

    Received Qty is what the supplier bills for, so Amount is based on it;
    Free Qty rides on top; Total Qty is the head count that actually reaches
    the farm and is therefore what stock counts.

    Note the naming moved with the formula: what this model used to call
    rcv_qty (physical) is now total_qty, and what it called total_qty
    (chargeable) is now received_qty.
    """
    purchase = models.ForeignKey(ChicksPurchase, on_delete=models.CASCADE, related_name="items")
    sent_qty = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    free_percent = models.DecimalField(max_digits=5, decimal_places=2, default=0,
                                       help_text="Free % on the consignment; drives Received, Free and Total")
    mortality = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    shortage = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    weaks = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    excess_qty = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    received_qty = models.DecimalField(max_digits=12, decimal_places=2, default=0, editable=False,
                                       help_text="Chargeable count — what Amount is based on")
    free_qty = models.DecimalField(max_digits=12, decimal_places=2, default=0, editable=False)
    total_qty = models.DecimalField(max_digits=12, decimal_places=2, default=0, editable=False)
    rate = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    amount = models.DecimalField(max_digits=14, decimal_places=2, default=0, editable=False)
    farm_warehouse = models.ForeignKey("inventory.Warehouse", on_delete=models.PROTECT,
                                       related_name="chicks_purchase_items")
    batch = models.CharField(max_length=100, blank=True)

    # Chicks bought straight onto a farm. They are still booked in through
    # ``farm_warehouse`` (a stock transfer needs somewhere to come from), and
    # saving the purchase creates the Chicks Placement — a chick-category
    # transfer into ``farm`` / ``farm_batch`` — that every placed-birds figure
    # reads. ``placement`` is that transfer, kept in step on edit and delete
    # (see purchase.services.chicks_placement); the Chicks Placement page
    # refuses to change it on its own.
    farm = models.ForeignKey("broiler.BroilerFarm", on_delete=models.PROTECT, null=True, blank=True,
                             related_name="chicks_purchase_items",
                             help_text="Farm the chicks were placed at, when bought straight onto one")
    farm_batch = models.ForeignKey("broiler.BroilerBatch", on_delete=models.PROTECT, null=True, blank=True,
                                   related_name="chicks_purchase_items",
                                   help_text="The flock at that farm the chicks were placed into")
    placement = models.OneToOneField("inventory.StockTransfer", on_delete=models.SET_NULL,
                                     null=True, blank=True, related_name="chicks_purchase_line",
                                     help_text="The Chicks Placement this line created")

    class Meta:
        ordering = ["id"]

    def __str__(self):
        return f"Batch {self.batch or self.id} ({self.purchase.purchase_no})"

    def save(self, *args, **kwargs):
        self.recalculate()
        super().save(*args, **kwargs)

    def recalculate(self):
        """Derive Received / Free / Total / Amount from what was typed."""
        factor = 1 + _dec(self.free_percent) / 100
        gross = _dec(self.sent_qty) * factor
        after_losses = (gross - _dec(self.mortality) - _dec(self.shortage)
                        - _dec(self.weaks) + _dec(self.excess_qty))
        self.received_qty = round(after_losses / factor)
        self.free_qty = round(_dec(self.received_qty) * _dec(self.free_percent) / 100)
        self.total_qty = _dec(self.received_qty) + _dec(self.free_qty)
        # Billed on the chargeable count — the free chicks are free.
        self.amount = _dec(self.received_qty) * _dec(self.rate)



class SupplierPayment(models.Model):
    """Header for a multi-supplier payment voucher — one or more allocation
    lines (supplier/mode/account/amount), each line free to pay a different
    supplier, against a single date/location (Purchase > Transactions)."""

    payment_no = models.CharField(max_length=30, unique=True, editable=False, blank=True,
                                  help_text="Auto-generated transaction number, e.g. PAY-2627-0001")
    date = models.DateField(default=now)
    location = models.ForeignKey("inventory.Warehouse", on_delete=models.PROTECT,
                                 related_name="supplier_payments")

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ["-date", "-id"]

    def __str__(self):
        return self.payment_no

    def save(self, *args, **kwargs):
        is_new = self._state.adding
        super().save(*args, **kwargs)
        if is_new and not self.payment_no:
            self.payment_no = self._next_payment_no(self.date)
            # Issued off the current highest, so another save can take it
            # between that read and this write. The database says so, and
            # the next number is issued — which is what would have happened
            # had the two saves arrived one after the other.
            mint_with_retry(
                lambda: super(SupplierPayment, self).save(update_fields=["payment_no"]),
                lambda: setattr(self, "payment_no", self._next_payment_no(self.date)),
                label="payment number")

    @classmethod
    def _next_payment_no(cls, on_date=None):
        current_date = on_date or now().date()
        start_year = current_date.year if current_date.month >= 4 else current_date.year - 1
        fy = f"{start_year % 100:02d}{(start_year + 1) % 100:02d}"
        prefix = f"PAY-{fy}-"
        max_num = 0
        for existing in cls.objects.filter(payment_no__startswith=prefix).values_list("payment_no", flat=True):
            match = re.match(rf"^{re.escape(prefix)}(\d+)$", existing or "")
            if match:
                max_num = max(max_num, int(match.group(1)))
        return f"{prefix}{max_num + 1:04d}"

    def total_amount(self):
        return self.lines.aggregate(total=models.Sum("amount"))["total"] or 0

    def total_bank_charges(self):
        return self.lines.aggregate(total=models.Sum("bank_charges"))["total"] or 0

    def _line_summary(self, field):
        values = list(self.lines.values_list(field, flat=True))
        distinct = list(dict.fromkeys(v for v in values if v))
        if not distinct:
            return ""
        return distinct[0] if len(distinct) == 1 else "Multiple"

    def mode_summary(self):
        return self._line_summary("mode")

    def supplier_summary(self):
        names = list(dict.fromkeys(self.lines.values_list("supplier__name", flat=True)))
        names = [n for n in names if n]
        if not names:
            return ""
        return names[0] if len(names) == 1 else "Multiple"

    def method_summary(self):
        names = list(dict.fromkeys(self.lines.values_list("pay_account__description", flat=True)))
        names = [n for n in names if n]
        if not names:
            return ""
        return names[0] if len(names) == 1 else "Multiple"


class SupplierPaymentLine(models.Model):
    """One allocation line within a supplier payment voucher."""
    MODE_CHOICES = [
        ("Cash", "Cash"), ("Bank Transfer", "Bank Transfer"),
        ("Cheque", "Cheque"), ("UPI", "UPI"), ("Card", "Card"),
    ]

    payment = models.ForeignKey(SupplierPayment, on_delete=models.CASCADE, related_name="lines")
    supplier = models.ForeignKey(Supplier, on_delete=models.PROTECT, related_name="payment_lines")
    # A plain name from the Payment Mode master — which is what that master
    # says it is: "the transaction's own mode field stays a plain name
    # string". The five hardcoded choices predate it, and these dropdowns
    # have been fed from the master for a while, so a mode somebody added
    # ("Paytm Business Wallet") offered itself in the list and was then
    # refused on save. max_length follows PaymentMode.name for the same
    # reason: twenty characters could not hold that name either.
    mode = models.CharField(max_length=100, default="Cash")
    pay_account = models.ForeignKey("account.ChartOfAccount", on_delete=models.PROTECT,
                                    related_name="supplier_payment_lines")
    amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    bank_charges = models.DecimalField(max_digits=12, decimal_places=2, default=0)
    reference_no = models.CharField(max_length=100, blank=True)
    remarks = models.CharField(max_length=255, blank=True)

    class Meta:
        ordering = ["id"]

    def __str__(self):
        return f"{self.mode} {self.amount} ({self.payment.payment_no})"


class SupplierNoteBase(models.Model):
    """Shared base for supplier Debit / Credit Notes — a single-supplier note
    with an amount, account and sector (Purchase > Transactions). Entered a row
    at a time on a grid, so one screen can record several notes. Subclasses set
    NOTE_PREFIX for the auto number series.

    Kept deliberately parallel to sales.CustomerNoteBase; the two sides of the
    same idea should behave identically."""

    NOTE_PREFIX = "XN"

    note_no = models.CharField(max_length=30, unique=True, editable=False, blank=True,
                               help_text="Auto-generated, e.g. DN-2627-0001 / CN-2627-0001")
    date = models.DateField(default=now)
    supplier = models.ForeignKey("Supplier", on_delete=models.PROTECT, related_name="%(class)ss")
    against_bill = models.CharField(max_length=50, blank=True,
                                    help_text="Related purchase bill / DC no.")
    amount = models.DecimalField(max_digits=14, decimal_places=2, default=0)
    account = models.ForeignKey("account.ChartOfAccount", on_delete=models.SET_NULL, null=True,
                                blank=True, related_name="+")
    # "Sector" is the office/branch, the same meaning (and model) as
    # account.Voucher.sector, which the Journal screen labels
    # "Sector (Office / Branch)".
    sector = models.ForeignKey("inventory.Warehouse", on_delete=models.SET_NULL, null=True,
                               blank=True, related_name="+",
                               help_text="Office / branch this note belongs to")
    remarks = models.CharField(max_length=255, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True
        ordering = ["-date", "-id"]

    def __str__(self):
        return self.note_no or f"(unsaved {self.NOTE_PREFIX})"

    def save(self, *args, **kwargs):
        is_new = self._state.adding
        super().save(*args, **kwargs)
        if is_new and not self.note_no:
            self.note_no = self._next_no(self.date)
            # Issued off the current highest, so another save can take it
            # between that read and this write. The database says so, and
            # the next number is issued — which is what would have happened
            # had the two saves arrived one after the other.
            mint_with_retry(
                lambda: super(SupplierNoteBase, self).save(update_fields=["note_no"]),
                lambda: setattr(self, "note_no", self._next_no(self.date)),
                label="note number")

    @classmethod
    def _next_no(cls, on_date=None):
        current_date = on_date or now().date()
        start_year = current_date.year if current_date.month >= 4 else current_date.year - 1
        fy = f"{start_year % 100:02d}{(start_year + 1) % 100:02d}"
        prefix = f"{cls.NOTE_PREFIX}-{fy}-"
        max_num = 0
        for existing in cls.objects.filter(note_no__startswith=prefix).values_list("note_no", flat=True):
            m = re.match(rf"^{re.escape(prefix)}(\d+)$", existing or "")
            if m:
                max_num = max(max_num, int(m.group(1)))
        return f"{prefix}{max_num + 1:04d}"


class DebitNote(SupplierNoteBase):
    """Debit note against a supplier (rate difference, purchase return, etc.) —
    raises the payable (Debit side) in the supplier ledger."""
    NOTE_PREFIX = "DN"


class CreditNote(SupplierNoteBase):
    """Credit note from a supplier — reduces the payable (Credit side) in the
    supplier ledger."""
    NOTE_PREFIX = "CN"


class GeneralPurchaseAttachment(models.Model):
    """Proof filed against a General Purchase — invoice copy, weighbridge
    slip, photo etc. Several per purchase, same pattern as
    BirdSaleReceiptAttachment."""
    purchase = models.ForeignKey(GeneralPurchase, on_delete=models.CASCADE, related_name="attachments")
    file = models.FileField(upload_to="general_purchase/attachments/%Y/%m/", storage=private_media_storage)
    caption = models.CharField(max_length=150, blank=True)
    uploaded_by = models.ForeignKey('auth.User', on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='general_purchase_attachments')
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "General Purchase Attachment"
        verbose_name_plural = "General Purchase Attachments"
        ordering = ["id"]

    def __str__(self):
        return f"{self.purchase.purchase_no} — {self.file.name.rsplit('/', 1)[-1]}"


class ChicksPurchaseAttachment(models.Model):
    """Proof filed against a Chicks Purchase — invoice copy, weighbridge
    slip, photo etc. Several per purchase, same pattern as
    BirdSaleReceiptAttachment."""
    purchase = models.ForeignKey(ChicksPurchase, on_delete=models.CASCADE, related_name="attachments")
    file = models.FileField(upload_to="chicks_purchase/attachments/%Y/%m/", storage=private_media_storage)
    caption = models.CharField(max_length=150, blank=True)
    uploaded_by = models.ForeignKey('auth.User', on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='chicks_purchase_attachments')
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Chicks Purchase Attachment"
        verbose_name_plural = "Chicks Purchase Attachments"
        ordering = ["id"]

    def __str__(self):
        return f"{self.purchase.purchase_no} — {self.file.name.rsplit('/', 1)[-1]}"


class SupplierPaymentAttachment(models.Model):
    """Proof filed against a Supplier Payment voucher — bank slip, UPI
    screenshot or signed counterfoil. Several per payment, same pattern as
    BirdSaleReceiptAttachment."""
    payment = models.ForeignKey(SupplierPayment, on_delete=models.CASCADE, related_name="attachments")
    file = models.FileField(upload_to="supplier_payment/attachments/%Y/%m/", storage=private_media_storage)
    caption = models.CharField(max_length=150, blank=True)
    uploaded_by = models.ForeignKey('auth.User', on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='supplier_payment_attachments')
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Supplier Payment Attachment"
        verbose_name_plural = "Supplier Payment Attachments"
        ordering = ["id"]

    def __str__(self):
        return f"{self.payment.payment_no} — {self.file.name.rsplit('/', 1)[-1]}"


class DebitNoteAttachment(models.Model):
    """Proof filed against a supplier Debit Note. Several per note, same
    pattern as BirdSaleReceiptAttachment."""
    note = models.ForeignKey(DebitNote, on_delete=models.CASCADE, related_name="attachments")
    file = models.FileField(upload_to="debit_note/attachments/%Y/%m/", storage=private_media_storage)
    caption = models.CharField(max_length=150, blank=True)
    uploaded_by = models.ForeignKey('auth.User', on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='debit_note_attachments')
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Debit Note Attachment"
        verbose_name_plural = "Debit Note Attachments"
        ordering = ["id"]

    def __str__(self):
        return f"{self.note.note_no} — {self.file.name.rsplit('/', 1)[-1]}"


class CreditNoteAttachment(models.Model):
    """Proof filed against a supplier Credit Note. Several per note, same
    pattern as BirdSaleReceiptAttachment."""
    note = models.ForeignKey(CreditNote, on_delete=models.CASCADE, related_name="attachments")
    file = models.FileField(upload_to="credit_note/attachments/%Y/%m/", storage=private_media_storage)
    caption = models.CharField(max_length=150, blank=True)
    uploaded_by = models.ForeignKey('auth.User', on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name='credit_note_attachments')
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Credit Note Attachment"
        verbose_name_plural = "Credit Note Attachments"
        ordering = ["id"]

    def __str__(self):
        return f"{self.note.note_no} — {self.file.name.rsplit('/', 1)[-1]}"
