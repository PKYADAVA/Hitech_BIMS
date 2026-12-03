"""Layer Farming — Phase 1 data model.

The Layer module is deliberately a separate app with its own branch, farm,
shed, breed and flock masters. Nothing here points at any ``broiler`` model, and
no broiler table is altered. It shares only the organisation-wide masters every
module already shares: warehouse, supplier, hatchery, employee, user/group.

Bird counts are never stored on the flock, shed or farm. They are the sum of
``LayerBirdLedger``, an append-only record of every movement, so a count can
always be traced to the documents that produced it and cannot drift from them.
"""
import datetime
from datetime import date
from decimal import Decimal

from django.conf import settings
from django.contrib.auth.models import Group
from django.contrib.contenttypes.fields import GenericForeignKey, GenericRelation
from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError
from django.core.validators import MaxValueValidator, MinValueValidator
from django.db import models
from django.db.models import Sum
from django.utils import timezone

from Hitech_BIMS.minting import mint_with_retry

User = settings.AUTH_USER_MODEL


# --------------------------------------------------------------------------
# shared plumbing
# --------------------------------------------------------------------------
from Hitech_BIMS.storage_backends import private_media_storage

class AuditModel(models.Model):
    """Who created / last changed a row, and when. (Field-level history is kept
    automatically by the ``alerts`` audit trail, which tracks every model.)"""

    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True,
                                   blank=True, related_name="+", editable=False)
    modified_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True,
                                    blank=True, related_name="+", editable=False)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        abstract = True


class NumberedModel(models.Model):
    """A row carrying an auto-issued, unique document or master code.

    Subclasses set ``NUMBER_FIELD``, ``NUMBER_PREFIX`` and ``NUMBER_WIDTH``.
    The next number is read, written, and — if two saves collided on it —
    re-issued (see ``Hitech_BIMS.minting``), so the database arbitrates.
    """

    NUMBER_FIELD = "code"
    NUMBER_PREFIX = "L-"
    NUMBER_WIDTH = 4

    class Meta:
        abstract = True

    @classmethod
    def _next_number(cls):
        field = cls.NUMBER_FIELD
        prefix = cls.NUMBER_PREFIX
        highest = 0
        for value in cls.objects.filter(**{f"{field}__startswith": prefix}) \
                .values_list(field, flat=True):
            tail = value[len(prefix):]
            if tail.isdigit():
                highest = max(highest, int(tail))
        return f"{prefix}{highest + 1:0{cls.NUMBER_WIDTH}d}"

    def save(self, *args, **kwargs):
        field = self.NUMBER_FIELD
        if getattr(self, field):
            return super().save(*args, **kwargs)
        setattr(self, field, self._next_number())

        def remint():
            setattr(self, field, self._next_number())

        mint_with_retry(lambda: super(NumberedModel, self).save(*args, **kwargs),
                        remint, label=field)


# --------------------------------------------------------------------------
# masters
# --------------------------------------------------------------------------
class LayerBranch(NumberedModel, AuditModel):
    """A Layer branch: the top of the Layer hierarchy (branch -> farm -> shed).

    Distinct from the broiler branch master. Data access for Layer users is
    granted per Layer branch (see ``LayerBranchAccess``).
    """

    NUMBER_PREFIX = "LBR-"

    code = models.CharField(max_length=20, unique=True, editable=False, blank=True)
    name = models.CharField(max_length=120, unique=True)
    address = models.TextField(blank=True)
    latitude = models.FloatField(null=True, blank=True,
                                 validators=[MinValueValidator(-90), MaxValueValidator(90)])
    longitude = models.FloatField(null=True, blank=True,
                                  validators=[MinValueValidator(-180), MaxValueValidator(180)])
    manager = models.ForeignKey("hr.Employee", on_delete=models.SET_NULL, null=True, blank=True,
                                related_name="+", help_text="Unit manager (an existing employee).")
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        verbose_name = "layer unit"
        verbose_name_plural = "layer units"

    def __str__(self):
        return f"{self.code} - {self.name}"


class LayerBranchAccess(models.Model):
    """Restricts a user group to some Layer branches.

    A group with no row here is not restricted (the same convention as the
    Web-Access matrix, so adding this cannot lock anyone out). A group with a
    row sees only the listed branches - an empty list permits none.
    """

    group = models.OneToOneField(Group, on_delete=models.CASCADE, related_name="layer_branch_access")
    branches = models.ManyToManyField(LayerBranch, blank=True, related_name="+")

    def __str__(self):
        return f"{self.group} -> {self.branches.count()} unit(s)"


class LayerFarm(NumberedModel, AuditModel):
    """A layer farm. Distinct from the broiler farm master."""

    NUMBER_PREFIX = "LF-"

    FARM_TYPES = [("own", "Own"), ("leased", "Leased"), ("contract", "Contract")]
    CATEGORIES = [("rearing", "Rearing (pullets)"), ("laying", "Laying"), ("mixed", "Mixed (rearing and laying)")]
    WATER_SOURCES = [("borewell", "Borewell"), ("municipal", "Municipal supply"), ("river_canal", "River / canal"),
                     ("tanker", "Tanker"), ("other", "Other")]
    BIOSECURITY = [("low", "Low"), ("medium", "Medium"), ("high", "High")]

    code = models.CharField(max_length=20, unique=True, editable=False, blank=True)
    name = models.CharField(max_length=120, unique=True)
    branch = models.ForeignKey(LayerBranch, on_delete=models.PROTECT, related_name="farms")
    farm_type = models.CharField(max_length=10, choices=FARM_TYPES, default="own")
    category = models.CharField(max_length=10, choices=CATEGORIES, default="mixed")
    address = models.TextField(blank=True, help_text="Where the farm is: village, road, landmark.")
    state = models.CharField(max_length=100, blank=True)
    district = models.CharField(max_length=100, blank=True)
    latitude = models.FloatField(null=True, blank=True,
                                 validators=[MinValueValidator(-90), MaxValueValidator(90)])
    longitude = models.FloatField(null=True, blank=True,
                                  validators=[MinValueValidator(-180), MaxValueValidator(180)])
    manager = models.ForeignKey("hr.Employee", on_delete=models.SET_NULL, null=True, blank=True,
                                related_name="+", help_text="Farm manager (an existing employee).")
    supervisor = models.ForeignKey("hr.Employee", on_delete=models.SET_NULL, null=True,
                                   blank=True, related_name="+",
                                   help_text="Farm supervisor (an existing employee).")
    total_area_acres = models.DecimalField(
        max_digits=10, decimal_places=2, null=True, blank=True, validators=[MinValueValidator(Decimal("0"))],
        help_text="Total land of the farm, in acres.")
    water_source = models.CharField(max_length=12, choices=WATER_SOURCES, blank=True)
    electricity_details = models.CharField(
        max_length=200, blank=True, help_text="Connection and backup, e.g. 'Grid 63 kVA + 62 kVA generator'.")
    biosecurity_class = models.CharField(max_length=8, choices=BIOSECURITY, default="medium")
    feed_store = models.ForeignKey(
        "inventory.Warehouse", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="+", help_text="Warehouse that holds this farm's feed and medicine.")
    egg_store = models.ForeignKey(
        "inventory.Warehouse", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="+", help_text="Warehouse that holds this farm's eggs.")
    remarks = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return f"{self.code} - {self.name}"


class LayerFarmPhoto(models.Model):
    """A photograph of a farm: gate, sheds, store, whatever helps someone who has never been there.

    Rows, not fields, because a farm has any number of them. Public media storage, like the ERP's other
    operational photographs."""

    farm = models.ForeignKey(LayerFarm, on_delete=models.CASCADE, related_name="photos")
    image = models.ImageField(upload_to="layer/farms/photos/%Y/%m/")
    caption = models.CharField(max_length=120, blank=True)
    uploaded_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-uploaded_at", "-id"]

    def __str__(self):
        return f"{self.farm.name} photo {self.pk}"


class LayerFarmDocument(models.Model):
    """A document about a farm: lease or ownership papers, licences, registrations, insurance.

    Kept in the private media storage (signed links on Spaces), like the ERP's other sensitive scans, and
    only ever handed out through a view that checks the user's rights on the farm."""

    DOC_TYPES = [("ownership", "Ownership / title"), ("lease", "Lease agreement"), ("licence", "Licence"),
                 ("registration", "Registration"), ("insurance", "Insurance"), ("noc", "NOC / clearance"),
                 ("other", "Other")]

    farm = models.ForeignKey(LayerFarm, on_delete=models.CASCADE, related_name="documents")
    doc_type = models.CharField(max_length=12, choices=DOC_TYPES, default="other")
    title = models.CharField(max_length=150)
    file = models.FileField(upload_to="layer/farms/documents/%Y/%m/", storage=private_media_storage)
    valid_until = models.DateField(null=True, blank=True, help_text="When it expires, if it does.")
    uploaded_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    uploaded_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["doc_type", "-uploaded_at"]

    def __str__(self):
        return f"{self.farm.name}: {self.title}"

    @property
    def expired(self):
        return bool(self.valid_until and self.valid_until < date.today())


class LayerShed(NumberedModel, AuditModel):
    """A house on a layer farm, with the capacity birds are checked against."""

    NUMBER_PREFIX = "LS-"

    SHED_TYPES = [("brooder", "Brooder"), ("grower", "Grower / Pullet"),
                  ("layer", "Layer"), ("quarantine", "Quarantine")]
    HOUSING = [("cage", "Cage"), ("floor", "Floor / Deep litter"),
               ("aviary", "Aviary"), ("free_range", "Free range")]
    FEEDERS = [("chain", "Chain feeder"), ("pan", "Pan feeder"), ("trough", "Trough / linear"),
               ("trolley", "Feed trolley"), ("manual", "Manual"), ("other", "Other")]
    DRINKERS = [("nipple", "Nipple"), ("cup", "Cup"), ("bell", "Bell"), ("channel", "Channel / trough"),
                ("manual", "Manual"), ("other", "Other")]
    EGG_SYSTEMS = [("manual", "Manual"), ("semi_automatic", "Semi-automatic"), ("belt", "Egg belt (automatic)")]

    code = models.CharField(max_length=20, unique=True, editable=False, blank=True)
    farm = models.ForeignKey(LayerFarm, on_delete=models.PROTECT, related_name="sheds")
    name = models.CharField(max_length=80)
    shed_type = models.CharField(max_length=12, choices=SHED_TYPES, default="layer")
    housing = models.CharField(max_length=12, choices=HOUSING, default="cage")
    length_ft = models.DecimalField(max_digits=7, decimal_places=2, null=True, blank=True,
                                    validators=[MinValueValidator(Decimal("0"))])
    width_ft = models.DecimalField(max_digits=7, decimal_places=2, null=True, blank=True,
                                   validators=[MinValueValidator(Decimal("0"))])
    area_sqft = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True,
                                    editable=False)
    capacity = models.PositiveIntegerField(
        default=0, help_text="Most birds this shed may hold. 0 means no limit is enforced.")
    # How the shed is fitted out. Individual machines, with serial numbers and condition, are kept in
    # Equipment Master and sensors in Shed Sensors; these only describe the arrangement.
    feeder_type = models.CharField("Feeder type", max_length=10, choices=FEEDERS, blank=True)
    feeder_count = models.PositiveIntegerField("Feeders", null=True, blank=True,
                                               help_text="Number of feeder points or lines.")
    drinker_type = models.CharField("Drinker type", max_length=10, choices=DRINKERS, blank=True)
    drinker_count = models.PositiveIntegerField("Drinkers", null=True, blank=True,
                                                help_text="Number of drinker points or lines.")
    egg_collection_system = models.CharField("Egg collection", max_length=16, choices=EGG_SYSTEMS, blank=True)
    remarks = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["farm__name", "name"]
        constraints = [
            models.UniqueConstraint(fields=["farm", "name"], name="layer_shed_unique_name_per_farm"),
        ]

    def __str__(self):
        return f"{self.farm.name} / {self.name}"

    def save(self, *args, **kwargs):
        if self.length_ft and self.width_ft:
            self.area_sqft = (Decimal(str(self.length_ft)) * Decimal(str(self.width_ft))).quantize(Decimal("0.01"))
        else:
            self.area_sqft = None
        super().save(*args, **kwargs)


class LayerFarmAccess(models.Model):
    """Restricts a user group to some Layer farms, within any units it is limited to.

    As with ``LayerBranchAccess``: no row means no farm limit, and a row with no farms permits none.
    """

    group = models.OneToOneField(Group, on_delete=models.CASCADE, related_name="layer_farm_access")
    farms = models.ManyToManyField(LayerFarm, blank=True, related_name="+")

    def __str__(self):
        return f"{self.group} -> {self.farms.count()} farm(s)"


class LayerShedAccess(models.Model):
    """Restricts a user group to some Layer sheds, within any units and farms it is limited to.

    No row means no shed limit, and a row with no sheds permits none.
    """

    group = models.OneToOneField(Group, on_delete=models.CASCADE, related_name="layer_shed_access")
    sheds = models.ManyToManyField(LayerShed, blank=True, related_name="+")

    def __str__(self):
        return f"{self.group} -> {self.sheds.count()} shed(s)"


class LayerBreed(NumberedModel, AuditModel):
    NUMBER_PREFIX = "LB-"

    EGG_COLOURS = [("white", "White"), ("brown", "Brown"), ("tinted", "Tinted")]

    code = models.CharField(max_length=20, unique=True, editable=False, blank=True)
    name = models.CharField(max_length=80, unique=True, help_text="e.g. Hy-Line W-36")
    strain = models.CharField(max_length=80, blank=True)
    egg_colour = models.CharField(max_length=8, choices=EGG_COLOURS, default="white")
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class LayerProductionStandard(AuditModel):
    """A versioned set of benchmark values for one breed.

    Benchmarks are data, never code. A standard is edited while Draft, becomes
    read-only once Active, and is replaced by a new version rather than
    altered — so a report run last year can be reproduced from the version that
    was in force then.
    """

    DRAFT, ACTIVE, RETIRED = "draft", "active", "retired"
    STATUSES = [(DRAFT, "Draft"), (ACTIVE, "Active"), (RETIRED, "Retired")]

    breed = models.ForeignKey(LayerBreed, on_delete=models.PROTECT, related_name="standards")
    version = models.PositiveIntegerField(editable=False)
    name = models.CharField(max_length=120, blank=True,
                            help_text="Source, e.g. 'Hy-Line W-36 guide 2024'.")
    effective_from = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=8, choices=STATUSES, default=DRAFT, editable=False)
    activated_at = models.DateTimeField(null=True, blank=True, editable=False)
    remarks = models.TextField(blank=True)
    # Benchmarks that drive stage and transfer readiness. They live on the
    # versioned standard, not in code, so changing them means a new version.
    brooding_weeks = models.PositiveSmallIntegerField(
        default=6, help_text="Birds are in the brooding stage until this age (weeks).")
    laying_start_week = models.PositiveSmallIntegerField(
        default=18, help_text="Birds are in the laying stage from this age (weeks).")
    transfer_age_weeks = models.PositiveSmallIntegerField(
        default=16, help_text="Earliest age (weeks) at which pullets are ready to move to a layer house.")
    min_uniformity_pct = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal("80"),
        validators=[MinValueValidator(0), MaxValueValidator(100)],
        help_text="Flock uniformity needed before transfer.")
    weight_tolerance_pct = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal("10"),
        validators=[MinValueValidator(0), MaxValueValidator(100)],
        help_text="How far (%) body weight may sit below standard before transfer is held back.")

    class Meta:
        ordering = ["breed__name", "-version"]
        constraints = [
            models.UniqueConstraint(fields=["breed", "version"], name="layer_standard_unique_version"),
        ]

    def __str__(self):
        return f"{self.breed.name} v{self.version}"

    def save(self, *args, **kwargs):
        if not self.version:
            last = (LayerProductionStandard.objects.filter(breed=self.breed)
                    .aggregate(m=models.Max("version"))["m"] or 0)
            self.version = last + 1
        super().save(*args, **kwargs)

    @property
    def is_editable(self):
        return self.status == self.DRAFT


class LayerProductionStandardLine(models.Model):
    """Benchmark values for one age (in weeks). Every value is optional because
    rearing weeks carry weight and feed but no production."""

    standard = models.ForeignKey(LayerProductionStandard, on_delete=models.CASCADE,
                                 related_name="lines")
    age_weeks = models.PositiveSmallIntegerField(validators=[MaxValueValidator(150)])
    hen_day_pct = models.DecimalField(max_digits=5, decimal_places=2, null=True, blank=True,
                                      validators=[MinValueValidator(0), MaxValueValidator(100)])
    hen_housed_eggs = models.DecimalField(
        max_digits=6, decimal_places=1, null=True, blank=True, validators=[MinValueValidator(0)],
        help_text="Cumulative eggs per hen housed.")
    egg_weight_g = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True,
                                       validators=[MinValueValidator(0)])
    body_weight_g = models.DecimalField(max_digits=7, decimal_places=1, null=True, blank=True,
                                        validators=[MinValueValidator(0)])
    feed_g_per_bird_day = models.DecimalField(max_digits=6, decimal_places=1, null=True,
                                              blank=True, validators=[MinValueValidator(0)])
    cum_mortality_pct = models.DecimalField(max_digits=5, decimal_places=2, null=True,
                                            blank=True,
                                            validators=[MinValueValidator(0), MaxValueValidator(100)])
    lighting_hours = models.DecimalField(max_digits=4, decimal_places=1, null=True, blank=True,
                                         validators=[MinValueValidator(0), MaxValueValidator(24)],
                                         help_text="Lighting programme: hours of light per day.")

    class Meta:
        ordering = ["age_weeks"]
        constraints = [
            models.UniqueConstraint(fields=["standard", "age_weeks"],
                                    name="layer_standard_line_unique_age"),
        ]

    def __str__(self):
        return f"{self.standard} wk {self.age_weeks}"


# --------------------------------------------------------------------------
# workflow configuration and rights
# --------------------------------------------------------------------------
CHICK_RECEIPT, PLACEMENT = "chick_receipt", "placement"
DAILY_RECORD, FEED_CONSUMPTION = "daily_record", "feed_consumption"
WEIGHT_RECORD, HEALTH_EVENT = "weight_record", "health_event"
EGG_COLLECTION, EGG_GRADING = "egg_collection", "egg_grading"
EGG_INSPECTION, EGG_PACKING = "egg_inspection", "egg_packing"
EGG_SALE, EGG_SALE_RETURN = "egg_sale", "egg_sale_return"
CUSTOMER_RECEIPT, BIRD_SALE, FLOCK_CLOSURE = "customer_receipt", "bird_sale", "flock_closure"
FLOCK_EXPENSE = "flock_expense"
BIRD_TRANSFER, EGG_TRANSFER, STOCK_VERIFICATION = "bird_transfer", "egg_transfer", "stock_verification"
SALES_ORDER = "sales_order"
EGG_DISPATCH = "egg_dispatch"
DOC_TYPES = [(CHICK_RECEIPT, "Chick Receipt"), (PLACEMENT, "Placement"),
             (DAILY_RECORD, "Daily Record"), (FEED_CONSUMPTION, "Feed Consumption"),
             (WEIGHT_RECORD, "Weight Record"), (HEALTH_EVENT, "Vaccination & Medicine"),
             (EGG_COLLECTION, "Egg Collection"), (EGG_GRADING, "Egg Grading"),
             (EGG_INSPECTION, "Egg Inspection"), (EGG_PACKING, "Egg Packing"),
             (EGG_SALE, "Egg Sale"), (EGG_SALE_RETURN, "Egg Sale Return"),
             (CUSTOMER_RECEIPT, "Customer Receipt"), (BIRD_SALE, "Spent Hen Sale"),
             (FLOCK_CLOSURE, "Flock Closure"), (FLOCK_EXPENSE, "Flock Expense"),
             (BIRD_TRANSFER, "Bird Transfer"), (EGG_TRANSFER, "Egg Transfer"),
             (STOCK_VERIFICATION, "Stock Verification"), (SALES_ORDER, "Sales Order"),
             (EGG_DISPATCH, "Egg Dispatch")]


#: A production standard is a master, not a workflow document, but changing or deleting one that is in use is
#: guarded like a posted document: its own right (closed by default) and a logged reason.
STANDARD_DOC = "production_standard"
PERMISSION_TYPES = DOC_TYPES + [(STANDARD_DOC, "Production Standard in use (edit / delete)")]


class LayerWorkflowConfig(models.Model):
    """Which approval steps a document type needs. Draft -> Submitted ->
    [Verified] -> [Approved] -> Posted; the bracketed steps are optional per
    type, so approvals are not forced on every transaction."""

    doc_type = models.CharField(max_length=20, choices=DOC_TYPES, unique=True)
    require_verify = models.BooleanField(default=False)
    require_approve = models.BooleanField(default=False)
    separate_checker = models.BooleanField(
        "checked by a different person", default=False,
        help_text="Whoever created or submitted an entry may not verify or approve it.")
    updated_at = models.DateTimeField(auto_now=True)

    def __str__(self):
        return self.get_doc_type_display()

    @classmethod
    def for_doc(cls, doc_type):
        obj, _ = cls.objects.get_or_create(doc_type=doc_type)
        return obj


class LayerWorkflowPermission(models.Model):
    """What a group may do to a document type, beyond seeing and editing it
    (which the ordinary Web-Access matrix already decides)."""

    ACTIONS = ["submit", "verify", "approve", "post", "cancel", "export", "edit", "delete"]

    group = models.ForeignKey(Group, on_delete=models.CASCADE, related_name="layer_workflow_perms")
    doc_type = models.CharField(max_length=20, choices=PERMISSION_TYPES)
    can_submit = models.BooleanField(default=False)
    can_verify = models.BooleanField(default=False)
    can_approve = models.BooleanField(default=False)
    can_post = models.BooleanField(default=False)
    can_cancel = models.BooleanField(default=False)
    can_export = models.BooleanField(default=False)
    can_edit = models.BooleanField(
        default=False, help_text="Correct a posted document in place (its effects are reversed and re-posted).")
    can_delete = models.BooleanField(
        default=False, help_text="Delete a posted, cancelled or in-review document (its effects are reversed first).")

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["group", "doc_type"], name="layer_workflow_perm_unique"),
        ]

    def __str__(self):
        return f"{self.group} / {self.get_doc_type_display()}"


class LayerUserAccess(models.Model):
    """One person's own Layer settings, set on Layer's Access page. Each part is switched on by itself, and
    where it is on it replaces what the person's groups give for that part; where it is off the groups answer.
    A switch, not the presence of ticks: settings saved with nothing ticked must give nothing, and never fall
    back to the groups.

    The unit, farm and shed lists narrow one another as a group's do (see ``layer.scoping``). A level that is
    not limited is open; a limited level with nothing listed permits nothing.
    """

    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name="layer_access")
    own_screens = models.BooleanField(default=False)
    own_approvals = models.BooleanField(default=False)
    own_places = models.BooleanField(default=False)
    limit_units = models.BooleanField(default=False)
    limit_farms = models.BooleanField(default=False)
    limit_sheds = models.BooleanField(default=False)
    units = models.ManyToManyField("layer.LayerBranch", blank=True, related_name="+")
    farms = models.ManyToManyField("layer.LayerFarm", blank=True, related_name="+")
    sheds = models.ManyToManyField("layer.LayerShed", blank=True, related_name="+")
    updated_at = models.DateTimeField(auto_now=True)
    updated_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")

    def __str__(self):
        return f"Layer access of {self.user}"


class LayerUserScreenPermission(models.Model):
    """A person's own ticks for one Layer screen. Read only while ``LayerUserAccess.own_screens`` is on, and
    never for someone with personal permissions for the whole ERP: their list in the User module answers."""

    COLUMNS = ["view", "add", "edit", "delete", "print"]

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="layer_screen_perms")
    tab_code = models.CharField(max_length=100)
    can_view = models.BooleanField(default=False)
    can_add = models.BooleanField(default=False)
    can_edit = models.BooleanField(default=False)
    can_delete = models.BooleanField(default=False)
    can_print = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "tab_code"], name="layer_user_screen_unique"),
        ]

    def __str__(self):
        return f"{self.user} / {self.tab_code}"


class LayerUserWorkflowPermission(models.Model):
    """A person's own approval and posted-entry rights for one document type. Read only while
    ``LayerUserAccess.own_approvals`` is on."""

    ACTIONS = LayerWorkflowPermission.ACTIONS

    user = models.ForeignKey(User, on_delete=models.CASCADE, related_name="layer_workflow_perms")
    doc_type = models.CharField(max_length=20, choices=PERMISSION_TYPES)
    can_submit = models.BooleanField(default=False)
    can_verify = models.BooleanField(default=False)
    can_approve = models.BooleanField(default=False)
    can_post = models.BooleanField(default=False)
    can_cancel = models.BooleanField(default=False)
    can_export = models.BooleanField(default=False)
    can_edit = models.BooleanField(default=False)
    can_delete = models.BooleanField(default=False)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=["user", "doc_type"], name="layer_user_workflow_unique"),
        ]

    def __str__(self):
        return f"{self.user} / {self.get_doc_type_display()}"


class LayerPermissionTemplate(AuditModel):
    """A named set of Layer ticks that can be filled into any group on the Access page. It grants
    nothing by itself, and holds no unit, farm or shed lists: those differ from group to group."""

    name = models.CharField(max_length=80, unique=True)
    description = models.CharField(max_length=200, blank=True)
    #: ``{tab code: [web actions]}`` and ``{document type: [workflow actions]}``.
    tabs = models.JSONField(default=dict, blank=True)
    workflow = models.JSONField(default=dict, blank=True)

    class Meta:
        ordering = ["name"]

    def __str__(self):
        return self.name


class LayerDocumentLog(models.Model):
    """Append-only trail of corrections made to documents after they were posted.

    A posted document that is edited or deleted leaves reversing ledger and stock
    entries behind; this row records who did it, why, and what the document held,
    so the document's own number is never lost even after it is deleted.
    """

    EDITED, DELETED = "edited", "deleted"
    ACTIONS = [(EDITED, "Edited"), (DELETED, "Deleted")]

    doc_type = models.CharField(max_length=20, choices=PERMISSION_TYPES, db_index=True)
    doc_id = models.PositiveIntegerField()
    doc_no = models.CharField(max_length=40)
    action = models.CharField(max_length=8, choices=ACTIONS)
    status_before = models.CharField(max_length=10)
    reason = models.CharField(max_length=255)
    detail = models.TextField(blank=True)
    user = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name="+")
    at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["-at", "-id"]
        indexes = [models.Index(fields=["doc_type", "doc_id"])]

    def __str__(self):
        return f"{self.doc_no} {self.get_action_display().lower()}"

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError("The document log is append-only.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("The document log is append-only.")


class WorkflowDocument(AuditModel):
    """Base for documents that move through the approval workflow.

    Only a Draft may be edited or deleted directly. Everything after that is
    changed through ``layer.workflow``: a transition, or - for users holding the
    edit / delete right - ``amend`` and ``remove``, which first reverse the
    document's ledger and stock effects (appending reversing rows, never
    rewriting history) and leave a ``LayerDocumentLog`` entry.
    """

    DRAFT, SUBMITTED, VERIFIED, APPROVED, POSTED, CANCELLED = (
        "draft", "submitted", "verified", "approved", "posted", "cancelled")
    STATUSES = [(DRAFT, "Draft"), (SUBMITTED, "Submitted"), (VERIFIED, "Verified"),
                (APPROVED, "Approved"), (POSTED, "Posted"), (CANCELLED, "Cancelled")]

    DOC_TYPE = None

    status = models.CharField(max_length=10, choices=STATUSES, default=DRAFT,
                              db_index=True, editable=False)
    submitted_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name="+", editable=False)
    submitted_at = models.DateTimeField(null=True, blank=True, editable=False)
    verified_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name="+", editable=False)
    verified_at = models.DateTimeField(null=True, blank=True, editable=False)
    approved_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                    related_name="+", editable=False)
    approved_at = models.DateTimeField(null=True, blank=True, editable=False)
    posted_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                  related_name="+", editable=False)
    posted_at = models.DateTimeField(null=True, blank=True, editable=False)
    cancelled_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                     related_name="+", editable=False)
    cancelled_at = models.DateTimeField(null=True, blank=True, editable=False)
    cancel_reason = models.CharField(max_length=255, blank=True, editable=False)
    reject_reason = models.CharField(max_length=255, blank=True, editable=False)

    # Pictures and PDFs filed against the entry. The relation also takes them away when the entry is deleted.
    attachments = GenericRelation("layer.LayerAttachment")
    #: Where it was entered, if a phone recorded it. Removed with the entry.
    entry_locations = GenericRelation("layer.LayerEntryLocation")

    # Set only by layer.workflow while it performs a transition.
    _workflow_write = False

    class Meta:
        abstract = True

    def full_clean(self, *args, **kwargs):
        """Runs when a form saves a document and when it is submitted, posted or corrected: the one place the
        inactive-farm rules are applied. See ``layer.services.farm_status``."""
        super().full_clean(*args, **kwargs)
        from layer.services import farm_status
        farm_status.check(self)

    @property
    def is_draft(self):
        return self.status == self.DRAFT

    def save(self, *args, **kwargs):
        if self.pk and not self._workflow_write:
            stored = type(self).objects.filter(pk=self.pk).values_list("status", flat=True).first()
            if stored and stored != self.DRAFT:
                raise ValidationError(
                    f"This document is {stored} and can no longer be edited. "
                    "A posted document is corrected by cancelling it.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        if self.status != self.DRAFT and not self._workflow_write:
            raise ValidationError(
                "Only a draft can be deleted directly; a posted document is deleted "
                "through the workflow, which reverses its effects first.")
        return super().delete(*args, **kwargs)


# --------------------------------------------------------------------------
# flock, receipt, placement
# --------------------------------------------------------------------------
class LayerFlock(NumberedModel, AuditModel):
    """One group of birds raised together, from placement to closure."""

    NUMBER_PREFIX = "FL-"

    PLANNED, ACTIVE, CLOSED = "planned", "active", "closed"
    STATUSES = [(PLANNED, "Planned"), (ACTIVE, "Active"), (CLOSED, "Closed")]

    code = models.CharField(max_length=20, unique=True, editable=False, blank=True)
    name = models.CharField(max_length=80, unique=True, help_text="Your own flock number, e.g. F-2026-01.")
    farm = models.ForeignKey(LayerFarm, on_delete=models.PROTECT, related_name="flocks")
    breed = models.ForeignKey(LayerBreed, on_delete=models.PROTECT, related_name="flocks")
    hatch_date = models.DateField(null=True, blank=True,
                                  help_text="Used to work out bird age. Falls back to the first placement date when blank.")
    hatchery = models.ForeignKey("hatchery_master.Hatchery", on_delete=models.SET_NULL,
                                 null=True, blank=True, related_name="+")
    is_opening_balance = models.BooleanField(
        default=False, help_text="Birds already on the farm when the system went live.")
    opening_eggs_laid = models.PositiveBigIntegerField(
        default=0, help_text="Eggs this flock had already laid before the system went live "
                             "(opening-balance flocks only). Counted in eggs per hen housed.")
    status = models.CharField(max_length=8, choices=STATUSES, default=PLANNED, editable=False)
    remarks = models.TextField(blank=True)

    class Meta:
        ordering = ["-created_at"]

    def __str__(self):
        return f"{self.name} ({self.code})"

    def save(self, *args, **kwargs):
        # ``status`` is moved only by the placement/closure services (which use
        # queryset updates). A form or script holding a copy loaded before a
        # placement posted must not write its stale status back over the real one.
        if self.pk:
            stored = type(self).objects.filter(pk=self.pk).values_list("status", flat=True).first()
            if stored:
                self.status = stored
        super().save(*args, **kwargs)

    def farm_label(self):
        """The farm or farms it is on now; ``farm`` is only where it started."""
        from layer.services import flock as flock_svc
        return flock_svc.farm_label(self)

    def age_base_date(self):
        if self.hatch_date:
            return self.hatch_date
        placed = [LayerBirdLedger.PLACEMENT, LayerBirdLedger.OPENING]
        return self.first_arrivals([self.pk], placed).get(self.pk)

    @staticmethod
    def first_arrivals(flock_ids, movements=None):
        """``{flock id: the first day birds came in and are still on the books}``. The bird ledger is append-only:
        a cancelled or corrected entry keeps its line and gains its opposite, so a day counts only while it
        still adds up to birds coming in."""
        rows = LayerBirdLedger.objects.filter(flock_id__in=flock_ids)
        if movements:
            rows = rows.filter(movement_type__in=movements)
        found = {}
        for row in (rows.values("flock_id", "date", "movement_type").annotate(birds=Sum("quantity"))
                    .filter(birds__gt=0).order_by("date")):
            found.setdefault(row["flock_id"], row["date"])
        return found

    def age_days(self, as_of=None):
        base = self.age_base_date()
        if not base:
            return None
        return max(((as_of or timezone.localdate()) - base).days, 0)

    def age_weeks(self, as_of=None):
        days = self.age_days(as_of)
        return None if days is None else days // 7

    def live_birds(self, as_of=None):
        qs = self.ledger.all()
        if as_of:
            qs = qs.filter(date__lte=as_of)
        return qs.aggregate(t=Sum("quantity"))["t"] or 0

    def birds_housed(self):
        """Birds this flock has taken in: placed or opened, plus those received from other flocks. Birds moved
        out to another flock are not taken off, so its mortality percentage is not raised by birds that left
        alive."""
        placed = (self.ledger.filter(movement_type__in=[LayerBirdLedger.PLACEMENT, LayerBirdLedger.OPENING])
                  .aggregate(t=Sum("quantity"))["t"] or 0)
        return placed + self.birds_received()

    def _flock_moves(self, arriving):
        """The ledger rows of moves into this flock (or out of it), their reversals included."""
        sign = {"quantity__gt": 0} if arriving else {"quantity__lt": 0}
        undone = {"quantity__lt": 0} if arriving else {"quantity__gt": 0}
        rows = self.ledger.filter(movement_type=LayerBirdLedger.FLOCK_MOVE).filter(
            models.Q(is_reversal=False, **sign) | models.Q(is_reversal=True, **undone))
        return rows.aggregate(t=Sum("quantity"))["t"] or 0

    def birds_received(self):
        return self._flock_moves(arriving=True)

    def birds_given(self):
        return -self._flock_moves(arriving=False)


class LayerChickReceipt(NumberedModel, WorkflowDocument):
    """Day-old chicks received against a flock. A flock may have several."""

    NUMBER_FIELD = "receipt_no"
    NUMBER_PREFIX = "LCR-"
    NUMBER_WIDTH = 5
    DOC_TYPE = CHICK_RECEIPT

    receipt_no = models.CharField(max_length=20, unique=True, editable=False, blank=True)
    date = models.DateField(default=timezone.localdate, help_text="Purchase / receipt date.")
    flock = models.ForeignKey(LayerFlock, on_delete=models.PROTECT, related_name="receipts")
    supplier = models.ForeignKey("purchase.Supplier", on_delete=models.PROTECT, related_name="+")
    hatchery = models.ForeignKey("hatchery_master.Hatchery", on_delete=models.SET_NULL,
                                 null=True, blank=True, related_name="+")
    hatch_date = models.DateField(null=True, blank=True)
    qty_received = models.PositiveIntegerField(validators=[MinValueValidator(1)],
                                               help_text="Chargeable birds.")
    free_qty = models.PositiveIntegerField(default=0, help_text="Free birds supplied on top.")
    initial_mortality = models.PositiveIntegerField(default=0,
                                                    help_text="Dead on arrival / in transit.")
    rate = models.DecimalField(max_digits=10, decimal_places=2, default=0,
                               validators=[MinValueValidator(Decimal("0"))])
    amount = models.DecimalField(max_digits=14, decimal_places=2, default=0, editable=False)
    invoice_no = models.CharField(max_length=60, blank=True)
    invoice_file = models.FileField(upload_to="layer/receipts/%Y/%m/", blank=True)
    vet_certificate = models.FileField(upload_to="layer/receipts/%Y/%m/", blank=True)
    vaccination_certificate = models.FileField(upload_to="layer/receipts/%Y/%m/", blank=True)
    purchase_ref = models.ForeignKey(
        "purchase.ChicksPurchase", on_delete=models.SET_NULL, null=True, blank=True,
        related_name="+", help_text="Optional link to the purchase entry in the Purchase module.")
    narration = models.TextField(blank=True)
    narration_source = models.CharField(max_length=6, default="AUTO", editable=False)
    remarks = models.TextField(blank=True)

    class Meta:
        ordering = ["-date", "-id"]
        constraints = [
            models.CheckConstraint(check=models.Q(initial_mortality__lte=models.F("qty_received") + models.F("free_qty")),
                                   name="layer_receipt_mortality_within_received"),
        ]

    def __str__(self):
        return self.receipt_no or "Chick receipt"

    @property
    def net_birds(self):
        return (self.qty_received or 0) + (self.free_qty or 0) - (self.initial_mortality or 0)

    def placed_birds(self, statuses=(WorkflowDocument.POSTED,), exclude_pk=None):
        qs = self.placements.filter(status__in=statuses)
        if exclude_pk:
            qs = qs.exclude(pk=exclude_pk)
        return qs.aggregate(t=Sum("quantity"))["t"] or 0

    def unplaced_birds(self):
        return self.net_birds - self.placed_birds()

    def clean(self):
        from layer.services import farm_status
        if (self.flock_id and self.flock.status == LayerFlock.CLOSED
                and not farm_status.unchanged(self, "flock")):
            raise ValidationError({"flock": "This flock is closed, so no more chicks can be received for it."})
        if self.initial_mortality and self.initial_mortality > (self.qty_received or 0) + (self.free_qty or 0):
            raise ValidationError({"initial_mortality": "Mortality cannot exceed the birds received."})
        if self.hatch_date and self.date and self.hatch_date > self.date:
            raise ValidationError({"hatch_date": "Hatch date cannot be after the receipt date."})

    def save(self, *args, **kwargs):
        self.amount = (Decimal(self.qty_received or 0) * Decimal(str(self.rate or 0))).quantize(Decimal("0.01"))
        if self.narration_source != "MANUAL":
            from layer.services.narration import chick_receipt_narration
            self.narration = chick_receipt_narration(self)
        super().save(*args, **kwargs)

    # workflow hooks -------------------------------------------------------
    def on_post(self, user):
        """Posting a receipt makes its birds available to place; it moves none. Its amount goes to the
        accounts when cost posting is on."""
        from layer.services import posting
        if self.net_birds <= 0:
            raise ValidationError("A receipt with no live birds cannot be posted.")
        posting.post_chick_cost(self, user)

    def on_cancel(self, user):
        from layer.services import posting
        live = self.placements.exclude(status=WorkflowDocument.CANCELLED).exists()
        if live:
            raise ValidationError(
                "Birds from this receipt have been placed. Cancel those placements first.")
        posting.reverse(self, user, reason=f"{self.receipt_no} cancelled")


class LayerPlacement(NumberedModel, WorkflowDocument):
    """Birds put into one shed. A receipt may be placed in parts and across
    several sheds; an opening-balance placement carries birds that were already
    on the farm and has no receipt."""

    NUMBER_FIELD = "placement_no"
    NUMBER_PREFIX = "LPL-"
    NUMBER_WIDTH = 5
    DOC_TYPE = PLACEMENT

    FROM_RECEIPT, OPENING = "receipt", "opening"
    KINDS = [(FROM_RECEIPT, "From chick receipt"), (OPENING, "Opening balance")]

    placement_no = models.CharField(max_length=20, unique=True, editable=False, blank=True)
    date = models.DateField(default=timezone.localdate)
    flock = models.ForeignKey(LayerFlock, on_delete=models.PROTECT, related_name="placements")
    kind = models.CharField(max_length=8, choices=KINDS, default=FROM_RECEIPT)
    receipt = models.ForeignKey(LayerChickReceipt, on_delete=models.PROTECT, null=True,
                                blank=True, related_name="placements")
    shed = models.ForeignKey(LayerShed, on_delete=models.PROTECT, related_name="placements")
    quantity = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    narration = models.TextField(blank=True)
    narration_source = models.CharField(max_length=6, default="AUTO", editable=False)
    remarks = models.TextField(blank=True)

    class Meta:
        ordering = ["-date", "-id"]
        constraints = [
            models.CheckConstraint(
                check=(models.Q(kind="receipt", receipt__isnull=False)
                       | models.Q(kind="opening", receipt__isnull=True)),
                name="layer_placement_kind_matches_receipt"),
        ]

    def __str__(self):
        return self.placement_no or "Placement"

    def clean(self):
        errors = {}
        if self.flock_id and self.shed_id:
            from layer.services import flock as flock_svc
            allowed = flock_svc.farms_holding(self.flock, self.date) or {self.flock.farm_id}
            if self.shed.farm_id not in allowed:
                errors["shed"] = ("Birds can be placed only on a farm where this flock has birds, or on its "
                                  "starting farm while it has none.")
        if self.kind == self.FROM_RECEIPT:
            if not self.receipt_id:
                errors["receipt"] = "Choose the chick receipt these birds came from."
            elif self.flock_id and self.receipt.flock_id != self.flock_id:
                errors["receipt"] = "That receipt belongs to a different flock."
        else:
            if self.receipt_id:
                errors["receipt"] = "An opening-balance placement has no receipt."
            if self.flock_id and not self.flock.is_opening_balance:
                errors["kind"] = "Only a flock marked as an opening balance can take opening birds."
        from layer.services import farm_status
        if self.shed_id and not self.shed.is_active and not farm_status.unchanged(self, "shed"):
            errors["shed"] = "This shed is inactive."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.narration_source != "MANUAL":
            from layer.services.narration import placement_narration
            self.narration = placement_narration(self)
        super().save(*args, **kwargs)

    # workflow hooks -------------------------------------------------------
    def _write_ledger(self, user, sign, reversal):
        LayerBirdLedger.objects.create(
            date=self.date, flock=self.flock, shed=self.shed, quantity=sign * self.quantity,
            movement_type=(LayerBirdLedger.OPENING if self.kind == self.OPENING
                           else LayerBirdLedger.PLACEMENT),
            is_reversal=reversal, created_by=user,
            source_content_type=ContentType.objects.get_for_model(LayerPlacement),
            source_object_id=self.pk)

    def on_post(self, user):
        """Put the birds in the shed. Runs inside the workflow transaction.

        Both the flock and the shed are row-locked first and every limit is
        re-read under that lock, so two placements into the same shed cannot
        each pass a capacity check the other has already used up.
        """
        from layer.services import flock as flock_svc

        flock_svc.lock_flock_and_shed(self.flock_id, self.shed_id)
        if self.flock.status == LayerFlock.CLOSED:
            raise ValidationError("This flock is closed. Cancel its flock closure first if this entry still has to be made or changed.")
        if self.shed.capacity:
            current = flock_svc.shed_birds(self.shed_id)
            if current + self.quantity > self.shed.capacity:
                raise ValidationError(
                    f"{self.shed.name} holds {current:,} of {self.shed.capacity:,} birds; "
                    f"{self.quantity:,} more would exceed its capacity.")
        if self.kind == self.FROM_RECEIPT:
            receipt = LayerChickReceipt.objects.select_for_update().get(pk=self.receipt_id)
            if receipt.status != WorkflowDocument.POSTED:
                raise ValidationError("The chick receipt must be posted before its birds are placed.")
            already = receipt.placed_birds(exclude_pk=self.pk)
            if already + self.quantity > receipt.net_birds:
                raise ValidationError(
                    f"Receipt {receipt.receipt_no} has {receipt.net_birds - already:,} birds "
                    f"left to place; this placement is for {self.quantity:,}.")
        self._write_ledger(user, +1, reversal=False)
        flock_svc.refresh_flock_status(self.flock)

    def on_cancel(self, user):
        """Take the birds back out with a reversing entry. Refused when later
        events have already used them, so a count can never go negative."""
        from layer.services import flock as flock_svc

        flock_svc.lock_flock_and_shed(self.flock_id, self.shed_id)
        in_shed = (LayerBirdLedger.objects.filter(flock_id=self.flock_id, shed_id=self.shed_id)
                   .aggregate(t=Sum("quantity"))["t"] or 0)
        if in_shed - self.quantity < 0:
            raise ValidationError(
                f"Only {in_shed:,} birds of this flock are in {self.shed.name}; "
                f"cancelling would remove {self.quantity:,}.")
        self._write_ledger(user, -1, reversal=True)
        flock_svc.refresh_flock_status(self.flock)


class LayerBirdLedger(models.Model):
    """Append-only record of every change to a flock's bird count.

    Rows are only ever inserted. Cancelling a posted document inserts rows of
    the opposite sign (``is_reversal``) rather than touching the originals, so
    the history of what was believed and when is never lost.
    """

    PLACEMENT, OPENING, MORTALITY, CULLING = "placement", "opening", "mortality", "culling"
    SALE, TRANSFER = "sale", "transfer"
    #: Birds that died between two farms. Part of the flock's mortality, but not of any day's record.
    TRANSIT = "transit"
    #: Birds moved out of one flock and into another. Apart from TRANSFER, which keeps a flock's birds its own.
    FLOCK_MOVE = "flock_move"
    MOVEMENTS = [(PLACEMENT, "Placement"), (OPENING, "Opening balance"),
                 (MORTALITY, "Mortality"), (CULLING, "Culling"), (SALE, "Sale"),
                 (TRANSFER, "Transfer"), (TRANSIT, "Died on the way"), (FLOCK_MOVE, "Moved between flocks")]

    date = models.DateField(db_index=True)
    flock = models.ForeignKey(LayerFlock, on_delete=models.PROTECT, related_name="ledger")
    shed = models.ForeignKey(LayerShed, on_delete=models.PROTECT, related_name="ledger")
    movement_type = models.CharField(max_length=12, choices=MOVEMENTS)
    quantity = models.IntegerField(help_text="Signed: positive adds birds, negative removes them.")
    is_reversal = models.BooleanField(default=False)
    source_content_type = models.ForeignKey(ContentType, on_delete=models.PROTECT, related_name="+")
    source_object_id = models.PositiveIntegerField()
    source = GenericForeignKey("source_content_type", "source_object_id")
    created_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["date", "id"]
        indexes = [
            models.Index(fields=["flock", "shed", "date"]),
            models.Index(fields=["source_content_type", "source_object_id"]),
        ]
        constraints = [
            models.CheckConstraint(check=~models.Q(quantity=0), name="layer_ledger_nonzero"),
        ]

    def __str__(self):
        return f"{self.date} {self.flock_id}/{self.shed_id} {self.quantity:+d}"

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError("Bird ledger rows are append-only.")
        # A closed flock has no birds. Every change to a count passes here - posting, and the reversals made by
        # cancelling, correcting or deleting an entry - so none of them can bring birds back to a closed flock.
        # Closing and reopening write no rows.
        closed = LayerFlock.objects.filter(pk=self.flock_id, status=LayerFlock.CLOSED).values_list("name", flat=True)
        for name in closed:
            raise ValidationError(f"Flock {name} is closed. Cancel its flock closure first, "
                                  "then change or remove this entry.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Bird ledger rows are append-only.")


# --------------------------------------------------------------------------
# Phase 2: rearing (brooding and growing)
# --------------------------------------------------------------------------
def write_ledger(source, flock, shed, date, movement, quantity, user, reversal=False):
    """Append one bird-ledger row for ``source`` (a document)."""
    return LayerBirdLedger.objects.create(
        date=date, flock=flock, shed=shed, movement_type=movement, quantity=quantity,
        is_reversal=reversal, created_by=user,
        source_content_type=ContentType.objects.get_for_model(type(source)),
        source_object_id=source.pk)


class LayerStockSettings(models.Model):
    """The accounts Layer's generated stock issues are labelled with.

    A stock issue in the inventory module carries a chart-of-account label, so
    Layer cannot post a feed or medicine issue until it is told which. One row.
    """

    feed_account = models.ForeignKey("account.ChartOfAccount", on_delete=models.PROTECT, null=True,
                                     blank=True, related_name="+",
                                     help_text="Account for feed issued to flocks.")
    medicine_account = models.ForeignKey("account.ChartOfAccount", on_delete=models.PROTECT, null=True,
                                         blank=True, related_name="+",
                                         help_text="Account for vaccines and medicines issued to flocks.")
    egg_account = models.ForeignKey("account.ChartOfAccount", on_delete=models.PROTECT, null=True,
                                    blank=True, related_name="+",
                                    help_text="Account for eggs received into and issued from the egg store.")
    packing_account = models.ForeignKey("account.ChartOfAccount", on_delete=models.PROTECT, null=True,
                                        blank=True, related_name="+",
                                        help_text="Account for packing material issued.")
    ungraded_egg_item = models.ForeignKey(
        "inventory.Item", on_delete=models.PROTECT, null=True, blank=True, related_name="+",
        help_text="Inventory item that holds eggs between collection and grading.")
    max_defect_pct = models.DecimalField(
        max_digits=5, decimal_places=2, default=Decimal("5"),
        validators=[MinValueValidator(0), MaxValueValidator(100)],
        help_text="An egg inspection fails when defects exceed this share of the sample.")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name_plural = "layer stock settings"

    @classmethod
    def get_solo(cls):
        obj = cls.objects.first()
        return obj or cls.objects.create()


class LayerSummarySettings(models.Model):
    """The daily WhatsApp summary: whether it goes, when, to whom, and through which template.

    Off by default. The summary is built from posted documents (see ``layer.services.summary``) and
    sent once a day at ``send_at`` by whatever already runs the alert scan every few minutes. One row.
    """

    enabled = models.BooleanField(default=False, help_text="Send the daily summary.")
    send_at = models.TimeField(default=datetime.time(19, 0), help_text="Send once a day, from this time.")
    recipients = models.TextField(
        blank=True, help_text="One per line: a mobile number, or a name then a number (Ravi, 98765 43210).")
    template_key = models.CharField(
        max_length=100, default="layer.daily_summary",
        help_text="The WhatsApp template (key) to send. Without an active one the text is sent as a plain "
                  "message, which WhatsApp only delivers to people who wrote to you in the last 24 hours.")
    last_sent_on = models.DateField(null=True, blank=True, editable=False)
    last_attempt_at = models.DateTimeField(null=True, blank=True, editable=False)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name_plural = "layer summary settings"

    @classmethod
    def get_solo(cls):
        return cls.objects.first() or cls.objects.create()

    def recipient_list(self):
        """``[(name, number)]`` from the recipients box; a line with no digits is ignored."""
        out = []
        for line in (self.recipients or "").splitlines():
            line = line.strip()
            if not line:
                continue
            name, _sep, number = line.rpartition(",")
            digits = "".join(ch for ch in number if ch.isdigit() or ch == "+")
            if sum(ch.isdigit() for ch in digits) >= 7:
                out.append((name.strip(), digits))
        return out


class LayerStockLink(models.Model):
    """Ties a Layer document to the inventory document it generated.

    Layer never edits stock itself; it creates ordinary Stock Issue / Stock
    Receive documents, and this row is the audit trail between the two. Rows are
    only ever inserted: cancelling adds a ``reversal`` row pointing at the
    Stock Receive that put the stock back.
    """

    ISSUE, RECEIPT, REVERSAL = "issue", "receipt", "reversal"
    KINDS = [(ISSUE, "Stock issue"), (RECEIPT, "Stock receive"), (REVERSAL, "Reversal")]

    source_content_type = models.ForeignKey(ContentType, on_delete=models.PROTECT, related_name="+")
    source_object_id = models.PositiveIntegerField()
    source = GenericForeignKey("source_content_type", "source_object_id")
    kind = models.CharField(max_length=8, choices=KINDS)
    stock_content_type = models.ForeignKey(ContentType, on_delete=models.PROTECT, related_name="+")
    stock_object_id = models.PositiveIntegerField()
    stock_document = GenericForeignKey("stock_content_type", "stock_object_id")
    item = models.ForeignKey("inventory.Item", on_delete=models.PROTECT, related_name="+")
    warehouse = models.ForeignKey("inventory.Warehouse", on_delete=models.PROTECT, related_name="+")
    quantity = models.DecimalField(max_digits=12, decimal_places=3)
    rate = models.DecimalField(max_digits=12, decimal_places=2)
    amount = models.DecimalField(max_digits=14, decimal_places=2)
    reverses = models.ForeignKey("self", on_delete=models.PROTECT, null=True, blank=True,
                                 related_name="reversals", help_text="The link this one undoes.")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ["id"]
        indexes = [models.Index(fields=["source_content_type", "source_object_id"])]

    def __str__(self):
        return f"{self.get_kind_display()} {self.quantity} of {self.item_id}"

    @property
    def moves_stock_in(self):
        """True when this link put stock into the store (a receive, or the
        reversal of an issue)."""
        if self.kind == self.RECEIPT:
            return True
        return self.kind == self.REVERSAL and self.reverses is not None and self.reverses.kind == self.ISSUE

    def save(self, *args, **kwargs):
        if self.pk:
            raise ValidationError("Stock links are append-only.")
        super().save(*args, **kwargs)

    def delete(self, *args, **kwargs):
        raise ValidationError("Stock links are append-only.")


class NarratedDocument(WorkflowDocument):
    """A workflow document that writes its own plain-English narration on save.
    Overwrite it and ``narration_source`` becomes MANUAL, so it stops changing."""

    narration = models.TextField(blank=True)
    narration_source = models.CharField(max_length=6, default="AUTO", editable=False)

    class Meta:
        abstract = True

    def build_narration(self):
        return ""

    def narration_lines(self, *related):
        """The lines a narration names: those typed on a form that is only being previewed
        (``preview_lines``, never saved), else the saved ones."""
        typed = getattr(self, "preview_lines", None)
        if typed is not None:
            return list(typed)
        return list(self.lines.select_related(*related)) if self.pk else []

    def save(self, *args, **kwargs):
        if self.narration_source != "MANUAL":
            self.narration = self.build_narration()
        super().save(*args, **kwargs)


class RearingDocument(NarratedDocument):
    """Common ground of the daily rearing records: one flock, in one shed, on one date."""

    date = models.DateField(default=timezone.localdate)
    flock = models.ForeignKey(LayerFlock, on_delete=models.PROTECT, related_name="+")
    shed = models.ForeignKey(LayerShed, on_delete=models.PROTECT, related_name="+")
    remarks = models.TextField(blank=True)

    class Meta:
        abstract = True
        ordering = ["-date", "-id"]

    def clean(self):
        errors = {}
        if self.flock_id and self.shed_id:
            from layer.services import flock as flock_svc
            if self.shed.farm_id not in flock_svc.farm_ids_on(self.flock, self.date):
                errors["shed"] = "This shed belongs to a different farm than the flock was on that day."
        if self.date and self.date > timezone.localdate():
            errors["date"] = "The date cannot be in the future."
        if self.flock_id and self.flock.status == LayerFlock.CLOSED:
            errors["flock"] = "This flock is closed. Cancel its flock closure first if this entry still has to be made or changed."
        if errors:
            raise ValidationError(errors)

    @property
    def farm(self):
        """Where it happened: the shed's farm, which never changes. Not the flock's, which can be on more
        than one farm over its life - stock, reports and access for this record stay with this farm."""
        return self.shed.farm

    # shared helpers ---------------------------------------------------
    def birds_in_shed(self, upto_date=None, before=False):
        """This flock's birds in this shed from the ledger: up to and including
        ``upto_date`` (default the record date), or strictly before it."""
        if upto_date is None:
            # worked out for a whole page of records at once (services.day_context.warm_birds)
            known = getattr(self, "_birds_before_day" if before else "_birds_on_day", None)
            if known is not None:
                return known
        qs = LayerBirdLedger.objects.filter(flock_id=self.flock_id, shed_id=self.shed_id)
        d = upto_date or self.date
        qs = qs.filter(date__lt=d) if before else qs.filter(date__lte=d)
        return qs.aggregate(t=Sum("quantity"))["t"] or 0

    def lock_flock_and_shed(self):
        from layer.services import flock as flock_svc
        flock_svc.lock_flock_and_shed(self.flock_id, self.shed_id)


class LayerDailyRecord(NumberedModel, RearingDocument):
    """One flock's day in one shed: birds lost and the conditions they lived in.

    Posting moves the bird count (mortality and culling) through the append-only
    ledger. Opening and closing birds are never stored; they are read from the
    ledger, so a back-dated entry can never leave a later day's figures stale.
    """

    NUMBER_FIELD = "record_no"
    NUMBER_PREFIX = "LDR-"
    NUMBER_WIDTH = 5
    DOC_TYPE = DAILY_RECORD

    record_no = models.CharField(max_length=20, unique=True, editable=False, blank=True)
    mortality = models.PositiveIntegerField(default=0)
    culls = models.PositiveIntegerField(default=0)
    water_litres = models.DecimalField(max_digits=10, decimal_places=1, null=True, blank=True,
                                       validators=[MinValueValidator(Decimal("0"))])
    temp_min_c = models.DecimalField(max_digits=4, decimal_places=1, null=True, blank=True)
    temp_max_c = models.DecimalField(max_digits=4, decimal_places=1, null=True, blank=True)
    humidity_pct = models.DecimalField(max_digits=4, decimal_places=1, null=True, blank=True,
                                       validators=[MinValueValidator(0), MaxValueValidator(100)])
    lighting_hours = models.DecimalField(max_digits=4, decimal_places=1, null=True, blank=True,
                                         validators=[MinValueValidator(0), MaxValueValidator(24)])
    supervisor = models.ForeignKey("hr.Employee", on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name="+")
    latitude = models.FloatField(null=True, blank=True)
    longitude = models.FloatField(null=True, blank=True)

    class Meta(RearingDocument.Meta):
        constraints = [
            models.UniqueConstraint(fields=["flock", "shed", "date"], condition=~models.Q(status="cancelled"),
                                    name="layer_daily_record_one_per_shed_day"),
        ]

    def __str__(self):
        return self.record_no or "Daily record"

    def clean(self):
        super().clean()
        if (self.temp_min_c is not None and self.temp_max_c is not None
                and self.temp_min_c > self.temp_max_c):
            raise ValidationError({"temp_min_c": "Minimum temperature is above the maximum."})

    def build_narration(self):
        if not (self.flock_id and self.shed_id):
            return ""
        parts = [f"Daily record for flock {self.flock.name} in {self.shed.name}"]
        if self.date:
            parts[0] += f" on {self.date:%d-%b-%Y}"
        bits = [f"mortality {self.mortality or 0}", f"culling {self.culls or 0}"]
        if self.water_litres is not None:
            bits.append(f"water {self.water_litres} L")
        if self.temp_min_c is not None and self.temp_max_c is not None:
            bits.append(f"temperature {self.temp_min_c}-{self.temp_max_c} C")
        if self.humidity_pct is not None:
            bits.append(f"humidity {self.humidity_pct}%")
        if self.lighting_hours is not None:
            bits.append(f"{self.lighting_hours} h light")
        return parts[0] + ": " + ", ".join(bits) + "."

    @property
    def opening_birds(self):
        return self.birds_in_shed(before=True)

    @property
    def closing_birds(self):
        return self.birds_in_shed()

    @property
    def lost(self):
        return (self.mortality or 0) + (self.culls or 0)

    @property
    def mortality_pct(self):
        opening = self.opening_birds
        return (Decimal(self.lost) * 100 / opening).quantize(Decimal("0.01")) if opening else None

    def on_post(self, user):
        """Take the dead and culled birds off the shed, under the flock/shed lock."""
        self.lock_flock_and_shed()
        lost = self.lost
        if lost:
            on_date = self.birds_in_shed()
            now = self.birds_in_shed(upto_date=date.max)
            if lost > on_date or lost > now:
                raise ValidationError(
                    f"{self.shed.name} holds {min(on_date, now):,} birds of flock {self.flock.name} "
                    f"as of {self.date:%d-%b-%Y}; {lost:,} cannot be removed.")
        if self.mortality:
            write_ledger(self, self.flock, self.shed, self.date, LayerBirdLedger.MORTALITY,
                         -self.mortality, user)
        if self.culls:
            write_ledger(self, self.flock, self.shed, self.date, LayerBirdLedger.CULLING,
                         -self.culls, user)

    def on_cancel(self, user):
        """Put the birds back with reversing entries."""
        self.lock_flock_and_shed()
        if self.mortality:
            write_ledger(self, self.flock, self.shed, self.date, LayerBirdLedger.MORTALITY,
                         self.mortality, user, reversal=True)
        if self.culls:
            write_ledger(self, self.flock, self.shed, self.date, LayerBirdLedger.CULLING,
                         self.culls, user, reversal=True)


class StockLinkedMixin:
    """Behaviour shared by every Layer document that creates inventory documents."""

    def stock_links(self):
        return LayerStockLink.objects.filter(
            source_content_type=ContentType.objects.get_for_model(type(self)), source_object_id=self.pk)

    @property
    def issue_link(self):
        return self.stock_links().filter(kind=LayerStockLink.ISSUE).first()

    def link_exists(self):
        return self.stock_links().filter(kind=LayerStockLink.ISSUE).exists()

    @property
    def number_label(self):
        return str(self)

    def on_cancel(self, user):
        from layer.services import stock
        stock.reverse(self, user)


class StockMovingDocument(StockLinkedMixin, RearingDocument):
    """A rearing document that consumes an inventory item from the farm's store.

    Posting creates an ordinary Stock Issue (through ``layer.services.stock``,
    which applies the inventory module's own stock check and valuation);
    cancelling puts the stock back with a Stock Receive. Subclasses name the
    item, the quantity and which Layer stock account labels the issue.
    """

    ACCOUNT_FIELD = "feed_account"
    ACCOUNT_LABEL = "feed"

    item = models.ForeignKey("inventory.Item", on_delete=models.PROTECT, related_name="+")

    class Meta(RearingDocument.Meta):
        abstract = True

    def stock_quantity(self):
        raise NotImplementedError

    def on_post(self, user):
        from layer.services import stock
        self.lock_flock_and_shed()
        stock.issue(self, self.item, self.stock_quantity(), self.farm.feed_store,
                    getattr(LayerStockSettings.get_solo(), self.ACCOUNT_FIELD), self.ACCOUNT_LABEL, user)
        from layer.services import posting
        posting.post_stock_cost(self, user)

    def on_cancel(self, user):
        from layer.services import posting
        super().on_cancel(user)
        posting.reverse(self, user, reason=f"{self} cancelled")


class LayerFeedConsumption(NumberedModel, StockMovingDocument):
    """Feed given to one flock in one shed on one day, drawn from the farm's
    feed store. Quantity is in kg, as feed stock is held throughout the ERP."""

    NUMBER_FIELD = "consumption_no"
    NUMBER_PREFIX = "LFC-"
    NUMBER_WIDTH = 5
    DOC_TYPE = FEED_CONSUMPTION
    ACCOUNT_FIELD = "feed_account"
    ACCOUNT_LABEL = "feed"

    consumption_no = models.CharField(max_length=20, unique=True, editable=False, blank=True)
    quantity_kg = models.DecimalField(max_digits=10, decimal_places=2,
                                      validators=[MinValueValidator(Decimal("0.01"))])

    class Meta(RearingDocument.Meta):
        pass

    def __str__(self):
        return self.consumption_no or "Feed consumption"

    def stock_quantity(self):
        return self.quantity_kg

    def build_narration(self):
        if not (self.flock_id and self.shed_id and self.item_id):
            return ""
        store = self.farm.feed_store
        text = (f"Issued {self.quantity_kg or 0} kg of {self.item.description or self.item.item_code} "
                f"to flock {self.flock.name} in {self.shed.name}")
        if self.date:
            text += f" on {self.date:%d-%b-%Y}"
        return text + (f" from {store.name}." if store else ".")

    @property
    def grams_per_bird(self):
        birds = self.birds_in_shed()
        return (self.quantity_kg * 1000 / birds).quantize(Decimal("0.1")) if birds else None


class LayerWeightRecord(NumberedModel, RearingDocument):
    """A body-weight sample for one flock in one shed. It moves no birds and no
    stock; it exists to be compared against the breed standard."""

    NUMBER_FIELD = "record_no"
    NUMBER_PREFIX = "LWR-"
    NUMBER_WIDTH = 5
    DOC_TYPE = WEIGHT_RECORD

    record_no = models.CharField(max_length=20, unique=True, editable=False, blank=True)
    sample_size = models.PositiveIntegerField(validators=[MinValueValidator(1)],
                                              help_text="Number of birds weighed.")
    avg_weight_g = models.DecimalField(max_digits=7, decimal_places=1,
                                       validators=[MinValueValidator(Decimal("1"))])
    min_weight_g = models.DecimalField(max_digits=7, decimal_places=1, null=True, blank=True)
    max_weight_g = models.DecimalField(max_digits=7, decimal_places=1, null=True, blank=True)
    uniformity_pct = models.DecimalField(
        max_digits=5, decimal_places=2, null=True, blank=True,
        validators=[MinValueValidator(0), MaxValueValidator(100)],
        help_text="Share of the sample within 10% of the average weight.")

    class Meta(RearingDocument.Meta):
        constraints = [
            models.UniqueConstraint(fields=["flock", "shed", "date"], condition=~models.Q(status="cancelled"),
                                    name="layer_weight_record_one_per_shed_day"),
        ]

    def __str__(self):
        return self.record_no or "Weight record"

    def clean(self):
        super().clean()
        errors = {}
        lo, hi, avg = self.min_weight_g, self.max_weight_g, self.avg_weight_g
        if lo is not None and avg is not None and lo > avg:
            errors["min_weight_g"] = "The lightest bird cannot weigh more than the average."
        if hi is not None and avg is not None and hi < avg:
            errors["max_weight_g"] = "The heaviest bird cannot weigh less than the average."
        if errors:
            raise ValidationError(errors)

    def build_narration(self):
        if not (self.flock_id and self.shed_id):
            return ""
        text = (f"Weighed {self.sample_size or 0} birds of flock {self.flock.name} in {self.shed.name}"
                f"{f' on {self.date:%d-%b-%Y}' if self.date else ''}: average {self.avg_weight_g} g")
        if self.uniformity_pct is not None:
            text += f", uniformity {self.uniformity_pct}%"
        return text + "."

    def on_post(self, user):
        return None

    def on_cancel(self, user):
        return None


class LayerVaccinationSchedule(AuditModel):
    """One planned vaccination: what, at what age, how, and which product.

    A schedule with no breed applies to every breed. It drives the
    "vaccination due" lists and is checked off by posted vaccination events.
    """

    ROUTES = [("water", "Drinking water"), ("eye_drop", "Eye drop"), ("spray", "Spray"),
              ("injection", "Injection"), ("wing_web", "Wing web")]

    name = models.CharField(max_length=120, help_text="e.g. Newcastle + IB (Lasota)")
    breed = models.ForeignKey(LayerBreed, on_delete=models.CASCADE, null=True, blank=True,
                              related_name="vaccination_schedule",
                              help_text="Leave blank to apply to every breed.")
    age_days = models.PositiveSmallIntegerField(help_text="Age in days at which it falls due.")
    route = models.CharField(max_length=10, choices=ROUTES, default="water")
    item = models.ForeignKey("inventory.Item", on_delete=models.PROTECT, null=True, blank=True,
                             related_name="+", help_text="Usual vaccine item from the Inventory master.")
    withdrawal_days = models.PositiveSmallIntegerField(
        default=0, help_text="Days after giving it before eggs may be sold.")
    notes = models.CharField(max_length=255, blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["age_days", "name"]
        constraints = [
            models.UniqueConstraint(fields=["name", "age_days", "breed"], name="layer_vaccination_unique"),
        ]

    def __str__(self):
        return f"{self.name} (day {self.age_days})"


class LayerHealthEvent(NumberedModel, StockMovingDocument):
    """A vaccination or medication given to a flock, drawn from the farm store.

    The withdrawal period runs from the date given; until it ends the flock's
    eggs are flagged as not for sale.
    """

    NUMBER_FIELD = "event_no"
    NUMBER_PREFIX = "LHE-"
    NUMBER_WIDTH = 5
    DOC_TYPE = HEALTH_EVENT
    ACCOUNT_FIELD = "medicine_account"
    ACCOUNT_LABEL = "vaccine and medicine"

    VACCINATION, MEDICINE = "vaccination", "medicine"
    KINDS = [(VACCINATION, "Vaccination"), (MEDICINE, "Medicine / treatment")]

    event_no = models.CharField(max_length=20, unique=True, editable=False, blank=True)
    kind = models.CharField(max_length=12, choices=KINDS, default=VACCINATION)
    schedule = models.ForeignKey(LayerVaccinationSchedule, on_delete=models.PROTECT, null=True,
                                 blank=True, related_name="events",
                                 help_text="The scheduled vaccination this fulfils, if any.")
    quantity = models.DecimalField(max_digits=10, decimal_places=3,
                                   validators=[MinValueValidator(Decimal("0.001"))],
                                   help_text="In the item's stock unit.")
    birds_treated = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    route = models.CharField(max_length=10, choices=LayerVaccinationSchedule.ROUTES, default="water")
    reason = models.CharField(max_length=255, blank=True, help_text="Diagnosis or reason, for a treatment.")
    veterinarian = models.CharField(max_length=120, blank=True)
    batch_no = models.CharField(max_length=60, blank=True)
    withdrawal_days = models.PositiveSmallIntegerField(
        default=0, help_text="Days after this date before eggs may be sold.")

    class Meta(RearingDocument.Meta):
        pass

    def __str__(self):
        return self.event_no or "Health event"

    @property
    def withdrawal_until(self):
        if not self.withdrawal_days or not self.date:
            return None
        from datetime import timedelta
        return self.date + timedelta(days=self.withdrawal_days)

    def stock_quantity(self):
        return self.quantity

    def clean(self):
        super().clean()
        errors = {}
        if self.schedule_id and self.kind != self.VACCINATION:
            errors["schedule"] = "Only a vaccination can fulfil a vaccination schedule."
        if errors:
            raise ValidationError(errors)

    def build_narration(self):
        if not (self.flock_id and self.shed_id and self.item_id):
            return ""
        verb = "Vaccinated" if self.kind == self.VACCINATION else "Treated"
        text = (f"{verb} {self.birds_treated or 0} birds of flock {self.flock.name} in {self.shed.name}"
                f"{f' on {self.date:%d-%b-%Y}' if self.date else ''} with "
                f"{self.item.description or self.item.item_code} ({self.quantity or 0})")
        if self.schedule_id:
            text += f" as scheduled: {self.schedule.name}"
        elif self.reason:
            text += f" for {self.reason}"
        if self.withdrawal_days:
            text += f"; eggs withheld for {self.withdrawal_days} days"
        return text + "."

    def on_post(self, user):
        self.lock_flock_and_shed()
        held = self.birds_in_shed()
        if self.birds_treated > held:
            raise ValidationError(
                f"{self.birds_treated:,} birds treated, but {self.shed.name} holds only {held:,} "
                f"of flock {self.flock.name} on {self.date:%d-%b-%Y}.")
        super().on_post(user)


class LayerShedSensor(AuditModel):
    """Maps an existing environment sensor (Environmental Monitoring) to a shed,
    so brooding temperature and humidity can be read for it."""

    shed = models.ForeignKey(LayerShed, on_delete=models.CASCADE, related_name="sensors")
    sensor = models.ForeignKey("environmental_monitoring.Sensor", on_delete=models.CASCADE,
                               related_name="layer_sheds")
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["shed__farm__name", "shed__name"]
        constraints = [
            models.UniqueConstraint(fields=["shed", "sensor"], name="layer_shed_sensor_unique"),
        ]

    def __str__(self):
        return f"{self.shed} <- {self.sensor.alias or self.sensor.device_id}"


# --------------------------------------------------------------------------
# Phase 3: egg production
# --------------------------------------------------------------------------
class LayerCollectionRound(AuditModel):
    """A time of day eggs are collected: Morning, Noon, Evening. Several rounds a
    day are normal and share one flock population (no duplication)."""

    name = models.CharField(max_length=40, unique=True)
    start_time = models.TimeField(null=True, blank=True)
    sort_order = models.PositiveSmallIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["sort_order", "name"]

    def __str__(self):
        return self.name


class LayerEggGrade(AuditModel):
    """A size grade, defined by weight. Each grade is held in the inventory as its
    own item, so grade-wise and store-wise stock come from the ordinary stock
    reports. Weight bands must not overlap among active grades."""

    code = models.CharField(max_length=10, unique=True)
    name = models.CharField(max_length=60)
    min_weight_g = models.DecimalField(max_digits=5, decimal_places=1, validators=[MinValueValidator(0)])
    max_weight_g = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True,
                                       help_text="Leave blank for 'and above'.")
    item = models.ForeignKey("inventory.Item", on_delete=models.PROTECT, related_name="+",
                             help_text="The inventory item that holds eggs of this grade.")
    sort_order = models.PositiveSmallIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["sort_order", "min_weight_g"]

    def __str__(self):
        return f"{self.code} - {self.name}"

    def clean(self):
        if self.max_weight_g is not None and self.min_weight_g is not None and self.max_weight_g <= self.min_weight_g:
            raise ValidationError({"max_weight_g": "The upper weight must be above the lower weight."})
        if self.is_active and self.min_weight_g is not None:
            hi = self.max_weight_g if self.max_weight_g is not None else Decimal("9999")
            for other in LayerEggGrade.objects.filter(is_active=True).exclude(pk=self.pk):
                o_hi = other.max_weight_g if other.max_weight_g is not None else Decimal("9999")
                if self.min_weight_g < o_hi and other.min_weight_g < hi:
                    raise ValidationError(
                        f"The weight band overlaps grade {other.code} ({other.min_weight_g}-"
                        f"{other.max_weight_g or 'and above'} g).")


class LayerPackUnit(AuditModel):
    """Tray, crate, carton: how many eggs each holds. Configurable, never fixed in code."""

    name = models.CharField(max_length=40, unique=True)
    eggs_per_unit = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["eggs_per_unit", "name"]

    def __str__(self):
        return f"{self.name} ({self.eggs_per_unit} eggs)"


class LayerEggCollection(NumberedModel, StockLinkedMixin, RearingDocument):
    """Eggs collected from one shed in one round, counted by class.

    Several rounds a day share the day's flock population, which is read from the
    bird ledger and never copied. Posting receives the gradeable eggs (good, dirty,
    floor, double-yolk) into the farm's egg store as the ungraded-egg item; cracked,
    broken, soft-shell, abnormal and rejected eggs are written off, not stocked.
    """

    NUMBER_FIELD = "collection_no"
    NUMBER_PREFIX = "LEC-"
    NUMBER_WIDTH = 5
    DOC_TYPE = EGG_COLLECTION

    GRADEABLE = ("good", "dirty", "floor", "double_yolk")
    WASTAGE = ("cracked", "broken", "soft_shell", "abnormal", "rejected")

    collection_no = models.CharField(max_length=20, unique=True, editable=False, blank=True)
    round = models.ForeignKey(LayerCollectionRound, on_delete=models.PROTECT, related_name="+")
    good = models.PositiveIntegerField(default=0)
    dirty = models.PositiveIntegerField(default=0)
    floor = models.PositiveIntegerField(default=0, help_text="Laid outside the nest or cage.")
    double_yolk = models.PositiveIntegerField(default=0)
    cracked = models.PositiveIntegerField(default=0)
    broken = models.PositiveIntegerField(default=0)
    soft_shell = models.PositiveIntegerField(default=0)
    abnormal = models.PositiveIntegerField(default=0)
    rejected = models.PositiveIntegerField(default=0)
    supervisor = models.ForeignKey("hr.Employee", on_delete=models.SET_NULL, null=True, blank=True,
                                   related_name="+")
    latitude = models.FloatField(null=True, blank=True)
    longitude = models.FloatField(null=True, blank=True)

    class Meta(RearingDocument.Meta):
        constraints = [
            models.UniqueConstraint(fields=["flock", "shed", "date", "round"],
                                    condition=~models.Q(status="cancelled"),
                                    name="layer_egg_collection_one_per_round"),
        ]

    def __str__(self):
        return self.collection_no or "Egg collection"

    @property
    def gradeable(self):
        return sum(getattr(self, f) or 0 for f in self.GRADEABLE)

    @property
    def wastage(self):
        return sum(getattr(self, f) or 0 for f in self.WASTAGE)

    @property
    def total(self):
        return self.gradeable + self.wastage

    @property
    def wastage_pct(self):
        return (Decimal(self.wastage) * 100 / self.total).quantize(Decimal("0.01")) if self.total else None

    def build_narration(self):
        if not (self.flock_id and self.shed_id):
            return ""
        text = (f"Collected {self.total} eggs from flock {self.flock.name} in {self.shed.name}"
                f"{f' ({self.round.name} round)' if self.round_id else ''}"
                f"{f' on {self.date:%d-%b-%Y}' if self.date else ''}: {self.gradeable} for grading")
        if self.wastage:
            text += f", {self.wastage} wasted"
        return text + "."

    def birds_laying(self):
        """Birds that could have laid on this date: the ledger up to the day before,
        plus anything placed that day, with that day's deaths and culls counted as
        still present (they may have laid before they were lost)."""
        qs = LayerBirdLedger.objects.filter(flock_id=self.flock_id, shed_id=self.shed_id)
        before = qs.filter(date__lt=self.date).aggregate(t=Sum("quantity"))["t"] or 0
        same_day = (qs.filter(date=self.date).exclude(
            movement_type__in=[LayerBirdLedger.MORTALITY, LayerBirdLedger.CULLING])
            .aggregate(t=Sum("quantity"))["t"] or 0)
        return before + same_day

    def on_post(self, user):
        from layer.services import stock
        self.lock_flock_and_shed()
        birds = self.birds_laying()
        elsewhere = (LayerEggCollection.objects.filter(
            flock_id=self.flock_id, shed_id=self.shed_id, date=self.date, status=WorkflowDocument.POSTED)
            .exclude(pk=self.pk))
        laid_today = sum(c.total for c in elsewhere) + self.total
        if laid_today > birds:
            raise ValidationError(
                f"{laid_today:,} eggs on {self.date:%d-%b-%Y} would be more than the {birds:,} birds in "
                f"{self.shed.name}; a hen lays at most one egg a day.")
        if self.gradeable:
            cfg = LayerStockSettings.get_solo()
            stock.receive(self, cfg.ungraded_egg_item, self.gradeable, self.farm.egg_store,
                          cfg.egg_account, "egg", "ungraded egg item", user)


class LayerEggGrading(NumberedModel, StockLinkedMixin, NarratedDocument):
    """Eggs graded by size at a farm's egg store.

    Takes ungraded eggs out of stock and puts them back as grade items. Every egg
    must be accounted for: graded + wasted must equal the ungraded eggs used. The
    value of the ungraded eggs is carried into the graded eggs, so grading neither
    creates nor destroys value.
    """

    NUMBER_FIELD = "grading_no"
    NUMBER_PREFIX = "LEG-"
    NUMBER_WIDTH = 5
    DOC_TYPE = EGG_GRADING

    grading_no = models.CharField(max_length=20, unique=True, editable=False, blank=True)
    date = models.DateField(default=timezone.localdate)
    farm = models.ForeignKey(LayerFarm, on_delete=models.PROTECT, related_name="+")
    ungraded_used = models.PositiveIntegerField(validators=[MinValueValidator(1)],
                                                help_text="Ungraded eggs taken for grading.")
    wastage = models.PositiveIntegerField(default=0, help_text="Eggs broken or rejected during grading.")
    remarks = models.TextField(blank=True)

    class Meta:
        ordering = ["-date", "-id"]

    def __str__(self):
        return self.grading_no or "Egg grading"

    @property
    def graded_total(self):
        return sum(l.quantity for l in self.lines.all())

    @property
    def unaccounted(self):
        return self.ungraded_used - self.graded_total - (self.wastage or 0)

    def clean(self):
        errors = {}
        if self.date and self.date > timezone.localdate():
            errors["date"] = "The date cannot be in the future."
        if self.wastage and self.ungraded_used and self.wastage > self.ungraded_used:
            errors["wastage"] = "Wastage cannot exceed the eggs used."
        if errors:
            raise ValidationError(errors)

    def build_narration(self):
        if not self.farm_id:
            return ""
        text = f"Graded {self.ungraded_used or 0} eggs at {self.farm.name}"
        if self.date:
            text += f" on {self.date:%d-%b-%Y}"
        lines = self.narration_lines("grade")
        if lines:
            text += ": " + ", ".join(f"{l.quantity} {l.grade.code}" for l in lines)
        if self.wastage:
            text += f"; {self.wastage} wasted"
        return text + "."

    def on_post(self, user):
        from layer.services import stock
        lines = list(self.lines.select_related("grade", "grade__item"))
        if not lines:
            raise ValidationError("Enter the graded quantities before posting.")
        if self.unaccounted != 0:
            raise ValidationError(
                f"{self.graded_total:,} graded + {self.wastage:,} wasted = {self.graded_total + self.wastage:,}, "
                f"but {self.ungraded_used:,} ungraded eggs were used. Every egg must be accounted for.")
        cfg = LayerStockSettings.get_solo()
        store = self.farm.egg_store
        link = stock.issue(self, cfg.ungraded_egg_item, self.ungraded_used, store, cfg.egg_account,
                           "egg", user, item_label="ungraded egg item")
        graded = self.graded_total
        per_egg = (link.amount / graded).quantize(Decimal("0.01")) if graded else Decimal("0")
        for line in lines:
            stock.receive(self, line.grade.item, line.quantity, store, cfg.egg_account, "egg", None, user,
                          rate=per_egg)


class LayerEggGradingLine(models.Model):
    grading = models.ForeignKey(LayerEggGrading, on_delete=models.CASCADE, related_name="lines")
    grade = models.ForeignKey(LayerEggGrade, on_delete=models.PROTECT, related_name="+")
    quantity = models.PositiveIntegerField(validators=[MinValueValidator(1)])

    class Meta:
        ordering = ["grade__sort_order", "grade__min_weight_g"]
        constraints = [
            models.UniqueConstraint(fields=["grading", "grade"], name="layer_grading_line_one_per_grade"),
        ]

    def __str__(self):
        return f"{self.grade.code} x {self.quantity}"


class LayerEggInspection(NumberedModel, RearingDocument):
    """A quality sample of one flock's eggs. Moves no birds and no stock; passes or
    fails against the defect threshold in the stock settings."""

    NUMBER_FIELD = "inspection_no"
    NUMBER_PREFIX = "LEI-"
    NUMBER_WIDTH = 5
    DOC_TYPE = EGG_INSPECTION

    inspection_no = models.CharField(max_length=20, unique=True, editable=False, blank=True)
    sample_size = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    cracked = models.PositiveIntegerField(default=0)
    dirty = models.PositiveIntegerField(default=0)
    blood_spots = models.PositiveIntegerField(default=0)
    weak_shell = models.PositiveIntegerField(default=0)
    avg_egg_weight_g = models.DecimalField(max_digits=5, decimal_places=1, null=True, blank=True,
                                           validators=[MinValueValidator(0)])

    class Meta(RearingDocument.Meta):
        pass

    def __str__(self):
        return self.inspection_no or "Egg inspection"

    @property
    def defects(self):
        return (self.cracked or 0) + (self.dirty or 0) + (self.blood_spots or 0) + (self.weak_shell or 0)

    @property
    def defect_pct(self):
        return (Decimal(self.defects) * 100 / self.sample_size).quantize(Decimal("0.01")) if self.sample_size else None

    @property
    def passed(self):
        pct = self.defect_pct
        return pct is not None and pct <= LayerStockSettings.get_solo().max_defect_pct

    def clean(self):
        super().clean()
        errors = {}
        for f in ("cracked", "dirty", "blood_spots", "weak_shell"):
            if self.sample_size and (getattr(self, f) or 0) > self.sample_size:
                errors[f] = "More defects than eggs in the sample."
        if errors:
            raise ValidationError(errors)

    def build_narration(self):
        if not (self.flock_id and self.shed_id):
            return ""
        return (f"Inspected {self.sample_size or 0} eggs of flock {self.flock.name} in {self.shed.name}"
                f"{f' on {self.date:%d-%b-%Y}' if self.date else ''}: {self.defects} defective"
                f"{f' ({self.defect_pct}%)' if self.defect_pct is not None else ''}.")

    def on_post(self, user):
        return None

    def on_cancel(self, user):
        return None


class LayerEggPacking(NumberedModel, StockLinkedMixin, NarratedDocument):
    """Graded eggs packed into trays, crates or cartons.

    Packing does not change egg stock (the eggs are the same eggs); it records how
    many are now packed, and it can issue packing material from the store. It is
    refused if more eggs would be packed than the store holds loose.
    """

    NUMBER_FIELD = "packing_no"
    NUMBER_PREFIX = "LEP-"
    NUMBER_WIDTH = 5
    DOC_TYPE = EGG_PACKING

    packing_no = models.CharField(max_length=20, unique=True, editable=False, blank=True)
    date = models.DateField(default=timezone.localdate)
    farm = models.ForeignKey(LayerFarm, on_delete=models.PROTECT, related_name="+")
    grade = models.ForeignKey(LayerEggGrade, on_delete=models.PROTECT, related_name="+")
    pack_unit = models.ForeignKey(LayerPackUnit, on_delete=models.PROTECT, related_name="+")
    packs = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    eggs = models.PositiveIntegerField(editable=False, default=0)
    material_item = models.ForeignKey("inventory.Item", on_delete=models.PROTECT, null=True, blank=True,
                                      related_name="+", help_text="Packing material used, if any.")
    material_qty = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True,
                                       validators=[MinValueValidator(Decimal("0.01"))])
    remarks = models.TextField(blank=True)

    class Meta:
        ordering = ["-date", "-id"]

    def __str__(self):
        return self.packing_no or "Egg packing"

    def clean(self):
        errors = {}
        if self.date and self.date > timezone.localdate():
            errors["date"] = "The date cannot be in the future."
        if bool(self.material_item_id) != bool(self.material_qty):
            errors["material_qty"] = "Give both the packing material and its quantity, or neither."
        if errors:
            raise ValidationError(errors)

    def save(self, *args, **kwargs):
        if self.pack_unit_id and self.packs:
            self.eggs = self.packs * self.pack_unit.eggs_per_unit
        super().save(*args, **kwargs)

    def build_narration(self):
        if not (self.farm_id and self.grade_id and self.pack_unit_id):
            return ""
        return (f"Packed {self.packs or 0} {self.pack_unit.name.lower()}(s) of grade {self.grade.code} eggs "
                f"({self.eggs} eggs) at {self.farm.name}"
                f"{f' on {self.date:%d-%b-%Y}' if self.date else ''}.")

    def on_post(self, user):
        from django.db.models import Sum as _Sum

        from inventory.models import Warehouse, warehouse_item_stock
        from layer.services import stock
        store = self.farm.egg_store
        if store is None:
            raise ValidationError(f"Farm {self.farm.name} has no egg store set.")
        Warehouse.objects.select_for_update().get(pk=store.pk)
        held = min(warehouse_item_stock(self.grade.item_id, store.pk, as_of_date=self.date),
                   warehouse_item_stock(self.grade.item_id, store.pk))
        packed = (LayerEggPacking.objects.filter(farm=self.farm, grade=self.grade, status=WorkflowDocument.POSTED)
                  .exclude(pk=self.pk).aggregate(t=_Sum("eggs"))["t"] or 0)
        loose = held - packed
        if self.eggs > loose:
            raise ValidationError(
                f"Only {loose:,.0f} eggs of grade {self.grade.code} are held loose at {store.name} "
                f"({held:,.0f} in stock, {packed:,} already packed); {self.eggs:,} cannot be packed.")
        if self.material_item_id:
            cfg = LayerStockSettings.get_solo()
            stock.issue(self, self.material_item, self.material_qty, store, cfg.packing_account,
                        "packing material", user, item_label="packing material")


# --------------------------------------------------------------------------
# Phase 4: commercial - egg and spent-hen sales, returns, receipts, closure
# --------------------------------------------------------------------------
class LayerPostingSettings(models.Model):
    """Whether Layer sales and receipts post to the ledger, and from when.

    Off by default. While off, Layer documents move stock and bird counts but
    write no vouchers. The cutoff date keeps anything dated earlier out of the
    books, so a go-live part-way through a year does not restate closed months.
    One row.
    """

    enabled = models.BooleanField(default=False, help_text="Post Layer sales, returns and receipts as vouchers.")
    cutoff_date = models.DateField(null=True, blank=True,
                                   help_text="Documents dated before this are never posted.")
    egg_sales_account = models.ForeignKey("account.ChartOfAccount", on_delete=models.PROTECT, null=True,
                                          blank=True, related_name="+", help_text="Income account for egg sales.")
    bird_sales_account = models.ForeignKey("account.ChartOfAccount", on_delete=models.PROTECT, null=True,
                                           blank=True, related_name="+",
                                           help_text="Income account for spent-hen sales.")
    returns_account = models.ForeignKey("account.ChartOfAccount", on_delete=models.PROTECT, null=True,
                                        blank=True, related_name="+", help_text="Account debited by egg returns.")
    tax_account = models.ForeignKey("account.ChartOfAccount", on_delete=models.PROTECT, null=True, blank=True,
                                    related_name="+", help_text="Output tax (GST) payable, for sales that charge tax.")
    freight_account = models.ForeignKey("account.ChartOfAccount", on_delete=models.PROTECT, null=True, blank=True,
                                        related_name="+", help_text="Income account for freight billed to customers.")
    expense_credit_account = models.ForeignKey(
        "account.ChartOfAccount", on_delete=models.PROTECT, null=True, blank=True, related_name="+",
        help_text="Credited when a flock expense is posted: the cash, bank or payable the cost is owed from.")
    # Chick, feed and medicine cost has a switch of its own: turning sales posting on must not suddenly make
    # feed entries refuse to post for want of these accounts.
    post_costs = models.BooleanField(
        default=False, help_text="Post chick receipts, feed and medicine to the accounts as they are used.")
    costs_cutoff_date = models.DateField(null=True, blank=True,
                                         help_text="Cost entries dated before this are never posted.")
    chick_cost_account = models.ForeignKey(
        "account.ChartOfAccount", on_delete=models.PROTECT, null=True, blank=True, related_name="+",
        help_text="The cost account debited for chick.")
    chick_credit_account = models.ForeignKey(
        "account.ChartOfAccount", on_delete=models.PROTECT, null=True, blank=True, related_name="+",
        help_text="Credited when a chick receipt is posted. Blank = the supplier's own ledger.")
    feed_cost_account = models.ForeignKey(
        "account.ChartOfAccount", on_delete=models.PROTECT, null=True, blank=True, related_name="+",
        help_text="The cost account debited for feed.")
    feed_stock_account = models.ForeignKey(
        "account.ChartOfAccount", on_delete=models.PROTECT, null=True, blank=True, related_name="+",
        help_text="The stock (asset) account credited when feed is used.")
    medicine_cost_account = models.ForeignKey(
        "account.ChartOfAccount", on_delete=models.PROTECT, null=True, blank=True, related_name="+",
        help_text="The cost account debited for vaccine and medicine.")
    medicine_stock_account = models.ForeignKey(
        "account.ChartOfAccount", on_delete=models.PROTECT, null=True, blank=True, related_name="+",
        help_text="The stock (asset) account credited when vaccine and medicine is used.")
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name_plural = "layer posting settings"

    @classmethod
    def get_solo(cls):
        return cls.objects.first() or cls.objects.create()

    def posts_on(self, on_date):
        if not self.enabled:
            return False
        return self.cutoff_date is None or (on_date is not None and on_date >= self.cutoff_date)

    def posts_costs_on(self, on_date):
        if not self.post_costs:
            return False
        return self.costs_cutoff_date is None or (on_date is not None and on_date >= self.costs_cutoff_date)


class LayerEggRate(AuditModel):
    """The selling price of one egg of a grade, from a date. A rate set for a
    customer beats the general rate; the latest rate that has started applies."""

    grade = models.ForeignKey(LayerEggGrade, on_delete=models.PROTECT, related_name="rates")
    customer = models.ForeignKey("sales.Customer", on_delete=models.PROTECT, null=True, blank=True,
                                 related_name="+", help_text="Leave blank for the general rate.")
    effective_from = models.DateField(default=timezone.localdate)
    rate_per_egg = models.DecimalField(max_digits=8, decimal_places=4, validators=[MinValueValidator(Decimal("0.0001"))])
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["grade__sort_order", "-effective_from"]
        constraints = [
            models.UniqueConstraint(fields=["grade", "customer", "effective_from"],
                                    name="layer_egg_rate_unique", condition=models.Q(customer__isnull=False)),
            models.UniqueConstraint(fields=["grade", "effective_from"],
                                    name="layer_egg_rate_general_unique", condition=models.Q(customer__isnull=True)),
        ]

    def __str__(self):
        who = self.customer.name if self.customer_id else "All customers"
        return f"{self.grade.code} / {who} / {self.effective_from:%d-%b-%Y}"

    @classmethod
    def rate_for(cls, grade, customer, on_date):
        """The rate in force for ``grade`` on ``on_date``, or None when none is set."""
        qs = cls.objects.filter(grade=grade, is_active=True, effective_from__lte=on_date)
        if customer is not None:
            own = qs.filter(customer=customer).order_by("-effective_from").first()
            if own:
                return own.rate_per_egg
        general = qs.filter(customer__isnull=True).order_by("-effective_from").first()
        return general.rate_per_egg if general else None


FREIGHT_CUSTOMER, FREIGHT_BILLED = "paid_by_customer", "include_in_bill"
FREIGHT_TYPES = [(FREIGHT_CUSTOMER, "Paid by customer (not billed)"), (FREIGHT_BILLED, "Include in the bill")]


#: How far back an egg collection counts when asking which flocks could have supplied the eggs in store.
HOLD_LOOKBACK_DAYS = 14


def flocks_holding_eggs(farm_id, day):
    """``[(flock, last day of its withdrawal)]`` for the flocks whose eggs on that farm must not leave on ``day``.

    Eggs are not tracked back to a flock once they are in the store, so the hold is applied to the flocks that
    could have supplied them: those that collected eggs on the farm in the ``HOLD_LOOKBACK_DAYS`` days up to
    ``day``. A young flock that is not laying, and so cannot have supplied any egg, never holds anything up."""
    from datetime import timedelta
    from layer.services import rearing

    out = []
    since = day - timedelta(days=HOLD_LOOKBACK_DAYS)
    # collected on THIS farm: a flock that has since moved away still holds the eggs it left in the store
    laying = LayerEggCollection.objects.filter(
        status=WorkflowDocument.POSTED, date__gte=since, date__lte=day,
        shed__farm_id=farm_id).values("flock_id")
    for flock in LayerFlock.objects.filter(status=LayerFlock.ACTIVE, pk__in=laying):
        until = rearing.egg_sale_blocked_until(flock, as_of=day)
        if until:
            out.append((flock, until))
    return out


def refuse_held_eggs(farm_id, day, override_reason, going):
    held = flocks_holding_eggs(farm_id, day)
    if held and not (override_reason or "").strip():
        names = ", ".join(f"{f.name} (until {d:%d-%b-%Y})" for f, d in held)
        raise ValidationError(
            f"Eggs on this farm are under an egg-withdrawal period: {names}. "
            f"They must not be {going}. If that is deliberate, record the reason for overriding.")


def check_against_order(order_id, farm_id, customer_id, lines, exclude_sale_pk=None, exclude_dispatch_pk=None,
                        what="this sale"):
    """Eggs leaving against a sales order may not exceed what is left of it."""
    order = LayerSalesOrder.objects.select_for_update().get(pk=order_id)
    if order.status != WorkflowDocument.POSTED:
        raise ValidationError(f"Sales order {order.order_no} is not posted.")
    if order.farm_id != farm_id or order.customer_id != customer_id:
        raise ValidationError(f"Sales order {order.order_no} is for a different farm or customer.")
    ordered = {l.grade_id: l.quantity for l in order.lines.all()}
    supplied = order.supplied_by_grade(exclude_sale_pk=exclude_sale_pk, exclude_dispatch_pk=exclude_dispatch_pk)
    for line in lines:
        left = ordered.get(line.grade_id, 0) - supplied.get(line.grade_id, 0)
        if line.quantity > left:
            raise ValidationError(
                f"Grade {line.grade.code}: only {max(left, 0):,} eggs are left on sales order "
                f"{order.order_no}; {what} is for {line.quantity:,}.")


class LayerEggSale(NumberedModel, StockLinkedMixin, NarratedDocument):
    """Graded eggs sold from a farm's egg store to a customer.

    Posting issues the eggs from the store as an ordinary Stock Issue (so the stock
    checks and valuation of the inventory apply) and, when posting is on, raises the
    receivable and the sale. Eggs may not leave a farm while one of its flocks is
    inside an egg-withdrawal period unless a reason for overriding is recorded.
    """

    NUMBER_FIELD = "sale_no"
    NUMBER_PREFIX = "LES-"
    NUMBER_WIDTH = 5
    DOC_TYPE = EGG_SALE

    sale_no = models.CharField(max_length=20, unique=True, editable=False, blank=True)
    date = models.DateField(default=timezone.localdate)
    farm = models.ForeignKey(LayerFarm, on_delete=models.PROTECT, related_name="+")
    customer = models.ForeignKey("sales.Customer", on_delete=models.PROTECT, related_name="+")
    vehicle = models.CharField(max_length=50, blank=True)
    driver = models.CharField(max_length=100, blank=True)
    dispatch = models.ForeignKey(
        "layer.LayerEggDispatch", on_delete=models.PROTECT, null=True, blank=True, related_name="sales",
        help_text="The dispatch this bills. Its eggs have already left the store.")
    order = models.ForeignKey("layer.LayerSalesOrder", on_delete=models.PROTECT, null=True, blank=True,
                              related_name="sales", help_text="The sales order this sale supplies, if any.")
    freight_type = models.CharField(max_length=16, choices=FREIGHT_TYPES, default=FREIGHT_CUSTOMER)
    freight_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0,
                                         validators=[MinValueValidator(0)])
    hold_override_reason = models.CharField(
        max_length=255, blank=True, help_text="Only needed when a flock on this farm is in an egg-withdrawal period.")
    total_eggs = models.PositiveIntegerField(default=0, editable=False)
    taxable_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0, editable=False,
                                         help_text="Eggs at the rates charged, before tax and freight.")
    tax_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0, editable=False)
    total_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0, editable=False,
                                       help_text="What the customer owes: eggs + tax + freight billed.")
    remarks = models.TextField(blank=True)

    class Meta:
        ordering = ["-date", "-id"]
        constraints = [
            models.UniqueConstraint(
                fields=["dispatch"], name="layer_one_bill_per_dispatch",
                condition=~models.Q(status="cancelled") & models.Q(dispatch__isnull=False),
                violation_error_message="This dispatch already has a bill."),
        ]

    def __str__(self):
        return self.sale_no or "Egg sale"

    @property
    def freight_billed(self):
        return Decimal(self.freight_amount or 0) if self.freight_type == FREIGHT_BILLED else Decimal("0")

    @property
    def net_revenue(self):
        """Income before tax: eggs plus freight billed."""
        return Decimal(self.taxable_amount or 0) + self.freight_billed

    def clean(self):
        errors = {}
        if self.date and self.date > timezone.localdate():
            errors["date"] = "The date cannot be in the future."
        if self.order_id:
            if self.farm_id and self.order.farm_id != self.farm_id:
                errors["order"] = "This order is for a different farm."
            elif self.customer_id and self.order.customer_id != self.customer_id:
                errors["order"] = "This order is for a different customer."
        if self.dispatch_id and self.status != WorkflowDocument.CANCELLED:
            other = (LayerEggSale.objects.filter(dispatch_id=self.dispatch_id).exclude(pk=self.pk)
                     .exclude(status=WorkflowDocument.CANCELLED).first())
            if other is not None:
                errors["dispatch"] = f"{self.dispatch.dispatch_no} already has a bill ({other.sale_no})."
        if errors:
            raise ValidationError(errors)

    def recalculate(self, lines=None):
        lines = list(self.lines.all()) if lines is None else lines
        self.total_eggs = sum(l.quantity for l in lines)
        self.taxable_amount = sum((l.amount for l in lines), Decimal("0"))
        self.tax_amount = sum((l.tax_amount for l in lines), Decimal("0"))
        self.total_amount = self.taxable_amount + self.tax_amount + self.freight_billed

    def returnable_by_grade(self, exclude_pk=None):
        """Eggs of each grade sold on this sale that a return may still take back."""
        returned = self.returned_by_grade(exclude_pk=exclude_pk)
        return {line.grade_id: line.quantity - returned.get(line.grade_id, 0) for line in self.lines.all()}

    def returned_by_grade(self, exclude_pk=None):
        """Eggs already returned against this sale, per grade (non-cancelled returns)."""
        qs = LayerEggSaleReturnLine.objects.filter(
            sale_return__sale=self).exclude(sale_return__status__in=[WorkflowDocument.CANCELLED])
        if exclude_pk:
            qs = qs.exclude(sale_return_id=exclude_pk)
        out = {}
        for row in qs.values("grade_id").annotate(t=Sum("quantity")):
            out[row["grade_id"]] = row["t"]
        return out

    def held_flocks(self):
        """Flocks on this farm still inside an egg-withdrawal period on the sale date."""
        return flocks_holding_eggs(self.farm_id, self.date)

    def build_narration(self):
        if not (self.farm_id and self.customer_id):
            return ""
        text = f"Sold {self.total_eggs or 0:,} eggs from {self.farm.name} to {self.customer.name}"
        if self.date:
            text += f" on {self.date:%d-%b-%Y}"
        if self.dispatch_id:
            text += f" against dispatch {self.dispatch.dispatch_no}"
        lines = self.narration_lines("grade")
        if lines:
            text += ": " + ", ".join(f"{l.quantity:,} {l.grade.code} @ {l.rate}" for l in lines)
        text += f" - total {self.total_amount or 0:,.2f}"
        return text + "."

    def on_post(self, user):
        from layer.services import posting, stock
        lines = list(self.lines.select_related("grade", "grade__item"))
        if self.dispatch_id:
            self._bill_dispatch(lines, user)
        else:
            if not lines:
                raise ValidationError("Enter the eggs sold before posting.")
            refuse_held_eggs(self.farm_id, self.date, self.hold_override_reason, "sold")
        if self.order_id:
            check_against_order(self.order_id, self.farm_id, self.customer_id, lines, exclude_sale_pk=self.pk,
                                exclude_dispatch_pk=self.dispatch_id)
        if not self.dispatch_id:
            cfg = LayerStockSettings.get_solo()
            for line in lines:
                stock.issue(self, line.grade.item, line.quantity, self.farm.egg_store, cfg.egg_account, "egg",
                            user, item_label=f"item for grade {line.grade.code}", store_label="egg store")
        posting.post_sale(self, self.customer, user, what=f"{self.total_eggs:,} eggs", role="egg_sales_account",
                          net=self.taxable_amount, tax=self.tax_amount, freight=self.freight_billed)

    def _bill_dispatch(self, lines, user):
        """The eggs left with the dispatch (and its withdrawal hold was checked then). Every one of them must be
        accounted for here - billed, returned to the store or lost - and those returned go back into stock at
        the value they left at."""
        from layer.services import stock

        dispatch = LayerEggDispatch.objects.select_for_update().get(pk=self.dispatch_id)
        if dispatch.status != WorkflowDocument.POSTED:
            raise ValidationError(f"Dispatch {dispatch.dispatch_no} is not posted.")
        if dispatch.farm_id != self.farm_id or dispatch.customer_id != self.customer_id:
            raise ValidationError(f"Dispatch {dispatch.dispatch_no} is for a different farm or customer.")
        if self.date < dispatch.date:
            raise ValidationError(
                f"The bill cannot be dated before the dispatch ({dispatch.date:%d-%b-%Y}).")
        if dispatch.sales.exclude(pk=self.pk).exclude(status=WorkflowDocument.CANCELLED).filter(
                status=WorkflowDocument.POSTED).exists():
            raise ValidationError(f"Dispatch {dispatch.dispatch_no} already has a bill.")
        sent = {l.grade_id: l for l in dispatch.lines.select_related("grade", "grade__item")}
        billed = {l.grade_id: l.quantity for l in lines}
        short = {s.grade_id: s for s in self.shortfalls.select_related("grade")}
        for grade_id in set(sent) | set(billed) | set(short):
            went = sent[grade_id].quantity if grade_id in sent else 0
            returned = short[grade_id].returned if grade_id in short else 0
            lost = short[grade_id].lost if grade_id in short else 0
            if billed.get(grade_id, 0) + returned + lost != went:
                grade = LayerEggGrade.objects.get(pk=grade_id)
                raise ValidationError(
                    f"Grade {grade.code}: {went:,} eggs were dispatched, but {billed.get(grade_id, 0):,} billed + "
                    f"{returned:,} returned + {lost:,} lost is {billed.get(grade_id, 0) + returned + lost:,}.")
        cfg = LayerStockSettings.get_solo()
        for grade_id, row in short.items():
            if row.returned:
                item = sent[grade_id].grade.item
                stock.receive(self, item, row.returned, self.farm.egg_store, cfg.egg_account, "egg",
                              f"item for grade {row.grade.code}", user, rate=dispatch.issue_rate(item),
                              store_label="egg store")

    def on_cancel(self, user):
        from layer.services import posting, stock
        if self.returned_by_grade():
            raise ValidationError(
                "Eggs from this sale have been returned. Cancel the return first.")
        stock.reverse(self, user)
        posting.reverse(self, user, reason=f"{self.sale_no} cancelled")


class LayerEggSaleLine(models.Model):
    sale = models.ForeignKey(LayerEggSale, on_delete=models.CASCADE, related_name="lines")
    grade = models.ForeignKey(LayerEggGrade, on_delete=models.PROTECT, related_name="+")
    quantity = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    rate = models.DecimalField(max_digits=8, decimal_places=4, validators=[MinValueValidator(Decimal("0.0001"))])
    tax_percent = models.DecimalField(max_digits=5, decimal_places=2, default=0,
                                      validators=[MinValueValidator(0), MaxValueValidator(100)])
    amount = models.DecimalField(max_digits=14, decimal_places=2, default=0, editable=False)
    tax_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0, editable=False)

    class Meta:
        ordering = ["grade__sort_order", "grade__min_weight_g"]
        constraints = [
            models.UniqueConstraint(fields=["sale", "grade"], name="layer_sale_line_one_per_grade"),
        ]

    def __str__(self):
        return f"{self.grade.code} x {self.quantity} @ {self.rate}"

    def compute(self):
        self.amount = (Decimal(self.quantity) * Decimal(str(self.rate))).quantize(Decimal("0.01"))
        self.tax_amount = (self.amount * Decimal(str(self.tax_percent or 0)) / 100).quantize(Decimal("0.01"))

    def save(self, *args, **kwargs):
        self.compute()
        super().save(*args, **kwargs)


class LayerEggSaleReturn(NumberedModel, StockLinkedMixin, NarratedDocument):
    """Eggs a customer sent back against a posted sale: a credit note.

    The eggs go back into the store at what they cost when issued, and the
    receivable is reduced at the price they were sold for.
    """

    NUMBER_FIELD = "return_no"
    NUMBER_PREFIX = "LER-"
    NUMBER_WIDTH = 5
    DOC_TYPE = EGG_SALE_RETURN

    return_no = models.CharField(max_length=20, unique=True, editable=False, blank=True)
    date = models.DateField(default=timezone.localdate)
    sale = models.ForeignKey(LayerEggSale, on_delete=models.PROTECT, related_name="returns")
    reason = models.CharField(max_length=255, blank=True)
    tax_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0, editable=False)
    total_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0, editable=False,
                                       help_text="The credit: eggs returned plus the tax charged on them.")
    remarks = models.TextField(blank=True)

    class Meta:
        ordering = ["-date", "-id"]

    def __str__(self):
        return self.return_no or "Egg sale return"

    @property
    def net_amount(self):
        """The credit before tax."""
        return Decimal(self.total_amount or 0) - Decimal(self.tax_amount or 0)

    @property
    def farm(self):
        return self.sale.farm

    @property
    def customer(self):
        return self.sale.customer

    def clean(self):
        errors = {}
        if self.date and self.date > timezone.localdate():
            errors["date"] = "The date cannot be in the future."
        if self.sale_id and self.date and self.date < self.sale.date:
            errors["date"] = "A return cannot be dated before the sale."
        if errors:
            raise ValidationError(errors)

    def recalculate(self, lines=None):
        lines = list(self.lines.all()) if lines is None else lines
        self.tax_amount = sum((l.tax_amount for l in lines), Decimal("0"))
        self.total_amount = sum((l.amount + l.tax_amount for l in lines), Decimal("0"))

    def build_narration(self):
        if not self.sale_id:
            return ""
        text = f"Eggs returned by {self.sale.customer.name} against {self.sale.sale_no}"
        if self.date:
            text += f" on {self.date:%d-%b-%Y}"
        lines = self.narration_lines("grade")
        if lines:
            text += ": " + ", ".join(f"{l.quantity:,} {l.grade.code}" for l in lines)
        if self.reason:
            text += f" ({self.reason})"
        return text + "."

    def on_post(self, user):
        from layer.services import posting, stock
        if self.sale.status != WorkflowDocument.POSTED:
            raise ValidationError("The sale this return is against is not posted.")
        lines = list(self.lines.select_related("grade", "grade__item"))
        if not lines:
            raise ValidationError("Enter the eggs returned before posting.")
        sold = {l.grade_id: l for l in self.sale.lines.all()}
        already = self.sale.returned_by_grade(exclude_pk=self.pk)
        cfg = LayerStockSettings.get_solo()
        for line in lines:
            sold_line = sold.get(line.grade_id)
            if sold_line is None:
                raise ValidationError(f"Grade {line.grade.code} was not on {self.sale.sale_no}.")
            left = sold_line.quantity - already.get(line.grade_id, 0)
            if line.quantity > left:
                raise ValidationError(
                    f"Grade {line.grade.code}: {left:,} eggs of {sold_line.quantity:,} sold can still be "
                    f"returned; this return is for {line.quantity:,}.")
            cost = (self.sale.stock_links().filter(kind=LayerStockLink.ISSUE, item=line.grade.item)
                    .order_by("id").first())
            stock.receive(self, line.grade.item, line.quantity, self.sale.farm.egg_store, cfg.egg_account,
                          "egg", f"item for grade {line.grade.code}", user, rate=cost.rate if cost else None)
        posting.post_sale(self, self.sale.customer, user, what="returned eggs", role="returns_account",
                          net=self.net_amount, tax=self.tax_amount, returning=True)

    def on_cancel(self, user):
        from layer.services import posting, stock
        stock.reverse(self, user)
        posting.reverse(self, user, reason=f"{self.return_no} cancelled")


class LayerEggSaleReturnLine(models.Model):
    sale_return = models.ForeignKey(LayerEggSaleReturn, on_delete=models.CASCADE, related_name="lines")
    grade = models.ForeignKey(LayerEggGrade, on_delete=models.PROTECT, related_name="+")
    quantity = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    rate = models.DecimalField(max_digits=8, decimal_places=4, default=0, editable=False)
    tax_percent = models.DecimalField(max_digits=5, decimal_places=2, default=0, editable=False)
    amount = models.DecimalField(max_digits=14, decimal_places=2, default=0, editable=False)
    tax_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0, editable=False)

    class Meta:
        ordering = ["grade__sort_order", "grade__min_weight_g"]
        constraints = [
            models.UniqueConstraint(fields=["sale_return", "grade"], name="layer_return_line_one_per_grade"),
        ]

    def __str__(self):
        return f"{self.grade.code} x {self.quantity}"

    def save(self, *args, **kwargs):
        self.price_from(self.sale_return.sale.lines.filter(grade_id=self.grade_id).first())
        super().save(*args, **kwargs)

    def price_from(self, sold):
        """Credited at the rate and tax of the sale's own line."""
        self.rate = sold.rate if sold else 0
        self.tax_percent = sold.tax_percent if sold else 0
        self.amount = (Decimal(self.quantity) * Decimal(str(self.rate))).quantize(Decimal("0.01"))
        self.tax_amount = (self.amount * Decimal(str(self.tax_percent or 0)) / 100).quantize(Decimal("0.01"))


class LayerCustomerReceipt(NumberedModel, NarratedDocument):
    """Money received from a customer, into a cash or bank account. Settles what
    Layer sales left owing; it moves no stock."""

    NUMBER_FIELD = "receipt_no"
    NUMBER_PREFIX = "LCP-"
    NUMBER_WIDTH = 5
    DOC_TYPE = CUSTOMER_RECEIPT

    MODES = [("Cash", "Cash"), ("Bank Transfer", "Bank Transfer"), ("Cheque", "Cheque"),
             ("UPI", "UPI"), ("Card", "Card")]

    receipt_no = models.CharField(max_length=20, unique=True, editable=False, blank=True)
    date = models.DateField(default=timezone.localdate)
    farm = models.ForeignKey(LayerFarm, on_delete=models.PROTECT, related_name="+",
                             help_text="The Layer farm whose sales this payment is for.")
    customer = models.ForeignKey("sales.Customer", on_delete=models.PROTECT, related_name="+")
    amount = models.DecimalField(max_digits=14, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))])
    mode = models.CharField(max_length=20, choices=MODES, default="Cash")
    account = models.ForeignKey("account.ChartOfAccount", on_delete=models.PROTECT, related_name="+",
                                help_text="The cash or bank account the money went into.")
    reference = models.CharField(max_length=80, blank=True, help_text="Cheque / UTR / transaction number.")
    remarks = models.TextField(blank=True)

    class Meta:
        ordering = ["-date", "-id"]

    def __str__(self):
        return self.receipt_no or "Customer receipt"

    def clean(self):
        if self.date and self.date > timezone.localdate():
            raise ValidationError({"date": "The date cannot be in the future."})

    def build_narration(self):
        if not self.customer_id:
            return ""
        text = f"Received {self.amount or 0:,.2f} from {self.customer.name}"
        if self.mode:
            text += f" by {self.mode}"
        if self.date:
            text += f" on {self.date:%d-%b-%Y}"
        if self.reference:
            text += f" (ref {self.reference})"
        return text + "."

    def on_post(self, user):
        from layer.services import posting
        posting.post_receipt(self, user)

    def on_cancel(self, user):
        from layer.services import posting
        posting.reverse(self, user, reason=f"{self.receipt_no} cancelled")


class LayerBirdSale(NumberedModel, RearingDocument):
    """Spent (end-of-lay) hens, or any live birds, sold out of one shed.

    Takes the birds off the shed through the bird ledger, and - when posting is on -
    raises the receivable and the sale.
    """

    NUMBER_FIELD = "sale_no"
    NUMBER_PREFIX = "LBS-"
    NUMBER_WIDTH = 5
    DOC_TYPE = BIRD_SALE

    PER_BIRD, PER_KG = "bird", "kg"
    BASES = [(PER_BIRD, "Per bird"), (PER_KG, "Per kg")]

    sale_no = models.CharField(max_length=20, unique=True, editable=False, blank=True)
    customer = models.ForeignKey("sales.Customer", on_delete=models.PROTECT, related_name="+")
    birds = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    weight_kg = models.DecimalField(max_digits=10, decimal_places=2, null=True, blank=True,
                                    validators=[MinValueValidator(0)], help_text="Total live weight.")
    rate_basis = models.CharField(max_length=4, choices=BASES, default=PER_BIRD)
    rate = models.DecimalField(max_digits=10, decimal_places=2, validators=[MinValueValidator(Decimal("0.01"))])
    vehicle = models.CharField(max_length=50, blank=True)
    tax_percent = models.DecimalField(max_digits=5, decimal_places=2, default=0,
                                      validators=[MinValueValidator(0), MaxValueValidator(100)])
    freight_type = models.CharField(max_length=16, choices=FREIGHT_TYPES, default=FREIGHT_CUSTOMER)
    freight_amount = models.DecimalField(max_digits=12, decimal_places=2, default=0,
                                         validators=[MinValueValidator(0)])
    amount = models.DecimalField(max_digits=14, decimal_places=2, default=0, editable=False,
                                 help_text="The birds at the rate, before tax and freight.")
    tax_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0, editable=False)
    total_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0, editable=False,
                                       help_text="What the customer owes: birds + tax + freight billed.")

    class Meta(RearingDocument.Meta):
        pass

    def __str__(self):
        return self.sale_no or "Spent hen sale"

    @property
    def freight_billed(self):
        return Decimal(self.freight_amount or 0) if self.freight_type == FREIGHT_BILLED else Decimal("0")

    @property
    def net_revenue(self):
        return Decimal(self.amount or 0) + self.freight_billed

    def clean(self):
        super().clean()
        if self.rate_basis == self.PER_KG and not self.weight_kg:
            raise ValidationError({"weight_kg": "Enter the total weight for a per-kg sale."})

    def compute_amount(self):
        base = Decimal(self.weight_kg or 0) if self.rate_basis == self.PER_KG else Decimal(self.birds or 0)
        return (base * Decimal(str(self.rate or 0))).quantize(Decimal("0.01"))

    def save(self, *args, **kwargs):
        self.amount = self.compute_amount()
        self.tax_amount = (self.amount * Decimal(str(self.tax_percent or 0)) / 100).quantize(Decimal("0.01"))
        self.total_amount = self.amount + self.tax_amount + self.freight_billed
        super().save(*args, **kwargs)

    def build_narration(self):
        if not (self.flock_id and self.shed_id and self.customer_id):
            return ""
        text = f"Sold {self.birds or 0:,} birds of flock {self.flock.name} from {self.shed.name} to {self.customer.name}"
        if self.date:
            text += f" on {self.date:%d-%b-%Y}"
        if self.weight_kg:
            text += f", {self.weight_kg} kg"
        return text + f" - total {self.total_amount or 0:,.2f}."

    def on_post(self, user):
        from layer.services import posting
        self.lock_flock_and_shed()
        on_date = self.birds_in_shed()
        now = self.birds_in_shed(upto_date=date.max)
        if self.birds > min(on_date, now):
            raise ValidationError(
                f"{self.shed.name} holds {min(on_date, now):,} birds of flock {self.flock.name} as of "
                f"{self.date:%d-%b-%Y}; {self.birds:,} cannot be sold.")
        write_ledger(self, self.flock, self.shed, self.date, LayerBirdLedger.SALE, -self.birds, user)
        posting.post_sale(self, self.customer, user, what=f"{self.birds:,} spent hens", role="bird_sales_account",
                          net=self.amount, tax=self.tax_amount, freight=self.freight_billed)

    def on_cancel(self, user):
        from layer.services import posting
        self.lock_flock_and_shed()
        write_ledger(self, self.flock, self.shed, self.date, LayerBirdLedger.SALE, self.birds, user,
                     reversal=True)
        posting.reverse(self, user, reason=f"{self.sale_no} cancelled")


class LayerFlockClosure(NumberedModel, NarratedDocument):
    """Ends a flock's cycle. Allowed only once no birds are left on the farm
    (sell or cull them first); afterwards nothing more can be recorded for the flock."""

    NUMBER_FIELD = "closure_no"
    NUMBER_PREFIX = "LFC-"
    NUMBER_WIDTH = 5
    DOC_TYPE = FLOCK_CLOSURE

    REASONS = [("end_of_cycle", "End of laying cycle"), ("sold_out", "Sold out"),
               ("disease", "Disease"), ("other", "Other")]

    closure_no = models.CharField(max_length=20, unique=True, editable=False, blank=True)
    date = models.DateField(default=timezone.localdate)
    flock = models.ForeignKey(LayerFlock, on_delete=models.PROTECT, related_name="closures")
    reason = models.CharField(max_length=12, choices=REASONS, default="end_of_cycle")
    remarks = models.TextField(blank=True)

    class Meta:
        ordering = ["-date", "-id"]
        constraints = [
            models.UniqueConstraint(fields=["flock"], condition=~models.Q(status="cancelled"),
                                    name="layer_one_closure_per_flock"),
        ]

    def __str__(self):
        return self.closure_no or "Flock closure"

    def clean(self):
        if self.date and self.date > timezone.localdate():
            raise ValidationError({"date": "The date cannot be in the future."})

    def build_narration(self):
        if not self.flock_id:
            return ""
        text = f"Flock {self.flock.name} closed"
        if self.date:
            text += f" on {self.date:%d-%b-%Y}"
        return text + f" ({self.get_reason_display().lower()})."

    def on_post(self, user):
        flock = LayerFlock.objects.select_for_update().get(pk=self.flock_id)
        if flock.status == LayerFlock.CLOSED:
            raise ValidationError(f"Flock {flock.name} is already closed.")
        live = flock.live_birds()
        if live:
            raise ValidationError(
                f"Flock {flock.name} still has {live:,} birds. Sell or cull them before closing the flock.")
        if flock.ledger.filter(date__gt=self.date).exists():
            raise ValidationError("The flock has bird movements after the closure date.")
        LayerFlock.objects.filter(pk=flock.pk).update(status=LayerFlock.CLOSED)

    def on_cancel(self, user):
        flock = LayerFlock.objects.select_for_update().get(pk=self.flock_id)
        LayerFlock.objects.filter(pk=flock.pk).update(
            status=LayerFlock.ACTIVE if flock.birds_housed() > 0 else LayerFlock.PLANNED)


# --------------------------------------------------------------------------
# Phase 5: costing
# --------------------------------------------------------------------------
class LayerExpenseCategory(AuditModel):
    """A kind of direct cost charged to a flock that is not feed, medicine or the
    chicks themselves: labour, electricity, litter, transport, repairs."""

    name = models.CharField(max_length=60, unique=True)
    ledger_account = models.ForeignKey(
        "account.ChartOfAccount", on_delete=models.PROTECT, null=True, blank=True, related_name="+",
        help_text="The expense account this kind of cost is debited to when ledger posting is on.")
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["name"]
        verbose_name_plural = "layer expense categories"

    def __str__(self):
        return self.name


class LayerFlockExpense(NumberedModel, NarratedDocument):
    """A direct cost charged to one flock. Moves no stock and no birds; it feeds
    the flock cost ledger and the cost per egg. When ledger posting is on it also posts
    Dr the category's expense account / Cr the expense credit account chosen in settings."""

    NUMBER_FIELD = "expense_no"
    NUMBER_PREFIX = "LFE-"
    NUMBER_WIDTH = 5
    DOC_TYPE = FLOCK_EXPENSE

    expense_no = models.CharField(max_length=20, unique=True, editable=False, blank=True)
    date = models.DateField(default=timezone.localdate)
    flock = models.ForeignKey(LayerFlock, on_delete=models.PROTECT, related_name="expenses")
    category = models.ForeignKey(LayerExpenseCategory, on_delete=models.PROTECT, related_name="+")
    amount = models.DecimalField(max_digits=14, decimal_places=2,
                                 validators=[MinValueValidator(Decimal("0.01"))])
    payee = models.CharField(max_length=120, blank=True, help_text="Who was paid, or the bill reference.")
    remarks = models.TextField(blank=True)

    class Meta:
        ordering = ["-date", "-id"]

    def __str__(self):
        return self.expense_no or "Flock expense"

    def clean(self):
        if self.date and self.date > timezone.localdate():
            raise ValidationError({"date": "The date cannot be in the future."})

    def build_narration(self):
        if not (self.flock_id and self.category_id):
            return ""
        text = f"{self.category.name} cost of {self.amount or 0:,.2f} charged to flock {self.flock.name}"
        if self.date:
            text += f" on {self.date:%d-%b-%Y}"
        if self.payee:
            text += f" ({self.payee})"
        return text + "."

    def on_post(self, user):
        from layer.services import posting
        if not self.category.is_active:
            raise ValidationError(f"The category {self.category.name} is inactive.")
        posting.post_expense(self, user)

    def on_cancel(self, user):
        from layer.services import posting
        posting.reverse(self, user, reason=f"{self.expense_no} cancelled")



# --------------------------------------------------------------------------
# Phase 7: movements and counts - bird transfer, egg transfer, stock verification
# --------------------------------------------------------------------------
class LayerBirdTransfer(NumberedModel, NarratedDocument):
    """Birds of one flock moved from one shed to another: within a farm (brooder to grower, grower
    to layer house) or to another farm. The two sheds' counts change through a pair of ledger rows.
    Between farms, birds that die on the way come off at the receiving shed as their own kind of
    movement, so they count in the flock's mortality without belonging to a daily record. Every other
    record keeps the farm of its own shed, so nothing already recorded moves with the birds."""

    NUMBER_FIELD = "transfer_no"
    NUMBER_PREFIX = "LBT-"
    NUMBER_WIDTH = 5
    DOC_TYPE = BIRD_TRANSFER

    transfer_no = models.CharField(max_length=20, unique=True, editable=False, blank=True)
    date = models.DateField(default=timezone.localdate)
    flock = models.ForeignKey(LayerFlock, on_delete=models.PROTECT, related_name="transfers")
    to_flock = models.ForeignKey(
        LayerFlock, on_delete=models.PROTECT, null=True, blank=True, related_name="moves_in",
        help_text="Blank keeps the birds in their own flock.")
    from_shed = models.ForeignKey(LayerShed, on_delete=models.PROTECT, related_name="+")
    to_shed = models.ForeignKey(LayerShed, on_delete=models.PROTECT, related_name="+")
    quantity = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    reason = models.CharField(max_length=120, blank=True, help_text="For example: moved to layer house at 17 weeks.")
    vehicle = models.CharField(max_length=50, blank=True)
    dead_in_transit = models.PositiveIntegerField(default=0, help_text="Only for a move between farms.")
    remarks = models.TextField(blank=True)

    class Meta:
        ordering = ["-date", "-id"]

    def __str__(self):
        return self.transfer_no or "Bird transfer"

    @property
    def mixing(self):
        """Whether the birds join a different flock."""
        return bool(self.to_flock_id and self.to_flock_id != self.flock_id)

    @property
    def destination_flock(self):
        return self.to_flock if self.mixing else self.flock

    def mixing_warnings(self):
        """What differs between the two flocks, in words. The receiving flock's breed, age and production
        standard will apply to the birds that join it."""
        if not self.mixing:
            return []
        giving, taking = self.flock, self.to_flock
        out = [f"Their costs so far move with the birds, and from then on {taking.name}'s breed, age and "
               "production standard apply to them."]
        if giving.breed_id != taking.breed_id:
            out.append(f"The breeds differ: {giving.breed.name} into {taking.breed.name}.")
        on = self.date or timezone.localdate()
        ages = giving.age_weeks(on), taking.age_weeks(on)
        if None in ages:
            out.append("The age of one of the flocks is not known.")
        elif ages[0] != ages[1]:
            out.append(f"The ages differ: {giving.name} is {ages[0]} weeks old, {taking.name} is {ages[1]}.")
        return out

    @property
    def crossing(self):
        """Whether the birds go to another farm."""
        return bool(self.from_shed_id and self.to_shed_id and self.from_shed.farm_id != self.to_shed.farm_id)

    @property
    def arrived(self):
        return (self.quantity or 0) - (self.dead_in_transit or 0)

    def clean(self):
        errors = {}
        if self.date and self.date > timezone.localdate():
            errors["date"] = "The date cannot be in the future."
        if self.flock_id:
            if self.flock.status == LayerFlock.CLOSED:
                errors["flock"] = "This flock is closed. Cancel its flock closure first if this entry still has to be made or changed."
            if self.from_shed_id:
                from layer.services import flock as flock_svc
                if self.from_shed.farm_id not in flock_svc.farm_ids_on(self.flock, self.date):
                    errors["from_shed"] = "The flock was not on this shed's farm on that day."
        if self.dead_in_transit:
            if self.from_shed_id and self.to_shed_id and not self.crossing:
                errors["dead_in_transit"] = ("Deaths on the way are for a move between farms. Within a farm, "
                                             "record them on the Daily Record.")
            elif self.quantity and self.dead_in_transit > self.quantity:
                errors["dead_in_transit"] = "More birds cannot die on the way than were moved."
        if self.to_flock_id and self.to_flock_id == self.flock_id:
            self.to_flock = None                                  # the same flock is no change of flock
        if self.mixing:
            if self.to_flock.status == LayerFlock.CLOSED:
                errors["to_flock"] = ("This flock is closed. Cancel its flock closure first if birds still have "
                                      "to join it.")
            if not (self.reason or "").strip():
                errors["reason"] = "Give the reason for mixing two flocks."
        elif self.from_shed_id and self.from_shed_id == self.to_shed_id:
            errors["to_shed"] = "Choose a different shed to move the birds to."
        from layer.services import farm_status
        if self.to_shed_id and not self.to_shed.is_active and not farm_status.unchanged(self, "to_shed"):
            errors["to_shed"] = "This shed is inactive."
        if errors:
            raise ValidationError(errors)

    def build_narration(self):
        if not (self.flock_id and self.from_shed_id and self.to_shed_id):
            return ""
        source, target = ((str(self.from_shed), str(self.to_shed)) if self.crossing
                          else (self.from_shed.name, self.to_shed.name))
        if self.mixing and self.from_shed_id == self.to_shed_id:
            text = (f"Moved {self.quantity or 0:,} birds of flock {self.flock.name} into flock "
                    f"{self.to_flock.name} in {self.to_shed.name}")
        else:
            text = (f"Moved {self.quantity or 0:,} birds of flock {self.flock.name} from {source} "
                    f"to {target}")
            if self.mixing:
                text += f", into flock {self.to_flock.name}"
        if self.date:
            text += f" on {self.date:%d-%b-%Y}"
        if self.vehicle:
            text += f" by vehicle {self.vehicle}"
        text += f" ({self.reason})" if self.reason else ""
        if self.dead_in_transit:
            text += f"; {self.dead_in_transit:,} died on the way, {self.arrived:,} arrived"
        return text + "."

    def _count(self, shed, on_date=None, flock_id=None):
        qs = LayerBirdLedger.objects.filter(flock_id=flock_id or self.flock_id, shed_id=shed.pk)
        if on_date:
            qs = qs.filter(date__lte=on_date)
        return qs.aggregate(t=Sum("quantity"))["t"] or 0

    def _lock(self):
        """Both flocks and both sheds, always in the same order so two postings cannot deadlock."""
        for pk in sorted({self.flock_id, self.destination_flock.pk}):
            LayerFlock.objects.select_for_update().get(pk=pk)
        for pk in sorted({self.from_shed_id, self.to_shed_id}):
            LayerShed.objects.select_for_update().get(pk=pk)

    def _movement(self):
        return LayerBirdLedger.FLOCK_MOVE if self.mixing else LayerBirdLedger.TRANSFER

    def _refresh_flocks(self):
        from layer.services import flock as flock_svc
        if self.mixing:
            for pk in (self.flock_id, self.to_flock_id):
                flock_svc.refresh_flock_status(LayerFlock.objects.get(pk=pk))

    def on_post(self, user):
        from layer.services import flock as flock_svc
        self._lock()
        into = self.destination_flock
        held = min(self._count(self.from_shed, self.date), self._count(self.from_shed))
        if self.quantity > held:
            raise ValidationError(
                f"{self.from_shed.name} holds {held:,} birds of flock {self.flock.name} as of "
                f"{self.date:%d-%b-%Y}; {self.quantity:,} cannot be moved.")
        capacity = self.to_shed.capacity
        if capacity:
            current = flock_svc.shed_birds(self.to_shed_id)
            if self.to_shed_id == self.from_shed_id:
                current -= self.quantity                          # mixed where they stand: they take no new room
            if current + self.arrived > capacity:
                raise ValidationError(
                    f"{self.to_shed.name} holds {current:,} of {capacity:,} birds; "
                    f"{self.arrived:,} more would exceed its capacity.")
        write_ledger(self, self.flock, self.from_shed, self.date, self._movement(), -self.quantity, user)
        write_ledger(self, into, self.to_shed, self.date, self._movement(), self.quantity, user)
        if self.dead_in_transit:
            write_ledger(self, into, self.to_shed, self.date, LayerBirdLedger.TRANSIT,
                         -self.dead_in_transit, user)
        self._refresh_flocks()

    def on_cancel(self, user):
        self._lock()
        into = self.destination_flock
        at_destination = self._count(self.to_shed, flock_id=into.pk)
        if self.arrived > at_destination:
            raise ValidationError(
                f"Only {at_destination:,} birds of flock {into.name} are in {self.to_shed.name}; they have been "
                f"lost or moved since, so the {self.arrived:,} that arrived cannot be moved back.")
        if self.dead_in_transit:
            write_ledger(self, into, self.to_shed, self.date, LayerBirdLedger.TRANSIT,
                         self.dead_in_transit, user, reversal=True)
        write_ledger(self, into, self.to_shed, self.date, self._movement(), -self.quantity, user, reversal=True)
        write_ledger(self, self.flock, self.from_shed, self.date, self._movement(), self.quantity, user,
                     reversal=True)
        self._refresh_flocks()


class LayerEggTransfer(NumberedModel, StockLinkedMixin, NarratedDocument):
    """Eggs moved from one farm's egg store to another's. Issued from the first store and
    received into the second at the same value, so the transfer neither creates nor
    destroys value. One line per grade, plus any ungraded eggs."""

    NUMBER_FIELD = "transfer_no"
    NUMBER_PREFIX = "LET-"
    NUMBER_WIDTH = 5
    DOC_TYPE = EGG_TRANSFER

    transfer_no = models.CharField(max_length=20, unique=True, editable=False, blank=True)
    date = models.DateField(default=timezone.localdate)
    from_farm = models.ForeignKey(LayerFarm, on_delete=models.PROTECT, related_name="+")
    to_farm = models.ForeignKey(LayerFarm, on_delete=models.PROTECT, related_name="+")
    ungraded_qty = models.PositiveIntegerField(default=0, help_text="Ungraded eggs moved.")
    vehicle = models.CharField(max_length=50, blank=True)
    remarks = models.TextField(blank=True)

    class Meta:
        ordering = ["-date", "-id"]

    def __str__(self):
        return self.transfer_no or "Egg transfer"

    @property
    def farm(self):
        return self.from_farm

    @property
    def farm_id(self):
        return self.from_farm_id

    @property
    def total_eggs(self):
        return (self.ungraded_qty or 0) + sum(l.quantity for l in self.lines.all())

    def clean(self):
        errors = {}
        if self.date and self.date > timezone.localdate():
            errors["date"] = "The date cannot be in the future."
        if self.from_farm_id and self.from_farm_id == self.to_farm_id:
            errors["to_farm"] = "Choose a different farm to send the eggs to."
        if errors:
            raise ValidationError(errors)

    def build_narration(self):
        if not (self.from_farm_id and self.to_farm_id):
            return ""
        lines = self.narration_lines("grade")
        total = (self.ungraded_qty or 0) + sum(l.quantity for l in lines)
        text = f"Moved {total:,} eggs from {self.from_farm.name} to {self.to_farm.name}"
        if self.date:
            text += f" on {self.date:%d-%b-%Y}"
        if lines:
            text += ": " + ", ".join(f"{l.quantity:,} {l.grade.code}" for l in lines)
            if self.ungraded_qty:
                text += f", {self.ungraded_qty:,} ungraded"
        return text + "."

    def on_post(self, user):
        from layer.services import stock
        lines = list(self.lines.select_related("grade", "grade__item"))
        if not lines and not self.ungraded_qty:
            raise ValidationError("Enter the eggs to move before posting.")
        cfg = LayerStockSettings.get_solo()
        source, target = self.from_farm.egg_store, self.to_farm.egg_store
        if target is None:
            raise ValidationError(f"Farm {self.to_farm.name} has no egg store set. Set it on the Layer Farm master.")
        if source is not None and source.pk == target.pk:
            raise ValidationError(
                f"{self.from_farm.name} and {self.to_farm.name} use the same egg store ({source.name}), so there "
                "is nothing to move. Give them separate egg stores on the Layer Farm master.")
        moves = [(l.grade.item, l.quantity, f"item for grade {l.grade.code}") for l in lines]
        if self.ungraded_qty:
            moves.append((cfg.ungraded_egg_item, self.ungraded_qty, "ungraded egg item"))
        for item, qty, label in moves:
            out = stock.issue(self, item, qty, source, cfg.egg_account, "egg", user, item_label=label,
                              store_label="egg store")
            stock.receive(self, item, qty, target, cfg.egg_account, "egg", label, user, rate=out.rate,
                          store_label="egg store")


class LayerEggTransferLine(models.Model):
    transfer = models.ForeignKey(LayerEggTransfer, on_delete=models.CASCADE, related_name="lines")
    grade = models.ForeignKey(LayerEggGrade, on_delete=models.PROTECT, related_name="+")
    quantity = models.PositiveIntegerField(validators=[MinValueValidator(1)])

    class Meta:
        ordering = ["grade__sort_order", "grade__min_weight_g"]
        constraints = [
            models.UniqueConstraint(fields=["transfer", "grade"], name="layer_egg_transfer_line_one_per_grade"),
        ]

    def __str__(self):
        return f"{self.grade.code} x {self.quantity}"


class LayerStockVerification(NumberedModel, StockLinkedMixin, NarratedDocument):
    """A physical count of a farm's egg store and feed store, with the difference between
    the count and the books written off or written on as an ordinary stock document.

    A line is an item and the quantity actually counted. Egg items are counted against the
    farm's egg store and every other item against its feed store. Items left out are
    not counted and not touched."""

    NUMBER_FIELD = "verification_no"
    NUMBER_PREFIX = "LSV-"
    NUMBER_WIDTH = 5
    DOC_TYPE = STOCK_VERIFICATION

    verification_no = models.CharField(max_length=20, unique=True, editable=False, blank=True)
    date = models.DateField(default=timezone.localdate)
    farm = models.ForeignKey(LayerFarm, on_delete=models.PROTECT, related_name="+")
    remarks = models.TextField(blank=True)

    class Meta:
        ordering = ["-date", "-id"]

    def __str__(self):
        return self.verification_no or "Stock verification"

    def clean(self):
        if self.date and self.date > timezone.localdate():
            raise ValidationError({"date": "The date cannot be in the future."})

    @property
    def difference_total(self):
        return sum((l.difference or Decimal("0") for l in self.lines.all()), Decimal("0"))

    def build_narration(self):
        if not self.farm_id:
            return ""
        text = f"Physical stock count at {self.farm.name}"
        if self.date:
            text += f" on {self.date:%d-%b-%Y}"
        lines = self.narration_lines("item")
        if lines and self.posted_at and getattr(self, "preview_lines", None) is None:
            diffs = [l for l in lines if l.difference]
            text += (": " + ", ".join(f"{l.item.description or l.item.item_code} {l.difference:+,.3f}" for l in diffs)
                     if diffs else ": no differences")
        elif lines:
            # Differences are worked out on posting; until then there is only what was counted.
            text += ": counted " + ", ".join(f"{l.item.description or l.item.item_code} {l.counted_qty:,.3f}"
                                             for l in lines)
        return text + "."

    def egg_item_ids(self):
        cfg = LayerStockSettings.get_solo()
        ids = set(LayerEggGrade.objects.values_list("item_id", flat=True))
        if cfg.ungraded_egg_item_id:
            ids.add(cfg.ungraded_egg_item_id)
        return ids

    def on_post(self, user):
        from inventory.models import warehouse_item_stock
        from inventory.services.valuation import compute_issue_rate
        from layer.services import stock
        lines = list(self.lines.select_related("item"))
        if not lines:
            raise ValidationError("Enter at least one counted quantity before posting.")
        cfg = LayerStockSettings.get_solo()
        eggs = self.egg_item_ids()
        for line in lines:
            is_egg = line.item_id in eggs
            store = self.farm.egg_store if is_egg else self.farm.feed_store
            account = cfg.egg_account if is_egg else cfg.feed_account
            label = "egg" if is_egg else "feed"
            if store is None:
                raise ValidationError(f"Farm {self.farm.name} has no {'egg' if is_egg else 'feed'} store set.")
            book = warehouse_item_stock(line.item_id, store.pk, as_of_date=self.date)
            line.book_qty = book
            line.difference = (line.counted_qty - book)
            line.save(update_fields=["book_qty", "difference"])
            if line.difference > 0:
                try:
                    rate = compute_issue_rate(line.item, store.pk, self.date, Decimal("1"))
                except Exception:
                    rate = line.item.standard_cost_per_unit
                stock.receive(self, line.item, line.difference, store, account, label, "item", user,
                              rate=rate or line.item.standard_cost_per_unit)
            elif line.difference < 0:
                stock.issue(self, line.item, -line.difference, store, account, label, user,
                            item_label="item", store_label=f"{label} store")


class LayerStockVerificationLine(models.Model):
    verification = models.ForeignKey(LayerStockVerification, on_delete=models.CASCADE, related_name="lines")
    item = models.ForeignKey("inventory.Item", on_delete=models.PROTECT, related_name="+")
    counted_qty = models.DecimalField(max_digits=12, decimal_places=3, validators=[MinValueValidator(0)])
    book_qty = models.DecimalField(max_digits=12, decimal_places=3, default=0, editable=False)
    difference = models.DecimalField(max_digits=12, decimal_places=3, default=0, editable=False)

    class Meta:
        ordering = ["item__item_code"]
        constraints = [
            models.UniqueConstraint(fields=["verification", "item"], name="layer_verification_line_one_per_item"),
        ]

    def __str__(self):
        return f"{self.item_id} counted {self.counted_qty}"



class LayerSalesOrder(NumberedModel, NarratedDocument):
    """A customer's order for graded eggs, ahead of the sale. Posting confirms it; it
    moves no stock and posts nothing. Egg sales made against it are checked against
    what is still to be supplied, and the order shows what has gone and what is left."""

    NUMBER_FIELD = "order_no"
    NUMBER_PREFIX = "LSO-"
    NUMBER_WIDTH = 5
    DOC_TYPE = SALES_ORDER

    order_no = models.CharField(max_length=20, unique=True, editable=False, blank=True)
    date = models.DateField(default=timezone.localdate)
    farm = models.ForeignKey(LayerFarm, on_delete=models.PROTECT, related_name="+")
    customer = models.ForeignKey("sales.Customer", on_delete=models.PROTECT, related_name="+")
    delivery_date = models.DateField(null=True, blank=True, help_text="When the customer wants the eggs.")
    total_eggs = models.PositiveIntegerField(default=0, editable=False)
    total_amount = models.DecimalField(max_digits=14, decimal_places=2, default=0, editable=False,
                                       help_text="Eggs at the ordered rates, before tax.")
    remarks = models.TextField(blank=True)

    class Meta:
        ordering = ["-date", "-id"]

    def __str__(self):
        return self.order_no or "Sales order"

    def clean(self):
        if self.delivery_date and self.date and self.delivery_date < self.date:
            raise ValidationError({"delivery_date": "Delivery cannot be before the order date."})

    def recalculate(self, lines=None):
        lines = list(self.lines.all()) if lines is None else lines
        self.total_eggs = sum(l.quantity for l in lines)
        self.total_amount = sum((l.amount for l in lines), Decimal("0"))

    def supplied_by_grade(self, exclude_sale_pk=None, exclude_dispatch_pk=None):
        """Eggs already supplied per grade: billed by posted sales against this order, plus eggs dispatched
        against it and not billed yet. Once billed, a dispatch counts only for what its bill accepted."""
        qs = LayerEggSaleLine.objects.filter(sale__order=self, sale__status=WorkflowDocument.POSTED)
        if exclude_sale_pk:
            qs = qs.exclude(sale_id=exclude_sale_pk)
        out = {r["grade_id"]: r["t"] for r in qs.values("grade_id").annotate(t=Sum("quantity"))}
        billed = LayerEggSale.objects.filter(status=WorkflowDocument.POSTED, dispatch__isnull=False)
        if exclude_sale_pk:
            billed = billed.exclude(pk=exclude_sale_pk)
        waiting = LayerEggDispatchLine.objects.filter(
            dispatch__order=self, dispatch__status=WorkflowDocument.POSTED
        ).exclude(dispatch_id__in=billed.values("dispatch_id"))
        if exclude_dispatch_pk:
            waiting = waiting.exclude(dispatch_id=exclude_dispatch_pk)
        for r in waiting.values("grade_id").annotate(t=Sum("quantity")):
            out[r["grade_id"]] = out.get(r["grade_id"], 0) + r["t"]
        return out

    def balance_rows(self):
        """One row per ordered grade: ordered, supplied, still to supply."""
        supplied = self.supplied_by_grade()
        return [{"grade": l.grade, "ordered": l.quantity, "rate": l.rate, "supplied": supplied.get(l.grade_id, 0),
                 "balance": max(l.quantity - supplied.get(l.grade_id, 0), 0)}
                for l in self.lines.select_related("grade")]

    @property
    def fully_supplied(self):
        rows = self.balance_rows()
        return bool(rows) and all(r["balance"] == 0 for r in rows)

    def build_narration(self):
        if not (self.farm_id and self.customer_id):
            return ""
        text = f"Order from {self.customer.name} for {self.total_eggs or 0:,} eggs from {self.farm.name}"
        if self.date:
            text += f" on {self.date:%d-%b-%Y}"
        lines = self.narration_lines("grade")
        if lines:
            text += ": " + ", ".join(f"{l.quantity:,} {l.grade.code} @ {l.rate}" for l in lines)
        if self.delivery_date:
            text += f"; delivery by {self.delivery_date:%d-%b-%Y}"
        return text + "."

    def on_post(self, user):
        if not self.lines.exists():
            raise ValidationError("Enter the eggs ordered before posting.")

    def on_cancel(self, user):
        live = self.sales.exclude(status__in=[WorkflowDocument.DRAFT, WorkflowDocument.CANCELLED]).exists()
        if live:
            raise ValidationError("Egg sales have been made against this order. Cancel them first.")
        if self.dispatches.exclude(status__in=[WorkflowDocument.DRAFT, WorkflowDocument.CANCELLED]).exists():
            raise ValidationError("Eggs have been dispatched against this order. Cancel those dispatches first.")


class LayerSalesOrderLine(models.Model):
    order = models.ForeignKey(LayerSalesOrder, on_delete=models.CASCADE, related_name="lines")
    grade = models.ForeignKey(LayerEggGrade, on_delete=models.PROTECT, related_name="+")
    quantity = models.PositiveIntegerField(validators=[MinValueValidator(1)])
    rate = models.DecimalField(max_digits=8, decimal_places=4, validators=[MinValueValidator(Decimal("0.0001"))])
    amount = models.DecimalField(max_digits=14, decimal_places=2, default=0, editable=False)

    class Meta:
        ordering = ["grade__sort_order", "grade__min_weight_g"]
        constraints = [
            models.UniqueConstraint(fields=["order", "grade"], name="layer_order_line_one_per_grade"),
        ]

    def __str__(self):
        return f"{self.grade.code} x {self.quantity} @ {self.rate}"

    def compute(self):
        self.amount = (Decimal(self.quantity) * Decimal(str(self.rate))).quantize(Decimal("0.01"))

    def save(self, *args, **kwargs):
        self.compute()
        super().save(*args, **kwargs)



class LayerFlockBudget(AuditModel):
    """What a flock is expected to cost, produce and earn, to measure the actuals against.

    One budget per flock: an amount for each cost head (the same four the cost ledger
    uses), the eggs expected over the flock's laying life, and the revenue expected.
    """

    flock = models.OneToOneField(LayerFlock, on_delete=models.CASCADE, related_name="budget")
    chicks = models.DecimalField(max_digits=14, decimal_places=2, default=0, validators=[MinValueValidator(0)])
    feed = models.DecimalField(max_digits=14, decimal_places=2, default=0, validators=[MinValueValidator(0)])
    medicine = models.DecimalField(max_digits=14, decimal_places=2, default=0, validators=[MinValueValidator(0)])
    other = models.DecimalField(max_digits=14, decimal_places=2, default=0, validators=[MinValueValidator(0)],
                                help_text="Labour, electricity, litter, transport, repairs.")
    eggs = models.PositiveBigIntegerField(default=0, help_text="Eggs expected to be laid.")
    revenue = models.DecimalField(max_digits=14, decimal_places=2, default=0, validators=[MinValueValidator(0)],
                                  help_text="Revenue expected, before tax.")
    remarks = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["flock__name"]

    def __str__(self):
        return f"Budget for {self.flock}"

    @property
    def cost(self):
        return (self.chicks or 0) + (self.feed or 0) + (self.medicine or 0) + (self.other or 0)



# --------------------------------------------------------------------------
# Phase 7: feed schedule and equipment masters
# --------------------------------------------------------------------------
class LayerFeedSchedule(AuditModel):
    """What to feed and how much, by age: for birds from ``from_week`` to ``to_week`` of age,
    this feed at this many grams per bird per day. A schedule for a breed beats one for all
    breeds. It is guidance - nothing stops a different feed being given - and the Feed Plan
    vs Actual report shows how far the flock was from it."""

    name = models.CharField(max_length=60, help_text="For example: Grower, Pre-lay, Layer phase 1.")
    breed = models.ForeignKey(LayerBreed, on_delete=models.PROTECT, null=True, blank=True, related_name="+",
                              help_text="Leave blank for every breed.")
    from_week = models.PositiveSmallIntegerField(help_text="Bird age in weeks, from.")
    to_week = models.PositiveSmallIntegerField(help_text="Bird age in weeks, up to and including.")
    item = models.ForeignKey("inventory.Item", on_delete=models.PROTECT, related_name="+",
                             help_text="The feed to give.")
    grams_per_bird_day = models.DecimalField(max_digits=6, decimal_places=1,
                                             validators=[MinValueValidator(Decimal("0.1"))])
    protein_pct = models.DecimalField(max_digits=4, decimal_places=1, null=True, blank=True,
                                      validators=[MinValueValidator(0), MaxValueValidator(100)],
                                      help_text="Crude protein of this feed (specification).")
    energy_kcal = models.PositiveIntegerField(null=True, blank=True,
                                              help_text="Metabolisable energy, kcal per kg (specification).")
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["breed__name", "from_week"]
        verbose_name_plural = "layer feed schedules"

    def __str__(self):
        who = self.breed.name if self.breed_id else "all breeds"
        return f"{self.name} ({who}, weeks {self.from_week}-{self.to_week})"

    def clean(self):
        if self.from_week is not None and self.to_week is not None and self.to_week < self.from_week:
            raise ValidationError({"to_week": "The last week cannot be before the first."})

    @classmethod
    def for_age(cls, breed, week):
        """The schedule line in force for a bird of ``breed`` at ``week`` of age, or None."""
        qs = cls.objects.filter(is_active=True, from_week__lte=week, to_week__gte=week).select_related("item")
        return qs.filter(breed=breed).first() or qs.filter(breed__isnull=True).first()


class LayerEquipment(AuditModel):
    """A piece of equipment on a farm: feeders, drinkers, cages, fans, lights, generators,
    egg belts. A register, so what is installed where, and in what state, is known."""

    TYPES = [("feeder", "Feeder"), ("drinker", "Drinker"), ("cage", "Cage / battery"), ("fan", "Fan / ventilation"),
             ("light", "Lighting"), ("generator", "Generator / power"), ("egg_belt", "Egg belt / collection"),
             ("other", "Other")]
    WORKING, REPAIR, RETIRED = "working", "needs_repair", "retired"
    STATUSES = [(WORKING, "Working"), (REPAIR, "Needs repair"), (RETIRED, "Retired")]

    name = models.CharField(max_length=80)
    equipment_type = models.CharField(max_length=12, choices=TYPES, default="other")
    farm = models.ForeignKey(LayerFarm, on_delete=models.PROTECT, related_name="equipment")
    shed = models.ForeignKey(LayerShed, on_delete=models.PROTECT, null=True, blank=True, related_name="equipment",
                             help_text="Leave blank for farm-level equipment.")
    serial_no = models.CharField(max_length=60, blank=True)
    installed_on = models.DateField(null=True, blank=True)
    status = models.CharField(max_length=12, choices=STATUSES, default=WORKING)
    remarks = models.TextField(blank=True)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["farm__name", "shed__name", "name"]
        verbose_name_plural = "layer equipment"

    def __str__(self):
        return f"{self.name} ({self.farm.name}{f' / {self.shed.name}' if self.shed_id else ''})"

    def clean(self):
        if self.shed_id and self.farm_id and self.shed.farm_id != self.farm_id:
            raise ValidationError({"shed": "This shed belongs to a different farm."})


class LayerEntryLocation(models.Model):
    """The phone's position when an entry was made. One per entry; see ``layer.services.location``."""

    content_type = models.ForeignKey(ContentType, on_delete=models.CASCADE, related_name="+")
    object_id = models.PositiveIntegerField()
    content_object = GenericForeignKey("content_type", "object_id")
    latitude = models.FloatField()
    longitude = models.FloatField()
    accuracy_m = models.FloatField(null=True, blank=True)
    #: The phone's clock when it took the reading (an offline entry arrives later).
    captured_at = models.DateTimeField(null=True, blank=True)
    captured_by = models.ForeignKey(settings.AUTH_USER_MODEL, null=True, blank=True, on_delete=models.SET_NULL,
                                    related_name="+")
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [models.UniqueConstraint(fields=["content_type", "object_id"], name="layer_one_location_per_entry")]

    def __str__(self):
        return f"{self.latitude:.5f}, {self.longitude:.5f}"


class LayerAttachmentManager(models.Manager):
    def for_model(self, model):
        return self.filter(content_type=ContentType.objects.get_for_model(model))


class LayerAttachment(models.Model):
    """A picture or PDF filed against a Layer entry, as the other modules' records carry. One table serves
    every Layer document; kept in the private media storage like the ERP's other scans."""

    content_type = models.ForeignKey(ContentType, on_delete=models.PROTECT, related_name="+")
    object_id = models.PositiveIntegerField()
    content_object = GenericForeignKey("content_type", "object_id")
    file = models.FileField(upload_to="layer/attachments/%Y/%m/", storage=private_media_storage)
    caption = models.CharField(max_length=150, blank=True)
    uploaded_by = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True, related_name="+")
    uploaded_at = models.DateTimeField(auto_now_add=True)

    objects = LayerAttachmentManager()

    class Meta:
        ordering = ["id"]
        indexes = [models.Index(fields=["content_type", "object_id"], name="layer_attach_object_idx")]

    def __str__(self):
        return f"{self.content_type_id}/{self.object_id}: {self.name}"

    @property
    def name(self):
        return self.file.name.rsplit("/", 1)[-1]


# --------------------------------------------------------------------------
# egg dispatch: the eggs leave before the sale
# --------------------------------------------------------------------------
class LayerEggDispatch(NumberedModel, StockLinkedMixin, NarratedDocument):
    """Eggs sent to a customer ahead of the bill. Posting issues them from the farm's egg store. The one egg
    sale made from it bills what the customer accepted and records the rest as returned or lost; that sale
    moves no stock out. It posts nothing to the accounts."""

    NUMBER_FIELD = "dispatch_no"
    NUMBER_PREFIX = "LED-"
    NUMBER_WIDTH = 5
    DOC_TYPE = EGG_DISPATCH

    dispatch_no = models.CharField(max_length=20, unique=True, editable=False, blank=True)
    date = models.DateField(default=timezone.localdate)
    farm = models.ForeignKey(LayerFarm, on_delete=models.PROTECT, related_name="+")
    customer = models.ForeignKey("sales.Customer", on_delete=models.PROTECT, related_name="+")
    order = models.ForeignKey(LayerSalesOrder, on_delete=models.PROTECT, null=True, blank=True,
                              related_name="dispatches")
    vehicle = models.CharField(max_length=50, blank=True)
    driver = models.CharField(max_length=80, blank=True)
    hold_override_reason = models.CharField(
        max_length=255, blank=True,
        help_text="Needed only to send eggs while a flock on the farm is in a medication withdrawal.")
    total_eggs = models.PositiveIntegerField(default=0, editable=False)
    remarks = models.TextField(blank=True)

    class Meta:
        ordering = ["-date", "-id"]

    def __str__(self):
        return self.dispatch_no or "Egg dispatch"

    def clean(self):
        if self.date and self.date > timezone.localdate():
            raise ValidationError({"date": "The date cannot be in the future."})

    def recalculate(self, lines=None):
        lines = list(self.lines.all()) if lines is None else lines
        self.total_eggs = sum(l.quantity for l in lines)

    @property
    def bill(self):
        """Its sale: the one that is not cancelled, or None."""
        return self.sales.exclude(status=WorkflowDocument.CANCELLED).first()

    def issue_rate(self, item):
        """What the eggs of that item left the store at, so that returned ones come back at the same value."""
        for link in self.stock_links().filter(kind=LayerStockLink.ISSUE, item=item).order_by("-id"):
            if not link.reversals.exists():
                return link.rate
        return None

    def build_narration(self):
        if not (self.farm_id and self.customer_id):
            return ""
        text = f"Dispatched {self.total_eggs or 0:,} eggs from {self.farm.name} to {self.customer.name}"
        if self.date:
            text += f" on {self.date:%d-%b-%Y}"
        lines = self.narration_lines("grade")
        if lines:
            text += ": " + ", ".join(f"{l.quantity:,} {l.grade.code}" for l in lines)
        if self.vehicle:
            text += f" by vehicle {self.vehicle}"
        return text + "."

    def on_post(self, user):
        from layer.services import stock
        lines = list(self.lines.select_related("grade", "grade__item"))
        if not lines:
            raise ValidationError("Enter the eggs dispatched before posting.")
        refuse_held_eggs(self.farm_id, self.date, self.hold_override_reason, "sent out")
        if self.order_id:
            check_against_order(self.order_id, self.farm_id, self.customer_id, lines,
                                exclude_dispatch_pk=self.pk, what="this dispatch")
        cfg = LayerStockSettings.get_solo()
        for line in lines:
            stock.issue(self, line.grade.item, line.quantity, self.farm.egg_store, cfg.egg_account, "egg",
                        user, item_label=f"item for grade {line.grade.code}", store_label="egg store")

    def on_cancel(self, user):
        from layer.services import stock
        if self.bill is not None:
            raise ValidationError(
                f"Dispatch {self.dispatch_no} has a bill ({self.bill.sale_no}). Cancel or delete the bill first.")
        stock.reverse(self, user)


class LayerEggDispatchLine(models.Model):
    dispatch = models.ForeignKey(LayerEggDispatch, on_delete=models.CASCADE, related_name="lines")
    grade = models.ForeignKey(LayerEggGrade, on_delete=models.PROTECT, related_name="+")
    quantity = models.PositiveIntegerField(validators=[MinValueValidator(1)])

    class Meta:
        ordering = ["grade__sort_order", "grade__min_weight_g"]
        constraints = [
            models.UniqueConstraint(fields=["dispatch", "grade"], name="layer_dispatch_line_one_per_grade"),
        ]

    def __str__(self):
        return f"{self.grade.code} x {self.quantity}"


class LayerEggSaleShortfall(models.Model):
    """Of the eggs a bill's dispatch sent, those of one grade that are not billed."""

    sale = models.ForeignKey(LayerEggSale, on_delete=models.CASCADE, related_name="shortfalls")
    grade = models.ForeignKey(LayerEggGrade, on_delete=models.PROTECT, related_name="+")
    returned = models.PositiveIntegerField(default=0, help_text="Came back into the egg store.")
    lost = models.PositiveIntegerField(default=0, help_text="Broken or lost on the way.")

    class Meta:
        ordering = ["grade__sort_order", "grade__min_weight_g"]
        constraints = [
            models.UniqueConstraint(fields=["sale", "grade"], name="layer_shortfall_one_per_grade"),
        ]

    def __str__(self):
        return f"{self.grade.code}: {self.returned} returned, {self.lost} lost"
