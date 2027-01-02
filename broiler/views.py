#pylint: disable=no-member

from typing import Dict, List, Optional, Union
from django.shortcuts import render, get_object_or_404, redirect

# Data scoping: every user-facing option list below is narrowed to the
# branches / farms / warehouses the signed-in user is scoped to.
from user.services.scoping import (allowed_ids, branches_for, customers_for,
                                   farm_ids_for, farms_for, lines_for, scope_any,
                                   scope_multi,
                                   scope_or_null, scope_queryset, suppliers_for,
                                   supervisors_for, warehouse_choices, warehouses_for)
from django.contrib.auth.decorators import login_required
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.http import require_POST
from django.contrib import messages
from django.http import Http404, JsonResponse
from django.db.models import Count, F, Max, Min, Prefetch, Q, Sum
from django.core.files.storage import default_storage
from django.core.exceptions import ValidationError
from Hitech_BIMS.entry_dates import reject_future_date, date_from_query
from django.db import transaction
from django.core.cache import cache
from django.conf import settings
from alerts.entry_source import entry_sources
from .models import (
    BirdSale, LiftingChallan, BirdSalePhoto, BirdSaleReceipt, BirdSaleReceiptAttachment, Branch, Breed, BreedStandard, BroilerBatch, BroilerDisease, BroilerFarm, BroilerFarmImage,
    BroilerFarmShed, BroilerLine, DailyEntry, DailyEntryPhoto, DailyEntryAttachment, Farmer, FarmerGroup,
    GrowingChargeScheme, GCProductionCostIncentive, GCSalesIncentive, GCMortalityIncentive,
    GCFCRIncentive, GCSummerIncentive, GCProductionCostDecentive, GCMortalityDecentive,
    GCFCRRecovery, GCFarmerClassification, GrowingChargeSettlement, GCSettlementAttachment,
    MedicineVaccineEntry, MedicineVaccineEntryAttachment,
    Region, Supervisor, FeedPhaseMaster, FeedPhaseLine, BirdCategory,
    FarmLocationCapture, FarmCaptureFile, FarmerFarmSetupRequest, FarmerFarmSetupRequestShed,
    FarmerFarmSetupRequestPhoto, FarmerFarmSetupRequestAttachment,
)
from account.models import ChartOfAccount
from .services import gc_posting
from .services import feed_requirement as fr_engine
from .services import feed_schedule as fs_bulk
from .services.open_batches import entry_farms, farm_ids_with_open_batch
from .services.entry_diseases import clean_diseases, disease_details
from .services.entry_geofence import (
    GeofenceRefused, apply_to_entry as apply_geofence, covers, farm_notice, log_refusal,
    needs_position, rule_for, write_audit)
from inventory.models import Item, Warehouse
from inventory.services.valuation import reuse_ledger_reads
from sales.models import Customer
from hatchery_master.models import Hatchery
from decimal import Decimal, ROUND_HALF_UP, InvalidOperation
from datetime import date, timedelta
from django.utils import timezone
import json
import logging
from user.services.record_reach import limits_for, records_in_reach

logger = logging.getLogger(__name__)


def _uom_label(uom):
    """Display text for a UnitOfMeasurement FK (symbol if set, else name)."""
    if not uom:
        return ""
    return uom.symbol or uom.name

# Constants
STATES_AND_TERRITORIES = [
    "Andhra Pradesh", "Arunachal Pradesh", "Assam", "Bihar", "Chhattisgarh",
    "Goa", "Gujarat", "Haryana", "Himachal Pradesh", "Jharkhand", "Karnataka",
    "Kerala", "Madhya Pradesh", "Maharashtra", "Manipur", "Meghalaya", "Mizoram",
    "Nagaland", "Odisha", "Punjab", "Rajasthan", "Sikkim", "Tamil Nadu",
    "Telangana", "Tripura", "Uttar Pradesh", "Uttarakhand", "West Bengal",
    "Andaman and Nicobar Islands", "Chandigarh",
    "Dadra and Nagar Haveli and Daman and Diu", "Delhi", "Jammu and Kashmir",
    "Ladakh", "Lakshadweep", "Puducherry",
]

class BaseAPIView(View):
    """Base class for API views with common functionality."""
    
    def handle_exception(self, e: Exception) -> JsonResponse:
        """Handle common exceptions and return appropriate responses."""
        logger.error(f"Error in {self.__class__.__name__}: {str(e)}", exc_info=True)
        if isinstance(e, Http404):
            return JsonResponse({"error": str(e)}, status=404)
        if isinstance(e, ValidationError):
            if hasattr(e, "message_dict"):
                message = "; ".join(
                    f"{field}: {' '.join(msgs)}" for field, msgs in e.message_dict.items()
                )
            else:
                message = "; ".join(e.messages)
            return JsonResponse({"error": message}, status=400)
        return JsonResponse({"error": "Internal server error"}, status=500)

    def get_cached_data(self, cache_key: str, ttl: int = 300) -> Optional[List]:
        """Get data from cache or return None if not found."""
        return cache.get(cache_key)

    def set_cached_data(self, cache_key: str, data: List, ttl: int = 300) -> None:
        """Set data in cache with specified TTL."""
        cache.set(cache_key, data, ttl)

@method_decorator(login_required, name="dispatch")
class FarmerGroupTemplateView(View):
    """View for rendering the farmer group template."""

    def get(self, request):
        context = {"chart_of_accounts": ChartOfAccount.objects.filter(status='Active')}
        return render(request, "farmer_group.html", context)

@method_decorator(login_required, name="dispatch")
class FarmerGroupAPI(BaseAPIView):
    """API endpoints for FarmerGroup operations."""

    def get(self, request, id: Optional[int] = None) -> JsonResponse:
        try:
            if id:
                fg = FarmerGroup.objects.get(id=id)
                return JsonResponse({
                    "id": fg.id,
                    "code": fg.code,
                    "description": fg.description,
                    "pay_account_id": fg.pay_account_id,
                    "pay_account_name": fg.pay_account.description,
                    "advance_account_id": fg.advance_account_id,
                    "advance_account_name": fg.advance_account.description,
                    "is_active": fg.is_active,
                    "is_locked": fg.is_locked,
                })

            farmer_groups = FarmerGroup.objects.select_related("pay_account", "advance_account").all()
            results = [{
                "id": fg.id,
                "code": fg.code,
                "description": fg.description,
                "pay_account_name": fg.pay_account.description,
                "advance_account_name": fg.advance_account.description,
                "is_active": fg.is_active,
                "is_locked": fg.is_locked,
            } for fg in farmer_groups]
            return JsonResponse(results, safe=False)
        except Exception as e:
            return self.handle_exception(e)

    def post(self, request) -> JsonResponse:
        try:
            data = request.POST
            with transaction.atomic():
                FarmerGroup.objects.create(
                    description=data["description"],
                    pay_account_id=data["pay_account"],
                    advance_account_id=data["advance_account"],
                )
            return JsonResponse({"message": "Farmer group created"}, status=201)
        except Exception as e:
            return self.handle_exception(e)

    def put(self, request, id: int) -> JsonResponse:
        try:
            fg = FarmerGroup.objects.get(id=id)
            if fg.is_locked:
                return JsonResponse({"error": "This farmer group is locked."}, status=400)
            data = json.loads(request.body)
            with transaction.atomic():
                fg.description = data["description"]
                fg.pay_account_id = data["pay_account"]
                fg.advance_account_id = data["advance_account"]
                fg.save()
            return JsonResponse({"message": "Farmer group updated"})
        except Exception as e:
            return self.handle_exception(e)

    def delete(self, request, id: int) -> JsonResponse:
        try:
            fg = FarmerGroup.objects.get(id=id)
            if fg.is_locked:
                return JsonResponse({"error": "This farmer group is locked."}, status=400)
            with transaction.atomic():
                fg.delete()
            return JsonResponse({"message": "Farmer group deleted"})
        except Exception as e:
            return self.handle_exception(e)


@login_required
def toggle_farmer_group_active(request, id):
    """Toggle a farmer group's active/inactive status."""
    if request.method != "POST":
        return JsonResponse({"error": "Invalid request method."}, status=400)
    try:
        fg = FarmerGroup.objects.get(id=id)
        if fg.is_locked:
            return JsonResponse({"error": "This farmer group is locked."}, status=400)
        fg.is_active = not fg.is_active
        fg.save(update_fields=["is_active"])
        return JsonResponse({"message": "Farmer group updated", "is_active": fg.is_active})
    except FarmerGroup.DoesNotExist:
        return JsonResponse({"error": "Farmer group not found."}, status=404)


@login_required
def toggle_farmer_group_lock(request, id):
    """Toggle a farmer group's locked status."""
    if request.method != "POST":
        return JsonResponse({"error": "Invalid request method."}, status=400)
    try:
        fg = FarmerGroup.objects.get(id=id)
        fg.is_locked = not fg.is_locked
        fg.save(update_fields=["is_locked"])
        return JsonResponse({"message": "Farmer group updated", "is_locked": fg.is_locked})
    except FarmerGroup.DoesNotExist:
        return JsonResponse({"error": "Farmer group not found."}, status=404)


@method_decorator(login_required, name="dispatch")
class RegionTemplateView(View):
    """View for rendering the region template."""

    def get(self, request):
        context = {"states_and_union_territories": STATES_AND_TERRITORIES}
        return render(request, "region.html", context)

@method_decorator(login_required, name="dispatch")
class RegionAPI(BaseAPIView):
    """API endpoints for Region operations."""

    def get(self, request, id: Optional[int] = None) -> JsonResponse:
        try:
            if id:
                region = Region.objects.get(id=id)
                return JsonResponse({
                    "id": region.id,
                    "code": region.code,
                    "description": region.description,
                    "is_active": region.is_active,
                    "is_locked": region.is_locked,
                })

            regions = Region.objects.all()
            results = [{
                "id": region.id,
                "code": region.code,
                "description": region.description,
                "is_active": region.is_active,
                "is_locked": region.is_locked,
            } for region in regions]
            return JsonResponse(results, safe=False)
        except Exception as e:
            return self.handle_exception(e)

    def post(self, request) -> JsonResponse:
        try:
            data = request.POST
            with transaction.atomic():
                Region.objects.create(description=data["description"])
            return JsonResponse({"message": "Region created"}, status=201)
        except Exception as e:
            return self.handle_exception(e)

    def put(self, request, id: int) -> JsonResponse:
        try:
            region = Region.objects.get(id=id)
            if region.is_locked:
                return JsonResponse({"error": "This region is locked."}, status=400)
            data = json.loads(request.body)
            with transaction.atomic():
                region.description = data["description"]
                region.save()
            return JsonResponse({"message": "Region updated"})
        except Exception as e:
            return self.handle_exception(e)

    def delete(self, request, id: int) -> JsonResponse:
        try:
            region = Region.objects.get(id=id)
            if region.is_locked:
                return JsonResponse({"error": "This region is locked."}, status=400)
            with transaction.atomic():
                region.delete()
            return JsonResponse({"message": "Region deleted"})
        except Exception as e:
            return self.handle_exception(e)


@login_required
def toggle_region_active(request, id):
    """Toggle a region's active/inactive status."""
    if request.method != "POST":
        return JsonResponse({"error": "Invalid request method."}, status=400)
    try:
        region = Region.objects.get(id=id)
        if region.is_locked:
            return JsonResponse({"error": "This region is locked."}, status=400)
        region.is_active = not region.is_active
        region.save(update_fields=["is_active"])
        return JsonResponse({"message": "Region updated", "is_active": region.is_active})
    except Region.DoesNotExist:
        return JsonResponse({"error": "Region not found."}, status=404)


@login_required
def toggle_region_lock(request, id):
    """Toggle a region's locked status."""
    if request.method != "POST":
        return JsonResponse({"error": "Invalid request method."}, status=400)
    try:
        region = Region.objects.get(id=id)
        region.is_locked = not region.is_locked
        region.save(update_fields=["is_locked"])
        return JsonResponse({"message": "Region updated", "is_locked": region.is_locked})
    except Region.DoesNotExist:
        return JsonResponse({"error": "Region not found."}, status=404)


@method_decorator(login_required, name="dispatch")
class BreedTemplateView(View):
    """View for rendering the breed template."""

    def get(self, request):
        return render(request, "breed.html", {
            "categories": BirdCategory.objects.filter(is_active=True).order_by("sort_order", "name"),
        })


@method_decorator(login_required, name="dispatch")
class BreedAPI(BaseAPIView):
    """API endpoints for Breed operations."""

    def get(self, request, id: Optional[int] = None) -> JsonResponse:
        try:
            if id:
                breed = Breed.objects.select_related("bird_category").get(id=id)
                return JsonResponse({
                    "id": breed.id,
                    "code": breed.code,
                    "description": breed.description,
                    "bird_category": breed.bird_category_id,
                    "bird_category_name": breed.bird_category.name if breed.bird_category_id else "",
                    "is_active": breed.is_active,
                    "is_locked": breed.is_locked,
                })

            breeds = Breed.objects.select_related("bird_category").all()
            results = [{
                "id": breed.id,
                "code": breed.code,
                "description": breed.description,
                "bird_category": breed.bird_category_id,
                "bird_category_name": breed.bird_category.name if breed.bird_category_id else "",
                "is_active": breed.is_active,
                "is_locked": breed.is_locked,
            } for breed in breeds]
            return JsonResponse(results, safe=False)
        except Breed.DoesNotExist:
            return JsonResponse({"error": "Breed not found."}, status=404)
        except Exception as e:
            return self.handle_exception(e)

    def post(self, request) -> JsonResponse:
        try:
            data = request.POST
            with transaction.atomic():
                Breed.objects.create(description=data["description"],
                                     bird_category_id=data.get("bird_category") or None)
            return JsonResponse({"message": "Breed created"}, status=201)
        except Exception as e:
            return self.handle_exception(e)

    def put(self, request, id: int) -> JsonResponse:
        try:
            breed = Breed.objects.get(id=id)
            if breed.is_locked:
                return JsonResponse({"error": "This breed is locked."}, status=400)
            data = json.loads(request.body)
            with transaction.atomic():
                breed.description = data["description"]
                if "bird_category" in data:
                    breed.bird_category_id = data["bird_category"] or None
                breed.save()
            return JsonResponse({"message": "Breed updated"})
        except Breed.DoesNotExist:
            return JsonResponse({"error": "Breed not found."}, status=404)
        except Exception as e:
            return self.handle_exception(e)

    def delete(self, request, id: int) -> JsonResponse:
        try:
            breed = Breed.objects.get(id=id)
            if breed.is_locked:
                return JsonResponse({"error": "This breed is locked."}, status=400)
            with transaction.atomic():
                breed.delete()
            return JsonResponse({"message": "Breed deleted"})
        except Breed.DoesNotExist:
            return JsonResponse({"error": "Breed not found."}, status=404)
        except Exception as e:
            return self.handle_exception(e)


@login_required
def toggle_breed_active(request, id):
    """Toggle a breed's active/inactive status."""
    if request.method != "POST":
        return JsonResponse({"error": "Invalid request method."}, status=400)
    try:
        breed = Breed.objects.get(id=id)
        if breed.is_locked:
            return JsonResponse({"error": "This breed is locked."}, status=400)
        breed.is_active = not breed.is_active
        breed.save(update_fields=["is_active"])
        return JsonResponse({"message": "Breed updated", "is_active": breed.is_active})
    except Breed.DoesNotExist:
        return JsonResponse({"error": "Breed not found."}, status=404)


@login_required
def toggle_breed_lock(request, id):
    """Toggle a breed's locked status."""
    if request.method != "POST":
        return JsonResponse({"error": "Invalid request method."}, status=400)
    try:
        breed = Breed.objects.get(id=id)
        breed.is_locked = not breed.is_locked
        breed.save(update_fields=["is_locked"])
        return JsonResponse({"message": "Breed updated", "is_locked": breed.is_locked})
    except Breed.DoesNotExist:
        return JsonResponse({"error": "Breed not found."}, status=404)


def _to_decimal(value):
    """Parse a user-supplied number, treating blanks as 0."""
    if value in (None, ""):
        return Decimal("0")
    try:
        return Decimal(str(value))
    except Exception:
        return Decimal("0")


def _fmt(value):
    """Render a Decimal without trailing zeros (12.00 -> '12', 0.240 -> '0.24')."""
    s = f"{Decimal(value):f}"
    if "." in s:
        s = s.rstrip("0").rstrip(".")
    return s or "0"


@method_decorator(login_required, name="dispatch")
class BreedStandardTemplateView(View):
    """View for rendering the breed standard template."""

    def get(self, request):
        context = {"breeds": Breed.objects.filter(is_active=True)}
        return render(request, "breed_standard.html", context)


def _breed_standard_row(bs):
    return {
        "id": bs.id,
        "code": bs.code,
        "age": bs.age,
        "body_weight": _fmt(bs.body_weight),
        "feed_intake": _fmt(bs.feed_intake),
        "avg_daily_gain": _fmt(bs.avg_daily_gain),
        "fcr": _fmt(bs.fcr),
        "cum_feed": _fmt(bs.cum_feed),
        "is_active": bs.is_active,
        "is_locked": bs.is_locked,
    }


@method_decorator(login_required, name="dispatch")
class BreedStandardAPI(BaseAPIView):
    """API endpoints for Breed Standard operations. The list is grouped
    into one folder per breed."""

    def get(self, request, id: Optional[int] = None) -> JsonResponse:
        try:
            if id:
                bs = BreedStandard.objects.select_related("breed").get(id=id)
                data = _breed_standard_row(bs)
                data.update({"breed_id": bs.breed_id, "breed_name": bs.breed.description})
                return JsonResponse(data)

            # Flat list, ordered by breed then age (keeps each breed's rows together).
            rows = (
                BreedStandard.objects.select_related("breed")
                .order_by("breed__code", "age")
            )
            results = []
            for bs in rows:
                data = _breed_standard_row(bs)
                data.update({
                    "breed_id": bs.breed_id,
                    "breed_code": bs.breed.code,
                    "breed_name": bs.breed.description,
                })
                results.append(data)
            return JsonResponse(results, safe=False)
        except BreedStandard.DoesNotExist:
            return JsonResponse({"error": "Breed standard not found."}, status=404)
        except Exception as e:
            return self.handle_exception(e)

    def delete(self, request, id: int) -> JsonResponse:
        try:
            bs = BreedStandard.objects.get(id=id)
            if bs.is_locked:
                return JsonResponse({"error": "This breed standard row is locked."}, status=400)
            with transaction.atomic():
                bs.delete()
            return JsonResponse({"message": "Breed standard deleted"})
        except BreedStandard.DoesNotExist:
            return JsonResponse({"error": "Breed standard not found."}, status=404)
        except Exception as e:
            return self.handle_exception(e)


@login_required
def breed_standard_by_breed(request, breed_id: int):
    """Return all standard rows for a breed (used to load the edit form)."""
    try:
        breed = Breed.objects.get(id=breed_id)
    except Breed.DoesNotExist:
        return JsonResponse({"error": "Breed not found."}, status=404)
    rows = [
        _breed_standard_row(bs)
        for bs in BreedStandard.objects.filter(breed=breed).order_by("age")
    ]
    return JsonResponse({
        "breed_id": breed.id,
        "breed_name": breed.description,
        "rows": rows,
    })


@login_required
def save_breed_standard(request):
    """Create/replace the whole standard curve for a breed. Rows are
    re-numbered by age (1..N) in submitted order."""
    if request.method != "POST":
        return JsonResponse({"error": "Invalid request method."}, status=400)
    try:
        data = json.loads(request.body or "{}")
        breed_id = data.get("breed_id")
        rows = data.get("rows") or []
        if not breed_id:
            return JsonResponse({"error": "Please select a breed."}, status=400)
        if not rows:
            return JsonResponse({"error": "Add at least one row."}, status=400)
        try:
            breed = Breed.objects.get(id=breed_id)
        except Breed.DoesNotExist:
            return JsonResponse({"error": "Invalid breed."}, status=400)

        existing = BreedStandard.objects.filter(breed=breed)
        if existing.filter(is_locked=True).exists():
            return JsonResponse(
                {"error": "This breed has locked rows. Unlock them before editing."},
                status=400,
            )

        # Resolve ages first (Age is editable; blanks default to row position) and
        # reject duplicates before we touch the DB, so nothing is half-written.
        ages = []
        seen = set()
        for idx, row in enumerate(rows, start=1):
            try:
                age = int(row.get("age"))
            except (TypeError, ValueError):
                age = idx
            if age <= 0:
                age = idx
            if age in seen:
                return JsonResponse(
                    {"error": f"Duplicate age {age}. Each row must have a unique age."},
                    status=400,
                )
            seen.add(age)
            ages.append(age)

        with transaction.atomic():
            existing.delete()
            cum_running = Decimal("0")  # running total, anchored to whatever is stored
            prev_body_weight = None     # previous row's body weight, for Avg Daily Gain
            for age, row in zip(ages, rows):
                body_weight = _to_decimal(row.get("body_weight"))
                feed_intake = _to_decimal(row.get("feed_intake"))

                # Cum. Feed: manual override if given, else previous cumulative + feed intake
                cum_raw = row.get("cum_feed")
                if cum_raw not in (None, ""):
                    cum_feed = _to_decimal(cum_raw)
                else:
                    cum_feed = cum_running + feed_intake
                cum_running = cum_feed

                # FCR: manual override if given, else cumulative feed / body weight
                fcr_raw = row.get("fcr")
                if fcr_raw not in (None, ""):
                    fcr = _to_decimal(fcr_raw)
                elif body_weight > 0:
                    fcr = (cum_feed / body_weight).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
                else:
                    fcr = Decimal("0")

                # Avg Daily Gain: manual override if given, else this row's body
                # weight minus the previous row's (the first row has no previous
                # weight to diff against, so it falls back to 0 unless overridden).
                gain_raw = row.get("avg_daily_gain")
                if gain_raw not in (None, ""):
                    avg_daily_gain = _to_decimal(gain_raw)
                elif prev_body_weight is not None:
                    avg_daily_gain = body_weight - prev_body_weight
                else:
                    avg_daily_gain = Decimal("0")
                prev_body_weight = body_weight

                BreedStandard.objects.create(
                    breed=breed,
                    age=age,
                    body_weight=body_weight,
                    feed_intake=feed_intake,
                    avg_daily_gain=avg_daily_gain,
                    fcr=fcr,
                    cum_feed=cum_feed,
                )
        return JsonResponse({"message": "Breed standard saved"}, status=201)
    except Exception as e:
        logger.error(f"Error in save_breed_standard: {str(e)}", exc_info=True)
        return JsonResponse({"error": "Internal server error"}, status=500)


@login_required
def toggle_breed_standard_active(request, id):
    """Toggle a breed standard row's active/inactive status."""
    if request.method != "POST":
        return JsonResponse({"error": "Invalid request method."}, status=400)
    try:
        bs = BreedStandard.objects.get(id=id)
        if bs.is_locked:
            return JsonResponse({"error": "This breed standard row is locked."}, status=400)
        bs.is_active = not bs.is_active
        bs.save(update_fields=["is_active"])
        return JsonResponse({"message": "Breed standard updated", "is_active": bs.is_active})
    except BreedStandard.DoesNotExist:
        return JsonResponse({"error": "Breed standard not found."}, status=404)


@login_required
def toggle_breed_standard_lock(request, id):
    """Toggle a breed standard row's locked status."""
    if request.method != "POST":
        return JsonResponse({"error": "Invalid request method."}, status=400)
    try:
        bs = BreedStandard.objects.get(id=id)
        bs.is_locked = not bs.is_locked
        bs.save(update_fields=["is_locked"])
        return JsonResponse({"message": "Breed standard updated", "is_locked": bs.is_locked})
    except BreedStandard.DoesNotExist:
        return JsonResponse({"error": "Breed standard not found."}, status=404)


@method_decorator(login_required, name="dispatch")
class BranchTemplateView(View):
    """View for rendering the branch template."""

    def get(self, request):
        context = {
            "regions": Region.objects.filter(is_active=True),
        }
        return render(request, "branch.html", context)

def _branch_to_dict(branch: Branch) -> dict:
    return {
        "id": branch.id,
        "code": branch.code,
        "branch_name": branch.branch_name,
        "region_id": branch.region_id,
        "region_name": branch.region.description,
        "prefix": branch.prefix,
        "is_active": branch.is_active,
        "is_locked": branch.is_locked,
        # The head office pin. The Farm Map & Route Planner starts a
        # supervisor's round here, so a branch nobody has pinned cannot be a
        # starting point and the planner asks for one instead of guessing.
        "latitude": branch.latitude,
        "longitude": branch.longitude,
    }


@method_decorator(login_required, name="dispatch")
class BranchAPI(BaseAPIView):
    """API endpoints for Branch operations."""

    def get(self, request, id: Optional[int] = None) -> JsonResponse:
        try:
            if id:
                branch = Branch.objects.select_related("region").get(id=id)
                return JsonResponse(_branch_to_dict(branch))

            # Scoped, because this feeds every branch picker in the ERP. It
            # returned every branch to everyone, so a user limited to Akbarpur
            # was still offered the rest — the restriction was in the profile
            # and nowhere on the screen.
            branches = branches_for(request.user,
                                    Branch.objects.select_related("region"))
            return JsonResponse([_branch_to_dict(b) for b in branches], safe=False)
        except Exception as e:
            return self.handle_exception(e)

    def post(self, request) -> JsonResponse:
        """Create one or more branches against a single region in one submit."""
        try:
            data = request.POST
            region = Region.objects.filter(id=data.get("region")).first()
            if not region:
                return JsonResponse({"error": "Select a valid region."}, status=400)

            branch_names = data.getlist("branch_name[]")
            prefixes = data.getlist("prefix[]")

            # Validate every row before creating anything.
            rows = []
            for branch_name, prefix in zip(branch_names, prefixes):
                branch_name = branch_name.strip()
                prefix = prefix.strip()
                if not branch_name and not prefix:
                    continue
                if not branch_name or not prefix:
                    return JsonResponse({"error": "Enter both a branch name and a prefix for every row."}, status=400)
                rows.append((branch_name, prefix))

            if not rows:
                return JsonResponse({"error": "Enter at least one branch name and prefix."}, status=400)

            created = 0
            with transaction.atomic():
                for branch_name, prefix in rows:
                    Branch.objects.create(region=region, branch_name=branch_name, prefix=prefix)
                    created += 1
                cache.delete("branch_list")

            return JsonResponse({"message": f"{created} branch(es) created"}, status=201)
        except Exception as e:
            return self.handle_exception(e)

    def put(self, request, id: int) -> JsonResponse:
        """Update the branch."""
        try:
            branch = Branch.objects.get(id=id)
            if branch.is_locked:
                return JsonResponse({"error": "This branch is locked."}, status=400)
            data = json.loads(request.body)
            region = Region.objects.filter(id=data.get("region")).first()
            if not region:
                return JsonResponse({"error": "Select a valid region."}, status=400)

            with transaction.atomic():
                branch.region = region
                branch.branch_name = data["branch_name"]
                branch.prefix = data["prefix"]
                # Blank clears the pin rather than writing a nought: (0, 0) is
                # in the Atlantic, and a branch there would route every round
                # through it.
                for field in ("latitude", "longitude"):
                    if field in data:
                        raw = str(data.get(field) or "").strip()
                        setattr(branch, field, float(raw) if raw else None)
                branch.save()
                cache.delete("branch_list")
            return JsonResponse({"message": "Branch updated"})
        except Exception as e:
            return self.handle_exception(e)

    def delete(self, request, id: int) -> JsonResponse:
        try:
            branch = Branch.objects.get(id=id)
            if branch.is_locked:
                return JsonResponse({"error": "This branch is locked."}, status=400)
            with transaction.atomic():
                branch.delete()
                cache.delete("branch_list")
            return JsonResponse({"message": "Branch deleted"})
        except Exception as e:
            return self.handle_exception(e)


@login_required
def toggle_branch_active(request, id):
    """Toggle a branch's active/inactive status."""
    if request.method != "POST":
        return JsonResponse({"error": "Invalid request method."}, status=400)
    try:
        branch = Branch.objects.get(id=id)
        if branch.is_locked:
            return JsonResponse({"error": "This branch is locked."}, status=400)
        branch.is_active = not branch.is_active
        branch.save(update_fields=["is_active"])
        cache.delete("branch_list")
        return JsonResponse({"message": "Branch updated", "is_active": branch.is_active})
    except Branch.DoesNotExist:
        return JsonResponse({"error": "Branch not found."}, status=404)


@login_required
def toggle_branch_lock(request, id):
    """Toggle a branch's locked status."""
    if request.method != "POST":
        return JsonResponse({"error": "Invalid request method."}, status=400)
    try:
        branch = Branch.objects.get(id=id)
        branch.is_locked = not branch.is_locked
        branch.save(update_fields=["is_locked"])
        cache.delete("branch_list")
        return JsonResponse({"message": "Branch updated", "is_locked": branch.is_locked})
    except Branch.DoesNotExist:
        return JsonResponse({"error": "Branch not found."}, status=404)

@method_decorator(login_required, name="dispatch")
class SupervisorTemplateView(View):
    """View for rendering the supervisor template."""
    
    def get(self, request):
        from hr.models import Employee

        # Cached per scope, not globally: a single "branch_list" key would hand
        # one user's branches to the next request from another.
        from user.services.dashboard_widgets import _scope_signature

        cache_key = "branch_list:%s" % _scope_signature(request.user)
        branches = cache.get(cache_key)
        if not branches:
            branches = list(branches_for(request.user, Branch.objects.all()).values())
            cache.set(cache_key, branches)
        context = {
            "branches": branches,
            "employees": Employee.objects.filter(relieve=False).order_by("full_name"),
        }
        return render(request, "supervisor.html", context)

@method_decorator(login_required, name="dispatch")
class BroilerLineTemplateView(View):
    """View for rendering the broiler line template."""

    def get(self, request):
        context = {"regions": Region.objects.filter(is_active=True)}
        return render(request, "broiler_line.html", context)

@method_decorator(login_required, name="dispatch")
class BroilerFarmTemplateView(View):
    """View for rendering the broiler farm template (Add Farmer + Add Farm tabs)."""

    def get(self, request):
        # Ordered by name and carrying the code, so the Farm form's Farmer
        # picker can name a farmer the same way the rest of the page does.
        farmers = list(Farmer.objects.order_by("farmer_name")
                       .values("id", "farmer_name", "farmer_code"))
        context = {
            "regions": Region.objects.filter(is_active=True),
            "farmers": farmers,
            "farmer_groups": FarmerGroup.objects.filter(is_active=True),
            "shed_types": BroilerFarmShed.SHED_TYPE_CHOICES,
            # Approving one of these is what creates the farmer and farm rows
            # this page lists, so the queue belongs next to its result rather
            # than only on a screen someone has to remember to visit.
            "pending_setup_requests": FarmerFarmSetupRequest.objects.filter(
                status=FarmerFarmSetupRequest.Status.PENDING).count(),
        }
        return render(request, "broiler_farm.html", context)

def batch_shed_options(farm_id=None) -> list[dict]:
    """The Shed / Unit picker for a new batch, as both front ends need it.

    Every shed, deliberately NOT filtered on ``is_active``.
    ``BroilerFarmShed.is_active`` is occupancy-driven ("has birds in it"), and
    birds only arrive through chicks placement on a batch, so filtering on it
    would hide exactly the vacant sheds a new batch needs.

    A unit already holding a flock is flagged ``occupied`` and named in
    ``occupied_by``, but it stays selectable: placements may share a shed, so
    a second flock can go in beside the first. The flag is there to tell
    someone what they are placing next to, not to stop them.

    Lives here rather than in each front end because the browser and the phone
    have to agree about what each unit holds; two copies of that would not
    stay in step.
    """
    occupied: dict[int, list[str]] = {}
    for shed_id, batch_name in BroilerBatch.objects.filter(
        shed__isnull=False, end_date__isnull=True, is_closed=False
    ).order_by("start_date", "id").values_list("shed_id", "batch_name"):
        occupied.setdefault(shed_id, []).append(batch_name)
    sheds = BroilerFarmShed.objects.order_by("farm__farm_code", "unit_no")
    if farm_id:
        sheds = sheds.filter(farm_id=farm_id)
    return [
        {
            "id": s.id,
            "farm_id": s.farm_id,
            "label": (s.shed_name or s.shed_code or f"Unit {s.unit_no}")
            + (f" · Unit {s.unit_no}" if s.unit_no else ""),
            "occupied": s.id in occupied,
            # Which flock or flocks are already in there, so the picker can
            # say what a new one would be joining rather than leave someone
            # to find out after the save.
            "occupied_by": ", ".join(occupied.get(s.id, [])),
        }
        for s in sheds
    ]


@login_required
def batch_shed_headroom(request, batch_id):
    """How full the unit housing this batch is, and what is left in it.

    Placement is what puts birds in a shed, and a unit may now hold more than
    one flock, so the room left is the shed's capacity less every open flock
    already in there — not just this one's. Reported rather than enforced: the
    placement screen warns with the numbers and lets the user go ahead, because
    a shed's capacity is a planning figure and the birds are already on the
    lorry.
    """
    batch = get_object_or_404(BroilerBatch, id=batch_id)
    shed = batch.shed
    if not shed or not shed.capacity:
        return JsonResponse({"capacity": None})
    in_shed = sum(_flock_counts(b)["live"]
                  for b in _open_batches_on_shed(shed.id))
    return JsonResponse({
        "shed": (shed.shed_name or shed.shed_code or f"Unit {shed.unit_no}"),
        "capacity": shed.capacity,
        "in_shed": in_shed,
        "headroom": max(shed.capacity - in_shed, 0),
    })


@login_required
@require_POST
def broiler_batches_create(request):
    """Start several flocks at once, on any farms.

    A placement round starts flocks on a handful of farms the same morning,
    and doing that a batch at a time is the same form filled in five times.
    Every row is checked before any of them is written, and a single bad row
    refuses the lot with its own row number: a half-saved round would leave
    someone to work out which farms had been done, and the numbering is
    minted on save, so a retry cannot repeat one.
    """
    try:
        rows = json.loads(request.body or "{}").get("rows") or []
    except json.JSONDecodeError:
        return JsonResponse({"error": "Could not read the rows."}, status=400)
    if not rows:
        return JsonResponse({"error": "Add at least one batch."}, status=400)

    checked, errors = [], []
    for index, row in enumerate(rows, start=1):
        farm = BroilerFarm.objects.filter(id=row.get("broiler_farm_id") or 0).first()
        if not farm:
            errors.append({"row": index, "error": "Choose the farm."})
            continue
        shed_id = row.get("shed") or None
        breed_id = row.get("breed") or None
        error = _batch_row_error(farm, shed_id, breed_id)
        if error:
            errors.append({"row": index, "error": error})
            continue
        checked.append((farm, shed_id, breed_id, row))
    if errors:
        return JsonResponse({"error": errors[0]["error"], "errors": errors}, status=400)

    created = []
    with transaction.atomic():
        for farm, shed_id, breed_id, row in checked:
            # batch_name is minted in BroilerBatch.save(), per farm, so two
            # rows on one farm take consecutive numbers rather than both
            # taking the number the form showed.
            batch = BroilerBatch.objects.create(
                broiler_farm=farm, shed_id=shed_id, breed_id=breed_id,
                book_number=row.get("book_number") or "",
                lot_no=row.get("lot_no") or "",
            )
            created.append({"id": batch.id, "batch_name": batch.batch_name,
                            "farm": farm.farm_name})
        cache.delete("broiler_batch_list")
    return JsonResponse({"created": created}, status=201)


@login_required
def farm_open_batches(request, farm_id):
    """The flocks still running on a farm, for the Add Batch form to show.

    Somebody adding a batch is about to put birds on a farm that may already
    have some, possibly in the unit they are about to choose. This is what is
    in there now — each flock's unit, when it was placed, how old it is today
    and how many birds are left alive — so the new placement is made against
    what is on the ground rather than from memory.
    """
    farm = get_object_or_404(BroilerFarm, id=farm_id)
    today = timezone.localdate()
    rows = []
    for batch in _open_batches_for_farm(farm.id).select_related("shed"):
        placed_on = _placement_date(batch)
        shed = batch.shed
        rows.append({
            "id": batch.id,
            "name": batch.batch_name,
            "shed_id": batch.shed_id,
            "shed": ((shed.shed_name or shed.shed_code or f"Unit {shed.unit_no}")
                     if shed else ""),
            "placed_on": placed_on.isoformat() if placed_on else None,
            "age_days": (today - placed_on).days if placed_on else None,
            "live": _flock_counts(batch)["live"],
            "status": "Active",
        })
    return JsonResponse({"farm": farm.farm_name, "rows": rows})


@login_required
def broiler_batch_next_name(request, farm_id):
    """The batch number a new batch on this farm would be given.

    The Add Batch form shows it as soon as a farm is chosen, so the number
    is known before the save rather than read off a toast afterwards. It
    comes from the same function the save calls, and it is read live rather
    than rendered with the page, so it cannot drift from what is assigned.
    """
    farm = get_object_or_404(BroilerFarm, id=farm_id)
    return JsonResponse({"name": BroilerBatch.next_batch_name(farm)})


def _rows_in_reach(rows, key, ids):
    """Cached rows narrowed to one user's limit.  The cache is shared by
    everyone, so this runs on every request and never writes back."""
    return rows if ids is None else [row for row in rows if row[key] in ids]


def _batch_form_context(user):
    """Everything the Add Batch form picks from.

    The list page needs the sheds for its inline edit rows, and the add page
    needs all of it, so the two read the same answer rather than each
    assembling their own.
    """
    cache_key = "broiler_farm_list"
    broiler_farms = cache.get(cache_key)
    if not broiler_farms:
        broiler_farms = list(BroilerFarm.objects.values())
        cache.set(cache_key, broiler_farms)
    reach = farm_ids_for(user)
    broiler_farms = _rows_in_reach(broiler_farms, "id", reach)
    sheds = _rows_in_reach(batch_shed_options(), "farm_id", reach)
    return {
        "broiler_farms": broiler_farms,
        # Narrowed to the branches these farms are on, so the picker
        # cannot offer a branch with nothing behind it.
        "branches": Branch.objects.filter(
            id__in={f["branch_id"] for f in broiler_farms if f["branch_id"]}
        ).order_by("branch_name"),
        "breeds": Breed.objects.filter(is_active=True).order_by("description"),
        "sheds": sheds,
    }


@method_decorator(login_required, name="dispatch")
class BroilerBatchTemplateView(View):
    """View for rendering the broiler batch template."""

    def get(self, request):
        return render(request, "broiler_batch.html", _batch_form_context(request.user))


@method_decorator(login_required, name="dispatch")
class BroilerBatchFormTemplateView(View):
    """Add New Batch, on its own page rather than in a dialog.

    A dialog has to stay small, and this form has to show what is already
    running on the farm underneath it — which is the thing a placement is
    judged against.
    """

    def get(self, request):
        return render(request, "broiler_batch_form.html", _batch_form_context(request.user))

@method_decorator(login_required, name="dispatch")
class BroilerDiseaseTemplateView(View):
    """View for rendering the broiler disease template."""
    
    def get(self, request):
        cache_key = "broiler_farm_list"
        broiler_farms = cache.get(cache_key)
        if not broiler_farms:
            broiler_farms = list(BroilerFarm.objects.values())
            cache.set(cache_key, broiler_farms)
        context = {"broiler_farms": _rows_in_reach(broiler_farms, "id",
                                                   farm_ids_for(request.user))}
        return render(request, "broiler_disease.html", context)

@method_decorator(login_required, name="dispatch")
class SupervisorAPI(BaseAPIView):
    """API endpoints for Supervisor operations."""
    
    def get(self, request, id: Optional[int] = None) -> JsonResponse:
        try:
            if id:
                supervisor = Supervisor.objects.select_related("branch", "employee").get(id=id)
                return JsonResponse({
                    "id": supervisor.id,
                    "supervisor": supervisor.name,
                    "branch": supervisor.branch_id,
                    "branch_name": supervisor.branch.branch_name,
                    "employee": supervisor.employee_id,
                })

            cache_key = "supervisor_list"
            branches = allowed_ids(request.user, "branches")
            cached_data = self.get_cached_data(cache_key)
            if cached_data:
                return JsonResponse(_rows_in_reach(cached_data, "branch", branches),
                                    safe=False)

            supervisors = list(
                Supervisor.objects.select_related("branch")
                .annotate(branch_name=F("branch__branch_name"))
                .values("id", "name", "branch_name", "branch", "employee")
            )
            self.set_cached_data(cache_key, supervisors)
            return JsonResponse(_rows_in_reach(supervisors, "branch", branches),
                                safe=False)
        except Exception as e:
            return self.handle_exception(e)

    @staticmethod
    def _apply_employee(supervisor, employee):
        """Supervisor's name/phone/address are always a copy of the chosen
        HR Employee record — Supervisor is picked from the Employee list,
        not typed in freehand."""
        supervisor.employee = employee
        supervisor.name = employee.full_name or ""
        supervisor.phone_no = str(employee.personal_contact) if employee.personal_contact else ""
        supervisor.address = employee.correspondence_address or ""

    def post(self, request) -> JsonResponse:
        from hr.models import Employee
        try:
            data = json.loads(request.body or "{}")
            try:
                branch = Branch.objects.get(id=data.get("branch"))
            except Branch.DoesNotExist:
                return JsonResponse({"error": "Invalid branch"}, status=400)
            try:
                employee = Employee.objects.get(id=data.get("employee"))
            except Employee.DoesNotExist:
                return JsonResponse({"error": "Select an employee"}, status=400)
            if Supervisor.objects.filter(employee=employee).exists():
                return JsonResponse({"error": f"{employee.full_name} is already mapped to a supervisor."}, status=400)
            with transaction.atomic():
                supervisor = Supervisor(branch=branch)
                self._apply_employee(supervisor, employee)
                supervisor.save()
                cache.delete("supervisor_list")
            return JsonResponse({"message": "Supervisor created"}, status=201)
        except Exception as e:
            return self.handle_exception(e)

    def put(self, request, id: int) -> JsonResponse:
        from hr.models import Employee
        try:
            supervisor = Supervisor.objects.get(id=id)
            data = json.loads(request.body or "{}")
            with transaction.atomic():
                if data.get("branch"):
                    supervisor.branch_id = data["branch"]
                if data.get("employee"):
                    try:
                        employee = Employee.objects.get(id=data["employee"])
                    except Employee.DoesNotExist:
                        return JsonResponse({"error": "Invalid employee"}, status=400)
                    if Supervisor.objects.filter(employee=employee).exclude(pk=supervisor.pk).exists():
                        return JsonResponse({"error": f"{employee.full_name} is already mapped to another supervisor."}, status=400)
                    self._apply_employee(supervisor, employee)
                supervisor.save()
                cache.delete("supervisor_list")
            return JsonResponse({"message": "Supervisor updated"})
        except Supervisor.DoesNotExist:
            raise Http404("Supervisor not found")
        except Exception as e:
            return self.handle_exception(e)

    def delete(self, request, id: int) -> JsonResponse:
        try:
            supervisor = Supervisor.objects.get(id=id)
            with transaction.atomic():
                supervisor.delete()
                cache.delete("supervisor_list")
            return JsonResponse({"message": "Supervisor deleted"})
        except Exception as e:
            return self.handle_exception(e)

def _broiler_line_to_dict(line: BroilerLine) -> dict:
    return {
        "id": line.id,
        "code": line.code,
        "description": line.description,
        "region_id": line.region_id,
        "region_name": line.region.description,
        "branch_id": line.branch_id,
        "branch_name": line.branch.branch_name,
        "is_active": line.is_active,
        "is_locked": line.is_locked,
    }

def _rename_line_on_farms(line, old_name):
    """A farm names its line in text, so a renamed line takes its farms with
    it; otherwise they would fall off the line, and out of any Line limit.
    Left alone where another line of the branch still has the old name."""
    new_name = line.description.strip()
    if new_name == old_name.strip() or BroilerLine.objects.filter(
            branch_id=line.branch_id, description__iexact=old_name.strip()
            ).exclude(pk=line.pk).exists():
        return
    if BroilerFarm.objects.filter(branch_id=line.branch_id,
                                  line__iexact=old_name.strip()).update(line=new_name):
        cache.delete("broiler_farm_list")


@method_decorator(login_required, name="dispatch")
class BroilerLineAPI(BaseAPIView):
    """API endpoints for BroilerLine operations."""

    def get(self, request, id: Optional[int] = None) -> JsonResponse:
        try:
            if id:
                line = BroilerLine.objects.select_related("region", "branch").get(id=id)
                return JsonResponse(_broiler_line_to_dict(line))

            lines = lines_for(
                request.user, BroilerLine.objects.select_related("region", "branch").all())
            return JsonResponse([_broiler_line_to_dict(l) for l in lines], safe=False)
        except Exception as e:
            return self.handle_exception(e)

    def post(self, request) -> JsonResponse:
        """Create one or more lines against a single region/branch in one submit."""
        try:
            data = request.POST
            region = Region.objects.filter(id=data.get("region")).first()
            branch = Branch.objects.filter(id=data.get("branch")).first()
            if not region or not branch:
                return JsonResponse({"error": "Select a valid region and branch."}, status=400)

            descriptions = data.getlist("description[]")

            created = 0
            with transaction.atomic():
                for description in descriptions:
                    description = description.strip()
                    if not description:
                        continue
                    BroilerLine.objects.create(region=region, branch=branch, description=description)
                    created += 1

            if not created:
                return JsonResponse({"error": "Enter at least one line."}, status=400)
            return JsonResponse({"message": f"{created} line(s) created"}, status=201)
        except Exception as e:
            return self.handle_exception(e)

    def put(self, request, id: int) -> JsonResponse:
        try:
            line = BroilerLine.objects.get(id=id)
            if line.is_locked:
                return JsonResponse({"error": "This line is locked."}, status=400)
            data = json.loads(request.body)
            region = Region.objects.filter(id=data.get("region")).first()
            branch = Branch.objects.filter(id=data.get("branch")).first()
            if not region or not branch:
                return JsonResponse({"error": "Select a valid region and branch."}, status=400)
            with transaction.atomic():
                old_branch, old_name = line.branch_id, line.description
                line.region = region
                line.branch = branch
                line.description = data["description"]
                line.save()
                if old_branch == branch.id:
                    _rename_line_on_farms(line, old_name)
            return JsonResponse({"message": "Line updated"})
        except Exception as e:
            return self.handle_exception(e)

    def delete(self, request, id: int) -> JsonResponse:
        try:
            line = BroilerLine.objects.get(id=id)
            if line.is_locked:
                return JsonResponse({"error": "This line is locked."}, status=400)
            with transaction.atomic():
                line.delete()
            return JsonResponse({"message": "Line deleted"})
        except Exception as e:
            return self.handle_exception(e)


@login_required
def toggle_broiler_line_active(request, id):
    """Toggle a broiler line's active/inactive status."""
    if request.method != "POST":
        return JsonResponse({"error": "Invalid request method."}, status=400)
    try:
        line = BroilerLine.objects.get(id=id)
        if line.is_locked:
            return JsonResponse({"error": "This line is locked."}, status=400)
        line.is_active = not line.is_active
        line.save(update_fields=["is_active"])
        return JsonResponse({"message": "Line updated", "is_active": line.is_active})
    except BroilerLine.DoesNotExist:
        return JsonResponse({"error": "Line not found."}, status=404)


@login_required
def toggle_broiler_line_lock(request, id):
    """Toggle a broiler line's locked status."""
    if request.method != "POST":
        return JsonResponse({"error": "Invalid request method."}, status=400)
    try:
        line = BroilerLine.objects.get(id=id)
        line.is_locked = not line.is_locked
        line.save(update_fields=["is_locked"])
        return JsonResponse({"message": "Line updated", "is_locked": line.is_locked})
    except BroilerLine.DoesNotExist:
        return JsonResponse({"error": "Line not found."}, status=404)


@login_required
def get_branches_by_region(request) -> JsonResponse:
    """Get branches for a specific region."""
    try:
        region_id = request.GET.get('region_id')
        # Shared by many forms, so it stays reachable for any signed-in user —
        # but it must not list branches outside their scope.
        branches = list(branches_for(request.user, Branch.objects.filter(
            region_id=region_id, is_active=True)).values('id', 'branch_name'))
        return JsonResponse({'branches': branches})
    except Exception as e:
        logger.error(f"Error in get_branches_by_region: {str(e)}", exc_info=True)
        return JsonResponse({"error": str(e)}, status=500)

@login_required
def get_lines_by_branch(request) -> JsonResponse:
    """Get broiler lines for a specific branch."""
    try:
        # An unchosen branch posts "", which reached the integer lookup and
        # came back a 500 rather than the empty list this already knows how to
        # answer with.
        branch_id = (request.GET.get('branch_id') or '').strip()
        if not branch_id.isdigit():
            return JsonResponse({'lines': []})
        if not branches_for(request.user).filter(id=branch_id).exists():
            return JsonResponse({'lines': []})
        lines = list(lines_for(
            request.user, BroilerLine.objects.filter(branch_id=branch_id, is_active=True))
            .values('id', 'description'))
        return JsonResponse({'lines': lines})
    except Exception as e:
        logger.error(f"Error in get_lines_by_branch: {str(e)}", exc_info=True)
        return JsonResponse({"error": str(e)}, status=500)

@method_decorator(login_required, name="dispatch")
class FarmerAPI(BaseAPIView):
    """API endpoints for Farmer operations."""

    FILE_FIELDS = ["farmer_photo", "pan_upload", "aadhar_upload_front", "aadhar_upload_back"]
    FORM_FIELDS = [
        "farmer_name", "phone_no", "mobile_no", "mobile_2", "pan_no", "aadhar_no",
        "national_id", "usc", "service_no", "tds_percent",
        "account_holder_name", "acc_no", "ifsc_code", "bank_name", "bank_branch", "address",
    ]

    def get(self, request, id: Optional[int] = None) -> JsonResponse:
        try:
            if id:
                farmer = Farmer.objects.select_related("farmer_group").get(id=id)
                data = {field: getattr(farmer, field) for field in self.FORM_FIELDS}
                data["id"] = farmer.id
                data["farmer_code"] = farmer.farmer_code
                data["status"] = farmer.status
                data["tds_percent"] = str(farmer.tds_percent) if farmer.tds_percent is not None else None
                data["farmer_group_id"] = farmer.farmer_group_id
                data["farmer_group"] = farmer.farmer_group.description if farmer.farmer_group_id else None
                for field in self.FILE_FIELDS:
                    file_obj = getattr(farmer, field)
                    data[field] = file_obj.url if file_obj else None
                return JsonResponse(data)

            # Not cached: a farmer table is small, and the list has to show a
            # farmer the moment one is added or changed.
            from django.db.models import Count

            from broiler.services.farm_overview import farmer_gaps

            farmers = list(
                Farmer.objects.select_related("farmer_group")
                .annotate(farm_count=Count("broiler_farms"))
                .order_by("farmer_name")
                .values(
                    "id", "farmer_code", "farmer_name", "mobile_no", "usc", "service_no",
                    "status", "farm_count", "farmer_group_id", "acc_no", "ifsc_code",
                    "account_holder_name", "pan_no",
                    farmer_group_name=F("farmer_group__description"),
                )
            )
            for farmer in farmers:
                gaps = farmer_gaps(farmer)
                farmer["payable_ready"] = not gaps["payable"]
                farmer["missing"] = gaps["payable"] + gaps["other"]
                # The raw fields were only fetched to work the gaps out; the
                # list shows whether they are filled, never the numbers.
                for field in ("acc_no", "ifsc_code", "account_holder_name", "pan_no"):
                    farmer.pop(field)
            return JsonResponse(farmers, safe=False)
        except Exception as e:
            return self.handle_exception(e)

    def post(self, request, id: Optional[int] = None) -> JsonResponse:
        try:
            data = request.POST
            with transaction.atomic():
                farmer = Farmer.objects.get(id=id) if id else Farmer()
                for field in self.FORM_FIELDS:
                    if field not in data:
                        continue
                    setattr(farmer, field, data[field] or None if field == "tds_percent" else data[field])
                if "farmer_group" in data:
                    farmer.farmer_group_id = data["farmer_group"] or None
                for field in self.FILE_FIELDS:
                    if field in request.FILES:
                        setattr(farmer, field, request.FILES[field])
                farmer.full_clean(exclude=self.FILE_FIELDS)
                farmer.save()
                cache.delete("farmer_list")
            return JsonResponse(
                {"message": "Farmer updated" if id else "Farmer created",
                 "id": farmer.id, "farmer_code": farmer.farmer_code},
                status=200 if id else 201,
            )
        except Exception as e:
            return self.handle_exception(e)

    def delete(self, request, id: int) -> JsonResponse:
        try:
            farmer = Farmer.objects.get(id=id)
            with transaction.atomic():
                farmer.delete()
                cache.delete("farmer_list")
            return JsonResponse({"message": "Farmer deleted"})
        except Exception as e:
            return self.handle_exception(e)


@login_required
@require_POST
def farmer_toggle_active(request, id):
    """Make a farmer Active or Inactive.

    An inactive farmer is one no longer dealt with. Nothing already recorded
    against them changes — their farms, flocks and settlements stay exactly as
    they are; the farmer simply stops being offered for new work.
    """
    farmer = get_object_or_404(Farmer, id=id)
    farmer.status = "inactive" if farmer.status == "active" else "active"
    farmer.save(update_fields=["status", "updated_at"])
    cache.delete("farmer_list")
    state = "Active" if farmer.status == "active" else "Inactive"
    return JsonResponse({"message": f"{farmer.farmer_name} is now {state}",
                         "status": farmer.status})


@login_required
def farmer_next_code(request):
    """The code the next farmer would be given.

    A preview, not a reservation, on the same terms as the farm one: the number
    is minted when the farmer is saved, and a farmer saved in between takes it.
    Unlike a farm's, it is not scoped to anything — a farmer belongs to no
    branch — so there is nothing to pass in.
    """
    return JsonResponse({"code": Farmer.next_farmer_code()})


@login_required
def broiler_farm_next_code(request):
    """The code the next farm at a branch would be given.

    A preview, not a reservation. The code is minted when the farm is saved,
    and if another farm at the same branch is saved first this one takes the
    following number instead — BroilerFarm.save retries for exactly that.
    Shown so the form can say what the code will be rather than leaving the
    field reading "Auto-generated" until after the save.
    """
    branch_id = request.GET.get("branch_id")
    if not str(branch_id or "").isdigit():
        return JsonResponse({"code": ""})
    # Scoped like the supervisor picker: a branch the person cannot see has no
    # code to offer them.
    branch = branches_for(request.user).filter(id=int(branch_id)).first()
    if not branch:
        return JsonResponse({"code": ""})
    return JsonResponse({"code": BroilerFarm.next_farm_code(branch)})


@login_required
@require_POST
def farmers_bulk_status(request):
    """Make the ticked farmers Active or Inactive together."""
    try:
        data = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)
    ids = [int(i) for i in (data.get("ids") or []) if str(i).isdigit()]
    if not ids:
        return JsonResponse({"error": "Tick at least one farmer."}, status=400)
    status = "active" if data.get("active") else "inactive"
    changed = Farmer.objects.filter(id__in=ids).exclude(status=status).update(
        status=status, updated_at=timezone.now())
    cache.delete("farmer_list")
    state = "Active" if status == "active" else "Inactive"
    return JsonResponse({"message": f"{changed} farmer{'' if changed == 1 else 's'} made {state}",
                         "changed": changed})


@login_required
def farmer_duplicate_check(request):
    """Farmers who look like the one being typed in.

    A warning, never a block: two farmers really can share a name, and the
    person entering the second one is better placed to judge that than a rule
    is. What it catches is the same farmer entered twice, which nothing else
    would notice — name, mobile, PAN and Aadhaar all allow duplicates.
    """
    name = (request.GET.get("farmer_name") or "").strip()
    mobile = (request.GET.get("mobile_no") or "").strip()
    pan = (request.GET.get("pan_no") or "").strip()
    aadhar = (request.GET.get("aadhar_no") or "").strip()
    exclude_id = request.GET.get("id")

    match = Q()
    if name:
        match |= Q(farmer_name__iexact=name)
    if mobile:
        match |= Q(mobile_no=mobile) | Q(mobile_2=mobile)
    if pan:
        match |= Q(pan_no__iexact=pan)
    if aadhar:
        match |= Q(aadhar_no=aadhar)
    if not match:
        return JsonResponse({"matches": []})

    farmers = Farmer.objects.filter(match)
    if exclude_id and str(exclude_id).isdigit():
        farmers = farmers.exclude(id=int(exclude_id))
    matches = []
    for farmer in farmers.order_by("farmer_name")[:5]:
        # Say which field matched, so "duplicate" is a fact the person can
        # check rather than an accusation they have to go and investigate.
        why = []
        if name and (farmer.farmer_name or "").lower() == name.lower():
            why.append("same name")
        if mobile and mobile in {farmer.mobile_no, farmer.mobile_2}:
            why.append("same mobile")
        if pan and (farmer.pan_no or "").lower() == pan.lower():
            why.append("same PAN")
        if aadhar and farmer.aadhar_no == aadhar:
            why.append("same Aadhaar")
        matches.append({"id": farmer.id, "farmer_code": farmer.farmer_code,
                        "farmer_name": farmer.farmer_name, "mobile_no": farmer.mobile_no,
                        "why": ", ".join(why)})
    return JsonResponse({"matches": matches})


@login_required
@require_POST
def farms_bulk_supervisor(request):
    """Move the ticked farms onto one supervisor.

    Supervisors change in batches — someone leaves and their whole line is
    handed over — and doing that one farm at a time through the form is where
    the odd farm gets missed. A farm may only be given a supervisor from its
    own branch (the same rule ``BroilerFarm.clean`` enforces), so farms from
    another branch are refused by name rather than silently skipped.
    """
    try:
        data = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)
    ids = [int(i) for i in (data.get("ids") or []) if str(i).isdigit()]
    supervisor_id = data.get("supervisor_id")
    if not ids:
        return JsonResponse({"error": "Tick at least one farm."}, status=400)
    if not str(supervisor_id or "").isdigit():
        return JsonResponse({"error": "Choose a supervisor."}, status=400)
    supervisor = Supervisor.objects.filter(id=int(supervisor_id)).select_related("branch").first()
    if not supervisor:
        return JsonResponse({"error": "That supervisor no longer exists."}, status=400)

    farms = list(BroilerFarm.objects.filter(id__in=ids).select_related("branch"))
    wrong_branch = [f.farm_code for f in farms if f.branch_id != supervisor.branch_id]
    if wrong_branch:
        shown = ", ".join(wrong_branch[:5])
        more = f" and {len(wrong_branch) - 5} more" if len(wrong_branch) > 5 else ""
        return JsonResponse(
            {"error": f"{supervisor.name} works at {supervisor.branch.branch_name}, "
                      f"so these farms cannot move to them: {shown}{more}."},
            status=400)
    with transaction.atomic():
        changed = BroilerFarm.objects.filter(id__in=[f.id for f in farms]).update(
            supervisor=supervisor, updated_at=timezone.now())
    return JsonResponse({"message": f"{changed} farm{'' if changed == 1 else 's'} moved to {supervisor.name}",
                         "changed": changed})


# ---------------------------------------------------------------------------
# Farmer & Farm Setup Request (Broiler > Transactions)
# ---------------------------------------------------------------------------

@login_required
def farmer_farm_setup_request_attachments(request, id):
    """List (GET) / upload (POST) / delete (DELETE ?attachment=<id>) proof
    filed against a Farmer & Farm Setup Request. Separate from the fixed
    KYC upload slots and from FarmerFarmSetupRequestPhoto (farm pictures)."""
    from user.access import user_can

    req = get_object_or_404(FarmerFarmSetupRequest, id=id)

    if request.method == "GET":
        return JsonResponse([{
            "id": a.id, "url": a.file.url, "name": a.file.name.rsplit("/", 1)[-1],
            "caption": a.caption,
            "uploaded_by": a.uploaded_by.username if a.uploaded_by_id else "",
            "uploaded_at": timezone.localtime(a.uploaded_at).strftime("%d-%b-%Y %H:%M"),
        } for a in req.attachments.select_related("uploaded_by")], safe=False)

    if request.method == "POST":
        if not user_can(request.user, "farmer_farm_setup_request_list", "add"):
            return JsonResponse({"error": "Not permitted."}, status=403)
        uploads = request.FILES.getlist("files")
        if not uploads:
            return JsonResponse({"error": "Choose at least one file."}, status=400)
        caption = (request.POST.get("caption") or "").strip()
        created = [FarmerFarmSetupRequestAttachment.objects.create(
            request=req, file=upload, caption=caption, uploaded_by=request.user)
            for upload in uploads]
        return JsonResponse({"message": "%d file(s) uploaded." % len(created)}, status=201)

    if request.method == "DELETE":
        if not user_can(request.user, "farmer_farm_setup_request_list", "edit"):
            return JsonResponse({"error": "Not permitted."}, status=403)
        attachment_id = request.GET.get("attachment")
        attachment = get_object_or_404(req.attachments, id=attachment_id)
        attachment.file.delete(save=False)
        attachment.delete()
        return JsonResponse({"message": "Attachment deleted."})

    return JsonResponse({"error": "Unsupported method."}, status=405)


@method_decorator(login_required, name="dispatch")
class FarmerFarmSetupRequestListTemplateView(View):
    """Renders the Register List page — Broiler > Transactions > Farmer &
    Farm Setup Request."""

    def get(self, request):
        return render(request, "farmer_farm_setup_request_list.html",
                      _place_filter_options(request.user))


@method_decorator(login_required, name="dispatch")
class FarmerFarmSetupRequestFormTemplateView(View):
    """Renders the 4-section submission form, for a new request or an
    existing draft (a submitted/reviewed request opens read-only — see the
    template)."""

    def get(self, request, id: Optional[int] = None):
        from user.access import user_can
        instance = get_object_or_404(FarmerFarmSetupRequest, id=id) if id else None
        # A draft belongs to no one in particular — any user with access to
        # this tab may pick it up and finish it. Once it's past Draft it's
        # locked read-only anyway, so only its owner or a reviewer (edit
        # right) has a reason to still open it — same split the API list uses.
        if instance and instance.status != FarmerFarmSetupRequest.Status.DRAFT \
                and instance.submitted_by_id != request.user.id \
                and not user_can(request.user, "farmer_farm_setup_request_list", "edit"):
            raise Http404("Request not found")
        return render(request, "farmer_farm_setup_request_form.html", {
            "request_id": id,
            "branches": branches_for(request.user, Branch.objects.order_by("branch_name")),
            "farmer_groups": FarmerGroup.objects.filter(is_active=True).order_by("description"),
            "farm_types": BroilerFarm.FARM_TYPES,
            "shed_types": FarmerFarmSetupRequest.SHED_TYPES,
            "states_and_union_territories": STATES_AND_TERRITORIES,
            "file_slots": [
                ("agreement_copy", "Agreement Copy"), ("security_cheque", "Security Cheque"),
            ],
            "next_request_no": FarmerFarmSetupRequest.next_request_no() if id is None else None,
            "can_review": user_can(request.user, "farmer_farm_setup_request_list", "edit"),
        })


@method_decorator(login_required, name="dispatch")
class FarmerFarmSetupRequestAPI(BaseAPIView):
    """CRUD + list for the request itself. Approve/Reject are separate
    endpoints below — they change the record's meaning (create real masters),
    not just its fields, so they don't belong on the generic post()."""

    FILE_FIELDS = ["farmer_photo", "aadhaar_front", "aadhaar_back", "pan_upload",
                   "agreement_copy", "security_cheque"]
    FK_FIELDS = {"branch": "branch_id", "farmer_group": "farmer_group_id", "supervisor": "supervisor_id"}
    BOOL_FIELDS = {"physically_verified"}
    # Numeric/datetime fields: a blank value here must become None, not "" —
    # "" fails FloatField/DateTimeField/PositiveIntegerField validation on
    # full_clean(), which is what turned a plain re-save (GPS re-captured as
    # empty, or never captured at all) into a 400 "Internal server error".
    NULLABLE_FIELDS = {"latitude", "longitude", "gps_accuracy_m", "gps_captured_at", "capacity_birds"}
    FORM_FIELDS = [
        "branch", "supervisor", "latitude", "longitude", "gps_accuracy_m", "gps_captured_at",
        "state", "district", "village_area", "line", "full_address",
        "farmer_name", "father_spouse_name", "primary_mobile", "whatsapp_number",
        "alternate_mobile", "email", "farmer_address",
        "farm_name", "farm_type", "farmer_group", "capacity_birds", "shed_type", "remarks",
        "aadhaar_number", "pan_card", "physically_verified",
        "account_holder_name", "acc_no", "ifsc_code", "bank_name", "bank_branch",
    ]

    def get(self, request, id: Optional[int] = None) -> JsonResponse:
        try:
            from user.access import user_can
            if id:
                req = (FarmerFarmSetupRequest.objects
                      .select_related("branch", "farmer_group", "submitted_by", "reviewed_by")
                      .prefetch_related("attachments")
                      .get(id=id))
                data = {f: getattr(req, f) for f in self.FORM_FIELDS if f not in self.FK_FIELDS}
                data["id"] = req.id
                data["branch"] = req.branch_id
                data["farmer_group"] = req.farmer_group_id
                data["supervisor"] = req.supervisor_id
                data["status"] = req.status
                data["request_no"] = req.request_no
                data["review_note"] = req.review_note
                data["submitted_by"] = req.submitted_by.get_full_name() or req.submitted_by.username
                data["created_at"] = req.created_at.isoformat()
                data["gps_captured_at"] = req.gps_captured_at.isoformat() if req.gps_captured_at else None
                for field in self.FILE_FIELDS:
                    file_obj = getattr(req, field)
                    data[field] = file_obj.url if file_obj else None
                    data[f"{field}_name"] = (file_obj.name.rsplit("/", 1)[-1] if file_obj else None)
                data["sheds"] = [
                    {"id": s.id, "length": str(s.length) if s.length is not None else None,
                     "width": str(s.width) if s.width is not None else None}
                    for s in req.sheds.all()
                ]
                data["photos"] = [{"id": p.id, "url": p.photo.url} for p in req.photos.all()]
                data["attachments"] = [{"id": a.id, "url": a.file.url,
                                       "name": a.file.name.rsplit("/", 1)[-1], "caption": a.caption}
                                      for a in req.attachments.all()]
                return JsonResponse(data)

            qs = (FarmerFarmSetupRequest.objects.select_related("branch", "farmer_group", "submitted_by")
                  .prefetch_related("attachments"))
            qs = records_in_reach(request.user, qs)
            qs = _apply_place_filters(request, qs, branch="branch")
            if not user_can(request.user, "farmer_farm_setup_request_list", "edit"):
                # A non-reviewer sees every draft in their branch — any of
                # them is up for grabs — plus their own past submissions, so
                # they can still track what happened after they submitted.
                qs = qs.filter(
                    Q(status=FarmerFarmSetupRequest.Status.DRAFT) | Q(submitted_by=request.user))
            rows = [{
                "id": r.id, "request_no": r.request_no, "status": r.status,
                "farmer_name": r.farmer_name, "farm_name": r.farm_name,
                "farmer_address": r.farmer_address,
                "branch_name": r.branch.branch_name,
                "submitted_by": r.submitted_by.get_full_name() or r.submitted_by.username,
                "created_at": r.created_at.isoformat(),
                "reviewed_at": r.reviewed_at.isoformat() if r.reviewed_at else None,
                "review_note": r.review_note,
                "has_location": r.latitude is not None and r.longitude is not None,
                "attachments": [{"id": a.id, "url": a.file.url,
                                "name": a.file.name.rsplit("/", 1)[-1], "caption": a.caption}
                               for a in r.attachments.all()],
            } for r in qs.order_by("-created_at")]
            return JsonResponse(rows, safe=False)
        except Exception as e:
            return self.handle_exception(e)

    def post(self, request, id: Optional[int] = None) -> JsonResponse:
        try:
            from user.access import user_can
            data = request.POST
            with transaction.atomic():
                if id:
                    instance = FarmerFarmSetupRequest.objects.get(id=id)
                    if instance.status != FarmerFarmSetupRequest.Status.DRAFT:
                        # Same ownership split as the edit page's GET — a
                        # stranger gets "not permitted", not "not a draft",
                        # so this never confirms a record's status to someone
                        # who has no business knowing it.
                        if instance.submitted_by_id != request.user.id \
                                and not user_can(request.user, "farmer_farm_setup_request_list", "edit"):
                            return JsonResponse({"error": "Not permitted."}, status=403)
                        return JsonResponse({"error": "Only a draft can be edited."}, status=400)
                    # A draft belongs to no one in particular — any user with
                    # access to this tab may pick it up, edit it, and save it
                    # again, same as the edit page's GET now allows.
                else:
                    instance = FarmerFarmSetupRequest(submitted_by=request.user)
                for field in self.FORM_FIELDS:
                    if field not in data:
                        continue
                    if field in self.FK_FIELDS:
                        setattr(instance, self.FK_FIELDS[field], data[field] or None)
                    elif field in self.BOOL_FIELDS:
                        setattr(instance, field, data[field] in ("true", "1", "on", "True"))
                    elif field in self.NULLABLE_FIELDS:
                        setattr(instance, field, data[field] or None)
                    else:
                        setattr(instance, field, data[field] or "")
                for field in self.FILE_FIELDS:
                    if field in request.FILES:
                        setattr(instance, field, request.FILES[field])
                instance.full_clean(exclude=self.FILE_FIELDS)
                instance.save()
                if "sheds" in data:
                    # Replaced wholesale, like BroilerFarmAPI._save_sheds does
                    # for the master form's own shed rows — simpler than
                    # diffing, and a draft has no downstream references yet
                    # to preserve ids across.
                    instance.sheds.all().delete()
                    for row in json.loads(data.get("sheds") or "[]"):
                        length, width = row.get("length"), row.get("width")
                        if not length and not width:
                            continue
                        FarmerFarmSetupRequestShed.objects.create(
                            request=instance, length=length or None, width=width or None)
                if "remove_photo_ids" in data:
                    remove_ids = json.loads(data.get("remove_photo_ids") or "[]")
                    if remove_ids:
                        instance.photos.filter(id__in=remove_ids).delete()
                # Added, not replaced: unlike sheds, a picture already on the
                # request has no editable fields to resend, so re-sending
                # nothing must not clear what a previous save attached.
                for photo in request.FILES.getlist("photos"):
                    FarmerFarmSetupRequestPhoto.objects.create(request=instance, photo=photo)
                if data.get("action") == "submit":
                    instance.submit()
            return JsonResponse(
                {"message": "Saved", "id": instance.id, "request_no": instance.request_no,
                 "status": instance.status},
                status=200 if id else 201,
            )
        except Exception as e:
            return self.handle_exception(e)

    def delete(self, request, id: int) -> JsonResponse:
        try:
            from user.access import user_can
            if not user_can(request.user, "farmer_farm_setup_request_list", "delete"):
                return JsonResponse({"error": "Not permitted."}, status=403)
            instance = FarmerFarmSetupRequest.objects.get(id=id)
            # Any status, not just Draft: the request is only ever a staging
            # record — deleting a Pending/Approved/Rejected one removes the
            # paper trail but never the Farmer/Farm it already created
            # (created_farmer/created_farm are PROTECT *from* this model, so
            # there is nothing on the other side to leave dangling).
            instance.delete()
            return JsonResponse({"message": "Request deleted"})
        except Exception as e:
            return self.handle_exception(e)


@login_required
@require_POST
def farmer_farm_setup_request_approve(request, id):
    from user.access import user_can
    if not user_can(request.user, "farmer_farm_setup_request_list", "edit"):
        return JsonResponse({"error": "Not permitted."}, status=403)
    instance = get_object_or_404(FarmerFarmSetupRequest, id=id)
    try:
        instance.approve(request.user, note=(request.POST.get("note") or "").strip())
    except ValidationError as e:
        return JsonResponse({"error": "; ".join(e.messages)}, status=400)
    return JsonResponse({
        "message": "Approved — Farmer and Farm created",
        "farmer_id": instance.created_farmer_id, "farm_id": instance.created_farm_id,
    })


@login_required
@require_POST
def farmer_farm_setup_request_reject(request, id):
    from user.access import user_can
    if not user_can(request.user, "farmer_farm_setup_request_list", "edit"):
        return JsonResponse({"error": "Not permitted."}, status=403)
    instance = get_object_or_404(FarmerFarmSetupRequest, id=id)
    try:
        instance.reject(request.user, note=(request.POST.get("note") or "").strip())
    except ValidationError as e:
        return JsonResponse({"error": "; ".join(e.messages)}, status=400)
    return JsonResponse({"message": "Rejected"})


@login_required
@require_POST
def farmer_farm_setup_request_clear_location(request, id):
    """Wipe a draft's captured GPS pin and the address fields it filled in,
    so the field supervisor gets a clean slate to re-capture from the
    Register List instead of having to retype everything by hand. Only a
    Draft may be touched -- once submitted, the location is part of what a
    reviewer is approving."""
    from user.access import user_can
    instance = get_object_or_404(FarmerFarmSetupRequest, id=id)
    if instance.status != FarmerFarmSetupRequest.Status.DRAFT:
        return JsonResponse({"error": "Only a draft's location can be cleared."}, status=400)
    if instance.submitted_by_id != request.user.id \
            and not user_can(request.user, "farmer_farm_setup_request_list", "edit"):
        return JsonResponse({"error": "Not permitted."}, status=403)
    instance.latitude = None
    instance.longitude = None
    instance.gps_accuracy_m = None
    instance.gps_captured_at = None
    instance.state = ""
    instance.district = ""
    instance.village_area = ""
    instance.full_address = ""
    instance.save(update_fields=[
        "latitude", "longitude", "gps_accuracy_m", "gps_captured_at",
        "state", "district", "village_area", "full_address",
    ])
    return JsonResponse({"message": "Location cleared"})


def _batch_row_error(farm, shed_id, breed_id):
    """Why this batch cannot be started, or None.

    A flock is housed somewhere and is of some breed: the shed is what
    occupancy, placement and the growing charge all hang off, and the breed
    is what the daily numbers are judged against. The unit must also be one
    of that farm's own — the id arrives from a form, and a flock housed in a
    shed its farm does not own is wrong everywhere it is later read.

    One function so the browser form, the rows form and the phone give the
    same answer; three copies would not stay in step.
    """
    missing = [name for name, value in (("shed", shed_id), ("breed", breed_id))
               if not value]
    if missing:
        return ("Choose the "
                + " and the ".join({"shed": "shed / unit", "breed": "breed"}[m]
                                   for m in missing) + ".")
    if not _shed_on_farm(shed_id, farm.id):
        return f"That shed / unit is not on {farm.farm_name}."
    return None


def _shed_on_farm(shed_id, farm_id):
    """The shed, if it is one of `farm_id`'s; otherwise None.

    A shed id arrives from a form and names a unit on some farm. Nothing
    stops a posted id naming another farm's unit, and a flock housed in a
    shed its own farm does not own is wrong everywhere it is later read —
    occupancy, placement, the growing charge. Checked on the way in.
    """
    if not shed_id or not farm_id:
        return None
    return BroilerFarmShed.objects.filter(id=shed_id, farm_id=farm_id).first()


def _open_batches_on_shed(shed_id, exclude_batch_id=None):
    """The open/active batches housed in `shed_id`, oldest placement first.

    A batch is 'active' while it is still growing — end_date not set and not
    yet closed by a growing-charge settlement. A unit may hold more than one
    at a time: placements are staggered, so a second flock can go in beside a
    first that is part way through. This reports what is in there; it does not
    gate placement.
    """
    if not shed_id:
        return BroilerBatch.objects.none()
    qs = BroilerBatch.objects.filter(
        shed_id=shed_id, end_date__isnull=True, is_closed=False
    ).order_by("start_date", "id")
    if exclude_batch_id:
        qs = qs.exclude(id=exclude_batch_id)
    return qs


@method_decorator(login_required, name="dispatch")
class BroilerBatchAPI(BaseAPIView):
    """API endpoints for BroilerBatch operations."""

    def get(self, request, id: Optional[int] = None) -> JsonResponse:
        try:
            if id:
                broiler_batch = BroilerBatch.objects.select_related("broiler_farm").get(id=id)
                return JsonResponse({
                    "id": broiler_batch.id,
                    "name": broiler_batch.batch_name,
                    "book_number": broiler_batch.book_number,
                    "lot_no": broiler_batch.lot_no,
                    "breed_id": broiler_batch.breed_id,
                    "shed_id": broiler_batch.shed_id,
                    "broiler_farm_id": broiler_batch.broiler_farm_id,
                    "broiler_farm_name": broiler_batch.broiler_farm.farm_name,
                })

            cache_key = "broiler_batch_list"
            reach = farm_ids_for(request.user)
            cached_data = self.get_cached_data(cache_key)
            if cached_data:
                return JsonResponse(_rows_in_reach(cached_data, "broiler_farm_id", reach),
                                    safe=False)

            broiler_batches = list(
                BroilerBatch.objects.select_related("broiler_farm", "breed", "shed")
                .annotate(broiler_farm_name=F("broiler_farm__farm_name"),
                          branch_name=F("broiler_farm__branch__branch_name"),
                          breed_name=F("breed__description"),
                          shed_name=F("shed__shed_name"),
                          shed_code=F("shed__shed_code"),
                          shed_unit_no=F("shed__unit_no"))
                .values("id", "batch_name", "book_number", "lot_no", "broiler_farm_name",
                        "branch_name", "broiler_farm_id", "breed_id", "breed_name",
                        "shed_id", "shed_name", "shed_code", "shed_unit_no",
                        "created_at", "end_date", "is_closed", "closed_on")
            )
            self.set_cached_data(cache_key, broiler_batches)
            return JsonResponse(_rows_in_reach(broiler_batches, "broiler_farm_id", reach),
                                safe=False)
        except Exception as e:
            return self.handle_exception(e)

    def post(self, request) -> JsonResponse:
        try:
            data = request.POST
            farm_obj = BroilerFarm.objects.get(id=data["broiler_farm_id"])
            shed_id = data.get("shed") or None
            error = _batch_row_error(farm_obj, shed_id, data.get("breed") or None)
            if error:
                return JsonResponse({"error": error}, status=400)
            with transaction.atomic():
                # batch_name is auto-generated (<farm code minus FRM/>-<n>,
                # e.g. BAH-0201-1) in BroilerBatch.save() — never accepted
                # from the form.
                batch = BroilerBatch.objects.create(
                    broiler_farm=farm_obj,
                    shed_id=shed_id,
                    book_number=data.get("book_number") or "",
                    lot_no=data.get("lot_no") or "",
                    breed_id=data.get("breed") or None,
                )
                cache.delete("broiler_batch_list")
            return JsonResponse({"message": "BroilerBatch created", "batch_name": batch.batch_name}, status=201)
        except Exception as e:
            return self.handle_exception(e)

    def put(self, request, id: int) -> JsonResponse:
        try:
            broiler_batch = BroilerBatch.objects.get(id=id)
            data = json.loads(request.body or "{}")
            with transaction.atomic():
                # Only Book Number / Lot No are editable — batch_name is an
                # auto-generated code and the farm is fixed at creation.
                if "book_number" in data:
                    broiler_batch.book_number = data["book_number"] or ""
                if "lot_no" in data:
                    broiler_batch.lot_no = data["lot_no"] or ""
                # Sent-and-empty is someone clearing a field that a batch
                # cannot be without; a key simply absent is a partial update
                # and leaves what is already there alone.
                if "breed" in data and not data["breed"]:
                    return JsonResponse({"error": "Choose the breed."}, status=400)
                if "shed" in data and not data["shed"]:
                    return JsonResponse({"error": "Choose the shed / unit."},
                                        status=400)
                if "breed" in data:
                    broiler_batch.breed_id = data["breed"] or None
                if "shed" in data:
                    if not _shed_on_farm(data["shed"], broiler_batch.broiler_farm_id):
                        return JsonResponse(
                            {"error": "That shed / unit is not on "
                                      f"{broiler_batch.broiler_farm.farm_name}."},
                            status=400,
                        )
                    broiler_batch.shed_id = data["shed"]
                broiler_batch.save()
                cache.delete("broiler_batch_list")
            return JsonResponse({"message": "BroilerBatch updated"})
        except BroilerBatch.DoesNotExist:
            raise Http404("Broiler batch not found")
        except Exception as e:
            return self.handle_exception(e)

    def delete(self, request, id: int) -> JsonResponse:
        try:
            broiler_batch = BroilerBatch.objects.get(id=id)
            with transaction.atomic():
                broiler_batch.delete()
                cache.delete("broiler_batch_list")
            return JsonResponse({"message": "BroilerBatch deleted"})
        except Exception as e:
            return self.handle_exception(e)

@method_decorator(login_required, name="dispatch")
class BroilerDiseaseAPI(BaseAPIView):
    """API endpoints for BroilerDisease operations."""
    
    def get(self, request, id: Optional[int] = None) -> JsonResponse:
        try:
            if id:
                broiler_disease = BroilerDisease.objects.get(id=id)
                return JsonResponse({
                    "id": broiler_disease.id,
                    "disease_code": broiler_disease.disease_code,
                    "disease_name": broiler_disease.disease_name,
                    "symptoms": broiler_disease.symptoms,
                    "diagnosis": broiler_disease.diagnosis,
                    "image": broiler_disease.image.url if broiler_disease.image else None,
                })
            
            cache_key = "broiler_disease_list"
            shown = (None if limits_for(request.user) is None else set(
                records_in_reach(request.user, BroilerDisease.objects.all())
                .values_list("id", flat=True)))
            cached_data = self.get_cached_data(cache_key)
            if cached_data:
                return JsonResponse(_rows_in_reach(cached_data, "id", shown),
                                    safe=False)
            
            broiler_diseases = list(
                BroilerDisease.objects.values(
                    "id", "disease_code", "disease_name", "symptoms", "diagnosis", "image"
                )
            )
            for disease in broiler_diseases:
                disease["image"] = request.build_absolute_uri(disease["image"]) if disease["image"] else None
            
            self.set_cached_data(cache_key, broiler_diseases)
            return JsonResponse(_rows_in_reach(broiler_diseases, "id", shown),
                                safe=False)
        except Exception as e:
            return self.handle_exception(e)

    def post(self, request, id: Optional[int] = None) -> JsonResponse:
        try:
            data = request.POST
            image = request.FILES.get("image")
            if id:
                # The Edit form posts here (broiler_disease/<id>/update/). A
                # picture is replaced only when a new one is chosen; leaving the
                # file box empty keeps the stored one.
                with transaction.atomic():
                    broiler_disease = BroilerDisease.objects.get(id=id)
                    for field in ("disease_code", "disease_name", "symptoms", "diagnosis"):
                        if field in data:
                            setattr(broiler_disease, field, data[field])
                    if image:
                        broiler_disease.image = image
                    broiler_disease.save()
                    cache.delete("broiler_disease_list")
                return JsonResponse({"message": "BroilerDisease updated"})
            with transaction.atomic():
                BroilerDisease.objects.create(
                    disease_code=data["disease_code"],
                    disease_name=data["disease_name"],
                    symptoms=data["symptoms"],
                    diagnosis=data["diagnosis"],
                    image=image,
                )
                cache.delete("broiler_disease_list")
            return JsonResponse({"message": "BroilerDisease created"}, status=201)
        except Exception as e:
            return self.handle_exception(e)

    def put(self, request, id: int) -> JsonResponse:
        try:
            broiler_disease = BroilerDisease.objects.get(id=id)
            data = json.loads(request.body.decode("utf-8"))
            with transaction.atomic():
                broiler_disease.disease_code = data.get("disease_code", broiler_disease.disease_code)
                broiler_disease.disease_name = data.get("disease_name", broiler_disease.disease_name)
                broiler_disease.symptoms = data.get("symptoms", broiler_disease.symptoms)
                broiler_disease.diagnosis = data.get("diagnosis", broiler_disease.diagnosis)
                broiler_disease.save()
                cache.delete("broiler_disease_list")
            return JsonResponse({"message": "BroilerDisease updated"})
        except Exception as e:
            return self.handle_exception(e)

    def delete(self, request, id: int) -> JsonResponse:
        try:
            broiler_disease = BroilerDisease.objects.get(id=id)
            with transaction.atomic():
                if broiler_disease.image:
                    default_storage.delete(broiler_disease.image.path)
                broiler_disease.delete()
                cache.delete("broiler_disease_list")
            return JsonResponse({"message": "BroilerDisease deleted"})
        except Exception as e:
            return self.handle_exception(e)

@method_decorator(login_required, name="dispatch")
class BroilerFarmShedTemplateView(View):
    """Broiler > Master > Farm Shed — manage the sheds that belong to each farm.
    Organization Centre / Branch / Company auto-fill from the chosen farm."""

    def get(self, request):
        from account.models import OrganizationCentre, CompanyProfile
        company_name = CompanyProfile.get_solo().name
        oc_by_branch = {oc.branch_id: oc for oc
                        in OrganizationCentre.objects.select_related("company").all()
                        if oc.branch_id}
        farms = []
        for f in farms_for(request.user, BroilerFarm.objects.select_related("branch")
                           .order_by("farm_code")):
            oc = oc_by_branch.get(f.branch_id)
            farms.append({
                "id": f.id, "farm_code": f.farm_code, "farm_name": f.farm_name,
                "branch_name": f.branch.branch_name if f.branch_id else "",
                "org_centre_name": oc.name if oc else "",
                "company_name": (oc.company.name if oc and oc.company_id else company_name),
            })
        return render(request, "broiler_farm_shed.html", {
            "farms": farms,
            "shed_types": BroilerFarmShed.SHED_TYPE_CHOICES,
        })


def _farm_shed_to_dict(s: BroilerFarmShed) -> dict:
    from account.models import CompanyProfile
    oc = s.organization_centre
    if oc and oc.company_id:
        company_name = oc.company.name
    else:
        company_name = CompanyProfile.get_solo().name
    return {
        "id": s.id,
        "shed_code": s.shed_code,
        "shed_name": s.shed_name or "",
        "farm_id": s.farm_id,
        "farm_code": s.farm.farm_code if s.farm_id else "",
        "farm_name": s.farm.farm_name if s.farm_id else "",
        "org_centre_id": s.organization_centre_id,
        "org_centre_name": oc.name if oc else "",
        "branch_name": s.farm.branch.branch_name if s.farm_id and s.farm.branch_id else "",
        "company_name": company_name,
        "shed_type": s.shed_type,
        "shed_type_display": s.get_shed_type_display(),
        "unit_no": s.unit_no,
        "is_active": s.is_active,
        "length": str(s.length) if s.length is not None else "",
        "width": str(s.width) if s.width is not None else "",
        "dimensions": s.dimensions or "",
        "sq_feet": s.sq_feet or "",
        "space_per_bird": str(s.space_per_bird) if s.space_per_bird is not None else "",
        "capacity": s.capacity,
        "occupied": s.occupied,
        "free_space": s.free_space,
        "utilization_pct": s.utilization_pct,
    }


@method_decorator(login_required, name="dispatch")
class BroilerFarmShedAPI(BaseAPIView):
    """CRUD for BroilerFarmShed (Broiler > Master > Farm Shed)."""

    def get(self, request, id: Optional[int] = None) -> JsonResponse:
        try:
            if id:
                s = BroilerFarmShed.objects.select_related("farm").get(id=id)
                return JsonResponse(_farm_shed_to_dict(s))
            sheds = scope_queryset(
                request.user,
                BroilerFarmShed.objects.select_related("farm")
                .order_by("farm__farm_code", "shed_no"),
                "farms", "farm_id")
            return JsonResponse([_farm_shed_to_dict(s) for s in sheds], safe=False)
        except Exception as e:
            return self.handle_exception(e)

    _VALID_TYPES = {c[0] for c in BroilerFarmShed.SHED_TYPE_CHOICES}

    def _clean(self, data):
        farm = BroilerFarm.objects.filter(id=data.get("farm")).first()
        if not farm:
            return None, "Select a valid farm."
        shed_name = (data.get("shed_name") or "").strip()  # blank -> auto in model.save()
        shed_type = (data.get("shed_type") or "broiler").strip()
        if shed_type not in self._VALID_TYPES:
            return None, "Select a valid shed type."

        def _int(v):
            try:
                return max(int(float(v)), 0)
            except (TypeError, ValueError):
                return 0

        def _dec(v):
            v = (str(v) if v is not None else "").strip()
            if not v:
                return None
            try:
                return max(Decimal(v), Decimal("0"))
            except (InvalidOperation, ValueError):
                return None
        capacity = _int(data.get("capacity"))
        occupied = _int(data.get("occupied"))
        if occupied > capacity:
            return None, "Occupied cannot exceed capacity."
        return {"farm": farm, "shed_name": shed_name, "shed_type": shed_type,
                "is_active": str(data.get("is_active", "true")).lower() in ("true", "1", "on", "yes"),
                "length": _dec(data.get("length")), "width": _dec(data.get("width")),
                "capacity": capacity, "occupied": occupied}, None

    def post(self, request) -> JsonResponse:
        try:
            vals, err = self._clean(request.POST)
            if err:
                return JsonResponse({"error": err}, status=400)
            with transaction.atomic():
                # shed_code, unit_no, organization_centre are auto-set in .save()
                BroilerFarmShed.objects.create(
                    farm=vals["farm"], shed_name=vals["shed_name"],
                    shed_no=vals["shed_name"], shed_type=vals["shed_type"],
                    is_active=vals["is_active"], length=vals["length"],
                    width=vals["width"], capacity=vals["capacity"],
                    occupied=vals["occupied"])
            return JsonResponse({"message": "Shed created"}, status=201)
        except Exception as e:
            return self.handle_exception(e)

    def put(self, request, id: int) -> JsonResponse:
        try:
            s = BroilerFarmShed.objects.get(id=id)
            vals, err = self._clean(json.loads(request.body.decode("utf-8")))
            if err:
                return JsonResponse({"error": err}, status=400)
            with transaction.atomic():
                farm_changed = s.farm_id != vals["farm"].id
                s.farm = vals["farm"]
                s.shed_name = vals["shed_name"]
                s.shed_no = vals["shed_name"]
                s.shed_type = vals["shed_type"]
                s.is_active = vals["is_active"]
                s.length = vals["length"]
                s.width = vals["width"]
                s.capacity = vals["capacity"]
                s.occupied = vals["occupied"]
                if farm_changed:  # re-derive centre for the new farm's branch
                    s.organization_centre = None
                s.save()
            return JsonResponse({"message": "Shed updated"})
        except Exception as e:
            return self.handle_exception(e)

    def delete(self, request, id: int) -> JsonResponse:
        try:
            s = BroilerFarmShed.objects.get(id=id)
            with transaction.atomic():
                s.delete()
            return JsonResponse({"message": "Shed deleted"})
        except Exception as e:
            return self.handle_exception(e)


@method_decorator(login_required, name="dispatch")
class BroilerFarmAPI(BaseAPIView):
    """API endpoints for BroilerFarm operations."""

    FILE_FIELDS = [
        "agreement_copy", "other_documents",
        "cheque_1_file", "cheque_2_file", "cheque_3_file", "cheque_4_file",
    ]
    # farm_code is auto-generated (<branch prefix>-<branch suffix><serial>,
    # e.g. AKB-0203) in BroilerFarm.save() — never accepted from the form.
    FORM_FIELDS = [
        "farm_name", "region", "line", "farm_pincode", "farm_capacity",
        "farm_type", "state", "district", "area", "farm_address", "farm_latitude",
        "farm_longitude", "agreement_start_date", "agreement_end_date", "agreement_months",
        "farm_sqft", "cheque_1_no", "cheque_2_no", "cheque_3_no", "cheque_4_no", "remarks",
        # How urgently the farm needs visiting. The Route Planner's Priority
        # Route promotes a critical or high farm up the day's order; without a
        # way to set it here, that mode had nothing to act on and every farm
        # stayed Normal for ever.
        "visit_priority",
    ]

    def get(self, request, id: Optional[int] = None) -> JsonResponse:
        try:
            if id:
                broiler_farm = BroilerFarm.objects.select_related(
                    "branch", "supervisor", "farmer"
                ).prefetch_related("sheds", "images").get(id=id)
                data = {field: getattr(broiler_farm, field) for field in self.FORM_FIELDS}
                data.update({
                    "id": broiler_farm.id,
                    "farm_code": broiler_farm.farm_code,
                    "branch_id": broiler_farm.branch_id,
                    "supervisor_id": broiler_farm.supervisor_id,
                    "farmer_id": broiler_farm.farmer_id,
                    "agreement_start_date": broiler_farm.agreement_start_date.isoformat() if broiler_farm.agreement_start_date else None,
                    "agreement_end_date": broiler_farm.agreement_end_date.isoformat() if broiler_farm.agreement_end_date else None,
                    "sheds": list(broiler_farm.sheds.values(
                        "id", "shed_code", "shed_name", "shed_type",
                        "length", "width", "capacity", "sq_feet")),
                    "images": [{"id": img.id, "url": img.image.url} for img in broiler_farm.images.all()],
                })
                for field in self.FILE_FIELDS:
                    file_obj = getattr(broiler_farm, field)
                    data[field] = file_obj.url if file_obj else None
                return JsonResponse(data)

            # Not cached. "broiler_farm_list" was also the cache key of two
            # other pages that store every farm column under it, so whichever
            # loaded first could hand the other the wrong shape.
            from broiler.services.farm_overview import (
                farm_flags, farm_occupancy, shed_totals, utilisation)

            broiler_farms = list(
                farms_for(request.user,
                          BroilerFarm.objects.select_related("branch", "supervisor", "farmer"))
                .order_by("farm_code")
                .values(
                    "id", "farm_code", "farm_name", "region", "line", "farm_type",
                    "agreement_start_date", "agreement_end_date",
                    "farm_capacity", "district", "state",
                    "location_verified", "farm_latitude", "farm_longitude", "visit_priority",
                    "branch_id", "supervisor_id", "farmer_id",
                    branch_name=F("branch__branch_name"),
                    supervisor_name=F("supervisor__name"),
                    farmer_name=F("farmer__farmer_name"),
                    farmer_code=F("farmer__farmer_code"),
                )
            )
            farm_ids = [farm["id"] for farm in broiler_farms]
            occupancy = farm_occupancy(farm_ids)
            sheds = shed_totals(farm_ids)
            today = timezone.localdate()
            for farm in broiler_farms:
                here = occupancy.get(farm["id"], {})
                shed = sheds.get(farm["id"], {})
                farm["has_location"] = (farm["farm_latitude"] is not None
                                        and farm["farm_longitude"] is not None)
                farm["shed_count"] = shed.get("shed_count", 0)
                farm["shed_capacity"] = shed.get("shed_capacity", 0)
                farm["occupied"] = bool(here.get("occupied"))
                # Active/Inactive, computed from whether the farm has an
                # open batch — same definition as BroilerFarm.computed_status,
                # done here instead since occupancy is already in hand.
                farm["computed_status"] = "active" if farm["occupied"] else "inactive"
                farm["batch_name"] = here.get("batch_name")
                farm["batch_id"] = here.get("batch_id")
                farm["placed_on"] = here.get("placed_on")
                farm["age_days"] = here.get("age_days")
                farm["live_birds"] = here.get("live") or 0
                farm["open_batches"] = here.get("open_batches") or 0
                farm["vacant_since"] = here.get("vacant_since")
                farm["utilisation"] = utilisation(farm["live_birds"], farm["farm_capacity"])
                farm["flags"] = farm_flags(farm, here, shed)
                # Days left on the agreement, negative once it has run out.
                # Sent as a number so the list can sort and filter on it
                # without every row re-deriving the same date arithmetic.
                end = farm["agreement_end_date"]
                farm["agreement_days_left"] = (end - today).days if end else None
            return JsonResponse(broiler_farms, safe=False)
        except Exception as e:
            return self.handle_exception(e)

    def _save_sheds(self, broiler_farm, sheds_json: str) -> None:
        """Upsert this farm's sheds from the form rows, sharing the Farm Shed
        master's model logic (auto code / unit / name / org-centre / sq-ft /
        status). Existing rows are matched by id so master-only fields (occupied,
        organization centre) are preserved; rows removed from the editor are
        deleted. Non-destructive to sheds the editor still shows."""
        sheds = json.loads(sheds_json) if sheds_json else []
        valid_types = {c[0] for c in BroilerFarmShed.SHED_TYPE_CHOICES}

        def _dec(v):
            v = (str(v) if v is not None else "").strip()
            if not v:
                return None
            try:
                return max(Decimal(v), Decimal("0"))
            except (InvalidOperation, ValueError):
                return None

        def _int(v):
            try:
                return max(int(float(v)), 0)
            except (TypeError, ValueError):
                return 0

        kept_ids = []
        for shed in sheds:
            shed_name = (shed.get("shed_name") or "").strip()
            length, width = _dec(shed.get("length")), _dec(shed.get("width"))
            # A shed saved before this field existed, or a row sent without
            # it, keeps the house standard rather than a zero that would make
            # its capacity meaningless.
            space = _dec(shed.get("space_per_bird")) or Decimal("1.50")
            capacity = _int(shed.get("capacity"))
            shed_type = shed.get("shed_type") or "broiler"
            if shed_type not in valid_types:
                shed_type = "broiler"
            sid = shed.get("id")
            if not sid and not (shed_name or length or width or capacity):
                continue  # skip a blank new row
            obj = broiler_farm.sheds.filter(id=sid).first() if sid else None
            if obj is None:
                obj = BroilerFarmShed(farm=broiler_farm)
            obj.shed_name = shed_name
            obj.shed_type = shed_type
            obj.length, obj.width = length, width
            obj.space_per_bird = space
            obj.capacity = capacity
            obj.save()  # auto: shed_code, unit_no, shed_name, org centre, sq_ft, status
            kept_ids.append(obj.id)
        broiler_farm.sheds.exclude(id__in=kept_ids).delete()

    def post(self, request, id: Optional[int] = None) -> JsonResponse:
        try:
            data = request.POST
            with transaction.atomic():
                broiler_farm = BroilerFarm.objects.get(id=id) if id else BroilerFarm()

                broiler_farm.branch = Branch.objects.get(id=data["branch_id"])
                broiler_farm.supervisor = Supervisor.objects.get(id=data["supervisor_id"])
                broiler_farm.farmer = Farmer.objects.get(id=data["farmer_id"])

                for field in self.FORM_FIELDS:
                    if field in data:
                        value = data[field]
                        if value == "" and BroilerFarm._meta.get_field(field).null:
                            value = None
                        setattr(broiler_farm, field, value)

                for field in self.FILE_FIELDS:
                    if field in request.FILES:
                        setattr(broiler_farm, field, request.FILES[field])

                broiler_farm.full_clean(exclude=self.FILE_FIELDS)
                broiler_farm.save()

                self._save_sheds(broiler_farm, data.get("sheds", "[]"))

                for picture in request.FILES.getlist("farm_pictures"):
                    BroilerFarmImage.objects.create(farm=broiler_farm, image=picture)

                cache.delete("broiler_farm_list")
            return JsonResponse(
                {"message": "BroilerFarm updated" if id else "BroilerFarm created", "id": broiler_farm.id},
                status=200 if id else 201,
            )
        except Exception as e:
            return self.handle_exception(e)

    def delete(self, request, id: int) -> JsonResponse:
        try:
            broiler_farm = BroilerFarm.objects.get(id=id)
            with transaction.atomic():
                broiler_farm.delete()
                cache.delete("broiler_farm_list")
            return JsonResponse({"message": "BroilerFarm deleted"})
        except Exception as e:
            return self.handle_exception(e)

@login_required()
def get_supervisors(request) -> JsonResponse:
    """Get supervisors for a specific branch."""
    try:
        branch_id = request.GET.get('branch_id')
        # A branch the user cannot see has no supervisors as far as they are
        # concerned; checked before the cache so a warm entry cannot leak one.
        if branch_id and not branches_for(request.user).filter(id=branch_id).exists():
            return JsonResponse({'supervisors': []})
        cache_key = f"supervisors_branch_{branch_id}"
        
        cached_data = cache.get(cache_key)
        if cached_data:
            return JsonResponse({'supervisors': cached_data})
        
        supervisors = list(Supervisor.objects.filter(branch_id=branch_id).values('id', 'name'))
        cache.set(cache_key, supervisors, 300)  # Cache for 5 minutes
        return JsonResponse({'supervisors': supervisors})
    except Exception as e:
        logger.error(f"Error in get_supervisors: {str(e)}", exc_info=True)
        return JsonResponse({"error": str(e)}, status=500)



# ---------------------------------------------------------------------------
# Daily Entry (Broiler > Transactions)
# ---------------------------------------------------------------------------

#: The order a day's photos are shown in: what died, what was culled, what was fed.
_DAILY_PHOTO_ORDER = ["mortality", "culls", "feed", "feed_2"]


def _daily_entry_photos(row):
    """Every photo evidencing one day's entry, for the register's thumbnails.

    The per-category rows are the full set. An entry saved before those rows
    existed carries its pictures only in the three single fields, so those are
    added too — unless they are the same file a row already holds, which is how
    a row's first photo is mirrored into its field (see DailyEntryPhoto.save).
    """
    labels = dict(DailyEntryPhoto.KIND_CHOICES)
    out, seen = [], set()
    for p in row.photos.all():
        if p.image:
            seen.add(p.image.name)
            out.append({"kind": p.kind, "label": str(labels.get(p.kind, p.kind)), "url": p.image.url})
    for kind, field in DailyEntryPhoto.LEGACY_FIELD.items():
        f = getattr(row, field)
        if f and f.name not in seen:
            out.append({"kind": kind, "label": str(labels[kind]), "url": f.url})
    out.sort(key=lambda p: _DAILY_PHOTO_ORDER.index(p["kind"])
             if p["kind"] in _DAILY_PHOTO_ORDER else len(_DAILY_PHOTO_ORDER))
    return out


def _daily_entry_dicts(rows):
    """The registers' rows, each saying whether it came from the web or the app."""
    rows = list(rows)
    sources = entry_sources(DailyEntry, [r.id for r in rows])
    return [_daily_entry_to_dict(r, sources.get(r.id, "")) for r in rows]


def _daily_entry_to_dict(row, entered_from=""):
    return {
        "entered_from": entered_from,
        "id": row.id, "date": row.date.isoformat(), "entry_no": row.entry_no,
        "branch_name": row.farm.branch.branch_name, "farm": row.farm_id,
        "farm_name": row.farm.farm_name,
        "batch": row.batch_id, "batch_name": row.batch.batch_name if row.batch_id else "",
        "age_days": row.age_days, "mortality": row.mortality, "culls": row.culls,
        "feed_1": row.feed_1_id, "feed_1_name": row.feed_1.description if row.feed_1_id else "",
        "feed_1_qty": str(row.feed_1_qty), "feed_1_stock": str(row.feed_1_stock),
        "feed_2": row.feed_2_id, "feed_2_name": row.feed_2.description if row.feed_2_id else "",
        "feed_2_qty": str(row.feed_2_qty), "feed_2_stock": str(row.feed_2_stock),
        "avg_weight_gms": str(row.avg_weight_gms), "remarks": row.remarks,
        "diseases": row.diseases, "disease_remarks": row.disease_remarks,
        "distance_from_farm_m": row.distance_from_farm_m, "away_from_farm": row.away_from_farm, "gps_reason": row.gps_reason, "entry_accuracy_m": row.entry_accuracy_m,
        "is_active": row.is_batch_active,
        "entry_by": row.entry_by.username if row.entry_by_id else "",
        "entry_time": timezone.localtime(row.entry_time).strftime("%Y-%m-%d %H:%M") if row.entry_time else "",
        "photos": _daily_entry_photos(row),
        "attachments": [{"id": a.id, "url": a.file.url,
                        "name": a.file.name.rsplit("/", 1)[-1], "caption": a.caption}
                       for a in row.attachments.all()],
    }


def _active_batch_for_farm(farm_id):
    return (_open_batches_for_farm(farm_id).first()
            or BroilerBatch.objects.filter(broiler_farm_id=farm_id).order_by('-start_date', '-id').first())


def _open_batches_for_farm(farm_id):
    """Every batch still running on a farm, newest first.

    A farm normally has one, but nothing stops it having two — and until this
    existed the forms silently took whichever sorted first, so a second open
    flock could take another's entries with no way to tell from the screen.
    """
    return (BroilerBatch.objects
            .filter(broiler_farm_id=farm_id, end_date__isnull=True, is_closed=False)
            .order_by('-start_date', '-id'))


def _resolve_batch(farm_id, batch_id=None):
    """The batch an entry belongs to: the one explicitly chosen, else the
    single open one.

    A chosen batch is checked against the farm rather than trusted — the id
    arrives from the browser, and one belonging to someone else's farm would
    otherwise post entries straight into it.
    """
    if not farm_id:
        return None
    if batch_id:
        chosen = BroilerBatch.objects.filter(id=batch_id,
                                             broiler_farm_id=farm_id).first()
        if chosen:
            return chosen
    return _active_batch_for_farm(farm_id)


def placement_context(farm_id, date_str=None, batch_id=None):
    """Which batch a farm is on, which day it is due, and its age that day.

    Extracted because the mobile ``farm-lookup`` endpoint had grown its own
    copy of it and drifted: it read the raw column rather than the resolved
    placement, so a batch placed by stock transfer reported age 0; it dated from the
    farm's last entry rather than the batch's, so a new flock inherited the
    previous one's; and it fell back to today instead of the day after
    placement. Every one of those was fixed on the web and not here.
    """
    from django.utils.dateparse import parse_date

    batch = _resolve_batch(farm_id, batch_id)
    placed_on = _placement_date(batch)

    # Scoped to the batch, not the farm: a farm re-used for a new flock would
    # otherwise inherit the previous batch's last entry and start weeks late.
    if batch:
        last_entry = DailyEntry.objects.filter(batch=batch).order_by("-date", "-id").first()
    elif farm_id:
        last_entry = DailyEntry.objects.filter(farm_id=farm_id).order_by("-date", "-id").first()
    else:
        last_entry = None

    if last_entry:
        next_date = last_entry.date + timedelta(days=1)
    elif placed_on:
        # Placement day is Age 0, so the first entry is the day after it.
        # Falling back to today skipped every day in between.
        next_date = placed_on + timedelta(days=1)
    else:
        next_date = timezone.localdate()

    entry_date = parse_date(date_str or "") or next_date
    age_days = max((entry_date - placed_on).days, 0) if placed_on else 0
    return {
        "batch": batch,
        "placed_on": placed_on,
        "next_date": next_date,
        "entry_date": entry_date,
        "age_days": age_days,
    }


def _batch_options(farm_id):
    """Open batches as the forms' Batch dropdown wants them. One entry means
    the form fills it in and stays quiet; more means the user has to pick."""
    if not farm_id:
        return []
    return [{"id": b.id, "name": b.batch_name,
             "placed_on": (_placement_date(b).isoformat()
                           if _placement_date(b) else None)}
            for b in _open_batches_for_farm(farm_id)]


def _row_figure(row, key, label, whole=False):
    """A quantity typed on an entry row. Blank is nought; anything that is not
    a sensible number is refused in words rather than failing later."""
    raw = row.get(key)
    if raw is None or str(raw).strip() == "":
        return 0 if whole else Decimal("0")
    try:
        number = Decimal(str(raw).strip())
    except InvalidOperation:
        number = None
    if number is None or not number.is_finite():
        raise ValidationError("%s must be a number." % label)
    if number < 0:
        raise ValidationError("%s cannot be negative." % label)
    if number >= Decimal("100000000"):
        raise ValidationError("%s is too large." % label)
    if whole:
        if number != number.to_integral_value():
            raise ValidationError("%s must be a whole number." % label)
        return int(number)
    return number


def _row_id(value, label):
    """A record id sent by a page (as text) as a number, or None when blank.

    Converted up front so that junk is refused in words rather than failing in
    a query.
    """
    if value is None or str(value).strip() == "":
        return None
    try:
        return int(str(value).strip())
    except ValueError:
        raise ValidationError("Choose a valid %s." % label)


def _entry_day(value):
    try:
        return timezone.datetime.fromisoformat(str(value)).date()
    except ValueError:
        raise ValidationError("%s is not a valid date." % value)


def _parse_fix_time(value):
    """The moment a device took its position, as an aware datetime, or None."""
    from django.utils.dateparse import parse_datetime

    if not value:
        return None
    when = parse_datetime(str(value))
    if when is None:
        return None
    return timezone.make_aware(when) if timezone.is_naive(when) else when


def _fix_accuracy(value):
    try:
        return None if value in (None, "") else float(value)
    except (TypeError, ValueError):
        return None


def _apply_daily_entry_row(instance, row, entry_date, user, default_farm_id=None):
    # Daily Entry sends farm per row; Single Batch Daily Entry fixes one farm
    # for the whole submission and only varies date/mortality/etc per row —
    # default_farm_id backs a row that omits its own "farm".
    farm_id = _row_id(row.get("farm") or default_farm_id, "farm")
    if row.get("date"):
        entry_date = _entry_day(row["date"])
    reject_future_date(entry_date)
    chosen = _row_id(row.get("batch"), "batch")
    if not chosen and instance.pk and instance.farm_id == farm_id:
        # An edit that names no batch keeps the one the entry is on.
        batch = instance.batch
    else:
        if not chosen and _open_batches_for_farm(farm_id).count() > 1:
            raise ValidationError(
                "This farm has more than one open batch. Choose the batch.")
        batch = _resolve_batch(farm_id, chosen)
    farm_moved = bool(instance.pk) and instance.farm_id != farm_id
    instance.date = entry_date
    instance.farm_id = farm_id
    instance.batch = batch
    placed_on = _placement_date(batch)
    if placed_on:
        # Placement day is Age 0; the first entry day (the day after
        # placement) is Age 1. This is the age that gets *stored*, and every
        # figure on the advisory panel — phase, standard feed, cumulative cap —
        # is derived from it, so a batch with no start_date recorded age 0 and
        # took the wrong numbers with it.
        instance.age_days = max((entry_date - placed_on).days, 0)
    else:
        instance.age_days = 0
    instance.mortality = _row_figure(row, "mortality", "Mortality", whole=True)
    instance.culls = _row_figure(row, "culls", "Culls", whole=True)
    instance.feed_1_id = _row_id(row.get("feed_1"), "feed item")
    instance.feed_1_qty = _row_figure(row, "feed_1_qty", "Feed 1 Kgs")
    instance.feed_2_id = _row_id(row.get("feed_2"), "feed item")
    instance.feed_2_qty = _row_figure(row, "feed_2_qty", "Feed 2 Kgs")
    wanted = {i for i in (instance.feed_1_id, instance.feed_2_id) if i}
    if wanted and Item.objects.filter(id__in=wanted).count() != len(wanted):
        raise ValidationError("A chosen feed item no longer exists.")
    instance.avg_weight_gms = _row_figure(row, "avg_weight_gms", "Avg. Weight")
    instance.remarks = str(row.get("remarks") or "")
    # A row that does not mention diseases (an older client) leaves them alone.
    if "diseases" in row:
        instance.diseases = clean_diseases(row.get("diseases"))
    if "disease_remarks" in row:
        instance.disease_remarks = str(row.get("disease_remarks") or "").strip()[:255]
    sent_position = (row.get("entry_latitude") not in (None, "")
                     and row.get("entry_longitude") not in (None, ""))
    taken = _parse_fix_time(row.get("entry_position_at"))
    if sent_position:
        instance.entry_latitude = float(row["entry_latitude"])
        instance.entry_longitude = float(row["entry_longitude"])
        instance.entry_accuracy_m = _fix_accuracy(row.get("entry_accuracy_m"))
        instance.entry_position_at = taken
    # Where it was made from. An edit that brings no position and stays on the
    # same farm is not judged again — the entry keeps what it was saved with.
    if not instance.pk or farm_moved or sent_position:
        apply_geofence(
            instance, user, BroilerFarm.objects.get(pk=farm_id),
            instance.entry_latitude, instance.entry_longitude,
            accuracy=instance.entry_accuracy_m, captured_at=instance.entry_position_at,
            device=row.get("entry_device"), mocked=bool(row.get("entry_mocked")),
            transaction_id=row.get("transaction_id"), source="web")
    if not instance.pk:
        instance.entry_by = user
    prev1 = DailyEntry.previous_stock(farm_id, instance.feed_1_id, entry_date, instance.pk)
    instance.feed_1_stock = Decimal(str(prev1)) - instance.feed_1_qty if instance.feed_1_id else 0
    prev2 = DailyEntry.previous_stock(farm_id, instance.feed_2_id, entry_date, instance.pk)
    instance.feed_2_stock = Decimal(str(prev2)) - instance.feed_2_qty if instance.feed_2_id else 0


def _refusal_text(error):
    """A ValidationError as the sentences to put in front of the user."""
    if not hasattr(error, "error_dict"):
        return " ".join(error.messages)
    parts = []
    for field, messages_ in error.message_dict.items():
        text = " ".join(messages_)
        if field != "__all__":
            label = str(DailyEntry._meta.get_field(field).verbose_name)
            text = "%s: %s" % (label[:1].upper() + label[1:], text)
        parts.append(text)
    return " ".join(parts)


class _RowRefused(Exception):
    """One row of a sheet could not be saved. Raised out of the transaction so
    that every row saved before it is undone with it."""

    def __init__(self, number, row, farm_id, error):
        super().__init__(_refusal_text(error))
        self.error = error
        self.number = number
        where = []
        day = str(row.get("date") or "")
        try:
            where.append(_entry_day(day).strftime("%d-%m-%Y"))
        except ValidationError:
            pass
        name = BroilerFarm.objects.filter(id=farm_id).values_list("farm_name", flat=True).first()
        if name:
            where.append(name)
        self.message = "Row %d%s: %s" % (
            number, " (%s)" % ", ".join(where) if where else "", _refusal_text(error))


def _lock_farms(farm_ids):
    """Make two saves for the same farm take turns, so each is checked against
    what the other has written. Call inside a transaction."""
    list(BroilerFarm.objects.select_for_update()
         .filter(id__in=sorted(i for i in farm_ids if i))
         .order_by("id").values_list("id", flat=True))


def _recompute_stock_chain(farm_id, item_id):
    """Recomputes feed_1_stock/feed_2_stock for every entry of this farm that
    touches item_id, walking chronologically.

    Each row closes at *what the farm has been sent by that date, less what
    every entry up to and including this one has fed*. Reading the receipts
    per row rather than once at the start is what makes a delivery arriving
    mid-chain show up on the day it arrived.

    This used to walk from an opening balance of zero over the entries alone,
    which is why the column showed cumulative consumption with a minus sign
    instead of a balance.

    Needed after an edit changes a row's date, Kgs, or feed item, since every
    later row's opening balance is the previous row's closing balance."""
    if not farm_id or not item_id:
        return
    from inventory.services.item_summary import farm_receipts_balance

    qs = (DailyEntry.objects.filter(farm_id=farm_id)
          .filter(Q(feed_1_id=item_id) | Q(feed_2_id=item_id))
          .order_by('date', 'id'))
    used = Decimal('0')
    receipts_on = {}
    for r in qs:
        if r.date not in receipts_on:
            receipts_on[r.date] = farm_receipts_balance(farm_id, item_id, r.date)
        changed = False
        if r.feed_1_id == item_id:
            used += r.feed_1_qty or 0
            closing = receipts_on[r.date] - used
            if r.feed_1_stock != closing:
                r.feed_1_stock = closing
                changed = True
        if r.feed_2_id == item_id:
            used += r.feed_2_qty or 0
            closing = receipts_on[r.date] - used
            if r.feed_2_stock != closing:
                r.feed_2_stock = closing
                changed = True
        if changed:
            r.save(update_fields=["feed_1_stock", "feed_2_stock"])


# Branch / Warehouse filtering for the transaction lists. Defined in
# user.services so inventory's StockTransfer API — which serves the
# Chicks Placement page — can use the same rule without importing this
# module back and closing a cycle.
from user.services.list_filters import (  # noqa: E402
    apply_place_filters as _apply_place_filters,
    place_filter_options as _place_filter_options,
)


def _scope_rows(user, qs, farm_field="farm"):
    """Narrow a transaction queryset to the farms and branches a user may see.

    Scoping the dropdowns only narrows what can be *asked for*; the rows behind
    them still have to be filtered, or the grid answers a question the filter
    bar would not let you type.
    """
    from user.services.scoping import scope_multi

    return scope_multi(user, qs, farms=f"{farm_field}_id",
                       branches=f"{farm_field}__branch_id")


def _farm_in_scope(user, farm_id):
    """Whether this user may work with this farm -- the same rule that decides
    which farms the entry forms offer."""
    return farms_for(user, BroilerFarm.objects.all()).filter(id=farm_id).exists()


FARM_REFUSED = "You do not have access to this farm."


# What a Daily Entry attachment may be, matching the upload box. Each is checked
# against the file's opening bytes: a name is whatever the sender typed, and a
# web page saved as "proof" would run when somebody opened it.
ATTACHMENT_TYPES = {
    ".jpg": ("image/jpeg", (b"\xff\xd8\xff",)),
    ".jpeg": ("image/jpeg", (b"\xff\xd8\xff",)),
    ".png": ("image/png", (b"\x89PNG\r\n",)),
    ".gif": ("image/gif", (b"GIF87a", b"GIF89a")),
    ".webp": ("image/webp", (b"RIFF",)),
    ".bmp": ("image/bmp", (b"BM",)),
    ".heic": ("image/heic", ()),
    ".heif": ("image/heif", ()),
    ".pdf": ("application/pdf", (b"%PDF",)),
}
ATTACHMENT_MAX_MB = 15


def _attachment_refusal(upload):
    """Why this file may not be attached, or None. Also states the type it is
    stored as, whatever the sender claimed."""
    name = (upload.name or "").lower()
    ext = name[name.rfind("."):] if "." in name else ""
    kind = ATTACHMENT_TYPES.get(ext)
    if kind is None:
        return "%s: only pictures and PDF files can be attached." % upload.name
    if upload.size > ATTACHMENT_MAX_MB * 1024 * 1024:
        return "%s is larger than %d MB." % (upload.name, ATTACHMENT_MAX_MB)
    content_type, openings = kind
    head = upload.read(16)
    upload.seek(0)
    genuine = (head.startswith(openings) if openings
               else head[4:8] == b"ftyp")          # HEIC / HEIF
    if ext == ".webp":
        genuine = genuine and head[8:12] == b"WEBP"
    if not genuine:
        return "%s is not really a %s file." % (upload.name, ext[1:].upper())
    upload.content_type = content_type
    return None


@login_required
def daily_entry_attachments(request, id):
    """List (GET) / upload (POST) / delete (DELETE ?attachment=<id>) proof
    filed against a Daily Entry. Shared by both Daily Entry and Single Batch
    Daily Entry — they read/write the same DailyEntry rows."""
    from user.access import user_can

    entry = get_object_or_404(_scope_rows(request.user, DailyEntry.objects.all()), id=id)

    if request.method == "GET":
        if not (user_can(request.user, "daily_entry_list", "view")
                or user_can(request.user, "daily_entry_single_list", "view")):
            return JsonResponse({"error": "Not permitted."}, status=403)
        return JsonResponse([{
            "id": a.id, "url": a.file.url, "name": a.file.name.rsplit("/", 1)[-1],
            "caption": a.caption,
            "uploaded_by": a.uploaded_by.username if a.uploaded_by_id else "",
            "uploaded_at": timezone.localtime(a.uploaded_at).strftime("%d-%b-%Y %H:%M"),
        } for a in entry.attachments.select_related("uploaded_by")], safe=False)

    if request.method == "POST":
        if not (user_can(request.user, "daily_entry_list", "add")
                or user_can(request.user, "daily_entry_single_list", "add")):
            return JsonResponse({"error": "Not permitted."}, status=403)
        uploads = request.FILES.getlist("files")
        if not uploads:
            return JsonResponse({"error": "Choose at least one file."}, status=400)
        # All checked before any is stored.
        refusals = [reason for reason in map(_attachment_refusal, uploads) if reason]
        if refusals:
            return JsonResponse({"error": " ".join(refusals)}, status=400)
        caption = (request.POST.get("caption") or "").strip()
        created = [DailyEntryAttachment.objects.create(
            entry=entry, file=upload, caption=caption, uploaded_by=request.user)
            for upload in uploads]
        return JsonResponse({"message": "%d file(s) uploaded." % len(created)}, status=201)

    if request.method == "DELETE":
        if not (user_can(request.user, "daily_entry_list", "edit")
                or user_can(request.user, "daily_entry_single_list", "edit")):
            return JsonResponse({"error": "Not permitted."}, status=403)
        attachment_id = request.GET.get("attachment")
        attachment = get_object_or_404(entry.attachments, id=attachment_id)
        attachment.file.delete(save=False)
        attachment.delete()
        return JsonResponse({"message": "Attachment deleted."})

    return JsonResponse({"error": "Unsupported method."}, status=405)


def _form_feed_items(entry_id):
    """Active feed, plus whatever the entry being edited already records. Left
    out, a feed since made inactive showed as blank and saving removed it."""
    offered = Q(id__in=feed_items().filter(is_active=True).values("id"))
    if entry_id:
        for pair in DailyEntry.objects.filter(id=entry_id).values_list("feed_1_id", "feed_2_id"):
            offered |= Q(id__in=[i for i in pair if i])
    return Item.objects.filter(offered).order_by("item_code")


@method_decorator(login_required, name="dispatch")
class DailyEntryListTemplateView(View):
    def get(self, request):
        return render(request, "daily_entry_list.html", {
            **_place_filter_options(request.user),
            "farms": farms_for(request.user, BroilerFarm.objects.order_by("farm_name")),
            "items": Item.objects.order_by("item_code"),
        })


@method_decorator(login_required, name="dispatch")
class SingleBatchDailyEntryListTemplateView(View):
    def get(self, request):
        return render(request, "daily_entry_single_list.html", {
            **_place_filter_options(request.user),
            # Same rule as the form: the register's edit dialog offers the same
            # Feed pickers, so it must offer the same list.
            "items": feed_items(),
        })


@method_decorator(login_required, name="dispatch")
class SingleBatchDailyEntryFormTemplateView(View):
    def get(self, request, id: Optional[int] = None, request_mode: bool = False):
        if id:
            entry = DailyEntry.objects.filter(id=id).select_related("batch").first()
            if entry and not entry.is_batch_active:
                messages.error(request, "This entry's batch is closed and cannot be edited.")
                return redirect("daily_entry_single_list")
        return render(request, "daily_entry_single_form.html", {
            "supervisors": supervisors_for(request.user, Supervisor.objects.order_by("name")),
            "farms": farms_for(request.user, BroilerFarm.objects.select_related("branch").order_by("farm_name")),
            # Feed only: the Feed-1/Feed-2 columns are the only pickers on this
            # page, and the whole master offered Day Old Chicks among them.
            "items": _form_feed_items(id),
            "disease_details": disease_details(),
            "geofence_active": needs_position(request.user, "daily_entry"),
            "today": timezone.localdate().isoformat(),
            # The register's Edit action loads this same page (in a modal
            # iframe) in edit mode for one saved row. request_mode mirrors the
            # hatchery add-forms: a user without edit rights gets the same
            # page but Save submits a change request instead of the real PUT.
            "edit_id": id or "",
            "request_mode": request_mode,
        })


@method_decorator(login_required, name="dispatch")
class DailyEntryFormTemplateView(View):
    def get(self, request, id: Optional[int] = None, request_mode: bool = False):
        if id:
            entry = DailyEntry.objects.filter(id=id).select_related("batch").first()
            if entry and not entry.is_batch_active:
                messages.error(request, "This entry's batch is closed and cannot be edited.")
                return redirect("daily_entry_list")
        return render(request, "daily_entry_form.html", {
            "supervisors": supervisors_for(request.user, Supervisor.objects.order_by("name")),
            "farms": farms_for(request.user, BroilerFarm.objects.select_related("branch").order_by("farm_name")),
            # Feed only: the Feed-1/Feed-2 columns are the only pickers on this
            # page, and the whole master offered Day Old Chicks among them.
            "items": _form_feed_items(id),
            "disease_details": disease_details(),
            "geofence_active": needs_position(request.user, "daily_entry"),
            "today": timezone.localdate().isoformat(),
            # The register's Edit action loads this same page (in a modal
            # iframe) in edit mode for one saved row. request_mode mirrors the
            # hatchery add-forms: a user without edit rights gets the same
            # page but Save submits a change request instead of the real PUT.
            "edit_id": id or "",
            "request_mode": request_mode,
        })


@method_decorator(login_required, name="dispatch")
class DailyEntryAPI(BaseAPIView):
    def get(self, request, id: Optional[int] = None) -> JsonResponse:
        try:
            if id:
                # Scoped on the single fetch too: a row id in the url is not a
                # permission, and the list below is the only thing that would
                # otherwise have hidden it.
                row = (_scope_rows(request.user, DailyEntry.objects.select_related(
                    "farm__branch", "batch", "feed_1", "feed_2").prefetch_related("photos", "attachments"))
                    .filter(id=id).first())
                # A row that is gone, or that this user may not see, is a 404.
                # It used to raise DoesNotExist into the catch-all below and
                # come back as "Internal server error", so the caller could not
                # tell a deleted entry from a broken server.
                if row is None:
                    return JsonResponse({"error": "Daily entry not found."}, status=404)
                return JsonResponse(_daily_entry_dicts([row])[0])

            qs = _scope_rows(request.user, DailyEntry.objects.select_related(
                "farm__branch", "batch", "feed_1", "feed_2", "entry_by")
                .prefetch_related("photos", "attachments"))
            qs = _apply_place_filters(request, qs, branch="farm__branch")
            from_date = (request.GET.get("from_date") or "").strip()
            to_date = (request.GET.get("to_date") or "").strip()
            status = (request.GET.get("status") or "").strip()
            farm_id = (request.GET.get("farm") or "").strip()
            batch_id = (request.GET.get("batch") or "").strip()
            nobatch_farm_id = (request.GET.get("nobatch_farm") or "").strip()
            if farm_id:
                qs = qs.filter(farm_id=farm_id)
            if batch_id:
                qs = qs.filter(batch_id=batch_id)
            if nobatch_farm_id:
                qs = qs.filter(farm_id=nobatch_farm_id, batch__isnull=True)
            if status == "Active":
                qs = qs.filter(batch__end_date__isnull=True)
            elif status == "Inactive":
                qs = qs.filter(batch__end_date__isnull=False)
            dated = qs
            if from_date and date_from_query(from_date):
                dated = dated.filter(date__gte=date_from_query(from_date))
            if to_date and date_from_query(to_date):
                dated = dated.filter(date__lte=date_from_query(to_date))
            if request.GET.get("whole_batches"):
                # The registers list every batch with an entry in the dates, and
                # open each on its whole history. Only those batches are sent --
                # asking for all history and discarding most of it grew with
                # every day on record.
                if dated is not qs:
                    qs = qs.filter(
                        Q(batch_id__in=dated.exclude(batch__isnull=True).values("batch_id"))
                        | Q(batch__isnull=True,
                            farm_id__in=dated.filter(batch__isnull=True).values("farm_id")))
            else:
                qs = dated
            return JsonResponse(_daily_entry_dicts(qs.order_by("-date", "-id")), safe=False)
        except Exception as e:
            return self.handle_exception(e)

    def post(self, request) -> JsonResponse:
        try:
            data = json.loads(request.body)
            supervisor_id = _row_id(data.get("supervisor"), "supervisor")
            default_farm_id = data.get("farm")  # Single Batch Daily Entry: one farm for the whole submission
            rows = data.get("rows") or []
            if not supervisor_id:
                return JsonResponse({"error": "Supervisor is required"}, status=400)
            if not rows:
                return JsonResponse({"error": "Add at least one entry row"}, status=400)
            sheet_date = _entry_day(data.get("date") or timezone.localdate().isoformat())
            wanted = [(number, row, _row_id(row.get("farm") or default_farm_id, "farm"))
                      for number, row in enumerate(rows, start=1)
                      if row.get("farm") or default_farm_id]
            farm_ids = {farm_id for _, _, farm_id in wanted}
            # Checked before anything is written.
            for farm_id in farm_ids:
                if not _farm_in_scope(request.user, farm_id):
                    return JsonResponse({"error": FARM_REFUSED}, status=403)
            created = []
            # All rows or none. The block sits inside the ``try`` on purpose: a
            # refused row has to leave it as an exception for the rows already
            # saved to be undone. When the whole method was atomic the error was
            # caught inside the transaction, which then committed those rows.
            with transaction.atomic():
                _lock_farms(farm_ids)
                for number, row, farm_id in wanted:
                    instance = DailyEntry(supervisor_id=supervisor_id)
                    try:
                        _apply_daily_entry_row(instance, row, sheet_date, request.user,
                                               default_farm_id=default_farm_id)
                        instance.full_clean(exclude=["entry_no", "batch"])
                    except ValidationError as error:
                        raise _RowRefused(number, row, farm_id, error)
                    instance.save()
                    write_audit(instance)
                    created.append(instance.id)
                    # A backdated row can land ahead of already-saved later rows
                    # in the chain; recompute so every row's stored stock reflects
                    # its true chronological position, not just the ones after it
                    # at the moment each was individually inserted.
                    _recompute_stock_chain(instance.farm_id, instance.feed_1_id)
                    _recompute_stock_chain(instance.farm_id, instance.feed_2_id)
            if not created:
                return JsonResponse({"error": "Add at least one entry row with a Farm selected"}, status=400)
            return JsonResponse({"message": "Daily entries created", "ids": created}, status=201)
        except _RowRefused as refused:
            log_refusal(refused.error)
            return JsonResponse({"error": refused.message, "row": refused.number}, status=400)
        except ValidationError as error:
            log_refusal(error)
            return JsonResponse({"error": _refusal_text(error)}, status=400)
        except Exception as e:
            return self.handle_exception(e)

    def put(self, request, id: int) -> JsonResponse:
        try:
            instance = _scope_rows(request.user, DailyEntry.objects.all()).filter(id=id).first()
            if instance is None:
                return JsonResponse({"error": "Daily entry not found."}, status=404)
            # A settlement finalizes the batch's figures — an entry filed
            # against it afterwards would silently drift from what was paid
            # out for. Frozen the moment the batch closes, not just hidden
            # behind a permission.
            if not instance.is_batch_active:
                return JsonResponse(
                    {"error": "This entry's batch is closed and cannot be edited."}, status=400)
            from broiler.services.daily_entry_rules import feed_chains, recompute_chains

            old_chains = feed_chains([instance])
            data = json.loads(request.body)
            if data.get("supervisor"):
                instance.supervisor_id = _row_id(data["supervisor"], "supervisor")
            # Farm isn't editable from the edit modal (it's the grouping key),
            # so fall back to the row's existing farm rather than letting a
            # payload without "farm" wipe it out.
            new_farm = _row_id(data.get("farm"), "farm")
            if new_farm and not _farm_in_scope(request.user, new_farm):
                return JsonResponse({"error": FARM_REFUSED}, status=403)
            # One unit, inside the ``try`` for the same reason as in post().
            with transaction.atomic():
                _lock_farms({instance.farm_id, new_farm})
                _apply_daily_entry_row(instance, data, instance.date, request.user,
                                       default_farm_id=instance.farm_id)
                instance.full_clean(exclude=["entry_no", "batch"])
                instance.save()
                write_audit(instance)
                # Editing this row's date/Kgs/feed item invalidates the stored
                # closing stock of every later row chained after it — recompute
                # both the old and new feed items' full chains, not just this row.
                recompute_chains(old_chains | feed_chains([instance]))
            return JsonResponse({"message": "Daily entry updated"})
        except ValidationError as error:
            log_refusal(error)
            return JsonResponse({"error": _refusal_text(error)}, status=400)
        except Exception as e:
            return self.handle_exception(e)

    def delete(self, request, id: int) -> JsonResponse:
        from broiler.services.daily_entry_rules import delete_entries, delete_refusal

        try:
            instance = _scope_rows(request.user, DailyEntry.objects.all()).filter(id=id).first()
            if instance is None:
                return JsonResponse({"error": "Daily entry not found."}, status=404)
            with transaction.atomic():
                _lock_farms({instance.farm_id})
                refusal = delete_refusal(instance)
                if refusal:
                    return JsonResponse({"error": refusal}, status=400)
                delete_entries([instance])
            return JsonResponse({"message": "Daily entry deleted"})
        except Exception as e:
            return self.handle_exception(e)


def _phase_master(batch, on_date):
    """The active Feed Phase Master that applies to a batch on a date, by the
    batch's breed and then its bird category, or None."""
    if not batch or not batch.breed_id:
        return None
    breed = batch.breed

    def eff_ok(m):
        if on_date and m.effective_from and on_date < m.effective_from:
            return False
        if on_date and m.effective_to and on_date > m.effective_to:
            return False
        return True

    masters = (FeedPhaseMaster.objects.filter(status="active")
               .prefetch_related("lines__feed_item"))
    master = next((m for m in masters.filter(breed=breed) if eff_ok(m)), None)
    if not master and breed.bird_category_id:
        master = next((m for m in masters.filter(bird_category_id=breed.bird_category_id) if eff_ok(m)), None)
    return master


def phase_lines_for(batch, on_date):
    """Every phase line of the master that applies on ``on_date``, whatever the
    bird's age — what the lifetime requirement is measured against."""
    master = _phase_master(batch, on_date)
    if not master:
        return []
    return [{"item": x.feed_item_id, "from_age": x.from_age, "to_age": x.to_age,
             "cap": str(x.max_feed_qty)}
            for x in sorted(master.lines.all(), key=lambda x: x.from_age) if x.feed_item_id]


def resolve_feed_phase(batch, on_date, age_days):
    """The feed-phase line applicable to a batch at `age_days` on `on_date`.
    Matches the active Feed Phase Master by the batch's breed (then its bird
    category), whose effective window covers the date, then the phase whose
    From/To age range contains age_days. Returns a dict or None."""
    master = _phase_master(batch, on_date)
    if not master:
        return None

    lines = sorted(master.lines.all(), key=lambda x: x.from_age)
    # feed item -> its phase name + the age range(s) it's used in, so the form
    # can label & validate whichever feed is selected in either slot.
    phase_by_item = {}
    for l in lines:
        if not l.feed_item_id:
            continue
        e = phase_by_item.setdefault(str(l.feed_item_id),
                                     {"name": l.feed_item.description, "ranges": [], "max": 0,
                                      "seq": l.seq_no, "from_age": l.from_age,
                                      "priority": l.priority})
        e["ranges"].append([l.from_age, l.to_age])
        # An item used by several lines keeps the earliest position: that is
        # where it first enters the programme, and where a reader expects it.
        if l.seq_no is not None and (e["seq"] is None or l.seq_no < e["seq"]):
            e["seq"] = l.seq_no
        if l.from_age is not None and (e["from_age"] is None or l.from_age < e["from_age"]):
            e["from_age"] = l.from_age
        # Max Feed Qty (kg/bird) — the feed-quantity changeover trigger; keep the
        # largest cap if the item spans several phase lines.
        try:
            m = float(l.max_feed_qty or 0)
        except (TypeError, ValueError):
            m = 0
        if m > e["max"]:
            e["max"] = m

    for i, l in enumerate(lines):
        if l.from_age <= age_days and (l.to_age is None or age_days <= l.to_age):
            nxt = lines[i + 1] if i + 1 < len(lines) else None
            return {
                "program": master.program,
                # Every phase line, for the lifetime-requirement engine
                # (broiler.services.feed_requirement) — the same master the
                # rest of this dict was read from, so they cannot disagree.
                "lines": [{"item": x.feed_item_id, "from_age": x.from_age,
                           "to_age": x.to_age, "cap": str(x.max_feed_qty)}
                          for x in lines if x.feed_item_id],
                "phase_name": l.feed_item.description if l.feed_item_id else "",
                "phase_code": l.phase_code,
                "feed_item": l.feed_item_id,
                "max_feed_qty": str(l.max_feed_qty),
                # the next (changeover) phase — the Feed 2 hint when it's blank
                "next_name": (nxt.feed_item.description if nxt and nxt.feed_item_id else "") if nxt else "",
                "next_feed_item": (nxt.feed_item_id if nxt else None),
                "phase_by_item": phase_by_item,
            }
    return None


def _flock_counts(batch, as_of=None, losses_to=None):
    """Head count for a batch as of `as_of` (default: all-time), broken into
    the parts rather than just the total: chicks placed, mortality, culls,
    birds sold, and what is left alive.

    The total alone answers the feed-cap warning, but the phone's Daily Entry
    also shows each loss against the birds placed ("0.42% of opening"), and
    deriving those from a single number is not possible. Same one pass over the
    same records, so the parts and the total cannot disagree.

    ``losses_to`` moves the cutoff for the losses alone, leaving the placement
    where it is. The Daily Entry lookup wants the flock at the *start* of the
    day it is about to record — birds placed that morning are in the shed, but
    the deaths booked on that day are the very thing the entry is recording, so
    counting them here had the form take them off twice: once in the count it
    was handed, and again as they were typed.
    """
    from inventory.models import Item, StockTransfer
    from django.db.models import Sum
    empty = {"placed": 0, "mortality": 0, "culls": 0, "sold": 0, "live": 0}
    if not batch:
        return empty
    chick_ids = list(chick_items().values_list("id", flat=True))
    placed_q = StockTransfer.objects.filter(to_batch_id=batch.id, item_id__in=chick_ids)
    de_q = DailyEntry.objects.filter(batch_id=batch.id)
    sold_q = BirdSale.objects.filter(batch_id=batch.id)
    if as_of:
        placed_q = placed_q.filter(date__lte=as_of)
        loss_cutoff = as_of if losses_to is None else losses_to
        de_q = de_q.filter(date__lte=loss_cutoff)
        sold_q = sold_q.filter(date__lte=loss_cutoff)
    placed = int(placed_q.aggregate(t=Sum("quantity"))["t"] or 0)
    de = de_q.aggregate(m=Sum("mortality"), c=Sum("culls"))
    mortality, culls = int(de["m"] or 0), int(de["c"] or 0)
    sold = int(sold_q.aggregate(b=Sum("birds"))["b"] or 0)
    # Posted lifting challans not yet invoiced: gone from the farm, on no Bird Sale.
    sold += LiftingChallan.unbilled_birds_by_batch(
        [batch.id], up_to=(None if not as_of else (as_of if losses_to is None else losses_to))
    ).get(batch.id, 0)
    return {
        "placed": placed,
        "mortality": mortality,
        "culls": culls,
        "sold": sold,
        "live": max(placed - mortality - culls - sold, 0),
    }


def feed_items():
    """The items a Daily Entry may record as feed.

    The definition moved to inventory.item_families when Inventory needed the
    same answer for a stock transfer — the two have to agree, or a movement is
    a chicks placement on one screen and not on the other. Re-exported under
    the name it has been called by here since it was written.
    """
    from inventory.item_families import feed_items as _feed_items

    return _feed_items()


def chick_items():
    """The items a placement may move onto a farm — the same rule, for chicks."""
    from inventory.item_families import chick_items as _chick_items

    return _chick_items()


def _placement_date(batch):
    """The day the chicks went in, or None.

    ``BroilerBatch.start_date`` is the obvious source but it is not always
    filled: a batch can be created from a chicks placement without it, and one
    such batch is enough for every date on the form to silently fall back to
    today. The placement itself is a chick-category stock transfer into the
    batch, which is the same definition the Live Flock figures use, so the
    earliest of those stands in when start_date is blank.

    Where both exist they agree — checked against the live data before relying
    on it.
    """
    if batch is None:
        return None
    if batch.start_date:
        return batch.start_date
    from inventory.models import StockTransfer

    chick_ids = chick_items().values_list("id", flat=True)
    return (StockTransfer.objects
            .filter(to_batch=batch, item_id__in=chick_ids)
            .order_by("date").values_list("date", flat=True).first())


def _departed_feed_charge(batch, before_date, placed, with_per_bird=False):
    """Feed already eaten by birds that are no longer on the farm, per item.

    A bird that dies on day twelve has eaten twelve days of feed, and that
    feed is real: it is in the store's outflow whether or not the bird is
    still counted. Charging it to the flock's requirement is what lets
    "required less fed" resolve to what the survivors still need, instead of
    subtracting the whole flock's consumption from an allowance sized for part
    of it.

    Each departure is charged at the flock's cumulative feed per bird on the
    day it left — the best attribution available without tracking feed bird by
    bird. Birds sold count as departed for the same reason deaths do: they ate
    while they were here and they are not here now.

    Deaths and sales are walked together in date order. A lifting does not
    always fall on a day with a daily entry, and handling those separately at
    the end charged them the flock's *final* per-bird figure rather than the
    one standing when the birds actually left — and left every later feeding
    day divided by a flock they had already gone from.

    Within a day the feed is served before the departures are taken out: a
    bird that dies on a day it was fed still ate that day.

    Returns ``{item_id: kg}``, or with ``with_per_bird`` the pair
    ``({item_id: kg}, {item_id: kg per bird})`` — the cumulative feed per bird
    standing at ``before_date``, which is what a bird booked as lost on the day
    being entered has already eaten. The form needs it to give back that bird's
    unused allowance without giving back the feed it did eat.
    """
    from broiler.models import BirdSale

    fed_on, gone_on = {}, {}
    for e in (DailyEntry.objects.filter(batch=batch, date__lt=before_date)
              .values("date", "mortality", "culls",
                      "feed_1_id", "feed_1_qty", "feed_2_id", "feed_2_qty")):
        day = fed_on.setdefault(e["date"], {})
        for slot in ("feed_1", "feed_2"):
            item_id, qty = e[f"{slot}_id"], _num(e[f"{slot}_qty"])
            if item_id and qty > 0:
                day[item_id] = day.get(item_id, Decimal("0")) + qty
        gone_on[e["date"]] = (gone_on.get(e["date"], Decimal("0"))
                              + _num(e["mortality"]) + _num(e["culls"]))

    for r in (BirdSale.objects.filter(batch=batch, date__lt=before_date)
              .values("date", "birds")):
        gone_on[r["date"]] = gone_on.get(r["date"], Decimal("0")) + _num(r["birds"])

    alive = _num(placed)
    cum_per_bird, charge = {}, {}
    for day in sorted(set(fed_on) | set(gone_on)):
        if alive <= 0:
            break
        for item_id, qty in fed_on.get(day, {}).items():
            cum_per_bird[item_id] = (cum_per_bird.get(item_id, Decimal("0"))
                                     + qty / alive)
        gone = min(gone_on.get(day, Decimal("0")), alive)
        if gone > 0:
            for item_id, per_bird in cum_per_bird.items():
                charge[item_id] = charge.get(item_id, Decimal("0")) + gone * per_bird
            alive -= gone

    charged = {k: v.quantize(Decimal("0.01")) for k, v in charge.items()}
    if not with_per_bird:
        return charged
    return charged, {k: v for k, v in cum_per_bird.items()}


def _departures_by_age(batch, before_date, placed_on):
    """{age: birds} of every bird that has left the flock before ``before_date``.

    Deaths and culls from the daily entries, birds on Bird Sales, and posted
    lifting challans no sale has taken over yet — the same three sources, with
    the same de-duplication, as ``_flock_counts``, so a bird is counted once
    however it left. Age is days since placement (placement day is age 0).
    """
    if not batch or not placed_on:
        return {}
    from broiler.services.feed_ledger import departure_sources
    by_date = {}
    for src in departure_sources(batch, before_date):
        by_date[src["date"]] = by_date.get(src["date"], 0) + src["birds"]
    out = {}
    for d, n in by_date.items():
        age = max((d - placed_on).days, 0)
        out[age] = out.get(age, 0) + n
    return out


def _sibling_to_feed(batch, farm_id, entry_date):
    """What the farm's *other* active batches still have to be fed, per feed item.

    Farm stock is one pile shared by every flock on the farm, so a batch's
    Suggested Dispatch cannot subtract the whole pile from its own To Feed
    while each sibling does the same. The caller adds these to its own To Feed
    to get the farm's need and splits the dispatch between the batches.
    Computed exactly as the batch's own row is (same engine, same cut-off).
    """
    from broiler.services import feed_requirement as fr
    out = {}
    for sib in BroilerBatch.objects.filter(broiler_farm_id=farm_id, is_closed=False).exclude(pk=batch.pk):
        sib_placed_on = _placement_date(sib)
        if not sib_placed_on:
            continue
        counts = _flock_counts(sib, as_of=entry_date, losses_to=entry_date - timedelta(days=1))
        if counts["live"] <= 0:
            continue
        std = ({a: _num(v) for a, v in BreedStandard.objects.filter(breed_id=sib.breed_id)
                .values_list("age", "feed_intake")} if sib.breed_id else {})
        sib_lines = phase_lines_for(sib, entry_date)
        required, _l, _u = fr.required_by_item(
            sib_lines, counts["placed"],
            _departures_by_age(sib, entry_date, sib_placed_on), std, max(std) if std else None)
        fed = {}
        # Through the entry date, like the store: the sister's feed saved today has
        # already left the stock, so it must also come off what she still needs.
        for e in DailyEntry.objects.filter(batch=sib, date__lte=entry_date):
            for iid, q in ((e.feed_1_id, e.feed_1_qty), (e.feed_2_id, e.feed_2_qty)):
                if iid:
                    fed[iid] = fed.get(iid, Decimal("0")) + _num(q)
        # Programme order: a feed fed past its own requirement is feed the
        # flock already ate, so it comes off the next feed's requirement.
        first_age = {}
        for ln in sib_lines:
            first_age[ln["item"]] = min(first_age.get(ln["item"], 10**6), ln["from_age"] if ln["from_age"] is not None else 10**6)
        carry = Decimal("0")
        for iid in sorted(required, key=lambda i: (first_age.get(i, 10**6), i)):
            adj = required[iid] - carry
            f = fed.get(iid, Decimal("0"))
            out[iid] = out.get(iid, Decimal("0")) + fr.to_feed(adj, f)
            carry = max(Decimal("0"), f - adj)
    return out


def daily_entry_lookup_payload(farm_id, date_str=None, batch_id=None):
    """Returns the active batch/age for a farm, for the Add form's
    auto-filled Batch/Age fields as soon as a Farm is picked. ``next_date``
    continues the day after this farm's most recently saved entry (so
    backfilling picks up where it left off), falling back to today when
    there's no prior entry.

    Plain dict rather than a response, because the mobile API serves the same
    payload (``broiler.api.DailyEntryLookupView``). The feed-phase, breed
    standard and live-bird figures behind every warning on the form are
    computed here once, so the two clients cannot drift apart.
    """
    # Imported up here, not in the branches below that use them: the live-bird
    # walk needs Sum whenever there is a batch at all, while the breed-standard
    # block that used to import it only runs for a batch whose breed has a
    # standard. A batch with no breed (or no standard) reached that Sum unbound
    # and 500'd the lookup — for the web form as well as the API.
    from django.db.models import F, Max, Min, Sum
    from django.utils.dateparse import parse_date
    # Which batch, which day, what age — shared with the mobile endpoints via
    # placement_context so the two cannot answer differently. Everything below
    # (phase, standards, live birds) is then resolved as of that entry date, so
    # a backfilled or edited row gets the right phase and bird count.
    ctx = placement_context(farm_id, date_str, batch_id)
    batch = ctx["batch"]
    placed_on = ctx["placed_on"]
    next_date = ctx["next_date"]
    entry_date = ctx["entry_date"]

    age_days = 0
    if placed_on:
        # Placement day is Age 0; the first entry day is Age 1.
        age_days = max((entry_date - placed_on).days, 0)

    phase = resolve_feed_phase(batch, entry_date, age_days) if batch else None

    # Expected daily feed per bird from the Breed Standard master (feed_intake is
    # grams/bird/day at that age) — drives the day's over-feed cap check. Only
    # trusted while the age is within the breed's defined curve; beyond it we
    # flag the gap instead of carrying forward a stale (too-low) value.
    std_feed_kg, std_weight_g, std_note = None, None, None
    if batch and batch.breed_id:
        max_age = BreedStandard.objects.filter(breed_id=batch.breed_id).aggregate(m=Max("age"))["m"]
        min_age = BreedStandard.objects.filter(breed_id=batch.breed_id).aggregate(m=Min("age"))["m"]
        if max_age is None:
            std_note = "No breed standard for this breed"
        elif age_days > max_age:
            std_note = f"No breed standard beyond age {max_age} - add rows to Breed Standard"
        elif min_age is not None and age_days < min_age:
            # The other end of the same gap, and the one that used to pass
            # silently: the curve was read at its first row instead.
            std_note = f"No breed standard below age {min_age} - add rows to Breed Standard"
        else:
            std = _breed_standard_at(batch.breed_id, age_days)
            if std and std.feed_intake:
                std_feed_kg = str((_num(std.feed_intake) / 1000).quantize(Decimal("0.001")))
            if std and std.body_weight:
                std_weight_g = str(_num(std.body_weight).quantize(Decimal("0.1")))

    # Breed-standard curve + this batch's feed-to-date, so the form can show
    # "Std Feed @ B.Wt" / "Std B.Wt @ Feed" (like the Live Flock report).
    bs_curve, cum_feed_before_kg = [], None
    if batch and batch.breed_id and not std_note:
        bs_curve = [
            {"a": r.age, "w": float(r.body_weight), "cf": float(r.cum_feed)}
            for r in BreedStandard.objects.filter(breed_id=batch.breed_id, is_active=True).order_by("age")
        ]
        prior = (DailyEntry.objects.filter(batch=batch, date__lt=entry_date)
                 .aggregate(t=Sum(F("feed_1_qty") + F("feed_2_qty")))["t"])
        cum_feed_before_kg = str(_num(prior).quantize(Decimal("0.01")))

    # Actual feed consumed to date (saved entries before this date), per item.
    consumed_by_item, consumed_total_kg = [], None
    if batch:
        by_item = {}
        de_qs = DailyEntry.objects.filter(batch=batch, date__lt=entry_date).select_related("feed_1", "feed_2")
        for de in de_qs:
            if de.feed_1_id:
                by_item[de.feed_1.description] = by_item.get(de.feed_1.description, Decimal("0")) + _num(de.feed_1_qty)
            if de.feed_2_id:
                by_item[de.feed_2.description] = by_item.get(de.feed_2.description, Decimal("0")) + _num(de.feed_2_qty)
        consumed_by_item = [{"name": k, "kg": str(v.quantize(Decimal("0.01")))}
                            for k, v in sorted(by_item.items(), key=lambda x: -x[1]) if v > 0]
        consumed_total_kg = str(sum((v for v in by_item.values()), Decimal("0")).quantize(Decimal("0.01")))

    # Actual feed eaten per SURVIVING bird (bird-day weighted): each day's feed
    # is shared among the birds alive that day, so — unlike total ÷ current-live
    # — it excludes the extra share that later-dead/culled/sold birds ate.
    # Sum over saved days of (that day's feed / birds alive that day), in g/bird.
    consumed_per_bird_actual_g = None
    if batch:
        from inventory.models import Item as _Item, StockTransfer as _ST
        chick_ids = list(chick_items().values_list("id", flat=True))
        placed = _ST.objects.filter(to_batch_id=batch.id, item_id__in=chick_ids, date__lt=entry_date)\
                            .aggregate(t=Sum("quantity"))["t"] or 0
        sold_by_date = {}
        for bs in BirdSale.objects.filter(batch=batch, date__lt=entry_date).values("date").annotate(t=Sum("birds")):
            sold_by_date[bs["date"]] = bs["t"] or 0
        alive = int(placed)
        cum_pb = Decimal("0")
        for de in DailyEntry.objects.filter(batch=batch, date__lt=entry_date).order_by("date", "id"):
            feed_d = _num(de.feed_1_qty) + _num(de.feed_2_qty)   # birds present at start of day eat it
            if alive > 0 and feed_d:
                cum_pb += feed_d / Decimal(alive) * Decimal("1000")
            alive -= (de.mortality or 0) + (de.culls or 0) + sold_by_date.get(de.date, 0)   # end-of-day losses
        consumed_per_bird_actual_g = str(cum_pb.quantize(Decimal("0.01")))

    # Who this flock is — shed, breed, bird type. The phone heads the entry with
    # it so a supervisor can see they are recording the flock in front of them;
    # the web form has the same facts on screen in its Batch panel.
    shed = batch.shed if batch and batch.shed_id else None
    breed = batch.breed if batch and batch.breed_id else None
    # The flock at the *start* of the day being entered. Everything else on
    # this payload — the feed already fed, the departures already charged — is
    # read up to but not including the entry date, and the head count was the
    # one figure read through it. On a day that already has an entry (an edit,
    # or a backfill over a saved row) that made the count end-of-day: the form
    # showed an opening already net of that day's mortality and then took the
    # typed mortality off it again.
    counts = (_flock_counts(batch, as_of=entry_date,
                            losses_to=entry_date - timedelta(days=1))
              if batch else _flock_counts(None))

    # The last weighing on this flock, so the box asks for today's figure
    # against something. A weight is taken every few days rather than daily,
    # and "40 g" means nothing without knowing the flock was 38 g four days
    # ago — that is the growth the entry is really recording.
    last_weight_g, last_weight_date = None, None
    if batch:
        prev = (DailyEntry.objects
                .filter(batch=batch, date__lt=entry_date, avg_weight_gms__gt=0)
                .order_by("-date", "-id").values("avg_weight_gms", "date").first())
        if prev:
            last_weight_g = str(_num(prev["avg_weight_gms"]).quantize(Decimal("0.01")))
            last_weight_date = prev["date"].isoformat()

    # --- Feed plan: what this phase needs, what has reached the farm, what is
    # left. The three questions a supervisor asks standing at the shed, and the
    # three the form could not answer: how much of this feed does the batch
    # still need, has enough been sent, and is any of it sitting unused.
    #
    # "Sent" is farm-level, because a delivery is booked to the farm and not to
    # a flock; the label on the form says so rather than implying otherwise.
    feed_plan, farm_feed_stock = [], []
    feed_plan_totals, adjustment_ledger = None, []
    if batch:
        from inventory.services.item_summary import (
            farm_receipts_balance, farm_receipts_by_batch)

        # A delivery is booked to a batch, so "Sent" is what was booked to
        # *this* batch, never the farm's lifetime total: that would add up the
        # feed of every earlier, closed flock (a farm's fourth round showed 15 t
        # sent against 1.3 t fed). Feed booked to no batch is shown apart when
        # two flocks are open, as nobody can say whose it is; with a single open
        # flock it can only be that flock's, so it is counted in.
        split_sent = _open_batches_for_farm(farm_id).count() > 1

        def sent_to_batch(item_id):
            """(sent to this batch, sent to no batch) in kg."""
            by_batch = farm_receipts_by_batch(farm_id, item_id, entry_date)
            own = _num(by_batch.get(batch.id, Decimal("0")))
            unbooked = _num(by_batch.get(None, Decimal("0")))
            return (own, unbooked) if split_sent else (own + unbooked, Decimal("0"))

        live = counts["live"] or 0
        # The phase allowance: every surviving bird's full cap, plus the feed
        # birds that have gone actually ate. Counted on survivors alone it sat
        # on one side of "required less fed" while the whole flock's
        # consumption sat on the other; counted on birds placed it charged
        # dead birds an allowance they never lived to eat. This charges each
        # departure what it really consumed, so the subtraction resolves to
        # exactly what the birds still here are owed.
        #
        # Each departure is charged only what it actually ate, at the flock's
        # cumulative feed per bird on the day it left.
        departed_charge, per_bird_fed = _departed_feed_charge(
            batch, entry_date, counts["placed"], with_per_bird=True)
        # Every feed item this phase master names for the flock's current age,
        # plus the changeover it is heading into — the two a supervisor is
        # deciding between when a phase is about to end.
        wanted = {}
        if phase:
            for item_id, info in (phase.get("phase_by_item") or {}).items():
                wanted[int(item_id)] = info
        fed_by_item = {}
        for de in DailyEntry.objects.filter(batch=batch, date__lt=entry_date):
            if de.feed_1_id:
                fed_by_item[de.feed_1_id] = fed_by_item.get(de.feed_1_id, Decimal("0")) + _num(de.feed_1_qty)
            if de.feed_2_id:
                fed_by_item[de.feed_2_id] = fed_by_item.get(de.feed_2_id, Decimal("0")) + _num(de.feed_2_qty)

        # What the FARM holds of each feed at the start of this day, whichever
        # flock is going to eat it.
        #
        # The balance column used to be this farm's receipts less *this batch's*
        # consumption, which on a farm that has had more than one flock is not a
        # balance of anything: Test Farm DE showed 2,237 kg of Starter in the
        # store while the store was 60 kg in deficit, because the previous
        # flock's 2,297 kg was nowhere in the sum. Every flock eats out of one
        # store, so every flock's feeding comes off it.
        #
        # Read up to but not including the entry date, and ignoring this batch's
        # own row on that date, because the form adds the kilos being typed. A
        # sister flock's entry on the same day is counted — it is not the row
        # being written.
        farm_used = {}
        for de in DailyEntry.objects.filter(farm_id=farm_id, date__lte=entry_date):
            if de.date == entry_date and de.batch_id == batch.id:
                continue
            for item_id, qty in ((de.feed_1_id, de.feed_1_qty),
                                 (de.feed_2_id, de.feed_2_qty)):
                if item_id:
                    farm_used[item_id] = farm_used.get(item_id, Decimal("0")) + _num(qty)

        def on_hand_of(item_id):
            return (_num(farm_receipts_balance(farm_id, item_id, entry_date))
                    - farm_used.get(item_id, Decimal("0"))).quantize(Decimal("0.01"))

        # REQUIRED is now the mortality-adjusted lifetime requirement, worked
        # out centrally in broiler.services.feed_requirement: placed x phase
        # cap, less each departure group's *future* standard entitlement.
        from broiler.services import feed_requirement as fr
        std_rows = (dict(BreedStandard.objects.filter(breed_id=batch.breed_id)
                         .values_list("age", "feed_intake")) if batch.breed_id else {})
        daily_std = {a: _num(v) for a, v in std_rows.items()}
        last_std_age = max(daily_std) if daily_std else None
        phase_lines = phase_lines_for(batch, entry_date)
        departures = _departures_by_age(batch, entry_date, placed_on)
        required_map, adj_ledger, unresolved = fr.required_by_item(
            phase_lines, counts["placed"], departures, daily_std, last_std_age)
        # What a bird lost on the day being typed would hand back — the forms
        # use this for the unsaved row instead of "cap less fed so far".
        future_today, future_curves, basis, gap_ages = {}, {}, {}, {}
        for ln in phase_lines:
            f = fr.future_entitlement_per_bird(ln["cap"], ln["from_age"], ln["to_age"],
                                               age_days, daily_std, last_std_age)
            future_today[ln["item"]] = future_today.get(ln["item"], Decimal("0")) + (f or Decimal("0"))
            curve = fr.future_curve(ln["cap"], ln["from_age"], ln["to_age"], daily_std,
                                    last_std_age, age_days)
            acc = future_curves.setdefault(ln["item"], {})
            for a, v in curve.items():
                acc[a] = acc.get(a, Decimal("0")) + v
            b = fr.line_basis(ln, daily_std, last_std_age)
            # worst basis wins across an item's lines
            rank = {"standard": 0, "even_spread": 1, "unresolved": 2}
            if rank[b] >= rank[basis.get(ln["item"], "standard")]:
                basis[ln["item"]] = b
            g = fr.standard_gaps(ln["from_age"], ln["to_age"], daily_std, last_std_age)
            if g:
                gap_ages.setdefault(ln["item"], []).extend(g)
        sibling_need = _sibling_to_feed(batch, farm_id, entry_date)
        tot = {"required": Decimal("0"), "fed": Decimal("0"), "balance": Decimal("0"),
               "sent": Decimal("0"), "to_feed": Decimal("0"), "dispatch": Decimal("0")}

        carry = Decimal("0")
        tot["extra"] = Decimal("0")
        for item_id, info in sorted(
                wanted.items(),
                key=lambda kv: (kv[1].get("from_age") if kv[1].get("from_age") is not None else 10**6,
                                kv[0])):
            cap_per_bird = Decimal(str(info.get("max") or 0))
            required_raw = required_map.get(item_id)
            if required_raw is None:       # no phase line (cannot happen) — old rule
                required_raw = cap_per_bird * Decimal(live) + departed_charge.get(item_id, Decimal("0"))
            required = required_raw.quantize(Decimal("0.01"))
            sent_raw, sent_unassigned = sent_to_batch(item_id)
            sent = sent_raw.quantize(Decimal("0.01"))
            fed_raw = fed_by_item.get(item_id, Decimal("0"))
            fed = fed_raw.quantize(Decimal("0.01"))
            balance_raw = on_hand_of(item_id)
            # The one rule (fr.row_position): no live birds -> nothing to feed;
            # dispatch is the farm's need less the farm's stock, shared out
            # between the active batches in proportion to what each still needs.
            pos = fr.row_position(required_raw, fed_raw, balance_raw,
                                  future_today.get(item_id, Decimal("0")), live,
                                  sibling_to_feed=sibling_need.get(item_id, Decimal("0")),
                                  carry_in=carry)
            to_feed_raw, dispatch_raw = pos["to_feed"], pos["dispatch"]
            carry_in_raw, carry = carry, pos["carry_out"]
            tot["extra"] += pos["extra"]
            tot["required"] += required_raw; tot["fed"] += fed_raw
            tot["balance"] += balance_raw; tot["sent"] += sent_raw
            tot["to_feed"] += to_feed_raw; tot["dispatch"] += dispatch_raw
            feed_plan.append({
                "to_feed_kg": str(to_feed_raw.quantize(Decimal("0.01"))),
                "extra_kg": str(pos["extra"].quantize(Decimal("0.01"))),
                "carry_in_kg": str(carry_in_raw.quantize(Decimal("0.01"))),
                "suggested_dispatch_kg": str(dispatch_raw.quantize(Decimal("0.01"))),
                "future_per_bird_kg": str(future_today.get(item_id, Decimal("0")).quantize(Decimal("0.0001"))),
                "requirement_unresolved": item_id in unresolved,
                "requirement_basis": basis.get(item_id, "standard"),
                "standard_gap_ages": sorted(set(gap_ages.get(item_id, []))),
                "future_by_age": {str(a): str(v.quantize(Decimal("0.0001")))
                                  for a, v in future_curves.get(item_id, {}).items()},
                "sibling_to_feed_kg": str(sibling_need.get(item_id, Decimal("0")).quantize(Decimal("0.01"))),
                "farm_suggested_dispatch_kg": str(pos["farm_dispatch"].quantize(Decimal("0.01"))),
                "item": item_id,
                "name": info.get("name") or "",
                "seq": info.get("seq"),
                "from_age": info.get("from_age"),
                "priority": info.get("priority"),
                "cap_per_bird_kg": str(cap_per_bird),
                # Cumulative kg per bird of this feed at the start of the day.
                # A bird booked as lost on this row gives back the allowance it
                # had not eaten yet — cap less this — and keeps what it ate.
                "per_bird_fed_kg": str(per_bird_fed.get(item_id, Decimal("0"))
                                       .quantize(Decimal("0.0001"))),
                "required_kg": str(required),
                "sent_kg": str(sent),
                # Booked to no batch at all: on the farm, but not this flock's
                # to claim. Only reported when the farm runs two flocks.
                "sent_unassigned_kg": str(sent_unassigned.quantize(Decimal("0.01"))) if split_sent else None,
                "fed_kg": str(fed),
                # What is on the farm, not what this flock has left of it.
                "balance_kg": str(on_hand_of(item_id)),
                # Still to feed against the phase's cap. Negative means the cap
                # has already been passed, which the panel says outright.
                "remaining_kg": str((required - fed).quantize(Decimal("0.01"))),
                # Delivered beyond what the phase can use. Sitting on the farm.
                "excess_kg": str((sent - required).quantize(Decimal("0.01"))) if sent > required else None,
            })
        # Programme order, not alphabetical: a flock eats Pre-Starter, then
        # Starter, then Finisher, and listing them F-P-S made a sequence read
        # as a jumble. Sequence number first, then the age it starts at, with
        # the name only to settle a tie.
        feed_plan.sort(key=lambda r: (r["seq"] if r["seq"] is not None else 10**6,
                                      r["from_age"] if r["from_age"] is not None else 10**6,
                                      r["name"]))

        # Everything else with feed on hand at this farm, so the panel can say
        # what is actually in the store rather than only the phase's own items.
        for item in feed_items():
            on_hand = on_hand_of(item.id)
            if on_hand:
                farm_feed_stock.append({"item": item.id, "name": item.description,
                                        "kg": str(on_hand)})

        # Totals from the unrounded phase figures; the displayed phase rows are
        # rounded on their own, so a total can differ from the sum of the
        # displayed rows by a rounding step — never forced to match.
        q2 = Decimal("0.01")
        feed_plan_totals = {k: str(v.quantize(q2)) for k, v in tot.items()}
        adjustment_ledger = [
            {"age": r["age"], "item": r["item"], "birds": r["birds"],
             "per_bird_kg": str(r["per_bird_kg"].quantize(Decimal("0.0001"))),
             "kg": str(r["kg"].quantize(Decimal("0.0001")))} for r in adj_ledger]

    return {
        "feed_plan_totals": feed_plan_totals,
        "feed_adjustment_ledger": adjustment_ledger,
        "batch": batch.id if batch else None,
        "batch_name": batch.batch_name if batch else "",
        "shed_name": (shed.shed_name or shed.shed_no or shed.shed_code) if shed else "",
        "breed_name": breed.description if breed else "",
        "bird_type": (breed.bird_category.name if breed and breed.bird_category_id else ""),
        # Chicks placed, and the losses booked against them before this entry —
        # the phone shows each as a share of the opening count.
        "opening_birds": counts["placed"],
        "mortality_to_date": counts["mortality"],
        "culls_to_date": counts["culls"],
        "sold_to_date": counts["sold"],
        # Every open batch on the farm, so the form can fill the Batch box in
        # when there is one and ask when there is more than one.
        "batches": _batch_options(farm_id),
        "age_days": age_days,
        # The resolved placement, not the raw column: the form computes Age
        # from this in the browser, so sending None leaves the Age box empty
        # on exactly the batches this fix is for.
        "start_date": placed_on.isoformat() if placed_on else None,
        "next_date": next_date.isoformat(),
        "feed_phase": phase,
        "std_feed_kg": std_feed_kg,
        "std_weight_g": std_weight_g,
        "std_note": std_note,
        "bs_curve": bs_curve,
        "cum_feed_before_kg": cum_feed_before_kg,
        "consumed_by_item": consumed_by_item,
        "consumed_total_kg": consumed_total_kg,
        "consumed_per_bird_actual_g": consumed_per_bird_actual_g,
        "live_birds": counts["live"],
        "feed_plan": feed_plan,
        "farm_feed_stock": farm_feed_stock,
        "last_weight_g": last_weight_g,
        "last_weight_date": last_weight_date,
    }


@login_required
def daily_entry_farm_lookup(request):
    """GET ?farm=&date= — the web form's wrapper around
    ``daily_entry_lookup_payload``."""
    try:
        farm_id = _row_id(request.GET.get("farm"), "farm")
        batch_id = _row_id(request.GET.get("batch"), "batch")
    except ValidationError as error:
        return JsonResponse({"error": _refusal_text(error)}, status=400)
    if farm_id and not _farm_in_scope(request.user, farm_id):
        return JsonResponse({"error": FARM_REFUSED}, status=403)
    # An unreadable date is treated as none given.
    day = date_from_query(request.GET.get("date"))
    payload = daily_entry_lookup_payload(
        farm_id, day.isoformat() if day else None, batch_id)
    payload["gps_notice"] = farm_notice(request.user, farm_id, channel="web")
    return JsonResponse(payload)


@login_required
def daily_entry_stock_lookup(request):
    """Opening stock for a farm+feed item as of a given date — i.e. the
    closing balance of the most recent saved entry before that date (0 if
    none). Used to seed the Add form's live running-stock preview; the grid
    itself then subtracts each row's own Kgs client-side as you type.

    ``entry`` is the id of a row being *edited*, and leaves that row's own
    consumption out of the balance — the same allowance ``clean()`` makes
    through ``self.pk``. Without it the register's edit dialog would weigh a
    saved row against a balance its own Kgs had already been taken out of, and
    call every unchanged entry short.
    """
    farm_id = request.GET.get("farm")
    item_id = request.GET.get("item")
    entry_date = request.GET.get("date")
    if not farm_id or not item_id or not entry_date:
        return JsonResponse({"stock": "0"})
    try:
        farm_id = _row_id(farm_id, "farm")
        item_id = _row_id(item_id, "feed item")
        d = _entry_day(entry_date)
    except ValidationError as error:
        return JsonResponse({"error": _refusal_text(error)}, status=400)
    if not _farm_in_scope(request.user, farm_id):
        return JsonResponse({"error": FARM_REFUSED}, status=403)
    try:
        editing = int(request.GET.get("entry") or 0) or None
    except ValueError:
        editing = None
    stock = DailyEntry.previous_stock(farm_id, item_id, d, editing)
    return JsonResponse({"stock": str(stock)})


# ---------------------------------------------------------------------------
# Medicine Vaccine Consumption (Broiler > Transactions)
# ---------------------------------------------------------------------------

def _medicine_entry_to_dict(row):
    return {
        "id": row.id, "date": row.date.isoformat(), "entry_no": row.entry_no,
        "branch_name": row.farm.branch.branch_name, "farm": row.farm_id,
        "farm_name": row.farm.farm_name,
        "batch": row.batch_id, "batch_name": row.batch.batch_name if row.batch_id else "",
        "age_days": row.age_days,
        "item": row.item_id, "item_name": row.item.item_code if row.item_id else "",
        "unit": _uom_label(row.item.consumption_uom) if row.item_id else "",
        "qty": str(row.qty), "stock": str(row.stock),
        "remarks": row.remarks,
        "is_active": row.is_batch_active,
        "entry_by": row.entry_by.username if row.entry_by_id else "",
        "entry_time": timezone.localtime(row.entry_time).strftime("%Y-%m-%d %H:%M") if row.entry_time else "",
        "attachments": [{"id": a.id, "url": a.file.url,
                        "name": a.file.name.rsplit("/", 1)[-1], "caption": a.caption}
                       for a in row.attachments.all()],
    }


def _judge_medicine_row(request, row, number=1, rows=1):
    """The GPS rule for one Medicine & Vaccine row. The website and the phone's
    save both arrive here, so the source is read from the path."""
    from .services.entry_geofence import check_transaction

    user = request.user
    phone = request.path.startswith("/api/")
    # One transaction id per saved row: the body's own, else the phone's
    # idempotency key (numbered when it covers several rows).
    key = row.get("transaction_id") or request.headers.get("Idempotency-Key") or ""
    if key and rows > 1 and not row.get("transaction_id"):
        key = "%s-%d" % (key, number)
    return check_transaction(
        "medicine_entry", user, BroilerFarm.objects.get(pk=_row_id(row.get("farm"), "farm")),
        row.get("entry_latitude"), row.get("entry_longitude"),
        accuracy=_fix_accuracy(row.get("entry_accuracy_m")),
        captured_at=_parse_fix_time(row.get("entry_position_at")),
        device=row.get("entry_device"), mocked=bool(row.get("entry_mocked")),
        transaction_id=key, source="phone" if phone else "web",
        offline=request.headers.get("X-Sync-Origin") == "offline-queue")


def _apply_medicine_entry_row(instance, row, entry_date, user):
    farm_id = row.get("farm") or instance.farm_id
    if row.get("date"):
        entry_date = timezone.datetime.fromisoformat(row["date"]).date()
    reject_future_date(entry_date)
    batch = _resolve_batch(farm_id, row.get("batch"))
    instance.date = entry_date
    instance.farm_id = farm_id
    instance.batch = batch
    placed_on = _placement_date(batch)
    if placed_on:
        # Placement day is Age 0; the first entry day (the day after
        # placement) is Age 1. This is the age that gets *stored*, and every
        # figure on the advisory panel — phase, standard feed, cumulative cap —
        # is derived from it, so a batch with no start_date recorded age 0 and
        # took the wrong numbers with it.
        instance.age_days = max((entry_date - placed_on).days, 0)
    else:
        instance.age_days = 0
    instance.item_id = row.get("item") or None
    instance.qty = Decimal(str(row.get("qty") or 0))
    instance.remarks = row.get("remarks") or ""
    if not instance.pk:
        instance.entry_by = user
    prev = MedicineVaccineEntry.previous_stock(farm_id, instance.item_id, entry_date, instance.pk)
    instance.stock = Decimal(str(prev)) - instance.qty if instance.item_id else 0


def _recompute_medicine_stock_chain(farm_id, item_id):
    """Recomputes stock for every medicine/vaccine entry of this farm that
    touches item_id, walking chronologically from what the farm was sent.
    See _recompute_stock_chain (Daily Entry) for the full rationale."""
    if not farm_id or not item_id:
        return
    from inventory.services.item_summary import farm_medicine_balance

    qs = (MedicineVaccineEntry.objects.filter(farm_id=farm_id, item_id=item_id)
          .order_by('date', 'id'))
    used = Decimal('0')
    receipts_on = {}
    for r in qs:
        if r.date not in receipts_on:
            receipts_on[r.date] = farm_medicine_balance(farm_id, item_id, r.date)
        used += r.qty or 0
        closing = receipts_on[r.date] - used
        if r.stock != closing:
            r.stock = closing
            r.save(update_fields=["stock"])


@login_required
def medicine_entry_attachments(request, id):
    """List (GET) / upload (POST) / delete (DELETE ?attachment=<id>) proof
    filed against a Medicine/Vaccine Entry."""
    from user.access import user_can

    entry = get_object_or_404(MedicineVaccineEntry, id=id)

    if request.method == "GET":
        return JsonResponse([{
            "id": a.id, "url": a.file.url, "name": a.file.name.rsplit("/", 1)[-1],
            "caption": a.caption,
            "uploaded_by": a.uploaded_by.username if a.uploaded_by_id else "",
            "uploaded_at": timezone.localtime(a.uploaded_at).strftime("%d-%b-%Y %H:%M"),
        } for a in entry.attachments.select_related("uploaded_by")], safe=False)

    if request.method == "POST":
        if not user_can(request.user, "medicine_entry_list", "add"):
            return JsonResponse({"error": "Not permitted."}, status=403)
        uploads = request.FILES.getlist("files")
        if not uploads:
            return JsonResponse({"error": "Choose at least one file."}, status=400)
        caption = (request.POST.get("caption") or "").strip()
        created = [MedicineVaccineEntryAttachment.objects.create(
            entry=entry, file=upload, caption=caption, uploaded_by=request.user)
            for upload in uploads]
        return JsonResponse({"message": "%d file(s) uploaded." % len(created)}, status=201)

    if request.method == "DELETE":
        if not user_can(request.user, "medicine_entry_list", "edit"):
            return JsonResponse({"error": "Not permitted."}, status=403)
        attachment_id = request.GET.get("attachment")
        attachment = get_object_or_404(entry.attachments, id=attachment_id)
        attachment.file.delete(save=False)
        attachment.delete()
        return JsonResponse({"message": "Attachment deleted."})

    return JsonResponse({"error": "Unsupported method."}, status=405)


@method_decorator(login_required, name="dispatch")
class MedicineEntryListTemplateView(View):
    def get(self, request):
        return render(request, "medicine_entry_list.html", {
            **_place_filter_options(request.user),
            "farms": farms_for(request.user, BroilerFarm.objects.order_by("farm_name")),
            "items": Item.objects.order_by("item_code"),
        })


@method_decorator(login_required, name="dispatch")
class MedicineEntryFormTemplateView(View):
    def get(self, request):
        return render(request, "medicine_entry_form.html", {
            "supervisors": supervisors_for(request.user, Supervisor.objects.order_by("name")),
            "farms": farms_for(request.user, BroilerFarm.objects.select_related("branch").order_by("farm_name")),
            "items": Item.objects.active().order_by("item_code"),
            "today": timezone.localdate().isoformat(),
            "geofence_active": needs_position(request.user, "medicine_entry"),
        })


@method_decorator(login_required, name="dispatch")
class MedicineEntryAPI(BaseAPIView):
    def get(self, request, id: Optional[int] = None) -> JsonResponse:
        try:
            if id:
                row = (MedicineVaccineEntry.objects.select_related("farm__branch", "batch", "item")
                       .prefetch_related("attachments").get(id=id))
                return JsonResponse(_medicine_entry_to_dict(row))

            qs = (MedicineVaccineEntry.objects.select_related("farm__branch", "batch", "item")
                  .prefetch_related("attachments"))
            qs = records_in_reach(request.user, qs)
            qs = _apply_place_filters(request, qs, branch="farm__branch")
            from_date = (request.GET.get("from_date") or "").strip()
            to_date = (request.GET.get("to_date") or "").strip()
            status = (request.GET.get("status") or "").strip()
            farm_id = (request.GET.get("farm") or "").strip()
            batch_id = (request.GET.get("batch") or "").strip()
            nobatch_farm_id = (request.GET.get("nobatch_farm") or "").strip()
            if from_date:
                qs = qs.filter(date__gte=date_from_query(from_date))
            if to_date:
                qs = qs.filter(date__lte=date_from_query(to_date))
            if farm_id:
                qs = qs.filter(farm_id=farm_id)
            if batch_id:
                qs = qs.filter(batch_id=batch_id)
            if nobatch_farm_id:
                qs = qs.filter(farm_id=nobatch_farm_id, batch__isnull=True)
            if status == "Active":
                qs = qs.filter(batch__end_date__isnull=True)
            elif status == "Inactive":
                qs = qs.filter(batch__end_date__isnull=False)
            return JsonResponse([_medicine_entry_to_dict(r) for r in qs.order_by("-date", "-id")], safe=False)
        except Exception as e:
            return self.handle_exception(e)

    @transaction.atomic
    def post(self, request) -> JsonResponse:
        try:
            data = json.loads(request.body)
            supervisor_id = data.get("supervisor")
            rows = data.get("rows") or []
            if not supervisor_id:
                return JsonResponse({"error": "Supervisor is required"}, status=400)
            if not rows:
                return JsonResponse({"error": "Add at least one entry row"}, status=400)
            entry_date = data.get("date") or timezone.localdate().isoformat()
            created = []
            # Where it is being made from, for every row, before any is saved.
            judged = {}
            for number, row in enumerate(rows, start=1):
                if row.get("farm"):
                    try:
                        judged[number] = _judge_medicine_row(request, row, number, len(rows))
                    except GeofenceRefused as refused:
                        log_refusal(refused)
                        return JsonResponse({"error": "Row %d: %s" % (number, refused.messages[0]),
                                             "row": number}, status=400)
            for number, row in enumerate(rows, start=1):
                if not row.get("farm"):
                    continue
                instance = MedicineVaccineEntry(supervisor_id=supervisor_id)
                _apply_medicine_entry_row(instance, row, timezone.datetime.fromisoformat(entry_date).date(), request.user)
                instance.full_clean(exclude=["entry_no", "batch"])
                instance.save()
                write_audit(instance, judged.get(number))
                created.append(instance.id)
                _recompute_medicine_stock_chain(instance.farm_id, instance.item_id)
            if not created:
                return JsonResponse({"error": "Add at least one entry row with a Farm selected"}, status=400)
            return JsonResponse({"message": "Medicine/Vaccine entries created", "ids": created}, status=201)
        except Exception as e:
            return self.handle_exception(e)

    @transaction.atomic
    def put(self, request, id: int) -> JsonResponse:
        try:
            instance = MedicineVaccineEntry.objects.get(id=id)
            old_item_id = instance.item_id
            data = json.loads(request.body)
            if data.get("supervisor"):
                instance.supervisor_id = data["supervisor"]
            entry_date = instance.date
            if data.get("date"):
                entry_date = timezone.datetime.fromisoformat(data["date"]).date()
            _apply_medicine_entry_row(instance, data, entry_date, request.user)
            instance.full_clean(exclude=["entry_no", "batch"])
            instance.save()
            for item_id in {old_item_id, instance.item_id}:
                _recompute_medicine_stock_chain(instance.farm_id, item_id)
            return JsonResponse({"message": "Medicine/Vaccine entry updated"})
        except MedicineVaccineEntry.DoesNotExist:
            raise Http404("Medicine/Vaccine entry not found")
        except Exception as e:
            return self.handle_exception(e)

    def delete(self, request, id: int) -> JsonResponse:
        try:
            instance = MedicineVaccineEntry.objects.get(id=id)
            # Same tail-only rule as Daily Entry: deleting a middle entry
            # would leave every later row's stored stock chained off a
            # balance that no longer exists.
            group_filter = ({"batch_id": instance.batch_id} if instance.batch_id
                             else {"farm_id": instance.farm_id, "batch_id": None})
            newer_exists = (MedicineVaccineEntry.objects.filter(**group_filter).exclude(id=instance.id)
                             .filter(Q(date__gt=instance.date) | (Q(date=instance.date) & Q(id__gt=instance.id)))
                             .exists())
            if newer_exists:
                return JsonResponse(
                    {"error": "Only the most recent entry in this batch can be deleted. Delete newer entries first."},
                    status=400)
            instance.delete()
            return JsonResponse({"message": "Medicine/Vaccine entry deleted"})
        except MedicineVaccineEntry.DoesNotExist:
            raise Http404("Medicine/Vaccine entry not found")
        except Exception as e:
            return self.handle_exception(e)


@login_required
def medicine_entry_farm_lookup(request):
    """Returns the active batch/age for a farm, for the Add form's
    auto-filled Batch/Age fields as soon as a Farm is picked."""
    farm_id = request.GET.get("farm")
    batch = _resolve_batch(farm_id, request.GET.get("batch"))
    age_days = 0
    placed_on = _placement_date(batch)
    if placed_on:
        age_days = max((timezone.localdate() - placed_on).days, 0)
    from .services.entry_geofence import farm_notice

    return JsonResponse({
        "batch": batch.id if batch else None,
        "batch_name": batch.batch_name if batch else "",
        "batches": _batch_options(farm_id),
        "age_days": age_days,
        "start_date": placed_on.isoformat() if placed_on else None,
        "gps_notice": farm_notice(request.user, farm_id, kind="medicine_entry", channel="web"),
    })


@login_required
def medicine_entry_item_lookup(request):
    """Unit (consumption UOM) for a selected Medicine/Vaccine item, for the
    Add form's auto-filled Unit field."""
    item_id = request.GET.get("item")
    item = Item.objects.filter(id=item_id).first() if item_id else None
    return JsonResponse({"unit": _uom_label(item.consumption_uom) if item else ""})


@login_required
def medicine_entry_stock_lookup(request):
    """Opening stock for a farm+item as of a given date — the closing
    balance of the most recent saved entry before that date (0 if none)."""
    farm_id = request.GET.get("farm")
    item_id = request.GET.get("item")
    entry_date = request.GET.get("date")
    if not farm_id or not item_id or not entry_date:
        return JsonResponse({"stock": "0"})
    d = timezone.datetime.fromisoformat(entry_date).date()
    stock = MedicineVaccineEntry.previous_stock(farm_id, int(item_id), d, None)
    return JsonResponse({"stock": str(stock)})


@login_required
def daily_entry_group_delete(request):
    """Bulk-deletes every Daily Entry / Single Batch Daily Entry row for one
    batch (or, for entries with no active batch, one farm) at once — the
    register's group-level Delete action. Safe to do in one shot regardless
    of the tail-only rule on individual deletes, since wiping the whole
    group at once leaves no later row anywhere still chained to it."""
    if request.method != "DELETE":
        return JsonResponse({"error": "Method not allowed"}, status=405)
    from broiler.services.daily_entry_rules import batch_is_closed, delete_entries

    try:
        batch_id = _row_id(request.GET.get("batch"), "batch")
        farm_id = _row_id(request.GET.get("farm"), "farm")
    except ValidationError as error:
        return JsonResponse({"error": _refusal_text(error)}, status=400)
    if batch_id:
        qs = DailyEntry.objects.filter(batch_id=batch_id)
    elif farm_id:
        qs = DailyEntry.objects.filter(farm_id=farm_id, batch__isnull=True)
    else:
        return JsonResponse({"error": "batch or farm is required"}, status=400)
    count = qs.count()
    if not count:
        return JsonResponse({"error": "No entries found for this batch"}, status=404)
    if _scope_rows(request.user, qs).count() != count:
        return JsonResponse({"error": FARM_REFUSED}, status=403)
    if batch_id and batch_is_closed(BroilerBatch.objects.filter(id=batch_id).first()):
        return JsonResponse(
            {"error": "This batch is closed, so its entries cannot be deleted."}, status=400)
    with transaction.atomic():
        delete_entries(qs)
    return JsonResponse({"message": f"Deleted {count} entries"})


@login_required
def medicine_entry_group_delete(request):
    """Bulk-deletes every Medicine Vaccine Consumption row for one batch (or,
    for entries with no active batch, one farm) at once. See
    daily_entry_group_delete for the rationale."""
    if request.method != "DELETE":
        return JsonResponse({"error": "Method not allowed"}, status=405)
    batch_id = (request.GET.get("batch") or "").strip()
    farm_id = (request.GET.get("farm") or "").strip()
    if batch_id:
        qs = MedicineVaccineEntry.objects.filter(batch_id=batch_id)
    elif farm_id:
        qs = MedicineVaccineEntry.objects.filter(farm_id=farm_id, batch__isnull=True)
    else:
        return JsonResponse({"error": "batch or farm is required"}, status=400)
    count = qs.count()
    if not count:
        return JsonResponse({"error": "No entries found for this batch"}, status=404)
    qs.delete()
    return JsonResponse({"message": f"Deleted {count} entries"})


# ---------------------------------------------------------------------------
# Bird Sale (Broiler > Transactions)
# ---------------------------------------------------------------------------

def _bird_sale_to_dict(row, balance_timeline=None):
    buyer_name = row.customer.name if row.customer_id else (row.farmer.farmer_name if row.farmer_id else "")
    ledger_balance = None
    if balance_timeline is not None and row.customer_id:
        from sales.views import customer_balance_as_of
        bal = customer_balance_as_of(balance_timeline, row.date)
        ledger_balance = (str(bal["debit"]), "Dr") if bal["debit"] else (str(bal["credit"]), "Cr")
    return {
        "id": row.id, "sale_no": row.sale_no, "date": row.date.isoformat(), "doc_no": row.doc_no,
        "sale_type": row.sale_type,
        "customer": row.customer_id, "customer_name": row.customer.name if row.customer_id else "",
        "farmer": row.farmer_id, "farmer_name": row.farmer.farmer_name if row.farmer_id else "",
        "buyer_name": buyer_name,
        "ledger_balance": ledger_balance[0] if ledger_balance else None,
        "ledger_balance_cr_dr": ledger_balance[1] if ledger_balance else None,
        "farm": row.farm_id, "farm_name": row.farm.farm_name,
        "batch": row.batch_id, "batch_name": row.batch.batch_name if row.batch_id else "",
        "birds": row.birds, "net_weight": str(row.net_weight), "avg_weight": str(row.avg_weight),
        "rate": str(row.rate), "round_off": str(row.round_off), "amount": str(row.amount),
        "lifting_supervisor": row.lifting_supervisor_id,
        # One resolved name whichever way it was recorded, so nothing reading
        # this has to know there are two columns behind it.
        "lifting_supervisor_name": (str(row.lifting_supervisor)
                                    if row.lifting_supervisor_id
                                    else row.lifting_supervisor_other),
        "lifting_supervisor_other": row.lifting_supervisor_other,
        "vehicle": row.vehicle, "driver": row.driver, "remarks": row.remarks,
        # Field evidence, captured by the phone. A desk raising the same sale
        # from a slip brought in has none of it, so every one of these is
        # allowed to be empty — the register says which liftings were
        # witnessed and which were typed up afterwards.
        "lift_latitude": row.lift_latitude, "lift_longitude": row.lift_longitude,
        "lift_place": row.lift_place,
        "photos": [
            {"id": p.id, "kind": p.kind, "label": p.get_kind_display(), "url": p.image.url}
            for p in row.photos.all() if p.image
        ],
    }


def _apply_bird_sale(instance, data):
    if data.get("date"):
        instance.date = reject_future_date(timezone.datetime.fromisoformat(data["date"]).date())
    instance.doc_no = data.get("doc_no") or ""
    sale_type = data.get("sale_type") or "customer"
    instance.sale_type = sale_type
    farm_id = data.get("farm") or None
    instance.farm_id = farm_id
    instance.batch = _resolve_batch(farm_id, data.get("batch"))
    if sale_type == "customer":
        instance.customer_id = data.get("customer") or None
        instance.farmer_id = None
    else:
        # A Farmer Sale is always the same farmer who grew these birds on
        # this farm (buying their own birds back) — never a free pick from
        # the whole Farmer list, so it's derived from the farm, not the
        # client payload.
        instance.customer_id = None
        farm = BroilerFarm.objects.filter(id=farm_id).first() if farm_id else None
        instance.farmer_id = farm.farmer_id if farm else None
    instance.birds = int(data.get("birds") or 0)
    instance.net_weight = Decimal(str(data.get("net_weight") or 0))
    instance.rate = Decimal(str(data.get("rate") or 0))
    # round_off and amount are derived in BirdSale.save(); a value sent for
    # either is ignored rather than trusted.
    instance.lifting_supervisor_id = data.get("lifting_supervisor") or None
    # A name typed by hand, kept only when nobody was picked from the list.
    # Letting both stand would leave the row with two answers and the reader
    # guessing which one the register meant.
    instance.lifting_supervisor_other = (
        "" if instance.lifting_supervisor_id
        else (data.get("lifting_supervisor_other") or "").strip()[:100])
    instance.vehicle = data.get("vehicle") or ""
    instance.driver = data.get("driver") or ""
    instance.remarks = data.get("remarks") or ""


@method_decorator(login_required, name="dispatch")
class BirdSaleListTemplateView(View):
    def get(self, request):
        from user.access import user_can

        return render(request, "bird_sale_list.html", {
            **_place_filter_options(request.user),
            "photo_kinds": BirdSalePhoto.KIND_CHOICES,
            # Whether the row's WhatsApp button is shown: sending is the
            # Messaging matrix's right, not the Bird Sale page's.
            "can_whatsapp_send": user_can(request.user, "bird_sale_list", "whatsapp"),
        })


@login_required
def next_transaction_no(request):
    """The number the next bird sale or receipt would be given.

    Shown on the Add page so the number is visible before saving rather than
    only afterwards. It is a preview and nothing more: numbers are minted
    after the row is written, precisely so two people adding at once cannot
    take the same one, and whoever saves second gets the next number instead.
    So this can go stale between being shown and being saved, and the page
    says so rather than presenting it as already assigned.
    """
    from user.access import user_can

    which = (request.GET.get("for") or "").strip()
    on = date_from_query(request.GET.get("date") or "") or None
    # Gated like the page that asks, rather than left open to anyone signed
    # in: the figure is only a counter, but it still says how much business
    # a register has seen this year.
    registers = {
        "sale": ("bird_sale_list", BirdSale._next_sale_no),
        "receipt": ("bird_sale_receipt_list", BirdSaleReceipt._next_receipt_no),
    }
    if which not in registers:
        return JsonResponse({"error": "Unknown register."}, status=400)
    tab, next_no = registers[which]
    if not (user_can(request.user, tab, "add") or user_can(request.user, tab, "view")):
        return JsonResponse({"error": "Not permitted."}, status=403)
    return JsonResponse({"next_no": next_no(on)})


def _challan_prefill(user, raw):
    """What the Bird Sale form is opened with when it is raised from a lifting challan.

    Only a posted challan nobody has invoiced yet, and only one this user may see. Anything
    else opens the form empty rather than half filled from a challan that cannot be used.
    """
    if not str(raw or "").isdigit():
        return None
    from .lifting_api import LiftingChallanSerializer

    challan = _scope_rows(user, LiftingChallan.objects.select_related("farm", "batch")).filter(
        pk=int(raw), status=LiftingChallan.STATUS_POSTED, bird_sale__isnull=True).first()
    if challan is None:
        return None
    return LiftingChallanSerializer(challan).data["invoice_prefill"]


@method_decorator(login_required, name="dispatch")
class BirdSaleFormTemplateView(View):
    def get(self, request, id=None, request_mode: bool = False):
        from hr.models import Employee
        # Several sales edited on one sheet: the register sends their ids and
        # each arrives as its own row, which is the grid the sheet already
        # adds through. Scoped to what this user may see, so a guessed id in
        # the address bar opens nothing they could not open one at a time.
        multi_ids = []
        if id is None:
            raw = (request.GET.get("edit") or "").strip()
            if raw:
                wanted = [int(p) for p in raw.split(",") if p.strip().isdigit()]
                qs = _scope_rows(request.user,
                                 BirdSale.objects.filter(id__in=wanted))
                multi_ids = list(qs.order_by("date", "id")
                                 .values_list("id", flat=True))
        return render(request, "bird_sale_form.html", {
            "instance": BirdSale.objects.filter(id=id).first() if id else None,
            "challan_json": json.dumps(_challan_prefill(request.user, request.GET.get("challan"))
                                       if id is None else None),
            "multi_ids_json": json.dumps(multi_ids),
            "farms": farms_for(request.user, BroilerFarm.objects.order_by("farm_name")),
            "customers": customers_for(request.user, Customer.objects.order_by("name")),
            "farmers": Farmer.objects.order_by("farmer_name"),
            # Lifting supervisor can be any active employee.
            "supervisors": Employee.objects.filter(relieve=False).order_by("full_name"),
            "today": timezone.localdate().isoformat(),
            "request_mode": request_mode,
            # What a photograph may be labelled, for the Add control on the
            # evidence card. Read off the model so the page cannot offer a
            # kind the API would reject.
            "photo_kinds": BirdSalePhoto.KIND_CHOICES,
        })


def _stamp_whatsapp_sent(user, module, rows, dicts, number):
    """Mark each document that has already been messaged, so the register shows
    it beside the Send button. One query for the page, and only for someone who
    may send -- the history of what was messaged is Messaging's to show.
    ``number`` says which document number the messages were logged under."""
    from user.access import may_send_document

    if not may_send_document(user, module):
        return
    from notification.models import WhatsappMessage

    numbers = {number(r) for r in rows} - {""}
    if not numbers:
        return
    delivered = {"sent", "delivered", "read", "mocked"}
    # Per sale: how many messages went out, how many did not, and the state of
    # the latest one that did -- "read" and "delivered" are the same message
    # further along, so they replace "sent" rather than adding to the count.
    tally = {}
    for m in (WhatsappMessage.objects
              .filter(module=module, document_no__in=numbers)
              .order_by("created_at").values("document_no", "status", "created_at")):
        t = tally.setdefault(m["document_no"], {"sent": 0, "failed": 0, "status": "",
                                                "sent_at": "", "last_at": ""})
        at = timezone.localtime(m["created_at"]).strftime("%d-%m-%Y %H:%M")
        t["last_at"] = at
        if m["status"] in delivered:
            t["sent"] += 1
            t["status"] = "sent" if m["status"] == "mocked" else m["status"]
            t["sent_at"] = at
        else:
            t["failed"] += 1
    for r, d in zip(rows, dicts):
        t = tally.get(number(r))
        d["wa_sent_at"] = (t and t["sent_at"]) or None
        d["wa"] = t


def _challan_for_sale(user, row, sale):
    """The posted challan a new sale is being raised from, checked before the sale is saved."""
    raw = row.get("challan")
    if not str(raw or "").isdigit():
        return None
    challan = _scope_rows(user, LiftingChallan.objects.all()).filter(pk=int(raw)).first()
    if challan is None:
        raise ValidationError("That lifting challan could not be found.")
    if challan.status != LiftingChallan.STATUS_POSTED:
        raise ValidationError("Only a posted lifting challan can be invoiced.")
    if challan.bird_sale_id:
        raise ValidationError("This challan already has a Bird Sale (%s)." % challan.bird_sale)
    if sale.farm_id != challan.farm_id or sale.batch_id != challan.batch_id:
        raise ValidationError("The Bird Sale must be for the challan's own farm and batch.")
    return challan


@method_decorator(login_required, name="dispatch")
class BirdSaleAPI(BaseAPIView):
    def get(self, request, id: Optional[int] = None) -> JsonResponse:
        try:
            if id:
                row = _scope_rows(request.user, BirdSale.objects.select_related(
                    "customer", "farmer", "farm", "batch", "lifting_supervisor")
                    .prefetch_related("photos")).get(id=id)
                return JsonResponse(_bird_sale_to_dict(row))

            # Evidence photos are rendered per row, so they are fetched with the
            # page rather than one query per sale.
            qs = _scope_rows(request.user, BirdSale.objects.select_related(
                "customer", "farmer", "farm", "batch", "lifting_supervisor")
                .prefetch_related("photos"))
            qs = _apply_place_filters(request, qs, branch="farm__branch")
            from_date = (request.GET.get("from_date") or "").strip()
            to_date = (request.GET.get("to_date") or "").strip()
            if from_date:
                qs = qs.filter(date__gte=date_from_query(from_date))
            if to_date:
                qs = qs.filter(date__lte=date_from_query(to_date))
            rows = list(qs.order_by("-date", "-id"))

            from sales.views import customer_balance_timelines
            timelines = customer_balance_timelines(
                {r.customer_id for r in rows if r.customer_id})
            out = [_bird_sale_to_dict(r, timelines.get(r.customer_id)) for r in rows]
            _stamp_whatsapp_sent(request.user, "bird_sale", rows, out,
                                 lambda r: r.sale_no or r.doc_no or "")
            return JsonResponse(out, safe=False)
        except BirdSale.DoesNotExist:
            raise Http404("Bird sale not found")
        except Exception as e:
            return self.handle_exception(e)

    @transaction.atomic
    def post(self, request) -> JsonResponse:
        try:
            data = json.loads(request.body or "{}")
            rows = data.get("rows") or []
            if not rows:
                return JsonResponse({"error": "Add at least one sale row"}, status=400)
            created = []
            for row in rows:
                if not row.get("farm"):
                    continue
                instance = BirdSale(entry_by=request.user)
                _apply_bird_sale(instance, row)
                instance.full_clean(exclude=["sale_no", "batch"])
                challan = _challan_for_sale(request.user, row, instance)
                instance.save()
                if challan is not None:
                    from .services import lifting as lifting_svc

                    lifting_svc.link_bird_sale(challan, instance, request.user)
                created.append(instance.id)
            if not created:
                return JsonResponse({"error": "Add at least one sale row with a Farm selected"}, status=400)
            return JsonResponse({"message": "Bird sale(s) created", "ids": created}, status=201)
        except Exception as e:
            return self.handle_exception(e)

    @transaction.atomic
    def put(self, request, id: int) -> JsonResponse:
        try:
            instance = BirdSale.objects.get(id=id)
            data = json.loads(request.body or "{}")
            _apply_bird_sale(instance, data)
            instance.full_clean(exclude=["sale_no", "batch"])
            instance.save()
            return JsonResponse({"message": "Bird sale updated"})
        except BirdSale.DoesNotExist:
            raise Http404("Bird sale not found")
        except Exception as e:
            return self.handle_exception(e)

    def delete(self, request, id: int) -> JsonResponse:
        try:
            instance = BirdSale.objects.get(id=id)
            instance.delete()
            return JsonResponse({"message": "Bird sale deleted"})
        except BirdSale.DoesNotExist:
            raise Http404("Bird sale not found")
        except Exception as e:
            return self.handle_exception(e)

    def _save(self, data, sale_id=None):
        """Same field application as put(), but dict-in rather than
        request-in — what an approved change request replays."""
        instance = get_object_or_404(BirdSale, id=sale_id) if sale_id else BirdSale()
        _apply_bird_sale(instance, data)
        instance.full_clean(exclude=["sale_no", "batch"])
        instance.save()
        return instance


@login_required
def bird_sale_farm_lookup(request):
    """Returns the active batch and owning farmer for a farm, for the Add
    form's auto-filled Batch field and Farmer Sale buyer (always the same
    farmer who grew the birds on this farm) as soon as a Farm is picked."""
    farm_id = request.GET.get("farm")
    batch = _resolve_batch(farm_id, request.GET.get("batch"))
    farm = BroilerFarm.objects.filter(id=farm_id).select_related("farmer").first() if farm_id else None
    return JsonResponse({
        "batch": batch.id if batch else None,
        "batch_name": batch.batch_name if batch else "",
        # Every open batch, so the form can fill the box in when there is one
        # and ask when there is more — a sale filed against the wrong flock
        # takes birds off it, which the stock and the settlement both carry.
        "batches": _batch_options(farm_id),
        "farmer": farm.farmer_id if farm else None,
        "farmer_name": farm.farmer.farmer_name if farm and farm.farmer_id else "",
    })


@login_required
def bird_sale_photos(request, id):
    """List (GET) / upload (POST) / delete (DELETE ?photo=<id>) evidence
    photos on a Bird Sale from the web — the same BirdSalePhoto set the
    field app fills, for a lifting whose slip reaches the office before the
    app does. Same per-kind cap the mobile upload enforces, so the two
    paths can't jointly exceed it."""
    from user.access import user_can

    sale = get_object_or_404(_scope_rows(request.user, BirdSale.objects.all()), id=id)

    if request.method == "GET":
        return JsonResponse([{
            "id": p.id, "url": p.image.url, "kind": p.kind,
            "label": p.get_kind_display(),
        } for p in sale.photos.all()], safe=False)

    if request.method == "POST":
        if not user_can(request.user, "bird_sale_list", "add"):
            return JsonResponse({"error": "Not permitted."}, status=403)
        kind = request.POST.get("kind") or BirdSalePhoto.KIND_OTHER
        if kind not in dict(BirdSalePhoto.KIND_CHOICES):
            return JsonResponse({"error": "Invalid photo type."}, status=400)
        uploads = request.FILES.getlist("photos")
        if not uploads:
            return JsonResponse({"error": "Choose at least one photo."}, status=400)
        existing = sale.photos.filter(kind=kind).count()
        if existing + len(uploads) > BirdSalePhoto.MAX_PER_KIND:
            return JsonResponse({
                "error": f"This sale already has {existing} {dict(BirdSalePhoto.KIND_CHOICES)[kind]} "
                         f"photo(s) — {BirdSalePhoto.MAX_PER_KIND} is the limit.",
            }, status=400)
        created = [BirdSalePhoto.objects.create(sale=sale, kind=kind, image=upload)
                   for upload in uploads]
        return JsonResponse({"message": "%d photo(s) uploaded." % len(created)}, status=201)

    if request.method == "DELETE":
        if not user_can(request.user, "bird_sale_list", "edit"):
            return JsonResponse({"error": "Not permitted."}, status=403)
        photo_id = request.GET.get("photo")
        photo = get_object_or_404(sale.photos, id=photo_id)
        photo.image.delete(save=False)
        photo.delete()
        return JsonResponse({"message": "Photo deleted."})

    return JsonResponse({"error": "Unsupported method."}, status=405)


# ---------------------------------------------------------------------------
# Bird Sale Receipt (Broiler > Transactions)
# ---------------------------------------------------------------------------

def _bird_sale_receipt_to_dict(row, balance_timeline=None):
    buyer_name = row.customer.name if row.customer_id else (row.farmer.farmer_name if row.farmer_id else "")
    ledger_balance = None
    if balance_timeline is not None and row.customer_id:
        from sales.views import customer_balance_as_of
        bal = customer_balance_as_of(balance_timeline, row.date)
        ledger_balance = (str(bal["debit"]), "Dr") if bal["debit"] else (str(bal["credit"]), "Cr")
    return {
        "id": row.id, "receipt_no": row.receipt_no, "date": row.date.isoformat(),
        "location": row.location_id, "location_name": row.location.name,
        "sale_type": row.sale_type,
        "customer": row.customer_id, "customer_name": row.customer.name if row.customer_id else "",
        "farmer": row.farmer_id, "farmer_name": row.farmer.farmer_name if row.farmer_id else "",
        "buyer_name": buyer_name,
        "ledger_balance": ledger_balance[0] if ledger_balance else None,
        "ledger_balance_cr_dr": ledger_balance[1] if ledger_balance else None,
        "mode": row.mode,
        "receipt_account": row.receipt_account_id,
        "receipt_account_name": (f"{row.receipt_account.code} - {row.receipt_account.description}"
                                 if row.receipt_account_id else ""),
        "amount": str(row.amount), "reference_no": row.reference_no, "remarks": row.remarks,
        "attachments": [{"id": a.id, "url": a.file.url,
                        "name": a.file.name.rsplit("/", 1)[-1], "caption": a.caption}
                       for a in row.attachments.all()],
    }


def _apply_bird_sale_receipt(instance, data):
    if data.get("date"):
        instance.date = reject_future_date(timezone.datetime.fromisoformat(data["date"]).date())
    instance.location_id = data.get("location") or None
    sale_type = data.get("sale_type") or "customer"
    instance.sale_type = sale_type
    if sale_type == "customer":
        instance.customer_id = data.get("customer") or None
        instance.farmer_id = None
    else:
        instance.customer_id = None
        instance.farmer_id = data.get("farmer") or None
    instance.mode = data.get("mode") or "Cash"
    instance.receipt_account_id = data.get("receipt_account") or None
    instance.amount = Decimal(str(data.get("amount") or 0))
    instance.reference_no = data.get("reference_no") or ""
    instance.remarks = data.get("remarks") or ""


@method_decorator(login_required, name="dispatch")
class BirdSaleReceiptListTemplateView(View):
    def get(self, request):
        from user.access import user_can

        return render(request, "bird_sale_receipt_list.html", {
            **_place_filter_options(request.user, branches=False, warehouses=True),
            # Sending is the Messaging matrix's right, not this page's.
            "can_whatsapp_send": user_can(request.user, "bird_sale_receipt_list", "whatsapp"),
        })


@method_decorator(login_required, name="dispatch")
class BirdSaleReceiptFormTemplateView(View):
    def get(self, request, id=None, request_mode: bool = False):
        from account.services.bank_cash import bank_cash_accounts, active_payment_modes, payment_mode_map
        import json as _json
        # Several receipts edited on one sheet; see BirdSaleFormTemplateView.
        multi_ids = []
        if id is None:
            raw = (request.GET.get("edit") or "").strip()
            if raw:
                wanted = [int(p) for p in raw.split(",") if p.strip().isdigit()]
                qs = scope_multi(request.user,
                                 BirdSaleReceipt.objects.filter(id__in=wanted),
                                 sectors="location_id")
                multi_ids = list(qs.order_by("date", "id")
                                 .values_list("id", flat=True))
        return render(request, "bird_sale_receipt_form.html", {
            "instance": BirdSaleReceipt.objects.filter(id=id).first() if id else None,
            "multi_ids_json": json.dumps(multi_ids),
            "locations": warehouse_choices(
                request.user,
                BirdSaleReceipt.objects.filter(id=id).first() if id else None),
            "customers": customers_for(request.user, Customer.objects.order_by("name")),
            "farmers": Farmer.objects.order_by("farmer_name"),
            "accounts": bank_cash_accounts(),   # receipt into a Bank/Cash master account
            "payment_modes": active_payment_modes("receipt"),
            "payment_mode_map_json": _json.dumps(payment_mode_map("receipt")),
            "today": timezone.localdate().isoformat(),
            "request_mode": request_mode,
        })


@method_decorator(login_required, name="dispatch")
class BirdSaleReceiptAPI(BaseAPIView):
    def get(self, request, id: Optional[int] = None) -> JsonResponse:
        try:
            if id:
                row = BirdSaleReceipt.objects.select_related(
                    "customer", "farmer", "location", "receipt_account").get(id=id)
                return JsonResponse(_bird_sale_receipt_to_dict(row))

            qs = (BirdSaleReceipt.objects
                  .select_related("customer", "farmer", "location", "receipt_account")
                  .prefetch_related("attachments"))
            qs = records_in_reach(request.user, qs)
            qs = _apply_place_filters(request, qs, warehouse="location")
            from_date = (request.GET.get("from_date") or "").strip()
            to_date = (request.GET.get("to_date") or "").strip()
            if from_date:
                qs = qs.filter(date__gte=date_from_query(from_date))
            if to_date:
                qs = qs.filter(date__lte=date_from_query(to_date))
            rows = list(qs.order_by("-date", "-id"))

            from sales.views import customer_balance_timelines
            timelines = customer_balance_timelines(
                {r.customer_id for r in rows if r.customer_id})
            out = [_bird_sale_receipt_to_dict(r, timelines.get(r.customer_id)) for r in rows]
            _stamp_whatsapp_sent(request.user, "bird_receipt", rows, out,
                                 lambda r: r.receipt_no or "")
            return JsonResponse(out, safe=False)
        except BirdSaleReceipt.DoesNotExist:
            raise Http404("Receipt not found")
        except Exception as e:
            return self.handle_exception(e)

    @transaction.atomic
    def post(self, request) -> JsonResponse:
        try:
            data = json.loads(request.body or "{}")
            rows = data.get("rows") or []
            if not rows:
                return JsonResponse({"error": "Add at least one receipt row"}, status=400)
            created = []
            for row in rows:
                if not row.get("location"):
                    continue
                instance = BirdSaleReceipt(entry_by=request.user)
                _apply_bird_sale_receipt(instance, row)
                instance.full_clean(exclude=["receipt_no"])
                instance.save()
                created.append(instance.id)
            if not created:
                return JsonResponse({"error": "Add at least one receipt row with a Location selected"}, status=400)
            return JsonResponse({"message": "Receipt(s) created", "ids": created}, status=201)
        except Exception as e:
            return self.handle_exception(e)

    @transaction.atomic
    def put(self, request, id: int) -> JsonResponse:
        try:
            instance = BirdSaleReceipt.objects.get(id=id)
            data = json.loads(request.body or "{}")
            _apply_bird_sale_receipt(instance, data)
            instance.full_clean(exclude=["receipt_no"])
            instance.save()
            return JsonResponse({"message": "Receipt updated"})
        except BirdSaleReceipt.DoesNotExist:
            raise Http404("Receipt not found")
        except Exception as e:
            return self.handle_exception(e)

    def delete(self, request, id: int) -> JsonResponse:
        try:
            instance = BirdSaleReceipt.objects.get(id=id)
            instance.delete()
            return JsonResponse({"message": "Receipt deleted"})
        except BirdSaleReceipt.DoesNotExist:
            raise Http404("Receipt not found")
        except Exception as e:
            return self.handle_exception(e)

    def _save(self, data, receipt_id=None):
        instance = get_object_or_404(BirdSaleReceipt, id=receipt_id) if receipt_id else BirdSaleReceipt()
        _apply_bird_sale_receipt(instance, data)
        instance.full_clean(exclude=["receipt_no"])
        instance.save()
        return instance


@login_required
def bird_sale_receipt_balance_lookup(request):
    """Outstanding balance for a Customer/Farmer at a cost centre (rolled up
    across every Farm sharing that Location's Branch), for the Add form's
    auto-filled Balance field as soon as Location and Customer/Farmer are
    picked."""
    location_id = request.GET.get("location")
    sale_type = request.GET.get("sale_type") or "customer"
    customer_id = request.GET.get("customer")
    farmer_id = request.GET.get("farmer")
    exclude_id = request.GET.get("exclude_id")
    if sale_type == "customer":
        # Customer receipts show the full customer ledger balance (all modules),
        # matching the Customer Ledger; farmer receipts keep the farm/branch
        # cost-centre balance since farmers aren't customers.
        from sales.views import _customer_current_balance
        balance = _customer_current_balance(customer_id, exclude_bird_receipt_id=exclude_id)
    else:
        balance = BirdSaleReceipt.balance_due(location_id, sale_type, customer_id, farmer_id, exclude_id=exclude_id)
    return JsonResponse({"balance": str(balance)})


@login_required
def bird_sale_receipt_attachments(request, id):
    """List (GET) / upload (POST) / delete (DELETE ?attachment=<id>) payment
    proof filed against a Bird Sale Receipt — a bank slip, a UPI screenshot,
    a signed counterfoil. Image or PDF, several per receipt."""
    from user.access import user_can

    receipt = get_object_or_404(BirdSaleReceipt, id=id)

    if request.method == "GET":
        return JsonResponse([{
            "id": a.id, "url": a.file.url, "name": a.file.name.rsplit("/", 1)[-1],
            "caption": a.caption,
            "uploaded_by": a.uploaded_by.username if a.uploaded_by_id else "",
            "uploaded_at": timezone.localtime(a.uploaded_at).strftime("%d-%b-%Y %H:%M"),
        } for a in receipt.attachments.select_related("uploaded_by")], safe=False)

    if request.method == "POST":
        if not user_can(request.user, "bird_sale_receipt_list", "add"):
            return JsonResponse({"error": "Not permitted."}, status=403)
        uploads = request.FILES.getlist("files")
        if not uploads:
            return JsonResponse({"error": "Choose at least one file."}, status=400)
        caption = (request.POST.get("caption") or "").strip()
        created = [BirdSaleReceiptAttachment.objects.create(
            receipt=receipt, file=upload, caption=caption, uploaded_by=request.user)
            for upload in uploads]
        return JsonResponse({"message": "%d file(s) uploaded." % len(created)}, status=201)

    if request.method == "DELETE":
        if not user_can(request.user, "bird_sale_receipt_list", "edit"):
            return JsonResponse({"error": "Not permitted."}, status=403)
        attachment_id = request.GET.get("attachment")
        attachment = get_object_or_404(receipt.attachments, id=attachment_id)
        attachment.file.delete(save=False)
        attachment.delete()
        return JsonResponse({"message": "Attachment deleted."})

    return JsonResponse({"error": "Unsupported method."}, status=405)


@login_required
@require_POST
def production_pl_entry_save(request, batch_id):
    """Store one hand-entered head against a batch, from the P&L page.

    Blanking a field deletes the row rather than storing zero. Zero is a
    figure — "the flock used no electricity" — and blank means nobody has said
    yet; the report shows them differently, so they have to be stored
    differently.
    """
    from decimal import Decimal, InvalidOperation

    from .models import BatchOtherEntry

    batch = get_object_or_404(
        scope_multi(request.user, BroilerBatch.objects.all(),
                    farms="broiler_farm_id", branches="broiler_farm__branch_id"),
        pk=batch_id)

    kind = (request.POST.get("kind") or "").strip()
    head = (request.POST.get("head") or "").strip()
    raw = (request.POST.get("amount") or "").strip()
    if kind not in ("cost", "revenue") or not head:
        return JsonResponse({"ok": False, "message": "Unknown head."}, status=400)

    if raw == "":
        BatchOtherEntry.objects.filter(batch=batch, kind=kind, head=head).delete()
        return JsonResponse({"ok": True, "amount": None})

    try:
        amount = Decimal(raw)
    except (InvalidOperation, ValueError):
        return JsonResponse({"ok": False, "message": "Enter a number."}, status=400)

    BatchOtherEntry.objects.update_or_create(
        batch=batch, kind=kind, head=head,
        defaults={"amount": amount, "entered_by": request.user})
    return JsonResponse({"ok": True, "amount": str(amount)})


def _production_pl_row(batch):
    """One flock's bottom line, for the fleet-wide list.

    Built from the same assembled report and the same P&L service the detail
    page uses, so a farm's profit cannot read one way in the list and another
    when opened. That costs a report build per flock — the price Live Flock
    Summary already pays for the same reason.
    """
    from .services.production_pl import build_production_pl

    report = _build_batch_report(batch)
    pl = build_production_pl(report, batch)
    costing = report.get("batch_costing") or {}
    farm = batch.broiler_farm
    # The statement's own five cost blocks, as columns. Keyed off the titles
    # the service names them with, so a block renamed there stops appearing
    # rather than silently reporting somebody else's money.
    block = {b["title"]: b["total"] for b in pl["cost_blocks"]}
    # Live Bird Sales is the only revenue with transactions behind it; the rest
    # is whatever was typed against the batch by hand.
    bird_sales = next((_num(r["amount"]) for r in pl["revenue_lines"]
                       if r.get("tracked")), Decimal("0"))
    return {
        "batch": batch, "farm": farm,
        "branch": farm.branch.branch_name if farm.branch_id else "",
        "supervisor": farm.supervisor.name if farm.supervisor_id else "",
        "is_live": batch.end_date is None and not batch.is_closed,
        "placed": _num(costing.get("chicks_placed")),
        "sold_birds": _num(costing.get("sold_birds")),
        "sold_weight": _num(costing.get("sold_weight")),
        "bird_sales": bird_sales,
        "other_revenue": _num(pl["total_revenue"]) - bird_sales,
        "revenue": pl["total_revenue"],
        "chick_cost": block.get("Chick Cost"),
        "feed_cost": block.get("Feed Cost"),
        "medicine_cost": block.get("Medicine & Health Cost"),
        # These two are hand-entered heads. None means nobody has filled any of
        # them in — which is not the same as nil, and the column says so.
        "growing_cost": block.get("Growing Expenses"),
        "admin_cost": block.get("Administrative Cost"),
        "cost": pl["total_cost"],
        "profit": pl["gross_profit"],
        # The service divides to zero rather than to None, which on a flock
        # that has sold nothing yet prints "0.00%" beside a loss of ₹81,240 —
        # a ratio nobody can compute, shown as if it were nil. Withheld here.
        "profit_pct": (pl["profit_pct"] if _num(pl["total_revenue"]) else None),
        "per_bird": (pl["profit_per_bird_placed"]
                     if _num(costing.get("chicks_placed")) else None),
        "per_kg": (pl["profit_per_kg"]
                   if _num(costing.get("sold_weight")) else None),
        "fcr": costing.get("fcr"),
        "mort_pct": costing.get("total_mort_pct"),
        # A flock whose feed has no purchase behind it shows a cost lower than
        # it really was, and therefore a profit higher. Said on the row, because
        # in a list the reader cannot see the block that names the items.
        "unpriced": len(pl["unpriced_items"]),
    }


@login_required
def production_pl_report(request):
    """Broiler > Reports > Production Profit & Loss — every flock's result.

    The Growing Charge Statement answers what the farmer is owed, against the
    rates in the Growing Charge Master. This answers what the flock made or
    lost for the company, and for that only money actually spent counts — so
    every cost is priced from purchases (see services/purchase_cost.py).

    Batch-scoped like the Batch History Report, and off the same assembled
    report, so the two pages cannot disagree about one flock's placements,
    feed or sales.
    """
    from account.models import CompanyProfile

    from .services.production_pl import build_production_pl

    batch_id = (request.GET.get("batch") or "").strip()
    branch_id = (request.GET.get("branch") or "").strip()
    supervisor_id = (request.GET.get("supervisor") or "").strip()
    farm_id = (request.GET.get("farm") or "").strip()
    status = (request.GET.get("status") or "live").strip().lower()

    batch = (scope_multi(request.user,
                         BroilerBatch.objects
                         .select_related("broiler_farm__branch",
                                         "broiler_farm__supervisor",
                                         "broiler_farm__farmer"),
                         farms="broiler_farm_id",
                         branches="broiler_farm__branch_id")
             .filter(id=batch_id).first()) if batch_id else None

    report = _build_batch_report(batch) if batch else None

    # No batch chosen is the fleet view, not an empty page: the question this
    # report is usually opened with is which farms are making money, and that
    # cannot be answered one flock at a time.
    overview, totals = [], None
    if not batch:
        flocks = scope_multi(request.user,
                             BroilerBatch.objects
                             .select_related("broiler_farm__branch",
                                             "broiler_farm__supervisor",
                                             "broiler_farm__farmer"),
                             farms="broiler_farm_id",
                             branches="broiler_farm__branch_id")
        if status == "closed":
            flocks = flocks.filter(Q(end_date__isnull=False) | Q(is_closed=True))
        elif status != "all":
            flocks = flocks.filter(end_date__isnull=True, is_closed=False)
        if branch_id.isdigit():
            flocks = flocks.filter(broiler_farm__branch_id=branch_id)
        if supervisor_id.isdigit():
            flocks = flocks.filter(broiler_farm__supervisor_id=supervisor_id)
        if farm_id.isdigit():
            flocks = flocks.filter(broiler_farm_id=farm_id)
        overview = [_production_pl_row(b) for b in
                    flocks.order_by("broiler_farm__farm_name", "batch_name")]
        # Worst first: a list read top-down should start with the flock that
        # needs an explanation.
        overview.sort(key=lambda r: r["profit"])
        z = Decimal("0")
        t_rev = sum((r["revenue"] for r in overview), z)
        t_cost = sum((r["cost"] for r in overview), z)
        t_weight = sum((r["sold_weight"] for r in overview), z)
        t_placed = sum((r["placed"] for r in overview), z)
        def col(key):
            """Sum a column, skipping the flocks that have nothing under it.
            None across the board stays None — an untouched hand-entered head
            reads as "nobody has said", not as nil."""
            vals = [r[key] for r in overview if r[key] is not None]
            return sum(vals, z) if vals else None

        totals = {
            "flocks": len(overview),
            "bird_sales": col("bird_sales"),
            "other_revenue": col("other_revenue"),
            "chick_cost": col("chick_cost"),
            "feed_cost": col("feed_cost"),
            "medicine_cost": col("medicine_cost"),
            "growing_cost": col("growing_cost"),
            "admin_cost": col("admin_cost"),
            "placed": t_placed,
            "sold_birds": sum((r["sold_birds"] for r in overview), z),
            "sold_weight": t_weight,
            "revenue": t_rev, "cost": t_cost, "profit": t_rev - t_cost,
            # Recomputed from the totals, never averaged from the rows: a mean
            # of per-kg figures weights a 200 kg flock like a 12,000 kg one.
            "per_kg": _div(t_rev - t_cost, t_weight) if t_weight else None,
            "per_bird": _div(t_rev - t_cost, t_placed) if t_placed else None,
            "profit_pct": _div((t_rev - t_cost) * 100, t_rev) if t_rev else None,
            "losing": sum(1 for r in overview if r["profit"] < 0),
            "unpriced": sum(1 for r in overview if r["unpriced"]),
        }

    return render(request, "production_pl_report.html", {
        "farms": farms_for(request.user, BroilerFarm.objects.order_by("farm_name")),
        "batches": scope_multi(request.user,
                               BroilerBatch.objects.select_related("broiler_farm")
                               .order_by("-start_date", "-id"),
                               farms="broiler_farm_id",
                               branches="broiler_farm__branch_id"),
        "batch": batch,
        "batch_requested": bool(batch_id),
        "overview": overview, "overview_totals": totals,
        "branches": branches_for(request.user, Branch.objects.order_by("branch_name")),
        "supervisors": supervisors_for(request.user, Supervisor.objects.order_by("name")),
        "branch_id": branch_id, "supervisor_id": supervisor_id,
        "farm_id": farm_id, "status": status,
        "report": report,
        "pl": build_production_pl(report, batch) if report else None,
        "company": CompanyProfile.get_solo(),
        # The boxes that type in other costs and revenues need Edit on this report.
        "can_enter": _may_enter_pl_figures(request.user),
    })


def _may_enter_pl_figures(user):
    from user.access import user_can

    return user_can(user, "production_pl_report", "edit")


def _std_fcr(batch, costing):
    """What the breed standard says this flock's FCR ought to be by now.

    Cumulative standard feed over standard body weight at the flock's age —
    the same curve the feed schedule and Live Flock Summary read, so "vs
    standard" means one thing across the reports. None when the breed has no
    curve, rather than a ratio invented from nothing.
    """
    if not batch.breed_id:
        return None
    curve = [(r["age"], r["cum_feed"] or Decimal("0"), r["body_weight"], r["feed_intake"])
             for r in BreedStandard.objects
             .filter(breed_id=batch.breed_id, is_active=True).order_by("age")
             .values("age", "cum_feed", "body_weight", "feed_intake")]
    if not curve:
        return None
    age = costing.get("mean_age") or costing.get("age_days")
    if age is None:
        return None
    row, found = None, None
    for row in curve:
        if row[0] > int(age):
            break
        found = row
    found = found or curve[0]
    cum_feed, body_weight = _num(found[1]), _num(found[2])
    if not body_weight:
        return None
    # Body weight is grams on the curve, cumulative feed kilos.
    return (cum_feed / (body_weight / Decimal("1000"))).quantize(Decimal("0.01"))


def _cost_detail(pl, growing_cost, gc_source, admin_cost, admin_source, admin_heads,
                 scheme_rates=None, placed=None, feed_kg=None):
    """The statement's blocks, with the two this report sources itself.

    The P&L only ever knew hand-typed figures for growing and admin, so its
    blocks read "not entered" for both however much a settlement or a scheme
    had to say. The drawer showed that while the table beside it showed a
    figure, which is the kind of disagreement a report cannot afford.
    """
    out = []
    for b in pl["cost_blocks"]:
        lines = [ln for ln in b["lines"]
                 if ln.get("amount") is not None or ln.get("quantity")]
        total = b["total"]
        if b["title"] == "Growing Expenses" and gc_source == "settlement":
            total = growing_cost
            lines = [{"label": "Growing Charge settlement", "amount": growing_cost,
                      "quantity": None, "rate": None}]
        elif b["title"] == "Chick Cost" and scheme_rates:
            total = (scheme_rates["chick"] * _num(placed)).quantize(Decimal("0.01"))
            lines = [{"label": "Day Old Chicks at scheme rate",
                      "quantity": placed, "rate": scheme_rates["chick"],
                      "amount": total}]
        elif b["title"] == "Feed Cost" and scheme_rates:
            # One line, not the per-item breakdown: the scheme names a single
            # feed rate, so splitting it by item would invent rates it does
            # not set.
            total = (scheme_rates["feed"] * _num(feed_kg)).quantize(Decimal("0.01"))
            lines = [{"label": "Feed at scheme rate", "quantity": feed_kg,
                      "rate": scheme_rates["feed"], "amount": total}]
        elif b["title"] == "Administrative Cost" and admin_source == "schema":
            total = admin_cost
            lines = [{"label": head, "amount": amount, "quantity": None, "rate": None}
                     for head, amount in sorted(admin_heads.items())]
        out.append({"title": b["title"], "total": total, "lines": lines})
    return out


def _cost_components(pl, growing_cost, gc_source, admin_cost, admin_source, admin_heads):
    """The component split, with the same two sourced rather than typed."""
    from .services.production_cost import cost_rows_from_pl

    rows = [(head, amount) for head, amount in cost_rows_from_pl(pl)]
    if gc_source == "settlement" and growing_cost:
        rows.append(("Growing Charges", _num(growing_cost)))
    if admin_source == "schema":
        rows.extend(sorted(admin_heads.items()))
    return rows


def _lines_with_branches(user):
    """``[(line, "1,3"), ...]`` — every line the user can see, with the ids of
    the branches it runs in, so the filter bar can narrow lines by branch."""
    pairs = {}
    for line, branch_id in (farms_for(user, BroilerFarm.objects.exclude(line=""))
                            .order_by("line")
                            .values_list("line", "branch_id")):
        pairs.setdefault(line, set()).add(branch_id)
    return [(line, ",".join(str(b) for b in sorted(ids) if b))
            for line, ids in sorted(pairs.items())]


def _production_cost_row(batch, fetch_type="management"):
    """One flock's cost, for the Production Cost Report.

    Built on the same assembled report and the same P&L service as the
    Profit & Loss page, so a flock's feed cost is one figure across the ERP.
    The standard side is this report's own: consumption re-costed at the item
    master's standard rate, which is the only standard the system holds.
    """
    from .services.production_pl import build_production_pl, _consumption_rows
    from .services.production_cost import (admin_cost_for, chick_rate_basis,
                                           cost_rows_from_pl, growing_charge_for,
                                           scheme_rates_for,
                                           standard_consumption_cost)

    # On the management basis this reprices chick, feed and medicine rows in
    # place through the valuation engine, at each source warehouse's own cost
    # ledger. Without the argument both views got the Item Price Master rate a
    # transfer happened to be recorded at, so "Management" showed the same
    # figures as "Farmer" and chicks read 35.00 against a 41.18 purchase.
    report = _build_batch_report(batch, fetch_type=fetch_type)
    # On the management basis, feed and medicine are priced at what this batch
    # actually paid for them — the transfer rows the line above has already
    # repriced through the valuation engine — rather than at a company-wide
    # purchase average. The average also silently drops any item with no
    # purchase behind it: Finisher Feed has none, so a flock that ate three
    # tonnes of it was costed as though it ate none.
    rate_override = None
    if fetch_type != "farmer":
        rate_override = {**_item_rate_map(report.get("feed_transfer_in") or []),
                         **_item_rate_map(report.get("medicine_transfer_in") or [])}
    pl = build_production_pl(report, batch, rates_override=rate_override)
    costing = report.get("batch_costing") or {}
    farm = batch.broiler_farm

    # The day the chicks went in. Through _placement_date rather than read off
    # the batch, for the reason that helper exists: a flock created from a
    # chicks placement can carry no start date at all, and both the Growing
    # Charge scheme match and the age below hang off this one value.
    placed_on = costing.get("placement_date") or _placement_date(batch)

    consumption, _ids = _consumption_rows(report)
    std_consumed, no_standard = standard_consumption_cost(consumption)
    # Feed on its own as well as the whole, so the performance table can set
    # feed against feed rather than only totals against totals.
    std_feed_cost, _ = standard_consumption_cost(
        [r for r in consumption if r.get("kind") == "feed"])
    # Chicks are bought as a placement, not consumed out of a store, so there
    # is no item-master rate for them. What was actually paid stands as the
    # standard: otherwise every flock shows a variance the size of its chicks.
    chick_cost = next((_num(b["total"]) for b in pl["cost_blocks"]
                       if b["title"] == "Chick Cost"), Decimal("0"))
    entered = _num(pl["entered_cost"])
    std_cost = (std_consumed + chick_cost + entered).quantize(Decimal("0.01"))

    # Every block on its own column, not "Feed and Other": the five are what
    # the money was spent on, and they have to add up to the total rather than
    # leave a remainder nobody can account for.
    block = {b["title"]: b["total"] for b in pl["cost_blocks"]}
    feed_cost = _num(block.get("Feed Cost"))
    medicine_cost = _num(block.get("Medicine & Health Cost"))
    growing_cost = block.get("Growing Expenses")
    admin_cost = block.get("Administrative Cost")

    # Growing charges come from the flock's GC settlement, where the rate, the
    # incentives and the deductions have already been worked out. A figure
    # typed against the batch still wins — somebody entering a real number
    # knows more than a settlement that may not be final.
    #
    # Nought is not a figure typed, it is an empty box saved. The Batch's Other
    # Entries carry a row per head whether or not anybody filled it in, so one
    # "Supervisor Salary 0.00" made the whole block "entered" and hid a real
    # settlement behind it — which is how a flock with a settled growing charge
    # showed nothing at all.
    gc_source = "entered"
    if not growing_cost:
        settled = growing_charge_for(batch)
        if settled is not None:
            growing_cost, gc_source = settled, "settlement"
        else:
            # No settlement and nothing really typed: the column says "not
            # settled" rather than a nought that reads as a flock costing
            # nothing to grow.
            growing_cost, gc_source = None, "unsettled"

    # Administrative overhead from the flock's Growing Charge Scheme, per bird
    # placed, unless somebody has typed it against this batch.
    # Same rule as the growing charge above: a zero in an admin head is a box
    # nobody filled in, not a flock that carries no overhead, and letting it
    # stand meant the scheme's rupees per bird never reached the report.
    admin_source = "entered"
    admin_heads = {}
    if not admin_cost:
        admin_heads = admin_cost_for(batch, _num(costing.get("chicks_placed")),
                                     fetch_type, placed_on)
        if admin_heads:
            admin_cost = sum(admin_heads.values(), Decimal("0")).quantize(Decimal("0.01"))
            admin_source = "schema"
        else:
            admin_cost, admin_source = None, "no scheme"
    feed_kg = sum((_num(r["quantity"]) for r in consumption
                   if r.get("kind") == "feed"), Decimal("0"))

    # The P&L knows nothing about either source, so the total is rebuilt here
    # rather than taken from it.
    total_cost = (_num(pl["total_cost"])
                  + (_num(growing_cost) if gc_source == "settlement" else Decimal("0"))
                  + (_num(admin_cost) if admin_source == "schema" else Decimal("0")))
    placed = _num(costing.get("chicks_placed"))
    mortality = _num(costing.get("mortality")) + _num(costing.get("culls"))
    live_birds = max(placed - mortality - _num(costing.get("sold_birds")), Decimal("0"))

    # The programme's own allowance per feed type, to set beside what was
    # actually eaten. Same source the Feed Scheduling report reads, so the two
    # pages cannot disagree about what a phase allows.
    std_feed_kg = {}
    masters = list(FeedPhaseMaster.objects.filter(status="active")
                   .select_related("breed", "bird_category")
                   .prefetch_related("lines__feed_item"))
    master = _feed_phase_master_for(batch, batch.end_date or timezone.localdate(), masters)
    if master:
        eating = live_birds if live_birds > 0 else placed
        for pl_line in master.lines.all():
            if pl_line.status != "active" or not pl_line.feed_item_id:
                continue
            name = pl_line.feed_item.description
            std_feed_kg[name] = (std_feed_kg.get(name, Decimal("0"))
                                 + _num(pl_line.max_feed_qty) * eating)
    # Weight, in three parts that reconcile.
    #
    #   Sold Weight            what left the farm, on a weighbridge
    #   Available Live Weight  what is still standing, at today's body weight
    #   the two together       the live weight this flock has produced so far,
    #                          which is what every ₹/kg on the page divides by
    #
    # Cost was incurred on the birds that left and the birds still here, so a
    # cost per kilo measured only against what has been sold overstates itself
    # on a flock mid-lift.
    sold_weight = _num(costing.get("sold_weight"))
    sold_birds = _num(costing.get("sold_birds"))

    # Two body weights, because they answer two questions.
    #
    #   Sold Avg Body Wt   what the birds that left actually weighed, off the
    #                      weighbridge: sold weight over sold birds
    #   Avg Body Weight    the last weighing entered on the flock — the birds
    #                      still standing, as last put on a scale
    #
    # They were one column, which could only ever answer one of the two: a
    # flock mid-lift showed its sale average and nothing about the birds left
    # behind, and a flock not yet lifted showed its weighing and nothing about
    # its sales.
    last_weighed = (DailyEntry.objects
                    .filter(batch=batch, avg_weight_gms__gt=0)
                    .order_by("-date", "-id")
                    .values("avg_weight_gms", "date").first())
    sold_avg_bwt = _pc_div(sold_weight, sold_birds)
    avg_bwt = ((_num(last_weighed["avg_weight_gms"]) / Decimal("1000")
                ).quantize(Decimal("0.0001")) if last_weighed else None)

    # What the birds still on the farm are valued at is a third question, and
    # the answer is simply the most recent reading of either kind.
    #
    # A lifting weighs birds on a weighbridge and a daily entry weighs a sample
    # by hand, but neither is worth much once the other is newer: birds sold on
    # the 17th at 1.70 kg say nothing about a flock weighed at 1.81 kg two days
    # later, and a weighing from a fortnight ago says nothing about birds that
    # went over a bridge this morning. Whichever happened last is what the
    # standing birds weigh now.
    #
    # The lifting's own average, not the flock's running one: it is that day's
    # reading that is being dated. A tie goes to the weighbridge, which is a
    # whole lorry rather than a handful of birds.
    last_sale = (BirdSale.objects
                 .filter(batch=batch, birds__gt=0, net_weight__gt=0)
                 .order_by("-date", "-id")
                 .values("date", "birds", "net_weight").first())
    readings = []
    if last_sale:
        readings.append((last_sale["date"], 1,
                         _pc_div(_num(last_sale["net_weight"]),
                                 _num(last_sale["birds"]), places="0.0001"),
                         "sold"))
    if last_weighed:
        readings.append((last_weighed["date"], 0, avg_bwt, "weighed"))
    latest = max(readings) if readings else None
    valued_at = latest[2] if latest else None
    weight_basis = latest[3] if latest else "none"

    # How long since anyone put birds on a scale. Separate from the entry gap:
    # a flock can be recorded daily and still not have been weighed for a
    # fortnight, and it is the weighing that every kilo on this page rests on.
    bwt_gap = ((timezone.localdate() - last_weighed["date"]).days
               if last_weighed else None)

    available_weight = ((valued_at * live_birds).quantize(Decimal("0.01"))
                        if valued_at and live_birds > 0 else Decimal("0"))
    weight = (sold_weight + available_weight).quantize(Decimal("0.01"))

    # FCR and CFCR against the weight this page divides everything else by.
    #
    # They used to come straight off the batch costing, which measures feed
    # against *sold* weight — a settlement figure, right for the Growing Charge
    # statement it belongs to and wrong here, where the row's Cost/Kg and the
    # report's own total FCR both divide by sold plus standing. So a flock
    # mid-grow reported an FCR against a third of the weight it had grown, and
    # one that had sold nothing at all reported FCR 0.00 beside CFCR 125.00 —
    # feed over a mortality weight of 200 grammes.
    #
    # CFCR is the corrected ratio: it charges the flock for the feed the birds
    # that died ate, by adding what they weighed back into the denominator.
    # Each day's deaths are valued at that day's own body weight, so an early
    # loss weighs almost nothing.
    mortality_weight = _num(costing.get("mortality_weight"))
    fcr = _pc_div(feed_kg, weight, places="0.001")
    cfcr = _pc_div(feed_kg, weight + mortality_weight, places="0.001")

    # The farmer is settled against his scheme's rates, so his view of what a
    # flock cost is real quantities at those rates. Management's is real
    # quantities at what was actually paid, which is what the P&L already
    # priced from purchases. Medicine stays actual in both — see
    # scheme_rates_for for why.
    scheme_rates = scheme_rates_for(batch, placed_on) if fetch_type == "farmer" else None
    priced_at = "purchase"
    if scheme_rates:
        priced_at = "scheme"
        chick_at_scheme = (scheme_rates["chick"] * placed).quantize(Decimal("0.01"))
        feed_at_scheme = (scheme_rates["feed"] * feed_kg).quantize(Decimal("0.01"))
        total_cost = total_cost - chick_cost - feed_cost + chick_at_scheme + feed_at_scheme
        chick_cost, feed_cost = chick_at_scheme, feed_at_scheme
    elif fetch_type == "farmer":
        priced_at = "no scheme"

    # Neither a growing charge nor an admin allocation has a master rate to be
    # measured against, so each stands at its actual value on the standard side
    # too. Otherwise every flock would show a variance the size of its
    # overhead, which says nothing about price.
    std_cost = (std_cost
                + (_num(growing_cost) if gc_source == "settlement" else Decimal("0"))
                + (_num(admin_cost) if admin_source == "schema" else Decimal("0")))
    variance = total_cost - std_cost

    # Where the flock sits in the organisation, how old it is, and whether it
    # is still being recorded — the context a cost figure is argued in. Age
    # runs to the day the flock closed rather than to today, so a finished
    # batch does not keep ageing on the page.
    as_of = batch.end_date or timezone.localdate()
    age_days = (as_of - placed_on).days if placed_on else None
    last_entry = (DailyEntry.objects.filter(batch=batch)
                  .order_by("-date").values_list("date", flat=True).first())
    gap_days = (timezone.localdate() - last_entry).days if last_entry else None

    return {
        "batch": batch, "farm": farm,
        "shed": batch.shed.shed_name if batch.shed_id else "",
        "line": farm.line or "",
        "supervisor": farm.supervisor.name if farm.supervisor_id else "",
        "placed_on": placed_on, "age_days": age_days,
        "last_entry": last_entry, "gap_days": gap_days,
        "branch": farm.branch.branch_name if farm.branch_id else "",
        "bird_type": (batch.breed.bird_category.name
                      if batch.breed_id and batch.breed.bird_category_id else ""),
        "placed": placed, "mortality": mortality,
        "live_birds": live_birds,
        "sold_birds": sold_birds,
        "weight": weight, "weight_basis": weight_basis, "avg_bwt": avg_bwt,
        "sold_avg_bwt": sold_avg_bwt,
        "bwt_gap": bwt_gap,
        "sold_weight": sold_weight, "available_weight": available_weight,
        "feed_kg": feed_kg.quantize(Decimal("0.01")),
        "chick_cost": chick_cost,
        "feed_cost": feed_cost,
        "medicine_cost": medicine_cost,
        # None where nobody has typed a single head: not the same as nil, and
        # the column says so rather than printing 0.00.
        "growing_cost": growing_cost, "gc_source": gc_source,
        "admin_cost": admin_cost, "admin_source": admin_source,
        "admin_heads": admin_heads,
        "other_cost": (total_cost - feed_cost).quantize(Decimal("0.01")),
        # The four blocks the Cost group shows. Growing is added after it, so
        # the group has to sub-total without it or the columns beside it would
        # not sum to the figure they sit under.
        "sub_total": (total_cost - _num(growing_cost)).quantize(Decimal("0.01")),
        "total_cost": total_cost,
        "std_cost": std_cost,
        "std_feed_cost": std_feed_cost,
        "sale_value": _num(pl["total_revenue"]),
        "variance": variance.quantize(Decimal("0.01")),
        "cost_per_kg": _pc_div(total_cost, weight),
        "cost_per_bird": _pc_div(total_cost, placed),
        "feed_per_bird": _pc_div(feed_kg, live_birds),
        "mortality_pct": _pc_div(mortality * 100, placed),
        "fcr": fcr, "cfcr": cfcr,
        "std_fcr": _std_fcr(batch, costing),
        "avg_weight": costing.get("avg_body_weight"),
        # Feed broken down by type, so the consumption figure in the table can
        # be opened rather than only totalled. The lines come from the P&L's
        # own feed block, which already carries each item's quantity at the
        # rate it was actually costed at.
        "feed_lines": [
            {"name": ln.get("label") or "", "kg": _num(ln.get("quantity")),
             "rate": ln.get("rate"), "amount": ln.get("amount"),
             # What the feed programme says this flock should have eaten of
             # that type: the phase's cap per bird across the birds that ate
             # it. None where no programme applies — a blank, not a zero,
             # because "no standard" and "should have eaten nothing" are
             # different answers.
             "std_kg": std_feed_kg.get(ln.get("label"))}
            for b in pl["cost_blocks"] if b["title"] == "Feed Cost"
            for ln in b["lines"] if _num(ln.get("quantity"))
        ],
        # Each block with its own lines, so the drawer can show what a cost was
        # worked out from — 4,20,000 of chicks is a quantity at a rate, and the
        # rate is the part somebody argues about.
        # All five blocks, including the ones nobody has filled in: a breakup
        # that lists only what has a figure reads as a complete account of the
        # flock's cost, and Admin missing from it looks like Admin was nil.
        "priced_at": priced_at,
        # Whether the chick rate came off a real purchase layer at the issuing
        # warehouse or fell back to the item master's standard cost.
        "chick_basis": ("scheme" if scheme_rates else chick_rate_basis(report)),
        "cost_detail": _cost_detail(pl, growing_cost, gc_source,
                                    admin_cost, admin_source, admin_heads,
                                    scheme_rates, placed, feed_kg),
        "components": _cost_components(pl, growing_cost, gc_source,
                                       admin_cost, admin_source, admin_heads),
        # The P&L carries these as item ids, which is all its own page needs;
        # here they are read as a sentence, and "No purchase to price: 15"
        # names nothing anybody can go and fix.
        # Only what actually leaves a figure on this page short. On the farmer
        # view feed is priced at the scheme's own rate across every kilo, so an
        # item with no purchase behind it costs that view nothing — warning
        # about it there would say the total is understated when it is not.
        "unpriced": (set() if scheme_rates else
                     set(Item.objects.filter(id__in=pl["unpriced_items"])
                         .values_list("description", flat=True))),
        "no_standard": no_standard,
    }


def _pc_div(numerator, denominator, places="0.01"):
    """None rather than zero when the denominator is nothing — see the note in
    services/production_cost.py. Kept beside the row builder so the view and
    the service round the same way.

    ``places`` is for the ratios that need a third decimal: two flocks at 1.68
    and 1.684 are not the same flock to anybody reading a feed conversion.
    """
    n, d = _num(numerator), _num(denominator)
    return (n / d).quantize(Decimal(places)) if d else None


@login_required
def production_cost_report(request):
    """Broiler > Reports > Production Cost — what the flocks cost to grow.

    Two questions, which the Profit & Loss page does not answer because it is
    busy with revenue: where the money went, and whether it was more than it
    should have been. The second is measured against the item master's
    standard cost, the only standard this system holds, applied to what was
    really consumed — so the variance is a price variance, not a forecast.

    The date window selects flocks that were running in it: a batch placed
    before "To" and not finished before "From". A cost report filtered to
    flocks that merely started inside the month would drop every batch the
    month was actually spent on.
    """
    from account.models import CompanyProfile
    from django.utils.dateparse import parse_date

    from .services.production_cost import build_production_cost

    branch_id = (request.GET.get("branch") or "").strip()
    line = (request.GET.get("line") or "").strip()
    supervisor_id = (request.GET.get("supervisor") or "").strip()
    farm_id = (request.GET.get("farm") or "").strip()
    batch_id = (request.GET.get("batch") or "").strip()
    bird_type_id = (request.GET.get("bird_type") or "").strip()
    # Farmer or Management, as the Batch History report asks it. Farmer is the
    # default: it is the basis the flock is settled on, and the one most people
    # open this page to read.
    report_type = (request.GET.get("report_type") or "farmer").strip().lower()
    if report_type not in ("farmer", "management"):
        report_type = "farmer"
    to_date = parse_date(request.GET.get("to_date") or "") or timezone.localdate()
    from_date = (parse_date(request.GET.get("from_date") or "")
                 or (to_date - timedelta(days=30)))

    flocks = scope_multi(request.user,
                         BroilerBatch.objects
                         .select_related("broiler_farm__branch", "broiler_farm__supervisor",
                                         "shed", "breed__bird_category"),
                         farms="broiler_farm_id",
                         branches="broiler_farm__branch_id")
    # Running in the window, not started in it.
    flocks = flocks.filter(Q(start_date__isnull=True) | Q(start_date__lte=date_from_query(to_date)))
    flocks = flocks.filter(Q(end_date__isnull=True) | Q(end_date__gte=date_from_query(from_date)))
    if branch_id.isdigit():
        flocks = flocks.filter(broiler_farm__branch_id=branch_id)
    if line:
        flocks = flocks.filter(broiler_farm__line=line)
    if supervisor_id.isdigit():
        flocks = flocks.filter(broiler_farm__supervisor_id=supervisor_id)
    if farm_id.isdigit():
        flocks = flocks.filter(broiler_farm_id=farm_id)
    if batch_id.isdigit():
        flocks = flocks.filter(id=batch_id)
    if bird_type_id.isdigit():
        flocks = flocks.filter(breed__bird_category_id=bird_type_id)

    rows = [_production_cost_row(b, report_type) for b in
            flocks.order_by("broiler_farm__farm_name", "batch_name")]
    # Oldest placement first, which is the same as oldest flock first: the
    # birds nearest to going out lead the report, and the ones just placed sit
    # at the bottom. Sorted here rather than in the query because a flock
    # created from a chicks placement carries no start_date at all — its
    # placement is the transfer that filled it, which only _production_cost_row
    # has resolved by this point. A flock with no placement date has no age to
    # sort by and goes last, name-ordered, rather than jumping the queue as a
    # null would.
    rows.sort(key=lambda r: (r["placed_on"] is None, r["placed_on"] or date.max,
                             r["farm"].farm_name, r["batch"].batch_name))
    summary = build_production_cost(rows) if rows else None

    # The drawer reads these rather than fetching again, so what it shows and
    # what the row shows cannot drift apart. Decimals go out as strings: JSON
    # floats would round money on the way to a panel that displays it.
    def _s(v):
        return None if v is None else str(v)

    detail = {
        str(r["batch"].id): {
            "batch": r["batch"].batch_name,
            "farm": r["farm"].farm_name,
            "placed": _s(r["placed"]), "mortality": _s(r["mortality"]),
            "live_birds": _s(r["live_birds"]), "sold_birds": _s(r["sold_birds"]),
            "weight": _s(r["weight"]),
            "components": [[head, str(amount)] for head, amount in r["components"]],
            "sub_total": _s(r["sub_total"]),
            "cost_detail": [
                {"title": b["title"], "total": _s(b["total"]),
                 "lines": [[ln.get("label") or "", _s(ln.get("quantity")),
                            _s(ln.get("rate")), _s(ln.get("amount"))]
                           for ln in b["lines"]]}
                for b in r["cost_detail"]
            ],
            "feed_kg": _s(r["feed_kg"]), "feed_cost": _s(r["feed_cost"]),
            "feed_lines": [[f["name"], _s(f["kg"]), _s(f["rate"]), _s(f["amount"]),
                            _s(f["std_kg"])] for f in r["feed_lines"]],
            "total_cost": _s(r["total_cost"]), "std_cost": _s(r["std_cost"]),
            "variance": _s(r["variance"]),
            "cost_per_kg": _s(r["cost_per_kg"]), "cost_per_bird": _s(r["cost_per_bird"]),
            "fcr": _s(r["fcr"]), "cfcr": _s(r["cfcr"]),
        }
        for r in rows
    }

    return render(request, "production_cost_report.html", {
        "rows": rows, "summary": summary, "pc_json": detail,
        # Each select carries the keys the one above it filters on, so the
        # cascade can narrow in the browser without a round trip per choice.
        "farms": farms_for(request.user,
                           BroilerFarm.objects.select_related("branch", "supervisor")
                           .order_by("farm_name")),
        "branches": branches_for(request.user, Branch.objects.order_by("branch_name")),
        "supervisors": supervisors_for(request.user,
                                       Supervisor.objects.select_related("branch")
                                       .order_by("name")),
        # A line is a farm attribute, not a master, so which branches it runs
        # in has to be gathered from the farms themselves — and a line can run
        # in more than one, which is why this is a list per line rather than a
        # single branch id.
        "lines": _lines_with_branches(request.user),
        "batches": scope_multi(request.user,
                               BroilerBatch.objects.select_related("broiler_farm")
                               .order_by("-start_date", "-id"),
                               farms="broiler_farm_id",
                               branches="broiler_farm__branch_id"),
        "bird_types": BirdCategory.objects.filter(is_active=True).order_by("sort_order", "name"),
        "branch_id": branch_id, "line": line, "supervisor_id": supervisor_id,
        "farm_id": farm_id, "batch_id": batch_id, "bird_type_id": bird_type_id,
        "report_type": report_type,
        "from_date": from_date, "to_date": to_date,
        "company": CompanyProfile.get_solo(),
    })


# ---------------------------------------------------------------------------
# Batch History Report (Broiler > Reports)
# ---------------------------------------------------------------------------

def _transfer_location_name(header):
    if header.from_warehouse_id:
        return header.from_warehouse.name
    if header.from_farm_id:
        return header.from_farm.farm_name
    return ""


def _transfer_to_location_name(header):
    if header.to_warehouse_id:
        return header.to_warehouse.name
    if header.to_farm_id:
        return header.to_farm.farm_name
    return ""


def _div(numerator, denominator):
    """Safe division returning Decimal('0') when the denominator is zero/None."""
    n = Decimal(str(numerator or 0))
    d = Decimal(str(denominator or 0))
    return (n / d) if d else Decimal("0")


def _match_growing_charge_scheme(batch, on_date):
    """The GrowingChargeScheme whose master-defined date range covers the
    placement date, for this batch's region — branch-specific preferred over
    an all-branches scheme. Returns None when no scheme covers the date (the
    caller then shows 'No Data' for scheme-driven cost/price figures). Never
    falls back to a scheme outside the date range or another branch."""
    if not on_date:
        return None
    branch = batch.broiler_farm.branch
    qs = GrowingChargeScheme.objects.filter(
        region_id=branch.region_id, is_active=True,
        from_date__lte=on_date, to_date__gte=on_date,
    )
    # -id breaks a tie on from_date. Two schemes starting the same day left the
    # order to the database, so the same batch could match one scheme on one
    # request and the other on the next, and settle at different rates for no
    # reason anybody could see. Newest wins, consistently.
    return (qs.filter(branch=branch).order_by("-from_date", "-id").first()
            or qs.filter(branch__isnull=True).order_by("-from_date", "-id").first())


def _price_rows_for_management(rows, items_by_id, transfer_key="transfer_id",
                               med_key="transfer_item_id"):
    """Repriced in place, each row's own ``rate``/``amount`` replaced by what
    that transfer actually cost the company — ``inventory.services.valuation.
    compute_issue_rate``, the same engine ``StockIssue`` re-costing uses, at
    the source warehouse's own cost ledger as of that transfer's own date, per
    the Item's configured valuation method — rather than the Item Price
    Master rate the transfer happened to be recorded at.

    Called once, on the same ``chick_rows``/``feed_rows``/
    ``medicine_transfer_rows`` lists both the Batch History Report's detail
    tables AND ``_build_batch_costing``'s own totals read from — so a
    Management-basis Chick Placement row and the Total Chick Cost above it
    can never disagree about what a transfer cost. A row with no resolvable
    item (e.g. one from before item_id was captured) is left exactly as it
    was rather than zeroed out.

    Each transfer excludes itself from the ledger replay (its own id, or its
    own line id for medicine) — without that, the transfer being priced is
    also one of the outflows the ledger would replay as "already consumed",
    which would draw FIFO/LIFO layers down past themselves before ever
    pricing the thing being asked about. Both keys are read per row, not per
    list: the medicine table is fed from two transactions at once (Medicine
    Vaccine Transfer lines and Stock Transfers of a medicine item), and a row
    carrying the key its list was not named for would exclude nothing.
    """
    from inventory.services.valuation import compute_issue_rate

    for row in rows:
        item = items_by_id.get(row.get("item_id"))
        if not item:
            continue
        real_rate = compute_issue_rate(
            item, row.get("warehouse_id"), row["date"], row.get("quantity") or 0,
            exclude_transfer_id=row.get(transfer_key) if transfer_key else None,
            exclude_medicine_transfer_item_id=row.get(med_key) if med_key else None,
        )
        # Rounded to paise, and the amount worked out from the rounded rate.
        #
        # compute_issue_rate divides a warehouse's value by its quantity and
        # hands back whatever that division gives — 41.17988165680473372781065089
        # for these chicks — which the reports printed verbatim. Rounding only
        # the display would have left rate x quantity disagreeing with the
        # amount beside it by a rupee, which is the first thing anybody checks;
        # rounding here keeps the row's own arithmetic true, at a cost of under
        # half a paisa a bird.
        row["rate"] = real_rate.quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)
        row["amount"] = (Decimal(str(row.get("quantity") or 0)) * row["rate"]
                         ).quantize(Decimal("0.01"), rounding=ROUND_HALF_UP)


def _item_rate_map(rows):
    """{item_id: blended ``amount``/``quantity`` rate} across ``rows`` — read
    after :func:`_price_rows_for_management` so it is the batch's own real
    acquisition cost per item, not a second, independent valuation."""
    totals = {}
    for row in rows:
        item_id = row.get("item_id")
        if not item_id:
            continue
        qty, amt = totals.setdefault(item_id, [Decimal("0"), Decimal("0")])
        totals[item_id][0] = qty + Decimal(str(row.get("quantity") or 0))
        totals[item_id][1] = amt + Decimal(str(row.get("amount") or 0))
    return {item_id: (amt / qty) for item_id, (qty, amt) in totals.items() if qty}


def _price_outgoing_rows_at_batch_cost(rows, item_rate_by_id):
    """Feed/medicine leaving the batch (a return to warehouse, or a transfer
    on to another farm) has no warehouse cost ledger of its own to price
    against — the batch isn't a warehouse. What it actually cost the company
    is what the batch itself paid to bring that item in, so outgoing rows are
    repriced at that same blended real rate instead of compute_issue_rate.
    A row for an item with nothing incoming to blend from (e.g. a return
    predating item_id being captured) is left exactly as it was."""
    for row in rows:
        rate = item_rate_by_id.get(row.get("item_id"))
        if rate is None:
            continue
        row["rate"] = rate
        row["amount"] = Decimal(str(row.get("quantity") or 0)) * rate


def _build_batch_costing(batch, placement_total, cum_mortality, cum_culls, mortality_rows,
                         chick_rows, feed_rows, feed_summary_rows, feed_return_rows,
                         medicine_transfer_rows, medicine_consumption_rows, medicine_return_rows,
                         bird_sale_rows, fetch_type="farmer", scheme_override=None,
                         feed_transfer_out_rows=None, medicine_transfer_out_rows=None):
    """Batch Costing Information and Summary block of the Growing Charge
    Statement — bird/feed/weight KPIs plus the cost roll-up. Cost drivers
    (Admin Cost, Grade) come from the batch's applicable GrowingChargeScheme
    (or ``scheme_override`` when a Schema is hand-picked in the filter bar).

    ``fetch_type`` chooses the statement perspective: 'farmer' bills only the
    farmer's admin share, 'management' bills the full admin cost."""
    q2, q3, q4 = Decimal("0.01"), Decimal("0.001"), Decimal("0.0001")

    # --- dates ---
    placement_date = min((r["date"] for r in chick_rows), default=None) or batch.start_date
    sale_start_date = min((r["date"] for r in bird_sale_rows), default=None)

    # --- birds ---
    sold_birds = sum(r["birds"] for r in bird_sale_rows)
    sold_weight = sum((r["net_weight"] or 0) for r in bird_sale_rows)
    sold_amount = sum((r["amount"] or 0) for r in bird_sale_rows)
    shortage_birds = 0  # not tracked in this system
    excess_birds = placement_total - cum_mortality - cum_culls - sold_birds - shortage_birds

    # --- mortality % (denominator = chicks placed) ---
    mort_upto_7 = mort_upto_30 = 0
    for r in mortality_rows:
        if r["age"] <= 7:
            mort_upto_7 = r["cum_mortality"]
        if r["age"] <= 30:
            mort_upto_30 = r["cum_mortality"]
    first_week_mort_pct = _div(mort_upto_7 * 100, placement_total)
    upto_30_mort_pct = _div(mort_upto_30 * 100, placement_total)
    after_30_mort_pct = _div((cum_mortality - mort_upto_30) * 100, placement_total)
    total_mort_pct = _div(cum_mortality * 100, placement_total)

    # --- weights / age ---
    avg_body_weight = _div(sold_weight, sold_birds).quantize(q2)        # kg
    weighted_age = sum(
        ((r["date"] - placement_date).days + 1) * r["birds"]
        for r in bird_sale_rows) if placement_date else 0
    mean_age = _div(weighted_age, sold_birds).quantize(q2)
    day_gain = _div(avg_body_weight * 1000, mean_age)                   # g/day (avg wt in g / mean age)

    # --- feed ---
    feed_in_kg = sum((r["quantity"] or 0) for r in feed_rows)
    feed_in_amount = sum((r["amount"] or 0) for r in feed_rows)
    avg_feed_rate = _div(feed_in_amount, feed_in_kg)
    feed_consumed = sum((r["consumed"] or 0) for r in feed_summary_rows)
    feed_return_kg = sum((r["quantity"] or 0) for r in feed_return_rows)
    # Feed that left the farm for another farm rather than back to the
    # warehouse. Both are stock leaving this batch's custody, and a closing
    # balance that counts only one of them says the farmer is still holding
    # feed they passed on weeks ago.
    feed_transfer_out_kg = sum(
        (r["quantity"] or 0) for r in (feed_transfer_out_rows or []))

    # --- medicine / vaccine ---
    med_in_qty = sum((r["quantity"] or 0) for r in medicine_transfer_rows)
    med_in_amount = sum((r["amount"] or 0) for r in medicine_transfer_rows)
    med_consumed = sum((r["quantity"] or 0) for r in medicine_consumption_rows)
    med_return_qty = sum((r["quantity"] or 0) for r in medicine_return_rows)
    med_transfer_out_qty = sum(
        (r["quantity"] or 0) for r in (medicine_transfer_out_rows or []))
    avg_med_rate = _div(med_in_amount, med_in_qty)

    # The Management report asks what this flock cost the company in money it
    # actually spent, not the Item Price Master rate a transfer happened to
    # be recorded at. For fetch_type="management", the caller
    # (_build_batch_report) has already repriced chick_rows/feed_rows/
    # medicine_transfer_rows in place via _price_rows_for_management — through
    # inventory.services.valuation.compute_issue_rate, the same engine
    # StockIssue re-costing uses — so avg_feed_rate/med_in_amount above and
    # chick_cost below already carry real money for that basis, and this
    # function needs no fetch_type branch of its own. That repricing is also
    # what the Batch History Report's own Chick Placement/Feed Transfer-In/
    # Medicine Transfer-In tables read, so a Management-basis detail row and
    # the Total Cost above it can never disagree about what it cost.
    feed_cost = feed_consumed * avg_feed_rate
    med_cost = med_consumed * avg_med_rate
    chick_cost = sum(((r["amount"] or 0) for r in chick_rows), Decimal("0"))

    # --- FCR / CFCR / Livability / EEF (per client KPI definitions) ---
    # Mortality Weight = weight of birds that died, from each day's mortality
    # valued at that day's average body weight (early deaths weigh less).
    mortality_weight = sum(
        (Decimal(str(r["mortality"])) * Decimal(str(r["avg_weight_kg"])) for r in mortality_rows),
        Decimal("0"),
    )
    # Live weight is what the flock has grown, not what has left it. Birds
    # still on the farm ate the feed too, so measuring against sold weight
    # alone charged a flock mid-lift for feed it had converted into birds the
    # denominator refused to count: a part-sold flock read 38% worse than it
    # was, and one that had sold nothing at all reported FCR 0.00 beside CFCR
    # 125.00 — 25 kg of feed over 200 grammes of mortality weight, because the
    # birds that died were the whole of the denominator. It was graded "Good".
    #
    # Nothing changes for a closed batch, which is why this hid for so long:
    # once nothing is standing, live weight *is* sold weight and every figure
    # here is what it always was. That also makes it safe for the settlement
    # slabs that read cfcr — a batch settled at close picks the same slab it
    # picks today, and one settled mid-lift stops picking off a nonsense.
    #
    # Standing birds are valued at the most recent reading of either kind: a
    # weighing, or what the last lifting averaged over the weighbridge. The
    # same rule the Production Cost report and the Live Flock Summary use, so
    # the three cannot hold three opinions about one flock.
    standing_birds = max(excess_birds, 0)
    readings = []
    last_sale = max((r for r in bird_sale_rows if r.get("birds")),
                    key=lambda r: r["date"], default=None)
    if last_sale:
        # Four places, the same precision the Production Cost report carries a
        # per-bird weight at. Left raw it arrives as a 27-digit repeating
        # division and travels into every report that reads it.
        readings.append((last_sale["date"], 1,
                         _div(Decimal(str(last_sale["net_weight"] or 0)),
                              Decimal(str(last_sale["birds"]))).quantize(q4)))
    weighed = [r for r in mortality_rows if Decimal(str(r["avg_weight_kg"] or 0)) > 0]
    if weighed:
        last_weighed = max(weighed, key=lambda r: r["date"])
        readings.append((last_weighed["date"], 0,
                         Decimal(str(last_weighed["avg_weight_kg"]))))
    # A tie goes to the sale: a weighbridge beats a sample taken the same day.
    valued_at = max(readings)[2] if readings else Decimal("0")
    standing_weight = ((valued_at * standing_birds).quantize(q2)
                       if standing_birds > 0 else Decimal("0"))
    live_weight = (Decimal(str(sold_weight)) + standing_weight).quantize(q2)

    fcr = _div(feed_consumed, live_weight)                              # Feed / Live Weight
    cfcr = _div(feed_consumed, live_weight + mortality_weight)          # Feed / (Live Wt + Mortality Wt)
    livability_pct = _div(sold_birds * 100, placement_total)           # (Birds Sold / Chicks Placed) x 100
    eef = _div(livability_pct * avg_body_weight * 100, mean_age * fcr)  # (Livability x Avg Wt x 100) / (Age x FCR)

    # --- costs from the applicable Growing Charge Scheme ---
    scheme = scheme_override or _match_growing_charge_scheme(batch, placement_date)
    if scheme:
        farmer_rate = scheme.farmer_admin_cost or 0
        mgmt_rate = scheme.management_admin_cost or 0
        # Farmer report bills only the farmer's admin share; Management report
        # bills the full admin cost (farmer + management).
        admin_rate = farmer_rate if fetch_type == "farmer" else (farmer_rate + mgmt_rate)
        admin_cost = admin_rate * placement_total
    else:
        admin_cost = Decimal("0")
    total_production_cost = feed_cost + chick_cost + med_cost + admin_cost
    production_cost_per_kg = _div(total_production_cost, sold_weight)

    # Cost Distribution donut (dashboard widget) — captured as plain floats
    # BEFORE the "no scheme -> No Data" string override below, so the chart
    # always has real numbers (admin_cost is simply 0 without a scheme).
    cost_breakdown = {
        "feed_cost": float(feed_cost.quantize(q2)),
        "chick_cost": float(Decimal(str(chick_cost)).quantize(q2)),
        "med_cost": float(med_cost.quantize(q2)),
        "admin_cost": float(admin_cost.quantize(q2)),
    }
    _cb_total = sum(cost_breakdown.values())
    cost_breakdown["total"] = round(_cb_total, 2)
    for _k in ("feed_cost", "chick_cost", "med_cost", "admin_cost"):
        cost_breakdown[f"{_k}_pct"] = round(cost_breakdown[_k] / _cb_total * 100, 1) if _cb_total else 0

    # Performance Overview (dashboard widget) — actual vs the Growing Charge
    # Master's standard rates, for the 3 metrics the master actually defines
    # a target for (standard_fcr, standard_mortality, std_production_cost).
    # Avg Live Weight / Feed-per-Bird / CFCR have no master-defined target in
    # this system, so they're deliberately left off rather than inventing one.
    def _perf_status(actual, target):
        if not target:
            return "No Target"
        actual, target = Decimal(str(actual)), Decimal(str(target))
        if actual <= target:
            return "Good"
        if actual <= target * Decimal("1.05"):
            return "Medium"
        return "High"

    performance_overview = [
        {"kpi": "Mortality %", "actual": total_mort_pct.quantize(q2),
         "target": scheme.standard_mortality if scheme else None,
         "status": _perf_status(total_mort_pct, scheme.standard_mortality if scheme else None)},
        {"kpi": "FCR", "actual": fcr.quantize(q2),
         "target": scheme.standard_fcr if scheme else None,
         "status": _perf_status(fcr, scheme.standard_fcr if scheme else None)},
        {"kpi": "Production Cost / Kg", "actual": production_cost_per_kg.quantize(q2),
         "target": scheme.std_production_cost if scheme else None,
         "status": _perf_status(production_cost_per_kg, scheme.std_production_cost if scheme else None)},
    ]

    # --- Grade: Farmer-Classification band matched on production cost/kg ---
    grade = ""
    if scheme:
        for fc in scheme.farmer_classifications.all():
            if fc.production_cost_from <= production_cost_per_kg <= fc.production_to:
                grade = fc.grade
                break

    # --- Financials (Management view) ---
    revenue = Decimal(str(sold_amount))
    gross_profit = revenue - total_production_cost
    # No overhead ledger (labour/electricity/fuel/...) exists, so Net == Gross here.
    net_profit = gross_profit
    prod_cost_per_bird = _div(total_production_cost, placement_total)
    margin_per_bird = _div(gross_profit, sold_birds)
    margin_per_kg = _div(gross_profit, sold_weight)
    roi = _div(gross_profit * 100, total_production_cost)

    # --- Standard rates from the Growing Charge Master (settlement basis;
    #     NEVER actual company purchase costs) ---
    _weight = Decimal(str(sold_weight))
    std_chick_rate = Decimal(str(scheme.chick_cost)) if scheme else Decimal("0")
    std_feed_rate = Decimal(str(scheme.feed_cost)) if scheme else Decimal("0")
    std_med_rate = Decimal(str(scheme.medicine_cost)) if scheme else Decimal("0")
    std_prod_per_kg = Decimal(str(scheme.std_production_cost)) if scheme else Decimal("0")
    base_gc_rate = Decimal(str(scheme.standard_gc_cost)) if scheme else Decimal("0")
    base_gc_amount = base_gc_rate * _weight
    std_prod_total = std_prod_per_kg * _weight
    prod_cost_variance_kg = std_prod_per_kg - production_cost_per_kg
    prod_cost_variance_total = std_prod_total - total_production_cost

    data = {
        "revenue": revenue.quantize(q2),
        "gross_profit": gross_profit.quantize(q2),
        "net_profit": net_profit.quantize(q2),
        "prod_cost_per_bird": prod_cost_per_bird.quantize(q2),
        "margin_per_bird": margin_per_bird.quantize(q2),
        "margin_per_kg": margin_per_kg.quantize(q2),
        "roi": roi.quantize(q2),
        "std_chick_rate": std_chick_rate.quantize(q2),
        "std_feed_rate": std_feed_rate.quantize(q2),
        "std_med_rate": std_med_rate.quantize(q2),
        "std_prod_per_kg": std_prod_per_kg.quantize(q2),
        "base_gc_rate": base_gc_rate.quantize(q2),
        "base_gc_amount": base_gc_amount.quantize(q2),
        "std_prod_total": std_prod_total.quantize(q2),
        "prod_cost_variance_kg": prod_cost_variance_kg.quantize(q2),
        "prod_cost_variance_total": prod_cost_variance_total.quantize(q2),
        "has_scheme": bool(scheme),
        "placement_date": placement_date,
        "sale_start_date": sale_start_date,
        "chicks_placed": placement_total,
        "mortality": cum_mortality,
        "culls": cum_culls,
        "excess_birds": excess_birds,
        "shortage_birds": shortage_birds,
        "grade": grade,
        "first_week_mort_pct": first_week_mort_pct.quantize(q2),
        "upto_30_mort_pct": upto_30_mort_pct.quantize(q2),
        "after_30_mort_pct": after_30_mort_pct.quantize(q2),
        "total_mort_pct": total_mort_pct.quantize(q2),
        "avg_body_weight": avg_body_weight.quantize(q2),
        "mean_age": mean_age.quantize(q2),
        "day_gain": day_gain.quantize(q2),
        "fcr": fcr.quantize(q2),
        "cfcr": cfcr.quantize(q2),
        "livability_pct": livability_pct.quantize(q2),
        "mortality_weight": mortality_weight.quantize(q2),
        # What the ratios above divide by, so a reader can see the denominator
        # rather than having to reconstruct it from sold weight and a headcount.
        "live_weight": live_weight,
        "standing_weight": standing_weight,
        # What one standing bird is reckoned to weigh, and where that came
        # from. Published rather than kept private so the reports that value
        # standing birds read this instead of each working out its own answer
        # — which is how the GC Realization report came to value them at the
        # blended average of every lifting while this and the Production Cost
        # report used the latest reading.
        "valued_at": valued_at,
        "eef": eef.quantize(q2),
        "sold_birds": sold_birds,
        "sold_weight": Decimal(str(sold_weight)).quantize(q2),
        "sold_amount": Decimal(str(sold_amount)).quantize(q2),
        "avg_sale_rate": _div(sold_amount, sold_weight).quantize(q2),
        "feed_sent": Decimal(str(feed_in_kg)).quantize(q2),
        "feed_consumed": Decimal(str(feed_consumed)).quantize(q2),
        "feed_return": Decimal(str(feed_return_kg)).quantize(q2),
        "feed_transfer_out": Decimal(str(feed_transfer_out_kg)).quantize(q2),
        "feed_balance": Decimal(str(feed_in_kg - feed_consumed - feed_return_kg
                                    - feed_transfer_out_kg)).quantize(q2),
        "feed_cost": feed_cost.quantize(q2),
        "chick_cost": Decimal(str(chick_cost)).quantize(q2),
        "med_sent": Decimal(str(med_in_qty)).quantize(q2),
        "med_consumed": Decimal(str(med_consumed)).quantize(q2),
        "med_return": Decimal(str(med_return_qty)).quantize(q2),
        "med_transfer_out": Decimal(str(med_transfer_out_qty)).quantize(q2),
        "med_balance": Decimal(str(med_in_qty - med_consumed - med_return_qty
                                   - med_transfer_out_qty)).quantize(q2),
        "med_cost": med_cost.quantize(q2),
        "admin_cost": admin_cost.quantize(q2),
        "total_production_cost": total_production_cost.quantize(q2),
        "production_cost_per_kg": production_cost_per_kg.quantize(q2),
        "scheme_code": scheme.scheme_code if scheme else "",
        "cost_breakdown": cost_breakdown,
        "performance_overview": performance_overview,
        "mortality_status": performance_overview[0]["status"],
        "fcr_status": performance_overview[1]["status"],
        "cost_status": performance_overview[2]["status"],
    }

    # No Growing Charge Scheme covers the placement date -> the scheme-driven
    # cost/settlement/variance figures are undefined; show "No Data" for them
    # (operational + performance figures still show real values).
    if not scheme:
        for key in ("admin_cost", "grade", "total_production_cost", "production_cost_per_kg",
                    "prod_cost_per_bird", "gross_profit", "net_profit", "margin_per_bird",
                    "margin_per_kg", "roi", "std_chick_rate", "std_feed_rate", "std_med_rate",
                    "std_prod_per_kg", "base_gc_rate", "base_gc_amount", "std_prod_total",
                    "prod_cost_variance_kg", "prod_cost_variance_total"):
            data[key] = "No Data"
    return data


#: Detail table -> the columns its Total row adds up. Rate is in none of
#: them on purpose: adding per-unit rates together gives a number that means
#: nothing, so that cell stays empty. Nor is Feed Transfer-In's Cumulative,
#: which is a running total whose last row is already the figure a Total row
#: would repeat, nor Medicine Consumption's Stock, which is a balance rather
#: than a flow. Bird Sales and Mortality total themselves (a tfoot and weekly
#: subtotals) and are not listed here.
_TABLE_TOTAL_COLUMNS = {
    "chick_placement": ("quantity", "amount"),
    "feed_purchase": ("quantity", "amount"),
    "feed_transfer_in": ("quantity", "amount"),
    "feed_return": ("quantity", "amount"),
    "feed_transfer_out": ("quantity", "amount"),
    "other_transfer_out": ("quantity", "amount"),
    "feed_summary": ("purchased", "transfer_in", "consumed", "returned",
                     "transferred_out", "balance"),
    "medicine_transfer_in": ("quantity", "amount"),
    "medicine_return": ("quantity", "amount"),
    "medicine_transfer_out": ("quantity", "amount"),
    "medicine_consumption": ("quantity",),
}


def _table_totals(tables):
    """``{table key: {column: total}}`` for every detail table that has
    figures to add up.

    Summed here rather than in the template so the Total row and the costing
    block above it are reading the same numbers, and so it happens after the
    Management basis has repriced the rows — a total worked out from the Item
    Price Master rates under a report showing real acquisition cost would be
    a footer that disagrees with the column above it.
    """
    totals = {}
    for key, columns in _TABLE_TOTAL_COLUMNS.items():
        rows = tables.get(key) or []
        if not rows:
            continue
        totals[key] = {
            column: sum((Decimal(str(row.get(column) or 0)) for row in rows),
                        Decimal("0"))
            for column in columns
        }
    return totals


def _build_batch_report(batch, fetch_type="farmer", scheme_override=None):
    from inventory.item_families import item_family
    from inventory.models import StockTransfer, MedicineTransfer, Mapping
    from purchase.models import GeneralPurchaseItem

    # Feed Purchase: what was bought *for this flock*.
    #
    # A purchase row now names where its goods landed — a warehouse, or a farm
    # (with the flock, when it was bought for one). This column takes the farm
    # deliveries: feed off the lorry into this batch's shed. Feed that went to a
    # warehouse first reaches the farm as a Stock Transfer and is already
    # counted in Feed Transfer-In; showing it here as well would double it.
    #
    # It used to sum every purchase at the branch, bounded to the batch's dates,
    # because the row carried nothing finer than a warehouse. That answered
    # "purchases somewhere in this branch" for a column headed as this flock's.
    purchase_items = GeneralPurchaseItem.objects.filter(farm=batch.broiler_farm_id)
    # Rows saved before the flock could be named fall back to the date window,
    # so an entry made last week is not silently dropped from the history.
    purchase_items = purchase_items.filter(
        Q(batch=batch) | Q(batch__isnull=True)
    )
    _placed = _placement_date(batch)
    if _placed:
        purchase_items = purchase_items.filter(purchase__date__gte=_placed)
    if batch.end_date:
        purchase_items = purchase_items.filter(purchase__date__lte=batch.end_date)
    purchase_items = (purchase_items
                      .select_related("purchase", "item__category", "farm", "batch")
                      .order_by("purchase__date", "id"))
    feed_purchase_rows = []
    for pi in purchase_items:
        category_name = pi.item.category.name if pi.item.category_id else ""
        if "chick" in category_name.lower():
            continue
        feed_purchase_rows.append({
            "date": pi.purchase.date, "trnum": pi.purchase.purchase_no, "dc_no": pi.purchase.dc_no,
            "from_location": pi.destination_name, "item": str(pi.item),
            "quantity": pi.rcv_qty, "rate": pi.rate, "amount": pi.amount,
            # Whether this row names the flock or was matched to it by date
            # alone (the batch__isnull branch above). The closing date reads
            # this: a purchase that only *might* be this batch's must not be
            # what decides when this batch finished.
            "batch_id": pi.batch_id,
        })

    transfers = (StockTransfer.objects.filter(to_batch=batch)
                 .select_related("item__category", "from_warehouse", "from_farm")
                 .order_by("date", "id"))
    chick_rows, feed_rows, medicine_transfer_rows = [], [], []
    feed_cum = Decimal("0")
    for t in transfers:
        row = {
            "date": t.date, "trnum": t.trnum, "dc_no": t.dc_no,
            "from_location": _transfer_location_name(t),
            "item": str(t.item), "item_id": t.item_id, "quantity": t.quantity, "rate": t.rate,
            "amount": (t.quantity or 0) * (t.rate or 0),
            # For pricing this exact transfer off the warehouse's own cost
            # ledger under Management (see _build_batch_costing): which
            # warehouse it left from (None if it left a farm — no cost pool
            # there), and the transfer's own id, so the ledger replay can
            # exclude this row from "already consumed" rather than double
            # counting the very outflow being priced.
            "warehouse_id": t.from_warehouse_id, "transfer_id": t.id,
        }
        # Chick-placement transfers are ordinary Stock Transfers of a "chicks"
        # item (this model has no dedicated chick-placement transaction), and
        # medicine reaches a farm on this screen as often as on Medicine
        # Vaccine Transfer. Everything not feed used to be filed as feed, so a
        # vaccine sent this way was listed under Feed Transfer In, priced into
        # feed cost, and left out of the medicine tables entirely.
        family = item_family(t.item)
        if family == "chicks":
            chick_rows.append(row)
        elif family == "medicine":
            medicine_transfer_rows.append(row)
        else:
            feed_cum += row["quantity"] or 0
            row["cumulative"] = feed_cum
            feed_rows.append(row)

    med_transfers = (MedicineTransfer.objects.filter(to_batch=batch)
                     .prefetch_related("items__item").select_related("from_warehouse", "from_farm")
                     .order_by("date", "id"))
    for mt in med_transfers:
        location_name = _transfer_location_name(mt)
        for line in mt.items.all():
            medicine_transfer_rows.append({
                "date": mt.date, "trnum": mt.trnum, "dc_no": mt.dc_no,
                "from_location": location_name, "item": str(line.item),
                "item_id": line.item_id,
                "quantity": line.quantity, "rate": line.rate,
                "amount": (line.quantity or 0) * (line.rate or 0),
                # See the matching comment on the feed/chick StockTransfer
                # rows above — same reason, same exclusion mechanism, just
                # keyed by this line's own id rather than the transfer's.
                "warehouse_id": mt.from_warehouse_id, "transfer_item_id": line.id,
            })
    # Two sources into one table, so the table is ordered once here rather
    # than reading as a Stock Transfer block followed by a Medicine Transfer
    # block.
    medicine_transfer_rows.sort(key=lambda r: (r["date"], r["trnum"] or ""))

    # Feed/Medicine Return and Transfer-to-Other-Farm are the same "moved
    # OUT of this batch" leg (from_batch) of the same Stock/Medicine
    # Transfer transactions — split by destination: back to a warehouse
    # (Return) vs on to a different farm/batch (Transfer to Other Farm).
    # Neither is a distinct "return" transaction type in this system.
    outgoing_transfers = (StockTransfer.objects.filter(from_batch=batch)
                          .select_related("item__category", "to_warehouse", "to_farm")
                          .order_by("date", "id"))
    feed_return_rows, feed_transfer_out_rows = [], []
    medicine_return_rows, medicine_transfer_out_rows = [], []
    # Items leaving the batch that are not feed go to the chicks or medicine
    # tables instead, so they neither inflate the feed figures nor disappear.
    # Same rule as the incoming split above, so an item is never counted as
    # feed on the way in and not on the way out.
    other_transfer_out_rows = []
    for t in outgoing_transfers:
        row = {
            "date": t.date, "trnum": t.trnum, "dc_no": t.dc_no,
            "to_location": _transfer_to_location_name(t),
            "item": str(t.item), "item_id": t.item_id, "quantity": t.quantity, "rate": t.rate,
            "amount": (t.quantity or 0) * (t.rate or 0),
        }
        family = item_family(t.item)
        if family == "chicks":
            other_transfer_out_rows.append(row)
        elif family == "medicine":
            (medicine_return_rows if t.to_warehouse_id else medicine_transfer_out_rows).append(row)
        else:
            (feed_return_rows if t.to_warehouse_id else feed_transfer_out_rows).append(row)

    outgoing_med_transfers = (MedicineTransfer.objects.filter(from_batch=batch)
                              .prefetch_related("items__item").select_related("to_warehouse", "to_farm")
                              .order_by("date", "id"))
    for mt in outgoing_med_transfers:
        location_name = _transfer_to_location_name(mt)
        target = medicine_return_rows if mt.to_warehouse_id else medicine_transfer_out_rows
        for line in mt.items.all():
            target.append({
                "date": mt.date, "trnum": mt.trnum, "dc_no": mt.dc_no,
                "to_location": location_name, "item": str(line.item), "item_id": line.item_id,
                "quantity": line.quantity, "rate": line.rate,
                "amount": (line.quantity or 0) * (line.rate or 0),
            })
    for rows in (medicine_return_rows, medicine_transfer_out_rows):
        rows.sort(key=lambda r: (r["date"], r["trnum"] or ""))

    # Placement baseline for Opening Birds / Cum Mort% / Feed-per-bird below
    # is the Chick Placement total itself — BroilerBatch has no count field,
    # but every placement is a real Chick Placement Stock Transfer, so the
    # baseline is just the sum of those quantities, not a new data point.
    placement_total = sum((r["quantity"] or 0) for r in chick_rows)

    def _bags(qty, item):
        return (qty / item.kg_per_bag) if item and item.kg_per_bag else Decimal("0")

    sold_by_date = {}
    for bs in BirdSale.objects.filter(batch=batch).values("date").annotate(total=Sum("birds")):
        sold_by_date[bs["date"]] = bs["total"] or 0

    daily_entries = DailyEntry.objects.filter(batch=batch).select_related("feed_1", "feed_2").order_by("date", "id")
    mortality_rows = []
    cum_mortality = cum_culls = 0
    cum_feed_kg = Decimal("0")
    opening_birds = placement_total
    for de in daily_entries:
        cum_mortality += de.mortality
        cum_culls += de.culls
        sold = sold_by_date.get(de.date, 0)
        closing_birds = opening_birds - de.mortality - de.culls - sold
        feed_1_kg = de.feed_1_qty or Decimal("0")
        feed_2_kg = de.feed_2_qty or Decimal("0")
        cum_feed_kg += feed_1_kg + feed_2_kg
        avg_bw_kg = (de.avg_weight_gms or Decimal("0")) / Decimal("1000")
        mortality_rows.append({
            "date": de.date, "age": de.age_days,
            "opening_birds": opening_birds,
            "mortality": de.mortality,
            "mortality_pct": round(de.mortality / opening_birds * 100, 2) if opening_birds else 0,
            "culls": de.culls, "cum_mortality": cum_mortality,
            "cum_mortality_pct": round(cum_mortality / placement_total * 100, 2) if placement_total else 0,
            "sold_birds": sold, "closing_birds": closing_birds,
            "avg_weight_kg": round(avg_bw_kg, 3),
            "fcr": round(cum_feed_kg / (closing_birds * avg_bw_kg), 2) if closing_birds and avg_bw_kg else 0,
            "feed_1_name": de.feed_1.description if de.feed_1_id else "", "feed_1_kg": feed_1_kg,
            "feed_1_bags": round(_bags(feed_1_kg, de.feed_1), 2),
            "feed_2_name": de.feed_2.description if de.feed_2_id else "", "feed_2_kg": feed_2_kg,
            "feed_2_bags": round(_bags(feed_2_kg, de.feed_2), 2),
            # Combined across both feed slots -- on a changeover day (both
            # fed) Feed 1/Feed 2 above only show each type's own quantity,
            # with no single figure for how much was fed that day in total.
            "daily_total_kg": feed_1_kg + feed_2_kg,
            "daily_total_bags": round(_bags(feed_1_kg, de.feed_1) + _bags(feed_2_kg, de.feed_2), 2),
            "cum_feed_kg": cum_feed_kg,
            "feed_per_bird_g": round(cum_feed_kg * 1000 / placement_total, 2) if placement_total else 0,
            "balance_feed_kg": (de.feed_1_stock or 0) + (de.feed_2_stock or 0),
            "balance_feed_bags": round(_bags(de.feed_1_stock or Decimal("0"), de.feed_1)
                                       + _bags(de.feed_2_stock or Decimal("0"), de.feed_2), 2),
            "remarks": de.remarks,
        })
        opening_birds = closing_birds

    # Weekly subtotal rows, interleaved after every 7th daily row: state
    # columns (opening/closing/cumulative/balance/%) repeat the week's LAST
    # day; only the flow quantities (mortality, culls, sold, feed consumed)
    # are summed across the week.
    mortality_display = []
    for i in range(0, len(mortality_rows), 7):
        week_rows = mortality_rows[i:i + 7]
        mortality_display.extend({**r, "is_total": False} for r in week_rows)
        last = week_rows[-1]
        mortality_display.append({
            "is_total": True, "label": f"Week {i // 7 + 1} Total",
            "opening_birds": week_rows[0]["opening_birds"],
            "mortality": sum(r["mortality"] for r in week_rows),
            "mortality_pct": last["cum_mortality_pct"],
            "culls": sum(r["culls"] for r in week_rows),
            "cum_mortality": last["cum_mortality"], "cum_mortality_pct": last["cum_mortality_pct"],
            "sold_birds": sum(r["sold_birds"] for r in week_rows), "closing_birds": last["closing_birds"],
            "avg_weight_kg": last["avg_weight_kg"], "fcr": last["fcr"],
            "feed_1_kg": sum(r["feed_1_kg"] for r in week_rows), "feed_1_bags": sum(r["feed_1_bags"] for r in week_rows),
            "feed_2_kg": sum(r["feed_2_kg"] for r in week_rows), "feed_2_bags": sum(r["feed_2_bags"] for r in week_rows),
            "daily_total_kg": sum(r["daily_total_kg"] for r in week_rows),
            "daily_total_bags": sum(r["daily_total_bags"] for r in week_rows),
            "cum_feed_kg": last["cum_feed_kg"], "feed_per_bird_g": last["feed_per_bird_g"],
            "balance_feed_kg": last["balance_feed_kg"], "balance_feed_bags": last["balance_feed_bags"],
        })

    medicine_entries = MedicineVaccineEntry.objects.filter(batch=batch).select_related("item").order_by("date", "id")
    medicine_consumption_rows = [{
        "date": me.date, "age": me.age_days, "item": str(me.item) if me.item_id else "",
        "item_id": me.item_id,
        "quantity": me.qty, "stock": me.stock, "remarks": me.remarks,
    } for me in medicine_entries]

    bird_sales = (BirdSale.objects.filter(batch=batch).select_related("customer", "farmer")
                  .order_by("date", "id"))
    bird_sale_rows = [{
        "date": bs.date, "sale_no": bs.sale_no, "doc_no": bs.doc_no,
        "buyer_name": bs.customer.name if bs.customer_id else (bs.farmer.farmer_name if bs.farmer_id else ""),
        "birds": bs.birds, "net_weight": bs.net_weight, "avg_weight": bs.avg_weight,
        "rate": bs.rate, "round_off": bs.round_off, "amount": bs.amount,
        "vehicle": bs.vehicle, "driver": bs.driver, "remarks": bs.remarks,
    } for bs in bird_sales]

    # Feed Summary: per feed item, Purchase + Transfer In - Consumed -
    # Return - Transfer to Other Farms = Balance (Kg). Bucketed by item_code
    # (not the row tables' display string) so purchases, transfers, and
    # DailyEntry consumption of the same item always land in one bucket.
    feed_summary = {}

    def _feed_bucket(item_code):
        return feed_summary.setdefault(item_code, {"purchased": Decimal("0"), "transfer_in": Decimal("0"),
                                                    "consumed": Decimal("0"), "returned": Decimal("0"),
                                                    "transferred_out": Decimal("0")})

    for pi in purchase_items:
        # Feed only, for the same reason as the transfer legs below. The Feed
        # Purchase table above still lists every non-chick purchase made for
        # the flock — it is the flock's purchase register — but a medicine
        # bought straight to the farm is not feed stock to be balanced off.
        if item_family(pi.item) == "feed":
            _feed_bucket(pi.item.item_code)["purchased"] += (pi.rcv_qty or 0) + (pi.free_qty or 0)
    for t in transfers:
        if item_family(t.item) == "feed":
            _feed_bucket(t.item.item_code)["transfer_in"] += t.quantity or 0
    for t in outgoing_transfers:
        # Same split as the tables above: chicks and medicine are not feed
        # stock. A vaccine counted here as feed came in and was never eaten —
        # Daily Entry cannot consume it — so it left a balance that could
        # never be worked off, and held the batch open at settlement. It
        # balances under medicine instead (see _pending_item_balances).
        if item_family(t.item) != "feed":
            continue
        if t.to_warehouse_id:
            _feed_bucket(t.item.item_code)["returned"] += t.quantity or 0
        else:
            _feed_bucket(t.item.item_code)["transferred_out"] += t.quantity or 0
    for de in daily_entries:
        if de.feed_1_id:
            _feed_bucket(de.feed_1.item_code)["consumed"] += de.feed_1_qty or 0
        if de.feed_2_id:
            _feed_bucket(de.feed_2.item_code)["consumed"] += de.feed_2_qty or 0
    # Bucketed by item_code (stable key), but display the item name — and carry
    # the item id too, so the Management costing pass below can price
    # consumption at real purchase rates without a second lookup.
    feed_item_by_code = {
        i.item_code: i for i in Item.objects.filter(item_code__in=feed_summary.keys())
    }
    feed_summary_rows = [{
        "item": feed_item_by_code[item_code].description if item_code in feed_item_by_code else item_code,
        "item_id": feed_item_by_code[item_code].id if item_code in feed_item_by_code else None,
        **b,
        "balance": b["purchased"] + b["transfer_in"] - b["consumed"] - b["returned"] - b["transferred_out"],
    } for item_code, b in feed_summary.items()]

    # Bird-sale totals (reused by the Total row and the costing block)
    _bs_birds = sum(r["birds"] for r in bird_sale_rows)
    _bs_weight = sum(r["net_weight"] for r in bird_sale_rows)
    _bs_amount = sum(r["amount"] for r in bird_sale_rows)

    if fetch_type == "management":
        # Repriced here, once, before either the detail tables below or
        # _build_batch_costing read these rows — see _price_rows_for_
        # management's own docstring for why: a Management-basis Chick
        # Placement/Feed Transfer-In/Medicine Transfer-In row and the Total
        # Cost figures built from the same rows must never disagree about
        # what a transfer actually cost the company.
        items_by_id = Item.objects.in_bulk(
            {r["item_id"] for r in chick_rows + feed_rows + medicine_transfer_rows
             if r.get("item_id")}
        )
        _price_rows_for_management(chick_rows, items_by_id)
        _price_rows_for_management(feed_rows, items_by_id)
        _price_rows_for_management(medicine_transfer_rows, items_by_id)

        # Feed/medicine leaving the batch — a return to warehouse, or a
        # transfer on to another farm — priced at the same blended real rate
        # the batch itself just paid to bring that item in (see
        # _price_outgoing_rows_at_batch_cost's own docstring for why not
        # compute_issue_rate here).
        feed_rate_by_item = _item_rate_map(feed_rows)
        med_rate_by_item = _item_rate_map(medicine_transfer_rows)
        _price_outgoing_rows_at_batch_cost(feed_return_rows, feed_rate_by_item)
        _price_outgoing_rows_at_batch_cost(feed_transfer_out_rows, feed_rate_by_item)
        _price_outgoing_rows_at_batch_cost(medicine_return_rows, med_rate_by_item)
        _price_outgoing_rows_at_batch_cost(medicine_transfer_out_rows, med_rate_by_item)

    batch_costing = _build_batch_costing(
        batch, placement_total, cum_mortality, cum_culls, mortality_rows,
        chick_rows, feed_rows, feed_summary_rows, feed_return_rows,
        medicine_transfer_rows, medicine_consumption_rows, medicine_return_rows,
        bird_sale_rows, fetch_type=fetch_type, scheme_override=scheme_override,
        feed_transfer_out_rows=feed_transfer_out_rows,
        medicine_transfer_out_rows=medicine_transfer_out_rows,
    )

    # Dashboard KPI tiles + trend charts (Feed Consumption / Mortality) — as
    # of the batch's latest DailyEntry, from the same per-day mortality_rows
    # already computed above (pre weekly-interleave), not a new data source.
    last_entry = mortality_rows[-1] if mortality_rows else None
    dashboard = {
        "current_live_birds": last_entry["closing_birds"] if last_entry else placement_total,
        "avg_live_weight_kg": last_entry["avg_weight_kg"] if last_entry else Decimal("0"),
        "as_of_date": last_entry["date"] if last_entry else None,
        "feed_per_bird_g": last_entry["feed_per_bird_g"] if last_entry else 0,
        "chart": {
            "dates": [r["date"].strftime("%d %b") for r in mortality_rows],
            "daily_feed_kg": [float(r["feed_1_kg"] + r["feed_2_kg"]) for r in mortality_rows],
            "cum_feed_kg": [float(r["cum_feed_kg"]) for r in mortality_rows],
            "daily_mortality_pct": [float(r["mortality_pct"]) for r in mortality_rows],
            "cum_mortality_pct": [float(r["cum_mortality_pct"]) for r in mortality_rows],
            "fcr": [float(r["fcr"]) for r in mortality_rows],
        },
    }

    tables = {
        "chick_placement": chick_rows,
        "feed_purchase": feed_purchase_rows,
        "feed_transfer_in": feed_rows,
        "feed_return": feed_return_rows,
        "feed_transfer_out": feed_transfer_out_rows,
        "other_transfer_out": other_transfer_out_rows,
        "feed_summary": feed_summary_rows,
        "medicine_transfer_in": medicine_transfer_rows,
        "medicine_return": medicine_return_rows,
        "medicine_transfer_out": medicine_transfer_out_rows,
        "medicine_consumption": medicine_consumption_rows,
    }

    return {
        "batch_costing": batch_costing,
        "dashboard": dashboard,
        "table_totals": _table_totals(tables),
        "chick_placement": chick_rows,
        "feed_purchase": feed_purchase_rows,
        "feed_transfer_in": feed_rows,
        "feed_return": feed_return_rows,
        "feed_transfer_out": feed_transfer_out_rows,
        "other_transfer_out": other_transfer_out_rows,
        "feed_summary": feed_summary_rows,
        "medicine_transfer_in": medicine_transfer_rows,
        "medicine_return": medicine_return_rows,
        "medicine_transfer_out": medicine_transfer_out_rows,
        "mortality": mortality_display,
        "placement_total": placement_total,
        "medicine_consumption": medicine_consumption_rows,
        "bird_sales": bird_sale_rows,
        "totals": {
            "birds": _bs_birds,
            "net_weight": _bs_weight,
            "amount": _bs_amount,
            # Overall averages for the Total row: Avg Wt = weight/birds, Rate = amount/weight
            "avg_weight": _div(_bs_weight, _bs_birds).quantize(Decimal("0.01")),
            "avg_sale_rate": _div(_bs_amount, _bs_weight).quantize(Decimal("0.01")),
            "mortality": cum_mortality, "culls": cum_culls,
        },
    }


# The growing-charge block, laid out the way Batch Costing Information and
# Summary is: a label/value grid read down its columns — the growing charge
# itself, then incentives, then recoveries, then what is left to pay.
# ``None`` is a blank cell. Every key is a GrowingChargeSettlement field name,
# so a saved settlement and a scheme-derived preview fill the same grid.
_GC = lambda key, label, strong=False: (key, label, strong)
GC_STATEMENT_GRID = (
    (_GC("standard_growing_charges", "Standard Growing Charges"),
     _GC("sales_incentives", "Sales Incentive"),
     _GC("birds_shortage_amount", "Birds Shortage Recovery"),
     _GC("gc_paid_per_kg", "Growing Charge / Kg")),
    (_GC("gc_incentive_decentive", "Incentive / Decentive"),
     _GC("mortality_incentives", "Mortality Incentive"),
     _GC("fcr_deduction", "FCR Recovery"),
     _GC("grade", "Grade")),
    (_GC("actual_growing_charges", "Actual Growing Charges", True),
     _GC("fcr_incentives", "FCR Incentive"),
     _GC("mortality_deduction", "Mortality Decentive"),
     None),
    (None,
     _GC("summer_incentives", "Summer Incentive"),
     _GC("total_deduction", "Total Deductions", True),
     None),
    (None,
     _GC("total_incentives", "Total Incentives", True),
     None,
     _GC("amount_payable", "Amount Payable to Farmer", True)),
)


def _gc_statement(batch, scheme, report=None):
    """The growing charge itself, as the Growing Charge Master works it out.

    The statement used to stop at this batch's own cost roll-up and never show
    the charge it is named after — the scheme's standard GC rate, the slab-matched
    incentives and recoveries, and what the farmer is actually owed. All of that
    is already worked out by _gc_settlement_autofill against the master's slab
    tables, so it is read from there rather than restated here and left to drift.

    A settled batch shows what was settled: those figures are a signed snapshot
    and may have been adjusted by hand on the settlement form, so recomputing
    them would show the farmer a number nobody agreed to. An unsettled batch
    shows the scheme's own working, marked as a projection.
    """
    saved = (GrowingChargeSettlement.objects
             .select_related("scheme").filter(batch=batch).first())
    if saved:
        values = {f.name: getattr(saved, f.name) for f in GrowingChargeSettlement._meta.fields}
        scheme_used, settled = saved.scheme, saved
    elif scheme:
        values = _gc_settlement_autofill(batch, scheme, report=report)
        scheme_used, settled = scheme, None
    else:
        return None   # No scheme covers this batch — nothing to work the charge from.

    values["grade"] = values.get("grade") or ""
    rows = [[None if cell is None else
             {"label": cell[1], "amount": values.get(cell[0]), "strong": cell[2]}
             for cell in row]
            for row in GC_STATEMENT_GRID]
    return {"settled": settled, "scheme": scheme_used, "rows": rows}


@login_required
def broiler_batch_report(request):
    """One Batch's full growing history — feed purchase, chick placement,
    feed/medicine transfers-in and returns/transfers-out, a feed summary,
    daily mortality & feed consumption, medicine consumption, and bird
    sales (Broiler > Reports > Batch History Report).

    Feed Purchase has no batch/farm FK at all (only a Warehouse), so it's
    rolled up at the Branch level and bounded to the batch's growing
    window rather than claimed to be exact-to-batch. The Batch Costing
    Information and Summary block uses the Chick Placement total as the
    placement baseline and pulls Admin Cost / Grade from the batch's
    applicable GrowingChargeScheme (see _build_batch_costing).
    """
    from account.models import CompanyProfile

    batch_id = (request.GET.get("batch") or "").strip()
    # Filter-bar selections
    fetch_type = (request.GET.get("fetch_type") or "farmer").strip().lower()
    if fetch_type not in ("farmer", "management"):
        fetch_type = "farmer"
    book_no = (request.GET.get("book_no") or "").strip()
    export = (request.GET.get("export") or "display").strip().lower()
    schema_id = (request.GET.get("schema") or "").strip()

    batch = (scope_multi(request.user,
                         BroilerBatch.objects
                         .select_related("broiler_farm__branch",
                                         "broiler_farm__supervisor",
                                         "broiler_farm__farmer"),
                         farms="broiler_farm_id",
                         branches="broiler_farm__branch_id")
             .filter(id=batch_id).first()) if batch_id else None
    # A hand-picked Schema overrides the auto-matched Growing Charge Scheme.
    scheme_override = (GrowingChargeScheme.objects.filter(id=schema_id).first()
                       if schema_id.isdigit() else None)

    # Schema dropdown: only schemes whose master-defined date range covers the
    # batch's placement date (region-matched); auto-select the applicable one.
    schemes = records_in_reach(request.user,
                               GrowingChargeScheme.objects.filter(is_active=True))
    selected_schema_id = int(schema_id) if schema_id.isdigit() else None
    if batch:
        placement = _placement_date(batch)
        region_id = batch.broiler_farm.branch.region_id
        if placement:
            schemes = schemes.filter(region_id=region_id,
                                     from_date__lte=placement, to_date__gte=placement)
        else:
            schemes = schemes.filter(region_id=region_id)
        if selected_schema_id is None:
            matched = _match_growing_charge_scheme(batch, placement)
            selected_schema_id = matched.id if matched else None
    schemes = schemes.order_by("schema_name")

    report = (_build_batch_report(batch, fetch_type=fetch_type,
                                  scheme_override=scheme_override) if batch else None)
    # The growing charge is settled on the farmer's admin share whoever is
    # reading, so the Management report's roll-up cannot be handed over — let
    # _gc_statement build its own farmer-basis pass in that case.
    gc_statement = _gc_statement(
        batch,
        scheme_override or _match_growing_charge_scheme(batch, _placement_date(batch)),
        report=report if fetch_type == "farmer" else None,
    ) if batch else None

    return render(request, "broiler_batch_report.html", {
        "branches": branches_for(request.user, Branch.objects.order_by("branch_name")),
        "farms": farms_for(request.user, BroilerFarm.objects.select_related("branch").order_by("farm_name")),
        "batches": scope_multi(request.user,
                               BroilerBatch.objects.select_related("broiler_farm")
                               .order_by("-start_date", "-id"),
                               farms="broiler_farm_id",
                               branches="broiler_farm__branch_id"),
        "schemes": schemes,
        "batch": batch,
        "batch_requested": bool(batch_id),
        "report": report,
        "gc_statement": gc_statement,
        "company": CompanyProfile.get_solo(),
        "fetch_type": fetch_type,
        "fetch_type_label": "Management" if fetch_type == "management" else "Farmer",
        "book_no": book_no,
        "export": export,
        "selected_schema_id": selected_schema_id,
    })


# ---------------------------------------------------------------------------
# Live Flock Summary Report (Broiler > Reports)
# ---------------------------------------------------------------------------

def _breed_standard_at(breed_id, age):
    """The breed's standard row at `age` — exact, else the nearest row at or
    below it, carrying the curve forward.

    None when the age is below the curve's first row. It used to return that
    first row instead, so a flock on day 12 against a breed whose standards
    start at day 20 was measured against a 20-day-old bird and read as badly
    behind. A blank says "no standard for this age", which is true; a wrong
    number does not announce itself.
    """
    if not breed_id or age is None:
        return None
    return (BreedStandard.objects.filter(breed_id=breed_id, age__lte=age)
            .order_by("-age").first())


def _interp_standard(breed_id, key_field, target, out_field):
    """Read the breed's standard curve at a *value* of `key_field` instead of at
    an age — e.g. "what's the standard cum_feed when body_weight = X", or the
    reverse. Walks the curve ordered by age (both body_weight and cum_feed rise
    with age) and linearly interpolates `out_field` where `key_field` crosses
    `target`; clamps to the end rows outside the curve. Returns a Decimal, or
    None when the breed has no usable rows."""
    if not breed_id or target is None:
        return None
    rows = [(Decimal(str(k)), Decimal(str(v)))
            for k, v in BreedStandard.objects.filter(breed_id=breed_id)
            .order_by("age").values_list(key_field, out_field)
            if k is not None and v is not None]
    if not rows:
        return None
    target = Decimal(str(target))
    if target <= rows[0][0]:
        return rows[0][1]
    if target >= rows[-1][0]:
        return rows[-1][1]
    for (k0, v0), (k1, v1) in zip(rows, rows[1:]):
        if k0 <= target <= k1:
            if k1 == k0:
                return v0
            return v0 + (v1 - v0) * (target - k0) / (k1 - k0)
    return rows[-1][1]


def _flock_valuation_remark(*, not_started, avg_bwt, std_bwt, fcr, std_fcr,
                            feed_con, std_feed_at_bwt, mort_pct, gap_days):
    """Auto-compose a one-line valuation of a live flock from its own numbers:
    an overall verdict (On Track / Watch / Behind / Critical) plus the drivers
    (weight vs std, feed vs the standard-for-that-weight, FCR vs std, mortality,
    data freshness). Purely derived — no stored field."""
    if not_started:
        return "Not Started — chicks placed, no daily entry yet"

    f = lambda x: float(x) if x is not None else None
    avg_bwt, std_bwt, fcr, std_fcr = f(avg_bwt), f(std_bwt), f(fcr), f(std_fcr)
    feed_con, std_feed_at_bwt, mort_pct = f(feed_con), f(std_feed_at_bwt), f(mort_pct)

    parts, penalty = [], 0
    # Body weight vs the age-standard
    if std_bwt and avg_bwt:
        dev = (avg_bwt - std_bwt) / std_bwt * 100
        if dev <= -20:
            parts.append(f"B.Wt {abs(dev):.0f}% below std"); penalty += 3
        elif dev <= -10:
            parts.append(f"B.Wt {abs(dev):.0f}% below std"); penalty += 2
        elif dev >= 10:
            parts.append(f"B.Wt {dev:.0f}% above std")
        else:
            parts.append("B.Wt on target")
    # Feed used vs what the standard bird eats to reach the SAME weight
    if std_feed_at_bwt and feed_con:
        fe = (feed_con - std_feed_at_bwt) / std_feed_at_bwt * 100
        if fe >= 15:
            parts.append(f"over-fed {fe:.0f}% for weight"); penalty += 2
        elif fe >= 8:
            parts.append(f"over-fed {fe:.0f}% for weight"); penalty += 1
        elif fe <= -10:
            parts.append(f"under-fed {abs(fe):.0f}% for weight")
    # FCR vs std
    if std_fcr and fcr:
        if fcr > std_fcr * 1.10:
            parts.append("FCR well above std"); penalty += 2
        elif fcr > std_fcr * 1.03:
            parts.append("FCR above std"); penalty += 1
        elif fcr < std_fcr * 0.97:
            parts.append("FCR better than std")
    # Mortality
    if mort_pct is not None:
        if mort_pct >= 8:
            parts.append(f"high mortality {mort_pct:.1f}%"); penalty += 3
        elif mort_pct >= 5:
            parts.append(f"mortality {mort_pct:.1f}%"); penalty += 1
    # Data freshness
    if gap_days and gap_days >= 2:
        parts.append(f"entries {gap_days}d stale"); penalty += 1

    verdict = ("Critical" if penalty >= 5 else "Behind" if penalty >= 3
               else "Watch" if penalty >= 1 else "On Track")
    return f"{verdict} — " + ("; ".join(parts) if parts else "all metrics near standard")


def _live_flock_row(batch, today, engine=None):
    """One report row for a live flock, reusing the batch report engine plus
    the age/feed-outlook columns the fleet view needs.

    ``engine`` is this flock's entry from ``_flock_engine_context``; the page
    reads it for every flock at once, a single call reads it for the one."""
    from inventory.models import StockTransfer
    if engine is None:
        engine = _flock_engine_context([batch], {batch.id: today})[batch.id]

    report = _build_batch_report(batch, fetch_type="management")
    bc = report["batch_costing"]
    farm = batch.broiler_farm

    placed = _num(bc.get("chicks_placed"))
    mort = _num(bc.get("mortality"))
    culls = _num(bc.get("culls"))
    sold = _num(bc.get("sold_birds"))
    placement_date = bc.get("placement_date") or batch.start_date
    actual_age = (today - placement_date).days if placement_date else 0

    # latest daily entry + gap
    entries = list(DailyEntry.objects.filter(batch=batch).order_by("-date")[:3])
    latest = entries[0].date if entries else None
    gap_days = (today - latest).days if latest else None
    # The flock's age on the day it was last recorded, not today's. Read beside
    # the entry date it belongs to, it says how old the birds were when that
    # reading was taken — Actual Age keeps moving while the entries stop, so on
    # a flock that has not been recorded for a week the two differ by the gap.
    latest_age = (latest - placement_date).days if (latest and placement_date) else None

    # last *body-weight* reading (skip days with no weight taken) + its gap
    last_wt = (DailyEntry.objects.filter(batch=batch, avg_weight_gms__gt=0)
               .order_by("-date").first())
    avg_bwt = last_wt.avg_weight_gms if last_wt else Decimal("0")
    last_bwt_date = last_wt.date if last_wt else None
    last_bwt_gap = (today - last_bwt_date).days if last_bwt_date else None

    # recent daily feed rate (last <=3 entries), fallback to overall
    feed_consumed = _num(bc.get("feed_consumed"))
    recent = sum((_num(e.feed_1_qty) + _num(e.feed_2_qty)) for e in entries)
    daily_rate = (recent / len(entries)) if entries else (
        feed_consumed / actual_age if actual_age else Decimal("0"))

    # farm<->farm feed movements (subset of the engine's in/out)
    feed_item_ids = list(feed_items().values_list("id", flat=True))
    transfer_in_farms = StockTransfer.objects.filter(
        to_batch=batch, from_location_type="farm", item_id__in=feed_item_ids
    ).aggregate(t=Sum("quantity"))["t"] or Decimal("0")
    # The costing engine counts this now, so the settlement tab and this panel
    # cannot drift apart: they disagreed for exactly as long as each worked it
    # out for itself, one of them forgetting that feed passed to another farm
    # has also left.
    transfer_out_farms = _num(bc.get("feed_transfer_out"))

    feed_sent = _num(bc.get("feed_sent"))
    feed_return = _num(bc.get("feed_return"))
    feed_balance = feed_sent - feed_consumed - feed_return - transfer_out_farms

    std = _breed_standard_at(batch.breed_id, actual_age)
    std_bwt = std.body_weight if std else None   # grams (matches Avg B.Wt in grams)
    std_fcr = std.fcr if std else None
    # cum_feed is per-bird grams -> total kg = cum_feed(g) x birds / 1000 (matches Feed Con in kg)
    std_feed_con = (std.cum_feed * placed / Decimal("1000")) if std else None
    # What the standard says the flock should have eaten by now is for the
    # birds that were there each day: a bird lifted or lost stops eating the
    # standard from the next day, so placed x cum_feed overstated it for every
    # flock that had lost birds. Where the daily standard is missing a day the
    # cumulative figure above stands, rather than inventing one.
    std_kg = fr_engine.standard_intake_to_date(
        engine["daily_std"], placed, engine["departures"], actual_age)
    if std_kg is not None:
        std_feed_con = std_kg

    # Weight-adjusted (age-independent) standards: read the curve at the flock's
    # ACTUAL weight/feed rather than its age. "Std Feed @ B.Wt" = the cum_feed a
    # standard bird eats to reach the birds' current body weight; "Std B.Wt @
    # Feed" = the body weight a standard bird has after eating the feed actually
    # consumed per bird. Lets you judge feed efficiency independent of how far
    # the flock is ahead/behind on age.
    actual_feed_per_bird = (feed_consumed * Decimal("1000") / placed) if placed else None  # g/bird
    std_feed_at_bwt_g = _interp_standard(batch.breed_id, "body_weight", avg_bwt, "cum_feed")   # g/bird
    std_feed_at_bwt = (std_feed_at_bwt_g * placed / Decimal("1000")) if std_feed_at_bwt_g is not None else None  # total kg
    std_bwt_at_feed = _interp_standard(batch.breed_id, "cum_feed", actual_feed_per_bird, "body_weight")  # g/bird

    # Live-flock metrics on the CURRENT weight on hand (sold weight + current
    # live weight = available birds x last body weight), not the sale-only
    # weight — so a still-growing flock shows real FCR/CFCR/PC/Kg instead of 0
    # (no sales) or a blown-up CFCR (feed / tiny mortality weight). For a sold-
    # out flock live_weight is 0, so this reduces to the sale-based figures.
    available = placed - mort - culls - sold
    # What the birds still on the farm are worth per head: whichever reading
    # came last, the scale or the weighbridge.
    #
    # A weighing is a hand-taken sample and is not always kept up — one flock
    # here last recorded 82 g while lifting birds at 2.27 kg, and valuing what
    # is still standing by that sample priced it at a twenty-seventh of its
    # weight, which then ran through the FCR, the CFCR and the cost per kilo
    # beside it. The lifting's own average, dated against the weighing's, is
    # the same rule the Production Cost report follows; a day they share goes
    # to the weighbridge, which is a whole lorry rather than a handful of
    # birds. The Avg B.Wt column still reports the weighing itself.
    last_sale_row = (BirdSale.objects
                     .filter(batch=batch, birds__gt=0, net_weight__gt=0)
                     .order_by("-date", "-id")
                     .values("date", "birds", "net_weight").first())
    readings = []
    if last_sale_row:
        readings.append((last_sale_row["date"], 1,
                         _div(_num(last_sale_row["net_weight"]),
                              _num(last_sale_row["birds"])
                              ).quantize(Decimal("0.0001"))))
    if last_bwt_date:
        readings.append((last_bwt_date, 0, avg_bwt / Decimal("1000")))
    per_bird_kg = max(readings)[2] if readings else Decimal("0")
    live_weight_kg = available * per_bird_kg
    sold_weight = _num(bc.get("sold_weight"))
    mortality_weight = _num(bc.get("mortality_weight"))
    total_weight_now = sold_weight + live_weight_kg
    total_prod_cost = _num(bc.get("total_production_cost"))

    m_pc_kg = (_div(total_prod_cost, total_weight_now) if total_weight_now > 0
               else _num(bc.get("production_cost_per_kg"))).quantize(Decimal("0.01"))
    fcr_val = _div(feed_consumed, total_weight_now).quantize(Decimal("0.001")) if total_weight_now > 0 else Decimal("0")
    cfcr_val = (_div(feed_consumed, total_weight_now + mortality_weight).quantize(Decimal("0.001"))
                if (total_weight_now + mortality_weight) > 0 else Decimal("0"))

    # EEF: keep the engine's sale-based value once the flock has sales (uses
    # mean lifting age); for a still-growing flock compute it on current values.
    if sold_weight > 0:
        eef_val = _num(bc.get("eef"))
    elif actual_age and fcr_val:
        surviving = sold + available
        livability = _div(surviving * 100, placed)
        avg_wt_kg = _div(total_weight_now, surviving)
        eef_val = _div(livability * avg_wt_kg * 100, Decimal(str(actual_age)) * fcr_val).quantize(Decimal("0.01"))
    else:
        eef_val = Decimal("0")

    q2 = Decimal("0.01")
    remark = _flock_valuation_remark(
        not_started=bool(placed > 0 and latest is None),
        avg_bwt=avg_bwt, std_bwt=std_bwt, fcr=fcr_val, std_fcr=std_fcr,
        feed_con=feed_consumed, std_feed_at_bwt=std_feed_at_bwt,
        mort_pct=_num(bc.get("total_mort_pct")), gap_days=gap_days)

    # --- Feed phase + Max Feed Qty (kg/bird) changeover, matching Daily Entry ---
    from broiler.models import BirdSale as _BirdSale
    phase = resolve_feed_phase(batch, today, actual_age)
    phase_name = phase.get("phase_name") if phase else ""
    next_phase = phase.get("next_name") if phase else ""
    phase_cap = phase_cum_bird = None
    phase_cap_reached = False
    if phase:
        cap = _num(phase.get("max_feed_qty"))
        phase_cap = cap if cap > 0 else None
        item_id = phase.get("feed_item")
        if item_id and phase_cap:
            agg = DailyEntry.objects.filter(batch=batch).aggregate(
                f1=Sum("feed_1_qty", filter=Q(feed_1_id=item_id)),
                f2=Sum("feed_2_qty", filter=Q(feed_2_id=item_id)))
            item_kg = _num(agg["f1"]) + _num(agg["f2"])
            figs = engine["figs"]
            required = figs["required"].get(item_id) if figs else None
            if required:
                # Against the engine's requirement, not the survivors: feed
                # eaten by birds that have since left is part of what was
                # eaten, so feed over survivors called a flock that had lost
                # birds "at cap" long before it was. Feed past an earlier
                # feed's requirement counts too. Shown per bird owed the cap.
                phase_cap_reached, ratio = fr_engine.cap_position(
                    item_kg, required, figs["carry"].get(item_id, Decimal("0")))
                phase_cum_bird = (ratio * phase_cap).quantize(Decimal("0.001"))
            else:
                denom = available if available > 0 else placed
                phase_cum_bird = (item_kg / denom).quantize(Decimal("0.001")) if denom else None
                phase_cap_reached = bool(phase_cum_bird and phase_cum_bird >= phase_cap)

    # --- Actual feed eaten per SURVIVING bird (bird-day weighted) ---
    sold_by_date = {}
    for _bs in _BirdSale.objects.filter(batch=batch).values("date").annotate(t=Sum("birds")):
        sold_by_date[_bs["date"]] = _bs["t"] or 0
    _alive = int(placed)
    _cum_pb = Decimal("0")
    _last_day_pb = None
    for _de in DailyEntry.objects.filter(batch=batch).order_by("date", "id"):
        _fd = _num(_de.feed_1_qty) + _num(_de.feed_2_qty)
        _last_day_pb = (_fd / Decimal(_alive) * Decimal("1000")) if _alive > 0 and _fd else Decimal("0")
        _cum_pb += _last_day_pb
        _alive -= (_de.mortality or 0) + (_de.culls or 0) + sold_by_date.get(_de.date, 0)
    act_feed_bird_live = _cum_pb.quantize(q2)
    # The most recently recorded day's own feed/bird — the last loop
    # iteration above, since entries are walked oldest to newest. None (not
    # zero) when the batch has no daily entry yet, so the column reads "-"
    # rather than claiming a day that was never recorded consumed nothing.
    actual_current_day_feed_bird = _last_day_pb.quantize(q2) if _last_day_pb is not None else None
    std_feed_bird_daily = std.feed_intake if std else None

    return {
        "branch": farm.branch.branch_name if farm.branch_id else "",
        "line": farm.line or "",
        "supervisor": farm.supervisor.name if farm.supervisor_id else "",
        "farmer": farm.farmer.farmer_name if farm.farmer_id else "",
        "batch": batch.batch_name,
        "batch_id": batch.id,
        "farm_id": farm.id,
        "book_no": batch.book_number or "",
        "actual_age": actual_age,
        "placement_date": placement_date,
        "lifting_start": bc.get("sale_start_date"),
        "mean_age": bc.get("mean_age"),
        "latest_entry": latest, "latest_entry_age": latest_age, "gap_days": gap_days,
        "not_started": bool(placed > 0 and latest is None),
        "housed": placed, "mort": mort,
        "mort_pct": _num(bc.get("total_mort_pct")),
        "cull": culls, "cull_pct": _div(culls * 100, placed).quantize(q2),
        "sold_birds": sold, "sold_weight": _num(bc.get("sold_weight")),
        "available": available, "available_weight": live_weight_kg.quantize(q2),
        "std_bwt": std_bwt, "avg_bwt": avg_bwt,
        "std_bwt_at_feed": std_bwt_at_feed.quantize(q2) if std_bwt_at_feed is not None else None,
        "last_bwt_date": last_bwt_date, "last_bwt_gap": last_bwt_gap,
        "std_fcr": std_fcr, "fcr": fcr_val, "cfcr": cfcr_val, "eef": eef_val,
        "m_pc_kg": m_pc_kg,
        "m_pc_bird": bc.get("prod_cost_per_bird"),
        "feed_transferred": feed_sent, "transfer_in_farms": transfer_in_farms,
        "std_feed_con": std_feed_con, "std_feed_con_bird": std.cum_feed if std else None,
        "feed_con": feed_consumed,
        "std_feed_at_bwt": std_feed_at_bwt.quantize(q2) if std_feed_at_bwt is not None else None,
        "std_feed_at_bwt_bird": std_feed_at_bwt_g.quantize(q2) if std_feed_at_bwt_g is not None else None,
        "transfer_out_farms": transfer_out_farms, "feed_balance": feed_balance,
        "feed_balance_days": _div(feed_balance, daily_rate).quantize(q2) if daily_rate else Decimal("0"),
        "next_3_days_feed": (daily_rate * 3).quantize(q2),
        # --- mirrors of Daily Entry feed metrics ---
        "feed_phase": phase_name, "next_phase": next_phase,
        "phase_cap": phase_cap, "phase_cum_bird": phase_cum_bird,
        "phase_cap_reached": phase_cap_reached,
        "act_feed_bird_live": act_feed_bird_live,
        "actual_current_day_feed_bird": actual_current_day_feed_bird,
        "std_feed_bird_daily": std_feed_bird_daily,
        "remark": remark, "remark_verdict": remark.split(" — ")[0],
    }


@login_required
def live_flock_summary_report(request):
    """Broiler > Reports > Live Flock Summary — one row per live/ongoing flock."""
    from account.models import CompanyProfile

    region_id = (request.GET.get("region") or "").strip()
    branch_id = (request.GET.get("branch") or "").strip()
    supervisor_id = (request.GET.get("supervisor") or "").strip()
    breed_id = (request.GET.get("breed") or "").strip()

    batches = (BroilerBatch.objects.filter(end_date__isnull=True, is_closed=False)
               .select_related("broiler_farm__branch", "broiler_farm__supervisor",
                               "broiler_farm__farmer", "breed")
               .order_by("broiler_farm__branch__branch_name", "batch_name"))
    batches = scope_multi(request.user, batches,
                          farms="broiler_farm_id",
                          branches="broiler_farm__branch_id")
    if branch_id.isdigit():
        batches = batches.filter(broiler_farm__branch_id=branch_id)
    elif region_id.isdigit():
        batches = batches.filter(broiler_farm__branch__region_id=region_id)
    if supervisor_id.isdigit():
        batches = batches.filter(broiler_farm__supervisor_id=supervisor_id)
    if breed_id.isdigit():
        batches = batches.filter(breed_id=breed_id)

    today = timezone.localdate()
    # Every flock's transfers are priced from the same few warehouses: read once.
    batches = list(batches)
    # The feed engine's inputs for every flock at once, not three queries each.
    engine = _flock_engine_context(batches, {b.id: today for b in batches})
    with reuse_ledger_reads():
        rows = [_live_flock_row(b, today, engine.get(b.id)) for b in batches]
    # Oldest flock first, as on the Production Cost report: the birds nearest
    # to going out lead the page and the ones just placed sit at the bottom.
    # Branch and batch only settle a tie now, and a flock whose placement was
    # never recorded has no age to sort by, so it goes last rather than
    # heading the report as a null would.
    rows.sort(key=lambda r: (r["placement_date"] is None,
                             r["placement_date"] or date.max,
                             r["branch"], r["batch"]))

    return render(request, "live_flock_summary_report.html", {
        "rows": rows,
        "today": today,
        "regions": Region.objects.order_by("description"),
        "branches": branches_for(request.user, Branch.objects.order_by("branch_name")),
        "supervisors": supervisors_for(request.user, Supervisor.objects.order_by("name")),
        "breeds": Breed.objects.filter(is_active=True).order_by("description"),
        "region_id": region_id, "branch_id": branch_id,
        "supervisor_id": supervisor_id, "breed_id": breed_id,
        "company": CompanyProfile.get_solo(),
    })


def _haversine_km(lat1, lon1, lat2, lon2):
    """Great-circle distance in km between two lat/long points; None if any
    coordinate is missing."""
    if None in (lat1, lon1, lat2, lon2):
        return None
    import math
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return r * 2 * math.asin(math.sqrt(a))


def _cum_act_feed_per_bird_map(batch, placed, BirdSale):
    """Per batch: the running sum of each of its days' own Act Feed/Bird
    (that day's feed intake over that day's opening bird count), keyed by
    date — i.e. the cumulative of the daily actual, not total feed to date
    over the original placed count. The two diverge as a flock shrinks: the
    latter understates what the birds still standing were actually fed,
    since it spreads every day's feed back over the day-one headcount."""
    q2 = Decimal("0.01")
    out = {}
    if not batch:
        return out
    entries = list(DailyEntry.objects.filter(batch=batch).order_by("date", "id")
                    .values("date", "mortality", "culls", "feed_1_qty", "feed_2_qty"))
    from django.db.models import Sum as _Sum
    sold_by_date = {
        r["date"]: _num(r["b"]) for r in
        BirdSale.objects.filter(batch=batch).values("date").annotate(b=_Sum("birds"))
    }
    opening = placed
    cum = Decimal("0")
    for row in entries:
        feed_con = _num(row["feed_1_qty"]) + _num(row["feed_2_qty"])
        cum += _div(feed_con * 1000, opening)
        out[row["date"]] = cum.quantize(q2)
        opening = opening - _num(row["mortality"]) - _num(row["culls"]) - sold_by_date.get(row["date"], Decimal("0"))
    return out


def _reading_on(readings, on_date):
    """The last value in a ``[(date, value)]`` list at or before ``on_date``."""
    found = Decimal("0")
    for when, value in readings:
        if when > on_date:
            break
        found = value
    return found


def _flock_weight_readings(batch, cache=None):
    """``(per-bird kg by date, cumulative mortality weight by date)`` for a flock.

    Both are running lists in date order, so a row can ask for its own day
    without a query of its own — a register prints a hundred rows and would
    otherwise walk the flock a hundred times.

    The per-bird figure takes whichever reading is the more recent on each day:
    a weighing, or the average a lifting came out at. The mortality weight
    charges each day's losses at the weight standing on that day, which is the
    definition ``_build_batch_costing`` uses — an early loss weighs almost
    nothing, and pricing it at a finished bird's weight is what made this
    report's CFCR disagree with every other page in the ERP.
    """
    if cache is not None and batch and batch.id in cache:
        return cache[batch.id]
    if not batch:
        return [], []

    from broiler.models import BirdSale as _BS

    weighings = list(DailyEntry.objects
                     .filter(batch=batch, avg_weight_gms__gt=0)
                     .order_by("date", "id")
                     .values_list("date", "avg_weight_gms"))
    liftings = list(_BS.objects.filter(batch=batch, birds__gt=0, net_weight__gt=0)
                    .order_by("date", "id")
                    .values_list("date", "birds", "net_weight"))
    readings = [(d, _num(g) / Decimal("1000")) for d, g in weighings]
    readings += [(d, (_num(w) / _num(b)).quantize(Decimal("0.0001")))
                 for d, b, w in liftings]
    # Sorted by date, and a lifting settles a day it shares with a weighing:
    # a whole lorry against a handful of birds.
    readings.sort(key=lambda r: r[0])

    per_bird, running = [], Decimal("0")
    for when, value in readings:
        running = value
        if per_bird and per_bird[-1][0] == when:
            per_bird[-1] = (when, running)
        else:
            per_bird.append((when, running))

    mort_by_date, carried = [], Decimal("0")
    for when, dead, grams in (DailyEntry.objects.filter(batch=batch)
                              .order_by("date", "id")
                              .values_list("date", "mortality", "avg_weight_gms")):
        weight = _num(grams) / Decimal("1000") or _reading_on(per_bird, when)
        carried += _num(dead) * weight
        if mort_by_date and mort_by_date[-1][0] == when:
            mort_by_date[-1] = (when, carried)
        else:
            mort_by_date.append((when, carried))

    out = (per_bird, mort_by_date)
    if cache is not None and batch:
        cache[batch.id] = out
    return out


def _day_record_row(e, sel_date, feed_ids, chick_ids, placed_cache, StockTransfer,
                    BirdSale, cum_act_cache=None, bwt_cache=None):
    """One Day Record row for a single DailyEntry `e` recorded on `sel_date`.
    Everything on the day (mort/cull/sold/feed) plus the cumulative figures to
    that date and the breed-standard comparison. Image/disease/entry-geo columns
    are returned blank — not yet captured on the daily entry."""
    from django.db.models import Sum as _Sum
    batch, farm = e.batch, e.farm
    q2 = Decimal("0.01")

    # chicks placed for this batch (chick-category stock transfers into it)
    if batch and batch.id not in placed_cache:
        placed_cache[batch.id] = _num(StockTransfer.objects.filter(
            to_batch_id=batch.id, item_id__in=chick_ids).aggregate(t=_Sum("quantity"))["t"])
    placed = placed_cache.get(batch.id, Decimal("0")) if batch else Decimal("0")

    if cum_act_cache is not None and batch and batch.id not in cum_act_cache:
        cum_act_cache[batch.id] = _cum_act_feed_per_bird_map(batch, placed, BirdSale)

    def _de_agg(flt):
        r = DailyEntry.objects.filter(**flt).aggregate(
            m=_Sum("mortality"), c=_Sum("culls"),
            f1=_Sum("feed_1_qty"), f2=_Sum("feed_2_qty"))
        return _num(r["m"]), _num(r["c"]), _num(r["f1"]) + _num(r["f2"])

    def _sale_agg(flt):
        r = BirdSale.objects.filter(**flt).aggregate(b=_Sum("birds"), w=_Sum("net_weight"))
        return _num(r["b"]), _num(r["w"])

    mort_before, cull_before, _feed_before = _de_agg({"batch": batch, "date__lt": sel_date})
    _mort_upto, _cull_upto, feed_upto = _de_agg({"batch": batch, "date__lte": sel_date})
    sold_before, _soldw_before = _sale_agg({"batch": batch, "date__lt": sel_date})
    sold_today, soldw_today = _sale_agg({"batch": batch, "date": sel_date})
    sold_upto, soldw_upto = _sale_agg({"batch": batch, "date__lte": sel_date})

    mort_today = _num(e.mortality)
    cull_today = _num(e.culls)
    cum_mort = mort_before + mort_today          # cumulative mortality to date
    cum_cull = cull_before + cull_today

    opening = placed - mort_before - cull_before - sold_before   # birds alive at day start
    balance = opening - mort_today - cull_today - sold_today      # closing birds for the day

    avg_bwt = _num(e.avg_weight_gms)
    age = e.age_days
    std = _breed_standard_at(batch.breed_id if batch else None, age)
    std_bwt = std.body_weight if std else None
    std_fcr = std.fcr if std else None

    # feed movement on the day
    feed_con = _num(e.feed_1_qty) + _num(e.feed_2_qty)
    feed_stock = _num(e.feed_1_stock) + _num(e.feed_2_stock)     # closing stock
    prev = (DailyEntry.objects.filter(batch=batch, date__lt=sel_date)
            .order_by("-date", "-id").first())
    feed_ob = (_num(prev.feed_1_stock) + _num(prev.feed_2_stock)) if prev else Decimal("0")
    feed_in = _num(StockTransfer.objects.filter(
        to_batch=batch, item_id__in=feed_ids, date=sel_date).aggregate(t=_Sum("quantity"))["t"])
    feed_out = _num(StockTransfer.objects.filter(
        from_batch=batch, item_id__in=feed_ids, date=sel_date).aggregate(t=_Sum("quantity"))["t"])

    # FCR / CFCR on the weight produced to date — live plus sold — as the Live
    # Flock Summary and the Production Cost report measure it.
    #
    # Two readings feed this, both taken as at *this row's* date, because the
    # row is a position on a day and not a summary of the flock:
    #
    #   per_bird_kg   what a standing bird weighs — the last weighing on or
    #                 before the day, or the last lifting's own average if that
    #                 came later. Read off this row alone, a day with no
    #                 weighing valued the whole flock at nothing, and every
    #                 ratio on the row with it.
    #   mort_weight   what the birds that died weighed, each day's losses at
    #                 that day's own weight. Valuing them all at today's weight
    #                 charged a chick lost in week one with a finished bird's
    #                 carcass: this flock's 151 deaths came to 320 kg against
    #                 the 55 kg the costing engine has, and its CFCR read 1.55
    #                 where every other report says 1.66.
    per_bird_kg, mort_by_date = _flock_weight_readings(batch, bwt_cache)
    per_bird = _reading_on(per_bird_kg, sel_date)
    live_weight = balance * per_bird
    total_weight = live_weight + soldw_upto
    mort_weight = _reading_on(mort_by_date, sel_date)
    fcr = _div(feed_upto, total_weight).quantize(Decimal("0.001")) if total_weight > 0 else Decimal("0")
    cfcr = (_div(feed_upto, total_weight + mort_weight).quantize(Decimal("0.001"))
            if (total_weight + mort_weight) > 0 else Decimal("0"))

    farmer = farm.farmer if farm and farm.farmer_id else None
    batch_no = ""
    if batch and batch.batch_name and "-" in batch.batch_name:
        tail = batch.batch_name.rsplit("-", 1)[-1]
        batch_no = tail if tail.isdigit() else ""

    # field-captured attachments / geo (mobile app populates; may be blank)
    from broiler.models import BroilerDisease
    diseases = list(BroilerDisease.objects.filter(batch=batch, diagnosed_date=sel_date)
                    .exclude(disease_name="").values_list("disease_name", flat=True)) if batch else []
    farm_lat = farm.farm_latitude if farm else None
    farm_lon = farm.farm_longitude if farm else None
    diff_km = _haversine_km(farm_lat, farm_lon, e.entry_latitude, e.entry_longitude)

    return {
        "farm_code": farm.farm_code if farm else "",
        "farmer": farmer.farmer_name if farmer else "",
        "batch": batch.batch_name if batch else "",
        "batch_no": batch_no,
        "supervisor": (e.supervisor.name if e.supervisor_id
                       else farm.supervisor.name if farm and farm.supervisor_id else ""),
        "age": age,
        "placed": placed, "opening": opening,
        "mort": mort_today,
        "mort_pct": _div(mort_today * 100, opening).quantize(q2),
        "mort_image": e.mort_image.url if e.mort_image else "",
        "cum_mort": cum_mort,
        "cum_mort_pct": _div(cum_mort * 100, placed).quantize(q2),
        "culls": cull_today, "cull_image": e.cull_image.url if e.cull_image else "",
        "sold": sold_today, "sold_wt": soldw_today.quantize(q2),
        "balance": balance,
        "std_bwt": std_bwt, "avg_bwt": avg_bwt,
        "std_fcr": std_fcr, "fcr": fcr, "cfcr": cfcr,
        "feed_ob": feed_ob.quantize(q2), "feed_in": feed_in.quantize(q2),
        "feed_out": feed_out.quantize(q2), "feed_con": feed_con.quantize(q2),
        "feed_stock": feed_stock.quantize(q2),
        "cum_feed": feed_upto.quantize(q2),
        "feed_images": e.feed_image.url if e.feed_image else "",
        # --- extra columns for the Farm Detailed Daily Entry report ---
        "entry_date": e.date,
        "book_no": batch_no,
        # T. Birds / T. Weight = total (cumulative) birds/weight sold to date.
        "t_birds": sold_upto, "t_weight": soldw_upto.quantize(q2),
        "feed_1_item": e.feed_1.description if e.feed_1_id else "",
        "feed_1_con": _num(e.feed_1_qty).quantize(q2),
        "feed_2_item": e.feed_2.description if e.feed_2_id else "",
        "feed_2_con": _num(e.feed_2_qty).quantize(q2),
        # g/bird, cumulative: the running sum of each day's own Act Feed/Bird,
        # not feed_upto/placed — that would spread every day's feed back over
        # the day-one headcount, understating it once the flock has shrunk.
        "cum_feed_per_bird": (cum_act_cache.get(batch.id, {}).get(sel_date, Decimal("0"))
                               if cum_act_cache is not None and batch
                               else _div(feed_upto * 1000, placed).quantize(q2)),
        "std_feed_per_bird": std.feed_intake if std else None,              # g/bird/day standard
        "act_feed_per_bird": _div(feed_con * 1000, opening).quantize(q2),   # g/bird today
        "std_cum_feed_per_bird": std.cum_feed if std else None,             # g/bird cumulative, standard
        "line": farm.line if farm else "",
        "branch": farm.branch.branch_name if farm and farm.branch_id else "",
        "farmer_contact": (farmer.mobile_no or farmer.phone_no or "") if farmer else "",
        "entry_time": e.entry_time,
        "entry_by": str(e.entry_by) if e.entry_by_id else "",
        "remarks": e.remarks or "",
        "diseases_name": ", ".join(diseases),
        "farm_location": (f"{farm_lat}, {farm_lon}"
                          if farm_lat is not None and farm_lon is not None else ""),
        "entry_location": (f"{e.entry_latitude}, {e.entry_longitude}"
                           if e.entry_latitude is not None and e.entry_longitude is not None else ""),
        "diff_km": round(diff_km, 3) if diff_km is not None else "",
    }


@login_required
def day_record_report(request):
    """Broiler > Reports > Day Record Report — one row per daily entry recorded
    on the selected date across all farms: that day's mortality/culls/sales,
    body weight vs breed standard, and feed movement (opening/in/out/consumed/
    stock/cumulative), with a Total footer. Image, disease and entry-location
    columns are shown but not yet captured on the daily entry (blank for now)."""
    from account.models import CompanyProfile
    from django.utils.dateparse import parse_date
    from inventory.models import StockTransfer, Item
    from broiler.models import BirdSale

    region_id = (request.GET.get("region") or "").strip()
    branch_id = (request.GET.get("branch") or "").strip()
    line = (request.GET.get("line") or "").strip()
    supervisor_id = (request.GET.get("supervisor") or "").strip()
    farm_id = (request.GET.get("farm") or "").strip()
    date_str = (request.GET.get("date") or "").strip()

    if date_str:
        sel_date = parse_date(date_str) or timezone.localdate()
    else:  # default to the most recent day that actually has entries
        sel_date = (DailyEntry.objects.order_by("-date")
                    .values_list("date", flat=True).first()) or timezone.localdate()

    entries = (DailyEntry.objects.filter(date=sel_date)
               .select_related("farm__branch", "farm__supervisor", "farm__farmer",
                               "batch__breed", "supervisor", "entry_by", "feed_1", "feed_2")
               .order_by("farm__farm_code", "batch__batch_name", "id"))
    entries = scope_multi(request.user, entries,
                          farms="farm_id", branches="farm__branch_id")
    if region_id:
        entries = entries.filter(farm__branch__region_id=region_id)
    if branch_id:
        entries = entries.filter(farm__branch_id=branch_id)
    if line:
        entries = entries.filter(farm__line=line)
    if supervisor_id:
        entries = entries.filter(Q(supervisor_id=supervisor_id) | Q(farm__supervisor_id=supervisor_id))
    if farm_id:
        entries = entries.filter(farm_id=farm_id)

    feed_ids = list(feed_items().values_list("id", flat=True))
    chick_ids = list(chick_items().values_list("id", flat=True))
    placed_cache = {}
    cum_act_cache = {}
    # One walk of each flock's weighings and liftings for the whole register,
    # rather than one per printed row.
    bwt_cache = {}

    rows = [_day_record_row(e, sel_date, feed_ids, chick_ids, placed_cache, StockTransfer, BirdSale,
                             cum_act_cache=cum_act_cache, bwt_cache=bwt_cache)
            for e in entries]

    # Total footer over the summable columns
    tkeys = ["placed", "opening", "mort", "cum_mort", "culls", "sold", "sold_wt",
             "balance", "feed_ob", "feed_in", "feed_out", "feed_con", "feed_stock", "cum_feed"]
    totals = {k: sum((_num(r[k]) for r in rows), Decimal("0")) for k in tkeys}
    totals["mort_pct"] = _div(totals["mort"] * 100, totals["opening"]).quantize(Decimal("0.01"))
    totals["cum_mort_pct"] = _div(totals["cum_mort"] * 100, totals["placed"]).quantize(Decimal("0.01"))

    lines = (farms_for(request.user).exclude(line="").order_by("line")
             .values_list("line", flat=True).distinct())

    return render(request, "day_record_report.html", {
        "rows": rows, "totals": totals, "sel_date": sel_date,
        "regions": Region.objects.order_by("description"),
        "branches": branches_for(request.user, Branch.objects.order_by("branch_name")),
        "lines": lines,
        "supervisors": supervisors_for(request.user, Supervisor.objects.order_by("name")),
        "farms": farms_for(request.user, BroilerFarm.objects.select_related("branch").order_by("farm_name")),
        "region_id": region_id, "branch_id": branch_id, "line": line,
        "supervisor_id": supervisor_id, "farm_id": farm_id,
        "company": CompanyProfile.get_solo(),
    })


@login_required
def farm_detailed_daily_entry_report(request):
    """Broiler > Reports > Farm Detailed Daily Entry Report — one row per daily
    entry over a From/To date range (farm-focused register): the day's
    mort/cull/sale/feed with cumulative figures, breed-standard comparison and
    per-bird feed. Reuses the Day Record row builder for each entry's own date."""
    from account.models import CompanyProfile
    from django.utils.dateparse import parse_date
    from datetime import timedelta
    from inventory.models import StockTransfer, Item
    from broiler.models import BirdSale

    branch_id = (request.GET.get("branch") or "").strip()
    line = (request.GET.get("line") or "").strip()
    supervisor_id = (request.GET.get("supervisor") or "").strip()
    farm_id = (request.GET.get("farm") or "").strip()
    # Live Flock Summary links here for one flock, so the register can be read
    # down to a single batch rather than the farm's whole history.
    batch_id = (request.GET.get("batch") or "").strip()

    to_date = parse_date(request.GET.get("to_date") or "") or timezone.localdate()
    from_date = parse_date(request.GET.get("from_date") or "") or (to_date - timedelta(days=30))

    entries = (DailyEntry.objects.filter(date__gte=date_from_query(from_date), date__lte=date_from_query(to_date))
               .select_related("farm__branch", "farm__supervisor", "farm__farmer",
                               "batch__breed", "supervisor", "entry_by", "feed_1", "feed_2")
               .order_by("farm__farm_code", "batch__batch_name", "date", "id"))
    entries = scope_multi(request.user, entries,
                          farms="farm_id", branches="farm__branch_id")
    if branch_id:
        entries = entries.filter(farm__branch_id=branch_id)
    if line:
        entries = entries.filter(farm__line=line)
    if supervisor_id:
        entries = entries.filter(Q(supervisor_id=supervisor_id) | Q(farm__supervisor_id=supervisor_id))
    if farm_id:
        entries = entries.filter(farm_id=farm_id)
    if batch_id:
        entries = entries.filter(batch_id=batch_id)

    feed_ids = list(feed_items().values_list("id", flat=True))
    chick_ids = list(chick_items().values_list("id", flat=True))
    placed_cache = {}
    cum_act_cache = {}
    # One walk of each flock's weighings and liftings for the whole register,
    # rather than one per printed row.
    bwt_cache = {}

    rows = [_day_record_row(e, e.date, feed_ids, chick_ids, placed_cache, StockTransfer, BirdSale,
                             cum_act_cache=cum_act_cache, bwt_cache=bwt_cache)
            for e in entries]

    # Total footer over the daily flow columns only (stock/cumulative columns
    # don't sum meaningfully across days).
    tkeys = ["mort", "culls", "sold", "sold_wt",
             "feed_in", "feed_out", "feed_con", "feed_1_con", "feed_2_con"]
    totals = {k: sum((_num(r[k]) for r in rows), Decimal("0")) for k in tkeys}

    lines = (farms_for(request.user).exclude(line="").order_by("line")
             .values_list("line", flat=True).distinct())

    columns = [
        ("slno", "Sl.No."), ("supervisor", "Supervisor"), ("farm_code", "Farm Code"),
        ("farmer", "Farmer"), ("batch", "Batch"), ("book_no", "Book No"),
        ("entry_date", "Entry Date"), ("age", "Age"), ("placed", "Placed Birds"),
        ("opening", "Opening Birds"), ("mort", "Mort"), ("mort_pct", "Mort%"),
        ("mort_image", "Mort Image"), ("cum_mort", "Cum Mort"), ("cum_mort_pct", "Cum Mort%"),
        ("culls", "Culls"), ("cull_image", "Cull Image"), ("sold", "Sold"),
        ("sold_wt", "Sold Wt"), ("t_birds", "T. Birds"), ("t_weight", "T. Weight"),
        ("balance", "Balance Birds"), ("std_bwt", "Std B.Wt"), ("avg_bwt", "Avg B.Wt"),
        ("std_fcr", "Std FCR"), ("fcr", "FCR"), ("cfcr", "CFCR"), ("feed_ob", "Feed OB"),
        ("feed_in", "Feed In"), ("feed_out", "Feed Out"), ("feed_con", "Feed Con"),
        ("feed_1_item", "Feed-1 Item"), ("feed_1_con", "Feed-1 Con"),
        ("feed_2_item", "Feed-2 Item"), ("feed_2_con", "Feed-2 Con"),
        ("feed_stock", "Feed Stock"), ("cum_feed", "Cum. Feed"),
        ("std_feed_per_bird", "Std Feed/Bird"), ("act_feed_per_bird", "Act Feed/Bird"),
        ("std_cum_feed_per_bird", "Std Cumulative Feed/Bird"), ("cum_feed_per_bird", "Act Cumulative Feed/Bird"),
        ("diseases_name", "Diseases Names"),
        ("remarks", "Remarks"), ("line", "Line"), ("branch", "Branch"),
        ("farmer_contact", "Farmer Contact"), ("entry_time", "Entry Time"),
        ("entry_by", "Entry By"), ("farm_location", "Farm Geo Position"),
        ("entry_location", "Entry Geo Position"),
    ]

    return render(request, "farm_detailed_daily_entry_report.html", {
        "rows": rows, "totals": totals, "from_date": from_date, "to_date": to_date,
        "columns": columns,
        "branches": branches_for(request.user, Branch.objects.order_by("branch_name")),
        "lines": lines,
        "supervisors": supervisors_for(request.user, Supervisor.objects.order_by("name")),
        "farms": farms_for(request.user, BroilerFarm.objects.select_related("branch").order_by("farm_name")),
        "branch_id": branch_id, "line": line,
        "supervisor_id": supervisor_id, "farm_id": farm_id,
        # Only the chosen farm's batches: the full list runs to thousands, and
        # a batch on another farm can never match the rest of the filters.
        "batches": (BroilerBatch.objects.filter(broiler_farm_id=farm_id)
                    .order_by("-start_date") if farm_id else []),
        "batch_id": batch_id,
        "company": CompanyProfile.get_solo(),
    })


def _kg_bags_display(kg, bags):
    """'24 (0)' — kg with its bag count in parentheses, the single-column
    format the Batch Daily Card uses everywhere a kg figure has a bags
    equivalent, rather than two separate columns for the same number."""
    kg_text = f"{kg:,.0f}" if kg is not None else "-"
    bags_text = f"{bags:,.2f}" if bags is not None else "-"
    return f"{kg_text} ({bags_text})"


def _item_phase_names(batch, masters=None):
    """Feed item id -> the phase name (Pre-Starter/Starter/Finisher, however
    this batch's own Feed Phase Master spells them) it belongs to, so a day's
    Feed Received or Feed Consumed can be filed under the Excel's Feed Type
    Wise columns even though this app's DailyEntry only has two generic feed
    slots rather than one column per feed type. Returns an ordered dict (by
    from_age/seq_no, the programme's own feeding order) rather than whatever
    order the database happens to return lines in, since Pre-Starter ->
    Starter -> Finisher is the order a reader expects, not alphabetical."""
    if masters is None:
        masters = list(FeedPhaseMaster.objects.filter(status="active")
                       .select_related("breed", "bird_category")
                       .prefetch_related("lines__feed_item"))
    out = {}
    if not batch.breed_id:
        return out
    cat_id = batch.breed.bird_category_id
    master = (next((m for m in masters if m.breed_id == batch.breed_id), None)
             or (next((m for m in masters if cat_id and m.bird_category_id == cat_id), None)))
    if not master:
        return out
    for pl in sorted(master.lines.all(), key=lambda x: (x.from_age, x.seq_no)):
        if pl.feed_item_id and pl.feed_item_id not in out:
            out[pl.feed_item_id] = pl.feed_item.description
    return out


def _batch_daily_card_rows(batch):
    """Section 1 of the Batch Daily Card: one row per DailyEntry (reusing
    _day_record_row, the same engine the Detailed Daily Entry Report runs),
    with a Weekly Actual rollup row inserted after every 7th daily row —
    day 1-7, 8-14, ... by sequence, matching the paper daily card's bands
    rather than the calendar week. Each row is also widened with the extra
    columns the Excel daily card shows that _day_record_row doesn't carry:
    feed in bags (daily/total/closing stock per slot), feed received by type
    (bags) on the day, and the day's own feed requirement (kg/bags) off the
    breed's cumulative standard curve."""
    from inventory.models import StockTransfer

    entries = (DailyEntry.objects.filter(batch=batch)
               .select_related("feed_1", "feed_2").order_by("date", "id"))
    feed_ids = list(feed_items().values_list("id", flat=True))
    chick_ids = list(chick_items().values_list("id", flat=True))
    placed_cache, cum_act_cache, bwt_cache = {}, {}, {}

    daily_rows = [_day_record_row(e, e.date, feed_ids, chick_ids, placed_cache,
                                  StockTransfer, BirdSale,
                                  cum_act_cache=cum_act_cache, bwt_cache=bwt_cache)
                 for e in entries]
    for e, row in zip(entries, daily_rows):
        # This report's own placement-day-is-Age-0 rule, recomputed fresh
        # from the entry date rather than trusting the stored
        # DailyEntry.age_days -- some older entries were saved before that
        # counting rule existed and still carry a stale value (e.g. a
        # placement-day entry stored as Age 1). Scoped to this report only;
        # every other report/FCR/growing-charge calculation keeps reading
        # the stored age_days as before.
        start_date = batch.start_date or None
        if start_date:
            row["age"] = max((e.date - start_date).days, 0)
            # The Std columns were looked up inside _day_record_row against
            # the (possibly stale) stored age -- re-pointing the age without
            # re-pointing these would show, say, Age 0 next to a day-1
            # standard. Recomputed here so the two stay in step for this
            # report's own display only.
            std = _breed_standard_at(batch.breed_id, row["age"])
            row["std_bwt"] = std.body_weight if std else None
            row["std_fcr"] = std.fcr if std else None
            row["std_feed_per_bird"] = std.feed_intake if std else None
            row["std_cum_feed_per_bird"] = std.cum_feed if std else None
    for row in daily_rows:
        row["livability_pct"] = (Decimal("100") - row["cum_mort_pct"]).quantize(Decimal("0.01"))
        # Exception flag: FCR running hot against standard (>10% over) or
        # livability sliding below the farm's usual 90% floor — the same
        # red-text treatment the negative-closing-stock column already uses,
        # so a problem day stands out without reading every cell.
        row["fcr_exception"] = bool(row["std_fcr"] and row["fcr"] and row["fcr"] > row["std_fcr"] * Decimal("1.10"))
        row["livability_exception"] = bool(row["livability_pct"] is not None and row["livability_pct"] < Decimal("90"))
        # FCR is computed off the last known weighing (see _day_record_row),
        # which can be several days stale — a day with no fresh weighing of
        # its own still shows a rising FCR (feed keeps accruing against a
        # weight that hasn't moved), which reads as a sudden worsening trend
        # rather than what it is: FCR needs feeding on a number Body Weight
        # itself shows as 0 (nothing entered that day). Flagging it here
        # rather than changing the FCR formula, which Live Flock Summary and
        # Production Cost also read and must keep agreeing with.
        row["bwt_stale"] = row["avg_bwt"] == Decimal("0")

    # Daily Weight Gain: today's weighing minus the last ACTUAL weighing
    # before it (skipping stale days, which carry no weighing of their own)
    # — so a gain is only shown between two real weigh-ins, not against a
    # day that just repeated the prior reading because nothing was entered.
    last_real_bwt = None
    for row in daily_rows:
        if row["bwt_stale"]:
            row["weight_gain"] = None
        else:
            row["weight_gain"] = (row["avg_bwt"] - last_real_bwt) if last_real_bwt is not None else None
            last_real_bwt = row["avg_bwt"]

    item_by_id = {i.id: i for i in Item.objects.filter(
        id__in={e.feed_1_id for e in entries if e.feed_1_id}
             | {e.feed_2_id for e in entries if e.feed_2_id})}
    item_phase = _item_phase_names(batch)
    # Programme order (Pre-Starter -> Starter -> Finisher), not alphabetical —
    # item_phase is itself already ordered this way (see _item_phase_names),
    # so de-duplicating by first appearance keeps that order rather than
    # re-sorting the names as strings.
    phase_names = list(dict.fromkeys(item_phase.values()))

    feed_in_by_day = {}
    for r in (StockTransfer.objects.filter(to_batch=batch, item_id__in=feed_ids)
             .values("date", "item_id").annotate(t=Sum("quantity"))):
        feed_in_by_day.setdefault(r["date"], {})[r["item_id"]] = r["t"] or Decimal("0")

    feed_out_by_day = {}
    for r in (StockTransfer.objects.filter(from_batch=batch, item_id__in=feed_ids)
             .values("date", "item_id").annotate(t=Sum("quantity"))):
        feed_out_by_day.setdefault(r["date"], {})[r["item_id"]] = r["t"] or Decimal("0")

    # One bag size per phase name, for converting that type's running kg
    # balance to bags — same "pick whichever item in this phase has a bag
    # size on file" convention as the other by-type columns.
    phase_bag_kg = {}
    for name in phase_names:
        matching_items = [iid for iid, nm in item_phase.items() if nm == name]
        phase_bag_kg[name] = next((_num(item_by_id[iid].kg_per_bag) for iid in matching_items
                                   if iid in item_by_id and item_by_id[iid].kg_per_bag), None)

    curve = []
    if batch.breed_id:
        curve = [(r["age"], r["cum_feed"] or Decimal("0"), None, None)
                for r in (BreedStandard.objects.filter(breed_id=batch.breed_id, is_active=True)
                         .order_by("age").values("age", "cum_feed"))]

    q2 = Decimal("0.01")
    # Running closing stock per feed type — received minus consumed minus
    # transferred out, carried day to day. DailyEntry has no column for this
    # (only two generic feed slots), so it's rebuilt here the same way the
    # combined feed_1_stock/feed_2_stock fields are, just split by type
    # instead of by slot.
    #
    # Seeded with whatever arrived before the batch's first DailyEntry (feed
    # dispatched ahead of placement, a common lead-time pattern) — without
    # this the running balance starts flat at zero and every later receipt
    # reads as a shortfall, going more negative day over day instead of
    # showing the stock that was actually on the ground.
    stock_by_type = {name: Decimal("0") for name in phase_names}
    if entries:
        first_date = entries[0].date
        pre_in = (StockTransfer.objects.filter(
                      to_batch=batch, item_id__in=feed_ids, date__lt=first_date)
                  .values("item_id").annotate(t=Sum("quantity")))
        pre_out = (StockTransfer.objects.filter(
                       from_batch=batch, item_id__in=feed_ids, date__lt=first_date)
                   .values("item_id").annotate(t=Sum("quantity")))
        pre_in_by_item = {r["item_id"]: r["t"] or Decimal("0") for r in pre_in}
        pre_out_by_item = {r["item_id"]: r["t"] or Decimal("0") for r in pre_out}
        for name in phase_names:
            matching_items = [iid for iid, nm in item_phase.items() if nm == name]
            opening_kg = (sum((pre_in_by_item.get(iid, Decimal("0")) for iid in matching_items), Decimal("0"))
                         - sum((pre_out_by_item.get(iid, Decimal("0")) for iid in matching_items), Decimal("0")))
            stock_by_type[name] = opening_kg
    for e, row in zip(entries, daily_rows):
        item1, item2 = item_by_id.get(e.feed_1_id), item_by_id.get(e.feed_2_id)
        kg1 = _num(item1.kg_per_bag) if item1 and item1.kg_per_bag else None
        kg2 = _num(item2.kg_per_bag) if item2 and item2.kg_per_bag else None
        bags_1 = _div(_num(e.feed_1_qty), kg1).quantize(q2) if kg1 else None
        bags_2 = _div(_num(e.feed_2_qty), kg2).quantize(q2) if kg2 else None
        stock_bags_1 = _div(_num(e.feed_1_stock), kg1).quantize(q2) if kg1 else None
        stock_bags_2 = _div(_num(e.feed_2_stock), kg2).quantize(q2) if kg2 else None
        # None when NEITHER slot has a bag size on file, so the column reads
        # "-" rather than a silent 0.00 that looks like no feed moved.
        row["feed_bags_today"] = ((bags_1 or Decimal("0")) + (bags_2 or Decimal("0"))
                                  if bags_1 is not None or bags_2 is not None else None)
        row["feed_stock_bags"] = ((stock_bags_1 or Decimal("0")) + (stock_bags_2 or Decimal("0"))
                                  if stock_bags_1 is not None or stock_bags_2 is not None else None)
        # Feed received vs transferred out, net, for the day — the Excel's
        # "Total Revd (+) / Trfr (-) kg" column. This app records receipts via
        # StockTransfer (feed_in_by_day below), not on the DailyEntry row
        # itself, so it's looked up by date rather than read off `e`.
        received_today_by_item = feed_in_by_day.get(e.date, {})
        received_today_total = sum(received_today_by_item.values(), Decimal("0"))
        row["feed_in_out"] = received_today_total.quantize(q2)
        # Bagged using whichever of today's two feed items the receipt
        # matches; a receipt of an item not fed today (rare) falls back to
        # feed_1's bag size, same single-figure assumption the Excel itself
        # makes for this column.
        received_bag_kg = kg1 or kg2
        row["feed_in_out_bags"] = (_div(received_today_total, received_bag_kg).quantize(q2)
                                   if received_bag_kg else None)
        row["feed_in_out_display"] = _kg_bags_display(row["feed_in_out"], row["feed_in_out_bags"])
        # Daily Cons and Feed Type Consumed show the same per-slot figures —
        # one slot's quantity when only one feed was fed, both slots' own kg
        # (bags) separated by " / " on a changeover day — rather than Daily
        # Cons collapsing them into one combined total that duplicates what
        # the Feed Type Consumed column already carries.
        slot1_qty = (_kg_bags_display(_num(e.feed_1_qty).quantize(q2), bags_1) if e.feed_1_id else "")
        slot2_qty = (_kg_bags_display(_num(e.feed_2_qty).quantize(q2), bags_2) if e.feed_2_id else "")
        row["daily_cons_display"] = " / ".join(p for p in (slot1_qty, slot2_qty) if p) or "-"
        # On a changeover day (both slots fed), Daily Cons above shows each
        # feed type's own quantity separately -- useful for knowing which
        # type was fed how much, but it leaves no single combined figure for
        # the day. Daily Total adds that: both slots summed into the one
        # number feed_con/feed_bags_today already hold.
        row["daily_total_display"] = _kg_bags_display(row["feed_con"], row["feed_bags_today"])
        # Feed Type Consumed: name(s) only — the quantity for each is already
        # in Daily Cons right beside it, in the same slot order.
        row["feed_type_consumed_display"] = (
            f"{row['feed_1_item']} / {row['feed_2_item']}" if e.feed_2_id
            else row["feed_1_item"] or "-")
        row["closing_stock_display"] = _kg_bags_display(row["feed_stock"], row["feed_stock_bags"])
        # Cumulative consumption in bags: the running total converted at
        # today's bag size, same convention as the daily/closing-stock bag
        # columns beside it.
        row["cum_feed_bags"] = (_div(row["cum_feed"], kg1 or kg2).quantize(q2)
                                if (kg1 or kg2) else None)
        row["total_cons_display"] = _kg_bags_display(row["cum_feed"], row["cum_feed_bags"])

        # Feed received that day, filed under each phase name the Excel keeps
        # its own column for — None (not zero) on a day nothing of that type
        # arrived, same as the sheet leaves those cells empty. A plain list in
        # `phase_names` order (not a dict), so the template can zip it against
        # the same `phase_names` it loops the header columns from, rather than
        # needing a by-name lookup filter that doesn't exist in this codebase.
        received_today = feed_in_by_day.get(e.date, {})
        row["feed_received_by_type"] = []
        for name in phase_names:
            matching_items = [iid for iid, nm in item_phase.items() if nm == name]
            total_kg = sum((received_today.get(iid, Decimal("0")) for iid in matching_items), Decimal("0"))
            display = None
            if total_kg:
                kg_per_bag = next((_num(item_by_id[iid].kg_per_bag) for iid in matching_items
                                   if iid in item_by_id and item_by_id[iid].kg_per_bag), None)
                bags = _div(total_kg, kg_per_bag).quantize(q2) if kg_per_bag else None
                display = _kg_bags_display(total_kg.quantize(q2), bags)
            row["feed_received_by_type"].append(display)

        # Running closing stock per feed type, carried from the day before:
        # + received today, - consumed today (feed_1/feed_2, whichever slot
        # holds that type), - transferred out today.
        consumed_by_item = {}
        if e.feed_1_id:
            consumed_by_item[e.feed_1_id] = consumed_by_item.get(e.feed_1_id, Decimal("0")) + _num(e.feed_1_qty)
        if e.feed_2_id:
            consumed_by_item[e.feed_2_id] = consumed_by_item.get(e.feed_2_id, Decimal("0")) + _num(e.feed_2_qty)
        out_today = feed_out_by_day.get(e.date, {})
        row["closing_stock_by_type"] = []
        for name in phase_names:
            matching_items = [iid for iid, nm in item_phase.items() if nm == name]
            in_kg = sum((received_today.get(iid, Decimal("0")) for iid in matching_items), Decimal("0"))
            cons_kg = sum((consumed_by_item.get(iid, Decimal("0")) for iid in matching_items), Decimal("0"))
            out_kg = sum((out_today.get(iid, Decimal("0")) for iid in matching_items), Decimal("0"))
            stock_by_type[name] += in_kg - cons_kg - out_kg
            stock_kg = stock_by_type[name].quantize(q2)
            bag_kg = phase_bag_kg.get(name)
            stock_bags = _div(stock_kg, bag_kg).quantize(q2) if bag_kg else None
            # (display text, negative flag) so the template can colour a
            # shortfall red without needing to parse the combined string
            # back into a number.
            row["closing_stock_by_type"].append(
                (_kg_bags_display(stock_kg, stock_bags), stock_kg < 0))

        # Requirement for THIS day alone: the std cumulative curve's value at
        # today's age minus yesterday's, i.e. what a standard bird was due to
        # eat today — not the whole-flock requirement to date (that's Section
        # 2's Due to Date figure).
        req_bird = None
        if curve and row["age"] is not None:
            req_bird = _feed_curve_at(curve, row["age"]) - _feed_curve_at(curve, row["age"] - 1)
        row["req_feed_per_bird"] = req_bird.quantize(q2) if req_bird is not None else None
        req_feed_kg = (_div(req_bird * row["opening"], 1000).quantize(q2)
                      if req_bird is not None else None)
        row["req_feed_kg"] = req_feed_kg
        # Bagged at whichever of today's two feed items has a bag size on
        # file — same single-figure convention as the other bag columns.
        req_bag_kg = kg1 or kg2
        row["req_feed_bags"] = (_div(req_feed_kg, req_bag_kg).quantize(q2)
                                if req_feed_kg is not None and req_bag_kg else None)
        row["req_feed_display"] = _kg_bags_display(row["req_feed_kg"], row["req_feed_bags"])

    # The register stops at the last day walked, but the card is read against
    # the breed's whole cycle — a reader wants to see what the flock is
    # heading into, not just where it has been. Every age the breed defines
    # beyond the last entry gets a row carrying that age's standards and its
    # projected date (placement + age); every actual figure on it stays blank,
    # because nothing has happened on that day yet. `is_projected` lets the
    # template grey them and keeps them out of anything that would read them
    # as real.
    if daily_rows:
        last_real = daily_rows[-1]
        last_age = last_real["age"]
        placed_on = _placement_date(batch)
        max_std_age = (BreedStandard.objects
                       .filter(breed_id=batch.breed_id, is_active=True)
                       .order_by("-age").values_list("age", flat=True).first()
                       if batch.breed_id else None)
        # Keys that describe the batch rather than the day (farm, line,
        # supervisor...) carry over; everything else blanks, so a projected
        # row cannot be mistaken for a day that was actually walked.
        carry = {"batch", "batch_no", "book_no", "branch", "farm_code",
                "farmer", "farmer_contact", "farm_location", "line",
                "supervisor", "placed"}
        if last_age is not None and max_std_age and placed_on:
            for age in range(last_age + 1, max_std_age + 1):
                std = _breed_standard_at(batch.breed_id, age)
                row = {k: (last_real[k] if k in carry else None) for k in last_real}
                row.update({
                    "age": age,
                    "entry_date": placed_on + timedelta(days=age),
                    "is_projected": True,
                    "is_last_entry": False,
                    # No weighing on a day that has not happened. True here
                    # is what keeps the weekly rollup from reading a blank as
                    # this week's closing weight and reporting the whole of
                    # the previous week's weight as a loss.
                    "bwt_stale": True,
                    "fcr_exception": False,
                    "livability_exception": False,
                    "feed_received_by_type": [None] * len(phase_names),
                    "closing_stock_by_type": [(None, False)] * len(phase_names),
                    # The *_display keys are rendered straight into cells, so
                    # a None would print the word "None" rather than an empty
                    # cell the way the numeric columns do.
                    "feed_in_out_display": "", "feed_type_consumed_display": "",
                    "daily_cons_display": "", "daily_total_display": "",
                    "total_cons_display": "", "closing_stock_display": "",
                    "req_feed_display": "", "remarks": "",
                    "std_bwt": std.body_weight if std else None,
                    "std_fcr": std.fcr if std else None,
                    "std_feed_per_bird": std.feed_intake if std else None,
                    "std_cum_feed_per_bird": std.cum_feed if std else None,
                })
                daily_rows.append(row)

    # Fields a week can sum; body weight and FCR are read off the week's last
    # day (closing position), not summed or averaged — an average of ratios
    # across the week isn't the ratio of the week's totals.
    sum_keys = ["mort", "culls", "sold", "sold_wt", "feed_con",
               "feed_1_con", "feed_2_con", "feed_in", "feed_out", "feed_in_out"]

    out = []
    week_no, bucket = 0, []
    # Body Weight is a running total, so a week's own figure is how much it
    # grew during the week — this week's closing value minus the PREVIOUS
    # week's closing value (day 0 at the very start of the batch), not minus
    # this week's own first day, which would double-count every week's first
    # day as already covered by the week before it. Cum Feed's weekly row
    # shows the running total itself (matching its own last day), not a
    # growth figure, so it needs no such tracking.
    prev_week_avg_bwt = Decimal("0")
    for row in daily_rows:
        out.append(row)
        bucket.append(row)
        if len(bucket) == 7:
            week_no += 1
            last = bucket[-1]
            first = bucket[0]
            # Body Weight, FCR and CFCR are read off a weighing, and the
            # week's final day often has none (a flock is weighed twice a
            # week, not daily). Reading them off `last` regardless left a
            # whole week blank whenever its 7th day happened to be an
            # unweighed one, discarding the real weighings taken earlier in
            # that same week. Use the week's last ACTUAL weighing instead,
            # falling back to `last` only when the week carries none at all
            # (which is what bwt_stale then correctly reports).
            weighed = next((r for r in reversed(bucket) if not r["bwt_stale"]), last)
            # Closing positions (cum mortality, livability, stock) come off
            # the week's last REAL day. A week straddling the end of the
            # register ends on projected rows, which carry no actuals, and
            # reading those blanked the week's closing figures and left a
            # bare "%" in the cells.
            last_actual = next((r for r in reversed(bucket) if not r.get("is_projected")), None)
            if last_actual is not None:
                last = last_actual
            rollup = {k: sum((_num(r[k]) for r in bucket), Decimal("0")) for k in sum_keys}
            # Feed Intake (gm/bird) for the week: the sum of the week's 7 daily
            # intakes, same convention as every other weekly total on this
            # register (Feed 1/Feed 2 kg, Daily Mort, etc.) — not an average.
            std_feed_vals = [r["std_feed_per_bird"] for r in bucket if r["std_feed_per_bird"] is not None]
            act_feed_vals = [_num(r["act_feed_per_bird"]) for r in bucket if r["act_feed_per_bird"] is not None]
            bags_vals = [r["feed_bags_today"] for r in bucket if r["feed_bags_today"] is not None]
            in_bags_vals = [r["feed_in_out_bags"] for r in bucket if r["feed_in_out_bags"] is not None]
            cur_cum_feed = _num(last["cum_feed_per_bird"])
            # Weight Gain is the week's own growth (this week's closing
            # weighing minus the PREVIOUS week's closing weighing); Std/
            # Actual Body Weight on the row are the closing weighing itself,
            # same running-total convention as Cum Feed above -- these were
            # both being set to the gain figure, so Actual duplicated
            # Weight Gain instead of showing where the flock's weight
            # actually stood at the end of the week.
            week_weight_gain = None
            if not weighed["bwt_stale"]:
                week_weight_gain = (_num(weighed["avg_bwt"]) - prev_week_avg_bwt).quantize(q2)
                prev_week_avg_bwt = _num(weighed["avg_bwt"])

            # The week's own mortality rate -- its mort total over its own
            # opening headcount, the same ratio a daily row's own "Daily %"
            # uses (mort_today / opening). Distinct from Cum % beside it,
            # which is the whole batch's mortality to date -- the template
            # was reading cum_mort_pct for both columns, so a week's actual
            # weekly rate never showed, only the running total twice over.
            week_mort_pct = (_div(rollup["mort"] * 100, first["opening"]).quantize(q2)
                             if first["opening"] else Decimal("0"))

            rollup.update({
                "is_week_rollup": True, "week_no": week_no,
                "week_from": first["entry_date"], "week_to": last["entry_date"],
                "opening": first["opening"],
                "mort_pct": week_mort_pct,
                "avg_bwt": weighed["avg_bwt"], "std_bwt": weighed["std_bwt"],
                "weight_gain": week_weight_gain,
                "bwt_stale": weighed["bwt_stale"],
                "fcr": weighed["fcr"], "std_fcr": weighed["std_fcr"], "cfcr": weighed["cfcr"],
                "balance": last["balance"], "cum_mort": last["cum_mort"],
                "cum_mort_pct": last["cum_mort_pct"], "livability_pct": last["livability_pct"],
                "feed_stock": last["feed_stock"],
                "cum_feed": last["cum_feed"], "age": last["age"],
                # Running total as of the week's last day, matching that
                # day's own row — not the week's own growth — so the column
                # stays one continuous ascending sequence through the weekly
                # rows instead of a delta that reads as a drop.
                "std_cum_feed_per_bird": last["std_cum_feed_per_bird"],
                "cum_feed_per_bird": cur_cum_feed.quantize(q2),
                "std_feed_per_bird": (sum(std_feed_vals, Decimal("0")).quantize(q2)
                                     if std_feed_vals else None),
                "act_feed_per_bird": (sum(act_feed_vals, Decimal("0")).quantize(q2)
                                     if act_feed_vals else None),
                "feed_bags_today": sum(bags_vals, Decimal("0")) if bags_vals else None,
                "feed_stock_bags": last["feed_stock_bags"],
                "feed_in_out_bags": sum(in_bags_vals, Decimal("0")) if in_bags_vals else None,
                "cum_feed_bags": last["cum_feed_bags"],
                "closing_stock_by_type": last["closing_stock_by_type"],
                # Flags the same reading the FCR above came from.
                "fcr_exception": weighed["fcr_exception"],
                "livability_exception": last["livability_exception"],
            })
            rollup["feed_in_out_display"] = _kg_bags_display(rollup["feed_in_out"], rollup["feed_in_out_bags"])
            rollup["daily_cons_display"] = _kg_bags_display(rollup["feed_con"], rollup["feed_bags_today"])
            # No changeover ambiguity at week level -- the week's combined
            # total is the same figure either column would show.
            rollup["daily_total_display"] = rollup["daily_cons_display"]
            rollup["total_cons_display"] = _kg_bags_display(rollup["cum_feed"], rollup["cum_feed_bags"])
            rollup["closing_stock_display"] = _kg_bags_display(rollup["feed_stock"], rollup["feed_stock_bags"])
            out.append(rollup)
            bucket = []
    # Flag the last-entered day — the register's own "today", since a flock
    # a week stale should still highlight the day it was last walked rather
    # than the calendar date.
    # The last REAL entry, not daily_rows[-1] — that is now a projected row
    # on any batch whose breed curve runs past the register.
    last_real_row = next((r for r in reversed(daily_rows) if not r.get("is_projected")), None)
    if last_real_row is not None:
        last_real_row["is_last_entry"] = True
    return out, daily_rows, phase_names


def _batch_feed_forecast(batch, as_of, birds, curve, avail_qty=Decimal("0"), bag_kg=None, horizon=7):
    """Section 3 top block: the Excel's own forecast method — std intake for
    each of the next `horizon` days (from the breed curve, one age ahead per
    day) times a Habit % (this flock's actual intake vs. std, from its last 7
    days) times that day's projected live birds (today's birds minus the
    flock's own average daily mortality over those same 7 days, compounding
    forward) — rather than the flat daily-burn-rate projection Section 2 uses
    for its own Next 3/7 Days columns. Both are legitimate; this is the one
    the paper daily card actually shows."""
    q2 = Decimal("0.01")
    # Anchored to the flock's last entered day, not the calendar date. For an
    # open batch as_of is today, and a register a few days (or months) behind
    # left the 7-day window empty: actual intake came out zero while std
    # intake did not, so Habit % was 0 and every figure derived from it --
    # Next 3/7 Days, Order Needed, every Day +n -- multiplied to zero beside
    # a correct Live Birds. The rest of the card already reads the flock's
    # own last walked day (it is what Last Day Entered reports); the forecast
    # now does too, falling back to as_of only when nothing is entered.
    last_entry_date = (DailyEntry.objects.filter(batch=batch, date__lte=as_of)
                       .order_by("-date").values_list("date", flat=True).first())
    anchor = last_entry_date or as_of
    week_entries = list(DailyEntry.objects.filter(
        batch=batch, date__gt=anchor - timedelta(days=7), date__lte=anchor
    ).order_by("date"))
    actual_feed_7d = sum((_num(e.feed_1_qty) + _num(e.feed_2_qty) for e in week_entries), Decimal("0"))
    avg_mort_7d = (_div(sum((Decimal(e.mortality) for e in week_entries), Decimal("0")), 7)
                  if week_entries else Decimal("0"))

    # _placement_date, not batch.start_date: without the fallback a batch
    # placed via a chicks placement had age=None, so std_feed_7d stayed zero
    # and the whole forecast — Next 3/7 Days, Order Needed, every Day +n —
    # read 0 beside a correct Live Birds and Avg Daily Mort.
    placed_on = _placement_date(batch)
    # Same anchor as the window above: reading std intake at today's age while
    # actual intake came off a register that stops months earlier compares two
    # different flocks.
    age = (anchor - placed_on).days if placed_on else None
    std_feed_7d = Decimal("0")
    if curve and age is not None:
        for d in range(7):
            _bwt, intake = _std_at(curve, max(age - d, 0))
            if intake:
                std_feed_7d += _div(Decimal(str(intake)) * birds, 1000)
    habit_pct = _div(actual_feed_7d, std_feed_7d) if std_feed_7d > 0 else Decimal("1")

    days, live = [], birds
    for d in range(1, horizon + 1):
        live = max(live - avg_mort_7d, Decimal("0"))
        _bwt, intake = _std_at(curve, (age + d) if age is not None else None)
        day_kg = (_div(Decimal(str(intake)) * live, 1000) * habit_pct).quantize(q2) if intake else Decimal("0.00")
        days.append(day_kg)

    next3 = sum(days[:3], Decimal("0"))
    next7 = sum(days[:7], Decimal("0"))
    order_needed = next7 - avail_qty
    order_needed = order_needed if order_needed > 0 else Decimal("0")
    return {
        "habit_pct": habit_pct.quantize(Decimal("0.0001")),
        "habit_pct_display": (habit_pct * 100).quantize(q2),
        "avg_daily_mort_7d": avg_mort_7d.quantize(q2),
        "live_birds": birds,
        "next_3d": next3.quantize(q2), "next_7d": next7.quantize(q2),
        "order_needed_7d": order_needed.quantize(q2),
        "order_needed_7d_bags": (_div(order_needed, bag_kg).quantize(q2) if bag_kg else None),
        "stock_covers_days": (_div(avail_qty, _div(next7, horizon)).quantize(q2)
                              if next7 > 0 and avail_qty > 0 else None),
        "days": days,
    }


def _recent_feed_rates(batch_ids, as_of):
    """``{(batch_id, feed_item_id): kg/day}``: the mean of each flock's last
    three entries that fed the item in the fortnight up to ``as_of`` - the burn
    rate every feed report projects cover from."""
    window = timedelta(days=14)
    recent = {}
    for de in (DailyEntry.objects.filter(batch_id__in=batch_ids, date__gte=as_of - window, date__lte=as_of)
               .values("batch_id", "feed_1_id", "feed_1_qty", "feed_2_id", "feed_2_qty")
               .order_by("-date", "-id")):
        for slot_item, slot_qty in (("feed_1_id", "feed_1_qty"), ("feed_2_id", "feed_2_qty")):
            if not de[slot_item]:
                continue
            bucket = recent.setdefault((de["batch_id"], de[slot_item]), [])
            if len(bucket) < 3:
                bucket.append(de[slot_qty] or Decimal("0"))
    return {k: _div(sum(v), len(v)) for k, v in recent.items() if v}


def _batch_feed_reconciliation_rows(batch, as_of, horizons=(3, 7)):
    """Sections 2 & 3 of the Batch Daily Card: one row per feed phase of this
    batch's Feed Phase Master, worked out by the same feed engine as the Batch
    wise Feed Scheduling report and the Daily Entry feed summary - requirement
    (birds placed x cap, less what each departed bird will never eat),
    scheduled to date for the birds eligible each day, carry-over from an
    earlier feed, sent, consumed and the farm's one shared stock - but scoped
    to one batch and reading every requested forecast horizon off the same
    daily burn rate rather than one horizon per request."""
    from inventory.models import Item

    q2 = Decimal("0.01")
    if not batch:
        return [], ""
    masters = list(FeedPhaseMaster.objects.filter(status="active")
                   .select_related("breed", "bird_category")
                   .prefetch_related("lines__feed_item"))
    eng = _flock_engine_context([batch], {batch.id: as_of}, masters)[batch.id]
    placed, placed_on, age = eng["placed"], eng["start"], eng["age"]
    alive = placed - sum(eng["departures"].values())
    birds = alive if alive > 0 else placed
    figs = eng["figs"] or {"required": {}, "carry": {}, "sched": {}, "basis": {}}
    master = eng["master"]
    programme_gap = _feed_programme_gap(batch, as_of, masters) if master is None else ""
    # No placement date on file silently breaks every age-dependent figure
    # (the day's intake, what is scheduled to date) the same way a missing feed
    # programme does - without a banner a reader sees "-" across the whole
    # column and has to guess why.
    #
    # Tested against the placement date the figures are computed from, not
    # batch.start_date: a batch placed via a chicks placement has no
    # start_date but does have a placement date.
    if not placed_on:
        programme_gap = (programme_gap + "; " if programme_gap else "") + "No placement date on file"

    # Sent, and what the farm holds, from the same movement replay the Daily
    # Entry reads: one pile per farm, shared by every flock on it.
    farm_id = batch.broiler_farm_id
    is_live = batch.end_date is None and not batch.is_closed
    feed_id_list = list(feed_items().values_list("id", flat=True))
    cells = fs_bulk.farm_feed_positions({(farm_id, as_of)}, feed_id_list)
    open_ids = list(_open_batches_for_farm(farm_id).values_list("id", flat=True))
    single = is_live and len(open_ids) <= 1
    feed_in, feed_out, pool = {}, {}, {}
    for item_id in feed_id_list:
        cell = cells.get((farm_id, as_of, item_id))
        if not cell:
            continue
        pool[item_id] = cell["pool"]
        for bucket, target in ((cell["in"], feed_in), (cell["out"], feed_out)):
            qty = bucket.get(batch.id, Decimal("0")) + (bucket.get(None, Decimal("0")) if single else Decimal("0"))
            if qty:
                target[item_id] = qty
    consumed = eng["fed"]

    # Burn rate: mean of the last 3 daily entries that used the item within
    # the fortnight up to `as_of`, same window the Feed Scheduling report uses.
    # Cover is the farm's one pile over every live flock's rate on it.
    rate_ids = list({batch.id, *open_ids}) if is_live else [batch.id]
    rates = _recent_feed_rates(rate_ids, as_of)
    daily_rate = {item: r for (b_id, item), r in rates.items() if b_id == batch.id}
    others_rate = {}
    for (b_id, item), r in rates.items():
        if b_id != batch.id:
            others_rate[item] = others_rate.get(item, Decimal("0")) + r

    item_meta = {r["id"]: r for r in Item.objects.filter(
        id__in=set(feed_in) | set(feed_out) | set(consumed)
    ).values("id", "description", "kg_per_bag")}

    phase_items, ordered = [], []
    if master:
        for pl in sorted(master.lines.all(), key=lambda x: (x.from_age, x.seq_no)):
            if pl.status == "active" and pl.feed_item_id and pl.feed_item_id not in phase_items:
                phase_items.append(pl.feed_item_id)
                ordered.append((pl.feed_item_id, pl.feed_item.description, pl.feed_item.kg_per_bag, pl))
    for item_id in set(feed_in) | set(feed_out) | set(consumed):
        if item_id not in phase_items:
            phase_items.append(item_id)
            meta = item_meta.get(item_id) or {}
            ordered.append((item_id, meta.get("description") or "", meta.get("kg_per_bag"), None))

    phase_lines = [o for o in ordered if o[3] is not None]
    current_item, next_phase = None, ""
    for idx, (iid, _nm, _kg, pl) in enumerate(phase_lines):
        if age is not None and pl.from_age <= age and (pl.to_age is None or age <= pl.to_age):
            current_item = iid
            next_phase = phase_lines[idx + 1][1] if idx + 1 < len(phase_lines) else ""
            break

    rows = []
    for item_id, item_name, kg_per_bag, pl in ordered:
        in_qty = feed_in.get(item_id, Decimal("0"))
        cons_qty = consumed.get(item_id, Decimal("0"))
        out_qty = feed_out.get(item_id, Decimal("0"))
        s_row = figs["sched"].get(item_id) if pl is not None else None
        due_qty = s_row["to_date"] if s_row else None
        due_bird = (_div(due_qty, placed) * 1000) if (due_qty is not None and placed) else None
        basis = ({"standard": "std", "even_spread": "even"}.get(figs["basis"].get(item_id), "")
                 if s_row else "")
        avail_qty = pool.get(item_id, Decimal("0"))
        sent_qty = in_qty - out_qty
        req_raw = figs["required"].get(item_id) if (pl is not None and pl.max_feed_qty) else None
        carry_in = figs["carry"].get(item_id, Decimal("0"))
        net_req = max(Decimal("0"), req_raw - carry_in) if req_raw is not None else None
        still_to_send = max(Decimal("0"), net_req - sent_qty) if net_req is not None else Decimal("0")
        excess_sent = max(Decimal("0"), sent_qty - net_req) if net_req is not None else Decimal("0")
        is_current = pl is not None and item_id == current_item
        rate = daily_rate.get(item_id, Decimal("0"))
        rate_basis = "actual" if rate > 0 else ""
        if rate <= 0 and is_current and s_row:
            rate = s_row["day"]
            rate_basis = "std" if rate > 0 else ""
        farm_rate = rate + others_rate.get(item_id, Decimal("0"))
        cap_bird = ((pl.max_feed_qty or Decimal("0")) * 1000) if pl else None
        row = {
            "item": item_name, "item_id": item_id,
            "phase_band": ("" if pl is None else
                           (f"{pl.from_age}+" if pl.to_age is None else f"{pl.from_age}-{pl.to_age}")),
            "phase_state": ("" if pl is None or age is None else
                            "current" if is_current else
                            "upcoming" if pl.from_age > age else "done"),
            "req_qty": req_raw.quantize(q2) if req_raw is not None else None,
            "due_bird": due_bird.quantize(q2) if due_bird is not None else None,
            "due_qty": due_qty.quantize(q2) if due_qty is not None else None,
            "basis": basis,
            "feed_in": in_qty.quantize(q2),
            "cons_qty": cons_qty.quantize(q2),
            "out_qty": out_qty.quantize(q2),
            "avail_qty": avail_qty.quantize(q2),
            "bags": _div(avail_qty, kg_per_bag).quantize(q2) if kg_per_bag else None,
            # What is still to go against the requirement (less feed already
            # eaten past an earlier feed), and what has gone past it: worked
            # row by row, so neither offsets the other.
            "excess_sent": excess_sent.quantize(q2),
            "still_to_send": still_to_send.quantize(q2),
            "carry_in": carry_in.quantize(q2) if req_raw is not None else None,
            "daily_rate": rate.quantize(q2), "rate_basis": rate_basis,
            "days_cover": _div(avail_qty, farm_rate).quantize(q2) if farm_rate > 0 else None,
            "is_current": is_current, "bag_kg": kg_per_bag,
        }
        for h in horizons:
            need = (rate * h).quantize(q2)
            row[f"next_{h}d_kg"] = need
            row[f"next_{h}d_bags"] = _div(need, kg_per_bag).quantize(q2) if kg_per_bag else None
            short = need - avail_qty
            row[f"order_{h}d_kg"] = short.quantize(q2) if short > 0 else Decimal("0.00")
            row[f"order_{h}d_bags"] = (_div(short, kg_per_bag).quantize(q2)
                                       if short > 0 and kg_per_bag else Decimal("0.00"))
        rows.append(row)
    return rows, programme_gap


@login_required
def broiler_batch_daily_card_report(request):
    """Broiler > Reports > Batch Daily Card Report — the paper daily card for
    one batch, rebuilt in the app: a day-by-day mortality/feed/weight/FCR
    register with weekly rollups, a feed-type reconciliation (requirement vs
    sent vs consumed vs still-to-send), a 3-day and 7-day feed forecast, and
    the batch's sales/liftings — the four blocks of the farm's Excel sheet,
    read live off the same daily entries every other broiler report runs on.
    """
    from account.models import CompanyProfile

    batch_id = (request.GET.get("batch") or "").strip()
    batch = (scope_multi(request.user,
                         BroilerBatch.objects.select_related(
                             "broiler_farm__branch", "broiler_farm__supervisor",
                             "broiler_farm__farmer", "breed"),
                         farms="broiler_farm_id", branches="broiler_farm__branch_id")
             .filter(id=batch_id).first()) if batch_id else None

    daily_rows, sales_rows = [], []
    recon_rows, programme_gap = [], ""
    recon_totals, forecast = None, None
    sales_totals = {"birds": Decimal("0"), "weight": Decimal("0"), "amount": Decimal("0")}
    snapshot = None
    phase_names = []
    q2 = Decimal("0.01")

    if batch:
        daily_rows, raw_rows, phase_names = _batch_daily_card_rows(batch)

        as_of = batch.end_date or timezone.localdate()
        # Target Day: the paper card's own age marker — the last day an entry
        # was actually recorded, not today, so a flock a week stale still
        # reads against the day it was last walked rather than one it hasn't
        # reached on this register.
        target_day = raw_rows[-1]["age"] if raw_rows else None

        recon_rows, programme_gap = _batch_feed_reconciliation_rows(batch, as_of, horizons=(3, 7))
        recon_totals = {
            "req_qty": sum((r["req_qty"] or Decimal("0") for r in recon_rows), Decimal("0")),
            "due_qty": sum((r["due_qty"] or Decimal("0") for r in recon_rows), Decimal("0")),
            "feed_in": sum((r["feed_in"] for r in recon_rows), Decimal("0")),
            "out_qty": sum((r["out_qty"] for r in recon_rows), Decimal("0")),
            "cons_qty": sum((r["cons_qty"] for r in recon_rows), Decimal("0")),
            "avail_qty": sum((r["avail_qty"] for r in recon_rows), Decimal("0")),
            "excess_sent": sum((r["excess_sent"] for r in recon_rows), Decimal("0")),
            "still_to_send": sum((r["still_to_send"] for r in recon_rows), Decimal("0")),
            "bags": sum((r["bags"] or Decimal("0") for r in recon_rows), Decimal("0")),
        }

        from inventory.models import StockTransfer as _ST
        placed = _num(_ST.objects.filter(
            to_batch_id=batch.id, item_id__in=chick_items().values_list("id", flat=True)
        ).aggregate(t=Sum("quantity"))["t"])
        losses = DailyEntry.objects.filter(batch=batch).aggregate(m=Sum("mortality"), c=Sum("culls"))
        sold_total = _num(BirdSale.objects.filter(batch=batch).aggregate(b=Sum("birds"))["b"])
        alive = placed - _num(losses["m"]) - _num(losses["c"]) - sold_total
        birds = alive if alive > 0 else placed
        curve = []
        if batch.breed_id:
            curve = [(r["age"], r["cum_feed"] or Decimal("0"), r["body_weight"], r["feed_intake"])
                    for r in (BreedStandard.objects.filter(breed_id=batch.breed_id, is_active=True)
                             .order_by("age").values("age", "cum_feed", "body_weight", "feed_intake"))]
        # The current phase's own bag size for the forecast's single Bags
        # column — the Excel assumes one bag size across the whole forecast,
        # which holds in practice since every feed on a farm is usually
        # bagged the same way; falls back to any row's bag size if none of
        # them is marked current (e.g. the programme has expired).
        current_row = next((r for r in recon_rows if r["is_current"]), None)
        bag_kg = ((current_row and current_row.get("bag_kg"))
                 or next((r.get("bag_kg") for r in recon_rows if r.get("bag_kg")), None))
        forecast = _batch_feed_forecast(batch, as_of, birds, curve,
                                        avail_qty=recon_totals["avail_qty"], bag_kg=bag_kg, horizon=7)

        snapshot = {
            "farm_name": batch.broiler_farm.farm_name,
            "placed_birds": placed,
            "placement_date": _placement_date(batch),
            "target_day": target_day,
        }

        # Batch Sales is its own table below the daily grid (a lifting is a
        # handful of days out of the whole cycle, easy to miss as mostly-
        # blank columns at the far right of a 20+ column grid).
        cum_birds = cum_weight = Decimal("0")
        for s in BirdSale.objects.filter(batch=batch).select_related(
                "customer", "farmer", "lifting_supervisor").order_by("date", "id"):
            cum_birds += s.birds
            cum_weight += _num(s.net_weight)
            sales_rows.append({
                "date": s.date, "sale_no": s.sale_no,
                "birds": s.birds, "weight": s.net_weight, "avg_weight": s.avg_weight,
                "rate": s.rate, "amount": s.amount,
                "party": (s.customer.name if s.customer_id
                         else s.farmer.farmer_name if s.farmer_id else ""),
                "vehicle": s.vehicle, "doc_no": s.doc_no,
                "cum_birds": cum_birds, "cum_weight": cum_weight.quantize(Decimal("0.01")),
            })
        sales_totals = {
            "birds": cum_birds, "weight": cum_weight.quantize(Decimal("0.01")),
            "amount": sum((s.amount for s in BirdSale.objects.filter(batch=batch)), Decimal("0")),
        }

    if batch and (request.GET.get("export") or "").strip() == "xlsx":
        return _batch_daily_card_xlsx(batch, snapshot, daily_rows, phase_names,
                                      recon_rows, recon_totals, forecast,
                                      sales_rows, sales_totals)

    return render(request, "broiler_batch_daily_card_report.html", {
        "branches": branches_for(request.user, Branch.objects.order_by("branch_name")),
        "farms": farms_for(request.user, BroilerFarm.objects.select_related("branch").order_by("farm_name")),
        "batches": scope_multi(request.user,
                               BroilerBatch.objects.select_related("broiler_farm")
                               .order_by("-start_date", "-id"),
                               farms="broiler_farm_id",
                               branches="broiler_farm__branch_id"),
        "batch": batch, "batch_requested": bool(batch_id),
        "snapshot": snapshot,
        "daily_rows": daily_rows, "phase_names": phase_names,
        "recon_rows": recon_rows, "recon_totals": recon_totals, "programme_gap": programme_gap,
        "forecast": forecast,
        "sales_rows": sales_rows, "sales_totals": sales_totals,
        "company": CompanyProfile.get_solo(),
    })


def _batch_daily_card_xlsx(batch, snapshot, daily_rows, phase_names,
                           recon_rows, recon_totals, forecast,
                           sales_rows, sales_totals):
    """Excel twin of the Batch Daily Card Report page — same four blocks, same
    Std/Actual/auto colour map read off the farm's own workbook (see the
    report template's <style> block for the hex values), so a downloaded copy
    looks like the sheet it was built to replace rather than a plain data
    dump."""
    from django.http import HttpResponse
    from openpyxl import Workbook
    from openpyxl.styles import Font, PatternFill, Alignment, Border, Side

    FILL_STD = PatternFill("solid", fgColor="FCE4D6")
    FILL_ACTUAL = PatternFill("solid", fgColor="E4DFEC")
    FILL_AUTO = PatternFill("solid", fgColor="EDEDED")
    FILL_DAILY = PatternFill("solid", fgColor="FFF9DB")
    FILL_OPTIONAL = PatternFill("solid", fgColor="E2EFDA")
    FILL_TYPE = PatternFill("solid", fgColor="D9F0EE")
    FILL_STOCK = PatternFill("solid", fgColor="DCE6F5")
    FILL_WEEK = PatternFill("solid", fgColor="DDEBF7")
    FILL_HEADER = PatternFill("solid", fgColor="1B3A6B")
    FILL_TODAY = PatternFill("solid", fgColor="FFF59D")
    FONT_BLUE = Font(color="0000FF")
    FONT_HEADER = Font(color="FFFFFF", bold=True)
    FONT_BOLD = Font(bold=True)
    FONT_EXCEPTION = Font(color="C0392B", bold=True)
    THIN = Side(style="thin", color="C7D6E3")
    BORDER = Border(left=THIN, right=THIN, top=THIN, bottom=THIN)
    CENTER = Alignment(horizontal="center", vertical="center")

    wb = Workbook()
    ws = wb.active
    ws.title = "Batch Daily Card"

    def header_row(row_idx, labels, start_col=1):
        for i, label in enumerate(labels, start=start_col):
            cell = ws.cell(row=row_idx, column=i, value=label)
            cell.fill, cell.font, cell.alignment, cell.border = FILL_HEADER, FONT_HEADER, CENTER, BORDER

    # Snapshot strip
    ws.append(["Farm Name", snapshot["farm_name"], "Placement Bird", snapshot["placed_birds"],
              "Placement Date", snapshot["placement_date"], "Target Day", snapshot["target_day"]])
    for cell in ws[1]:
        cell.font = FONT_BOLD
    ws.append([])

    # Daily register
    col_labels = (["Date", "Age", "Opening Birds", "Daily Mort", "Daily %", "Cum Total", "Cum %",
                  "Closing Birds", "Livability %",
                  "Feed Intake Std", "Feed Intake Actual", "Cum Feed Std", "Cum Feed Actual",
                  "Body Wt Std", "Body Wt Actual", "Weight Gain", "FCR Std", "FCR Actual", "CFCR"]
                 + [f"Revd {n}" for n in phase_names]
                 + ["Revd(+)/Trfr(-)", "Feed Type Consumed", "Daily Cons", "Total Cons", "Closing Stock"]
                 + [f"Closing Stock {n}" for n in phase_names]
                 + ["Remarks", "Feed Requirement"])
    header_row(ws.max_row + 1, col_labels)
    std_cols = {10, 12, 14, 17}
    actual_cols = {11, 13, 15, 18}
    daily_fill_cols = {4}
    optional_fill_cols = {15} | set(range(20, 20 + len(phase_names))) | {20 + len(phase_names)}
    type_col = 21 + len(phase_names)
    remarks_col = 25 + 2 * len(phase_names)
    stock_cols = set(range(25 + len(phase_names), 25 + 2 * len(phase_names)))
    auto_cols = ({2, 3, 5, 6, 7, 8, 9, 16, 19, 23 + len(phase_names), 24 + len(phase_names),
                 26 + 2 * len(phase_names)})

    for r in daily_rows:
        row_idx = ws.max_row + 1
        if r.get("is_week_rollup"):
            values = (["Weekly Actual", f"Wk {r['week_no']}", r["opening"], r["mort"], r["cum_mort_pct"],
                      r["cum_mort"], r["cum_mort_pct"], r["balance"], r["livability_pct"],
                      r["std_feed_per_bird"], r["act_feed_per_bird"],
                      r["std_cum_feed_per_bird"], r["cum_feed_per_bird"],
                      r["std_bwt"], (None if r["bwt_stale"] else r["avg_bwt"]), r["weight_gain"],
                      r["std_fcr"], (None if r["bwt_stale"] else r["fcr"]),
                      (None if r["bwt_stale"] else r["cfcr"])]
                     + [None] * len(phase_names)
                     + [r["feed_in_out_display"], None, r["daily_cons_display"],
                        r["total_cons_display"], r["closing_stock_display"]]
                     + [v for v, _ in r["closing_stock_by_type"]]
                     + [None, None])
            ws.append([float(v) if isinstance(v, Decimal) else v for v in values])
            for cell in ws[row_idx]:
                cell.fill, cell.font, cell.border = FILL_WEEK, FONT_BOLD, BORDER
            continue

        values = ([r["entry_date"], r["age"], r["opening"], r["mort"], r["mort_pct"], r["cum_mort"],
                  r["cum_mort_pct"], r["balance"], r["livability_pct"],
                  r["std_feed_per_bird"], r["act_feed_per_bird"],
                  r["std_cum_feed_per_bird"], r["cum_feed_per_bird"],
                  r["std_bwt"], (None if r["bwt_stale"] else r["avg_bwt"]), r["weight_gain"],
                  r["std_fcr"], (None if r["bwt_stale"] else r["fcr"]),
                  (None if r["bwt_stale"] else r["cfcr"])]
                 + [(v if v is not None else None) for v in r["feed_received_by_type"]]
                 + [r["feed_in_out_display"], r["feed_type_consumed_display"],
                    r["daily_cons_display"], r["total_cons_display"], r["closing_stock_display"]]
                 + [v for v, _ in r["closing_stock_by_type"]]
                 + [r.get("remarks") or "-", r["req_feed_display"]])
        ws.append([float(v) if isinstance(v, Decimal) else v for v in values])
        row = ws[row_idx]
        for cell in row:
            cell.border = BORDER
        if r.get("is_last_entry"):
            for cell in row:
                cell.fill = FILL_TODAY
        else:
            for i in std_cols:
                row[i - 1].fill, row[i - 1].font = FILL_STD, FONT_BOLD
            for i in actual_cols:
                row[i - 1].fill = FILL_ACTUAL
            for i in daily_fill_cols:
                row[i - 1].fill, row[i - 1].font = FILL_DAILY, FONT_BLUE
            for i in optional_fill_cols:
                row[i - 1].fill, row[i - 1].font = FILL_OPTIONAL, FONT_BLUE
            row[type_col - 1].fill = FILL_TYPE
            row[remarks_col - 1].fill, row[remarks_col - 1].font = PatternFill("solid", fgColor="FFFFFF"), FONT_BLUE
            for i in stock_cols:
                row[i - 1].fill = FILL_STOCK
            for i in auto_cols:
                row[i - 1].fill = FILL_AUTO
        if r.get("fcr_exception"):
            row[17].font = FONT_EXCEPTION
        if r.get("livability_exception"):
            row[8].font = FONT_EXCEPTION
    for i in range(1, len(col_labels) + 1):
        ws.column_dimensions[ws.cell(row=3, column=i).column_letter].width = 13

    # Feed Reconciliation block
    ws2 = wb.create_sheet("Feed Reconciliation")
    header_row(1, ["Feed Type", "Age Range", "Std g/bird", "Requirement (kg)", "Feed In (kg)",
                  "Feed Out (kg)", "Consumed (kg)", "Availability (kg)", "Excess/Short Sent (kg)",
                  "Still To Send (kg)", "Bags To Send"])
    for r in recon_rows:
        ws2.append([r["item"], r.get("phase_band") or "-", r.get("due_bird"),
                   r.get("req_qty"), r["feed_in"], r["out_qty"], r["cons_qty"], r["avail_qty"],
                   r["excess_sent"], r["still_to_send"], r.get("bags")])
    if recon_rows and recon_totals:
        total_row_idx = ws2.max_row + 1
        ws2.append(["Total", "", "", recon_totals["req_qty"], recon_totals["feed_in"],
                   recon_totals["out_qty"], recon_totals["cons_qty"], recon_totals["avail_qty"],
                   recon_totals["excess_sent"], recon_totals["still_to_send"], recon_totals["bags"]])
        for cell in ws2[total_row_idx]:
            cell.font = FONT_BOLD
    for row in ws2.iter_rows():
        for cell in row:
            if isinstance(cell.value, Decimal):
                cell.value = float(cell.value)
            cell.border = BORDER
    for i in range(1, 12):
        ws2.column_dimensions[ws2.cell(row=1, column=i).column_letter].width = 16

    # Feed Forecast block
    ws3 = wb.create_sheet("Feed Forecast")
    if forecast:
        header_row(1, ["Habit % vs Std", "Avg Daily Mort (7d)", "Live Birds",
                      "Next 3 Days (kg)", "Next 7 Days (kg)", "Order Needed 7 Days (kg)",
                      "Bags", "Stock Covers (days)"]
                     + [f"Day +{i}" for i in range(1, len(forecast["days"]) + 1)])
        ws3.append([float(forecast["habit_pct_display"]), float(forecast["avg_daily_mort_7d"]),
                   float(forecast["live_birds"]), float(forecast["next_3d"]), float(forecast["next_7d"]),
                   float(forecast["order_needed_7d"]),
                   float(forecast["order_needed_7d_bags"]) if forecast["order_needed_7d_bags"] is not None else None,
                   float(forecast["stock_covers_days"]) if forecast["stock_covers_days"] is not None else None]
                  + [float(d) for d in forecast["days"]])
        for row in ws3.iter_rows():
            for cell in row:
                cell.border = BORDER
        for i in range(1, 9 + len(forecast["days"])):
            ws3.column_dimensions[ws3.cell(row=1, column=i).column_letter].width = 15

    # Batch Sales block
    ws4 = wb.create_sheet("Batch Sales")
    header_row(1, ["Date", "Sale No.", "Party Name", "DC No.", "Birds Sold", "Weight Sold (kg)",
                  "Avg Wt (kg)", "Rate (Rs/kg)", "Amount (Rs)", "Cum Birds Sold",
                  "Cum Weight Sold (kg)", "Vehicle No."])
    for s in sales_rows:
        ws4.append([s["date"], s["sale_no"], s.get("party") or "-", s.get("doc_no") or "-",
                   float(s["birds"]) if s["birds"] is not None else None,
                   float(s["weight"]) if s["weight"] is not None else None,
                   float(s["avg_weight"]) if s["avg_weight"] is not None else None,
                   float(s["rate"]) if s["rate"] is not None else None,
                   float(s["amount"]) if s["amount"] is not None else None,
                   float(s["cum_birds"]), float(s["cum_weight"]), s.get("vehicle") or "-"])
    if sales_rows:
        total_row_idx = ws4.max_row + 1
        ws4.append(["Total", "", "", "", float(sales_totals["birds"]), float(sales_totals["weight"]),
                   "", "", float(sales_totals["amount"]), "", "", ""])
        for cell in ws4[total_row_idx]:
            cell.font = FONT_BOLD
    for row in ws4.iter_rows():
        for cell in row:
            cell.border = BORDER
    for i in range(1, 13):
        ws4.column_dimensions[ws4.cell(row=1, column=i).column_letter].width = 15

    response = HttpResponse(
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    farm_slug = (batch.broiler_farm.farm_name or "farm").replace(" ", "_")
    response["Content-Disposition"] = f'attachment; filename="batch_daily_card_{farm_slug}_{batch.batch_name}.xlsx"'
    wb.save(response)
    return response


LIFTING_XLSX_COLUMNS = [
    # (heading, key, kind, width) -- kind: text / int / money / weight
    ("Date", "date", "date", 12), ("Branch", "branch", "text", 16), ("Line", "line", "text", 10),
    ("Farm", "farm", "text", 24), ("Batch", "batch", "text", 14), ("Cust Code", "code", "text", 12),
    ("Customer", "customer", "text", 30), ("Invoice", "invoice", "text", 16),
    ("Dc No.", "dc_no", "text", 12), ("Mean Age", "mean_age", "int", 10),
    ("Birds", "birds", "int", 10), ("Weight", "weight", "weight", 12),
    ("Avg Wt", "avg_wt", "weight", 10), ("Rate", "rate", "weight", 10),
    ("Amount", "amount", "money", 15), ("TCS Amount", "tcs", "money", 13),
    ("Total Amount", "total", "money", 15), ("Receipt Amount", "receipt", "money", 15),
    ("Day Ledger Balance", "ledger_balance", "money", 17), ("Dr/Cr", "ledger_cr_dr", "text", 7),
    ("Lifting Supervisor", "supervisor", "text", 22), ("Vehicle", "vehicle", "text", 14),
    ("Driver", "driver", "text", 16), ("Remarks", "remarks", "text", 40),
    ("Photos", "photo_count", "int", 8),
]


def _lifting_report_excel(request, shown, totals, company, criteria):
    """The Lifting Report as an .xlsx workbook, the rows exactly as the screen
    shows them -- each customer's day total line included -- with the grand
    total at the foot. Figures are real numbers, so the sheet can be summed,
    filtered and pivoted; nothing is pre-formatted into text."""
    import openpyxl
    from django.http import HttpResponse
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Lifting Report"
    cols = LIFTING_XLSX_COLUMNS
    last = get_column_letter(len(cols))

    ws.append([company.name if company else ""])
    ws["A1"].font = Font(bold=True, size=14)
    ws.append(["Lifting Report"])
    ws["A2"].font = Font(bold=True)
    ws.append([criteria])
    ws.append([f"Generated {timezone.localtime().strftime('%d-%m-%Y %H:%M')} by {request.user.get_username()}"])
    ws.append([])

    head = ws.max_row + 1
    ws.append([c[0] for c in cols])
    navy = PatternFill("solid", fgColor="1B3A6B")
    for cell in ws[head]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = navy
        cell.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
    ws.freeze_panes = ws.cell(row=head + 1, column=8)     # date..customer stay put

    amber = PatternFill("solid", fgColor="FFF4D6")
    formats = {"money": "#,##0.00", "weight": "#,##0.00", "int": "0"}

    def put(row, r, day=False):
        out = []
        for _h, key, kind, _w in cols:
            v = r.get(key, "")
            if key == "photo_count":
                v = len(r.get("photos") or []) if not day else ""
            if kind == "date":
                v = v if v else ""
            elif kind in ("money", "weight"):
                v = float(v) if v not in ("", None) else None
            elif kind == "int":
                v = int(v) if v not in ("", None) else None
            out.append(v)
        row_no = ws.max_row + 1
        ws.append(out)
        for i, (_h, _k, kind, _w) in enumerate(cols, start=1):
            cell = ws.cell(row=row_no, column=i)
            if kind == "date":
                cell.number_format = "dd-mm-yyyy"
            elif kind in formats:
                cell.number_format = formats[kind]
            if day:
                cell.fill = amber
                cell.font = Font(bold=True)
        return row_no

    for r in shown:
        if r.get("is_day_total"):
            line = dict(r)
            line["farm"] = f"Day total ({r['count']})"
            standing = {"due": "{} due", "advance": "{} ahead"}.get(r["standing"])
            if standing:
                line["remarks"] = (f"Received {r['receipt']:,.2f} of {r['total']:,.2f}; "
                                   + standing.format(f"{r['gap']:,.2f}"))
            elif r["standing"] == "paid":
                line["remarks"] = f"Received {r['receipt']:,.2f}; paid in full"
            else:
                line["remarks"] = f"Nothing received against {r['total']:,.2f}"
            put(ws, line, day=True)
        else:
            put(ws, r)

    foot = {"farm": "Total", "birds": totals["birds"], "weight": totals["weight"],
            "avg_wt": totals["avg_wt"], "rate": totals["rate"], "amount": totals["amount"],
            "tcs": totals["tcs"], "total": totals["total"], "receipt": totals["receipt"]}
    foot_no = put(ws, foot, day=True)
    ws.cell(row=foot_no, column=1).value = "Total"
    ws.cell(row=foot_no, column=4).value = None

    for i, (_h, _k, _kind, width) in enumerate(cols, start=1):
        ws.column_dimensions[get_column_letter(i)].width = width
    if ws.max_row - 1 > head:
        ws.auto_filter.ref = f"A{head}:{last}{ws.max_row - 1}"

    response = HttpResponse(
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response["Content-Disposition"] = 'attachment; filename="lifting_report.xlsx"'
    wb.save(response)
    return response


@login_required
def lifting_report(request):
    """Broiler > Reports > Lifting Report — a register of every Bird Sale
    (bird "lifting") within a Region/Branch/Line/Supervisor/Farm/Customer/date
    window: one row per lifting with weight, rate, amount, TCS, receipt and the
    farm/batch/line/supervisor context. Receipts (not linked to a single sale)
    are attributed to the customer's first lifting on each date."""
    from account.models import CompanyProfile
    from broiler.models import BirdSale, BirdSaleReceipt
    from sales.models import SalesInvoice
    from hr.models import Employee
    from django.utils.dateparse import parse_date

    q2 = Decimal("0.01")
    from_date = (request.GET.get("from_date") or "").strip()
    to_date = (request.GET.get("to_date") or "").strip()
    customer_id = (request.GET.get("customer") or "").strip()
    region_id = (request.GET.get("region") or "").strip()
    branch_id = (request.GET.get("branch") or "").strip()
    line = (request.GET.get("line") or "").strip()
    supervisor_id = (request.GET.get("supervisor") or "").strip()
    farm_id = (request.GET.get("farm") or "").strip()
    sale_type = (request.GET.get("type") or "").strip()
    # When a customer's day gets a total line: only when they had more than one
    # lifting that day (the default, since one lifting already shows its own
    # figures), for every customer-day, or never.
    day_totals = (request.GET.get("day_totals") or "multi").strip()
    if day_totals not in ("multi", "all", "off"):
        day_totals = "multi"

    # A fresh visit opens on the last 7 days rather than on every lifting ever
    # recorded (days=6, because today is one of the seven).
    #
    # Reset has to stay able to mean "all of it". It links to the bare URL, so
    # a cleared range and a fresh visit look identical on the querystring --
    # it carries all=1 to say the dates were emptied deliberately.
    if not from_date and not to_date and request.GET.get("all") != "1":
        _today = timezone.localdate()
        from_date = (_today - timedelta(days=6)).isoformat()
        to_date = _today.isoformat()

    fd = date_from_query(from_date)
    td = date_from_query(to_date)

    sales = (BirdSale.objects
             .select_related("customer", "farmer", "farm__branch", "farm__supervisor",
                             "lifting_supervisor", "batch")
             # The evidence the phone took on site is a column here, so it is
             # fetched with the page rather than one query per lifting.
             .prefetch_related("photos")
             .order_by("date", "id"))
    sales = scope_multi(request.user, sales,
                        farms="farm_id", branches="farm__branch_id")
    if fd:
        sales = sales.filter(date__gte=fd)
    if td:
        sales = sales.filter(date__lte=td)
    if customer_id.isdigit():
        sales = sales.filter(customer_id=customer_id)
    if region_id.isdigit():
        sales = sales.filter(farm__branch__region_id=region_id)
    if branch_id.isdigit():
        sales = sales.filter(farm__branch_id=branch_id)
    if line:
        sales = sales.filter(farm__line=line)
    if supervisor_id.isdigit():
        sales = sales.filter(lifting_supervisor_id=supervisor_id)
    if farm_id.isdigit():
        sales = sales.filter(farm_id=farm_id)
    if sale_type in ("customer", "farmer"):
        sales = sales.filter(sale_type=sale_type)
    sales = list(sales)

    # Receipts summed per (customer, date), attributed to that customer's first
    # lifting of the day (mirrors the reference report's receipt column).
    rcpt_qs = BirdSaleReceipt.objects.filter(sale_type="customer")
    rcpt_qs = scope_or_null(request.user, rcpt_qs,
                            "customer_groups", "customer__customer_group_id")
    if fd:
        rcpt_qs = rcpt_qs.filter(date__gte=fd)
    if td:
        rcpt_qs = rcpt_qs.filter(date__lte=td)
    if customer_id.isdigit():
        rcpt_qs = rcpt_qs.filter(customer_id=customer_id)
    rcpt_by_key = {}
    for rc in rcpt_qs:
        rcpt_by_key[(rc.customer_id, rc.date)] = rcpt_by_key.get((rc.customer_id, rc.date), Decimal("0")) + _num(rc.amount)

    # Per-customer ledger events, so each lifting row can show that customer's
    # running balance as of its OWN sale date (all postings up to and including
    # that day). opening is the signed receivable (Dr = owes us).
    from sales.models import Customer as _Customer
    cust_ids = {s.customer_id for s in sales if s.customer_id}
    cust_events = {}  # cust_id -> (opening_signed, [(date, delta), ...])
    if cust_ids:
        for cust in _Customer.objects.filter(id__in=cust_ids):
            opening = _num(cust.signed_opening_balance)
            events = []
            for bs in BirdSale.objects.filter(sale_type="customer", customer=cust):
                events.append((bs.date, _num(bs.amount)))
            for inv in SalesInvoice.objects.filter(customer=cust, is_active=True):
                events.append((inv.date, _num(inv.net_amount)))
            for rc in BirdSaleReceipt.objects.filter(sale_type="customer", customer=cust):
                events.append((rc.date, -_num(rc.amount)))
            cust_events[cust.id] = (opening, events)

    def _balance_asof(cust_id, on_date):
        """Customer's ledger balance up to (and including) on_date."""
        opening, events = cust_events[cust_id]
        bal = opening
        for d, delta in events:
            if d and on_date and d <= on_date:
                bal += delta
        return bal

    # One customer's liftings on a day sit together, so their day total can
    # follow them: date, then customer, then entry order. (A farmer-side lifting
    # has no customer and sorts after the day's customers.)
    sales.sort(key=lambda x: (x.date, 0 if x.customer_id else 1,
                              (x.customer.name if x.customer_id else "").lower(), x.id))

    rows = []
    seen_rcpt_keys = set()
    for s in sales:
        farm = s.farm
        batch = s.batch
        gross = (_num(s.net_weight) * _num(s.rate)).quantize(q2)
        tcs = Decimal("0.00")
        total = (_num(s.amount) + tcs).quantize(q2)

        # attribute the day's receipts to the first lifting of this customer/date
        receipt = Decimal("0.00")
        if s.customer_id:
            key = (s.customer_id, s.date)
            if key not in seen_rcpt_keys:
                seen_rcpt_keys.add(key)
                receipt = rcpt_by_key.get(key, Decimal("0.00")).quantize(q2)

        mean_age = ""
        _placed = _placement_date(batch)
        if _placed and s.date:
            mean_age = (s.date - _placed).days

        party = s.customer.name if s.customer_id else (s.farmer.farmer_name if s.farmer_id else "")
        code = s.customer.code if s.customer_id else ""
        if s.customer_id and s.customer_id in cust_events:
            bal = _balance_asof(s.customer_id, s.date)
            ledger_balance = abs(bal).quantize(q2)
            ledger_cr_dr = "Dr" if bal >= 0 else "Cr"
        else:
            ledger_balance, ledger_cr_dr = "", ""
        # This column is the lifting / weighment supervisor recorded on the sale,
        # not the farm's managing supervisor.
        supervisor = (str(s.lifting_supervisor) if s.lifting_supervisor_id
                      else s.lifting_supervisor_other)

        rows.append({
            "date": s.date, "code": code or "", "customer": party,
            "customer_id": s.customer_id,
            "invoice": s.sale_no, "dc_no": s.doc_no or "",
            "birds": s.birds or 0, "weight": _num(s.net_weight).quantize(q2),
            "avg_wt": _num(s.avg_weight).quantize(q2), "rate": _num(s.rate).quantize(q2),
            "amount": gross, "tcs": tcs, "total": total, "receipt": receipt,
            "ledger_balance": ledger_balance, "ledger_cr_dr": ledger_cr_dr,
            "branch": farm.branch.branch_name if farm and farm.branch_id else "",
            "line": farm.line if farm else "",
            "supervisor": supervisor,
            "farm": farm.farm_name if farm else "",
            "batch": batch.batch_name if batch else "",
            "mean_age": mean_age,
            "vehicle": s.vehicle or "", "driver": s.driver or "", "remarks": s.remarks or "",
            # What the supervisor photographed at the weighbridge, and where
            # they were standing. Empty for a lifting typed up at a desk from a
            # slip brought back — which is itself worth being able to see.
            "photos": [{"label": p.get_kind_display(), "url": p.image.url}
                       for p in s.photos.all() if p.image],
            "lift_latitude": s.lift_latitude, "lift_longitude": s.lift_longitude,
            "lift_place": s.lift_place or "",
        })

    tkeys = ["birds", "weight", "amount", "tcs", "total", "receipt"]
    totals = {k: sum((_num(r[k]) for r in rows), Decimal("0")) for k in tkeys}
    totals["avg_wt"] = _div(totals["weight"], totals["birds"]).quantize(q2)
    totals["rate"] = _div(totals["amount"], totals["weight"]).quantize(q2)
    for k in ("weight", "amount", "tcs", "total", "receipt"):
        totals[k] = totals[k].quantize(q2)
    totals["birds"] = int(totals["birds"])

    lines = (farms_for(request.user).exclude(line="").order_by("line")
             .values_list("line", flat=True).distinct())

    # The rows as shown: each customer's liftings on a day, followed -- when
    # there was more than one -- by a line with that day's total sale value
    # beside the total received from them that day. The figures above still come
    # from ``rows``, so a day total is never counted twice.
    shown = []
    groups = {}
    for r in rows:
        if r["customer_id"]:
            groups.setdefault((r["customer_id"], r["date"]), []).append(r)
    done = set()
    needed = {"multi": 2, "all": 1}.get(day_totals)
    for r in rows:
        shown.append(r)
        key = (r["customer_id"], r["date"])
        members = groups.get(key) or []
        if (needed and r["customer_id"] and len(members) >= needed
                and r is members[-1] and key not in done):
            done.add(key)
            birds = sum(int(m["birds"] or 0) for m in members)
            weight = sum((_num(m["weight"]) for m in members), Decimal("0"))
            amount = sum((_num(m["amount"]) for m in members), Decimal("0"))
            tcs = sum((_num(m["tcs"]) for m in members), Decimal("0"))
            total = sum((_num(m["total"]) for m in members), Decimal("0"))
            shown.append({
                "is_day_total": True, "date": r["date"],
                "customer": r["customer"], "customer_id": r["customer_id"],
                "count": len(members), "birds": birds,
                "weight": weight.quantize(q2),
                "avg_wt": _div(weight, Decimal(birds)).quantize(q2) if birds else Decimal("0.00"),
                "rate": _div(amount, weight).quantize(q2) if weight else Decimal("0.00"),
                "amount": amount.quantize(q2), "tcs": tcs.quantize(q2),
                "total": total.quantize(q2),
                # Everything received from the customer that day, whichever
                # lifting the figure was attributed to.
                "receipt": rcpt_by_key.get(key, Decimal("0.00")).quantize(q2),
                "ledger_balance": r["ledger_balance"], "ledger_cr_dr": r["ledger_cr_dr"],
            })
            # Where that day left the customer against what was sold to them:
            # what they still owe for it, paid it exactly, or paid ahead.
            gap = (shown[-1]["total"] - shown[-1]["receipt"]).quantize(q2)
            shown[-1]["gap"] = abs(gap)
            shown[-1]["standing"] = ("due" if gap > 0 else "advance" if gap < 0
                                     else "paid")
            if not shown[-1]["receipt"]:
                shown[-1]["standing"] = "unpaid"

    if (request.GET.get("export") or "").strip().lower() == "excel":
        parts = []
        if from_date or to_date:
            parts.append(f"From {fd.strftime('%d-%m-%Y') if fd else 'start'} to "
                         f"{td.strftime('%d-%m-%Y') if td else 'today'}")
        else:
            parts.append("All dates")
        if customer_id.isdigit():
            parts.append("Customer: " + (Customer.objects.filter(pk=customer_id)
                                          .values_list("name", flat=True).first() or customer_id))
        if region_id.isdigit():
            parts.append("Region: " + (Region.objects.filter(pk=region_id)
                                       .values_list("description", flat=True).first() or region_id))
        if branch_id.isdigit():
            parts.append("Branch: " + (Branch.objects.filter(pk=branch_id)
                                       .values_list("branch_name", flat=True).first() or branch_id))
        if line:
            parts.append("Line: " + line)
        if farm_id.isdigit():
            parts.append("Farm: " + (BroilerFarm.objects.filter(pk=farm_id)
                                     .values_list("farm_name", flat=True).first() or farm_id))
        if sale_type in ("customer", "farmer"):
            parts.append("Type: " + sale_type.title() + " sale")
        return _lifting_report_excel(request, shown, totals, CompanyProfile.get_solo(),
                                     " | ".join(parts))

    _qs = request.GET.copy()
    _qs.pop("export", None)

    return render(request, "lifting_report.html", {
        "export_qs": _qs.urlencode(),
        "rows": rows, "shown_rows": shown, "totals": totals,
        "customers": customers_for(request.user, Customer.objects.order_by("name")),
        "regions": Region.objects.order_by("description"),
        "branches": branches_for(request.user, Branch.objects.order_by("branch_name")),
        "lines": lines,
        "supervisors": Employee.objects.filter(relieve=False).order_by("full_name"),
        "farms": farms_for(request.user, BroilerFarm.objects.select_related("branch").order_by("farm_name")),
        "from_date": from_date, "to_date": to_date, "customer_id": customer_id,
        "region_id": region_id, "branch_id": branch_id, "line": line,
        "supervisor_id": supervisor_id, "farm_id": farm_id, "sale_type": sale_type,
        "day_totals": day_totals,
        "company": CompanyProfile.get_solo(),
    })


@login_required
def chicks_placement_report(request):
    """Register of every Chicks Placement transaction (Warehouse -> Farm/Batch
    Stock Transfer of a chicks-category item) within a Branch/Farm/date window
    (Broiler > Reports > Chicks Placement Report). Chicks Ordered/Transit
    Mortality/Shortage/Culls are the same reference-only fields as the Chicks
    Placement transaction itself — only Placement Qty ever reaches inventory.
    """
    from account.models import CompanyProfile
    from inventory.models import StockTransfer, Warehouse

    region_id = (request.GET.get("region") or "").strip()
    branch_id = (request.GET.get("branch") or "").strip()
    line = (request.GET.get("line") or "").strip()
    supervisor_id = (request.GET.get("supervisor") or "").strip()
    farm_id = (request.GET.get("farm") or "").strip()
    warehouse_id = (request.GET.get("warehouse") or "").strip()
    hatchery_id = (request.GET.get("hatchery") or "").strip()
    from_date = (request.GET.get("from_date") or "").strip()
    to_date = (request.GET.get("to_date") or "").strip()
    status = (request.GET.get("status") or "").strip().lower()
    export = (request.GET.get("export") or "display").strip().lower()
    # Date order is the register's natural reading; transaction-number order is
    # how it is read back against a stack of dispatch papers. Anything else in
    # the querystring falls back to date rather than reaching the ORM.
    sort = (request.GET.get("sort") or "date").strip().lower()
    if sort not in ("date", "trnum"):
        sort = "date"
    # Opens on the last seven days rather than an empty page: the register is
    # read to see what has just come in, and a blank first screen made every
    # visit start by typing the same search. An explicit date still wins, and
    # clearing both deliberately is what the other filters are for.
    if not from_date and not to_date:
        _today = timezone.localdate()
        from_date = (_today - timedelta(days=6)).isoformat()
        to_date = _today.isoformat()
    submitted = bool(region_id or branch_id or line or supervisor_id or farm_id
                     or warehouse_id or hatchery_id
                     or from_date or to_date or status or request.GET.get("submit"))

    rows, totals = [], None
    if submitted:
        qs = (StockTransfer.objects
              .filter(to_location_type="farm", item__in=chick_items())
              .select_related("to_farm__branch", "to_farm__supervisor", "to_batch",
                              "from_warehouse", "source_hatchery", "source_supplier", "item")
              # Oldest first, and within a day the transaction numbers run in
              # their own order — a day's placements read down the page the
              # way they were entered.
              .order_by(*(("trnum",) if sort == "trnum" else ("date", "trnum"))))
        # The dropdowns below are scoped, but nothing stopped a restricted user
        # leaving them on "All" (or editing the query string) and reading every
        # branch's placements. A placement has two ends, so either the receiving
        # farm/branch or the dispatching warehouse being in scope is enough.
        qs = scope_any(request.user, qs,
                       branches="to_farm__branch_id",
                       farms="to_farm_id",
                       sectors="from_warehouse_id")
        if region_id:
            qs = qs.filter(to_farm__branch__region_id=region_id)
        if branch_id:
            qs = qs.filter(to_farm__branch_id=branch_id)
        if line:
            qs = qs.filter(to_farm__line=line)
        if supervisor_id:
            qs = qs.filter(to_farm__supervisor_id=supervisor_id)
        if farm_id:
            qs = qs.filter(to_farm_id=farm_id)
        if warehouse_id:
            qs = qs.filter(from_warehouse_id=warehouse_id)
        if hatchery_id:
            # Prefixed "h:<id>" / "s:<id>" (see _chicks_sources). A bare number
            # is an older bookmarked URL, back when only hatcheries existed.
            kind, _, source_pk = hatchery_id.partition(":")
            if not source_pk:
                qs = qs.filter(source_hatchery_id=kind)
            elif kind == "s":
                qs = qs.filter(source_supplier_id=source_pk)
            else:
                qs = qs.filter(source_hatchery_id=source_pk)
        # Parsed rather than handed to the ORM as typed: a string shaped like
        # a date but impossible — "2026-02-30" — passes Django's format check
        # and then fails its validation, which is a 500 on a report page.
        _fd, _td = date_from_query(from_date), date_from_query(to_date)
        if _fd:
            qs = qs.filter(date__gte=_fd)
        if _td:
            qs = qs.filter(date__lte=_td)
        # Status reflects the linked Batch's own state (see batch_status below).
        if status == "active":
            qs = qs.filter(to_batch__isnull=False, to_batch__end_date__isnull=True)
        elif status == "completed":
            qs = qs.filter(to_batch__isnull=False, to_batch__end_date__isnull=False)

        # Free Quantity has no backing field on StockTransfer yet, so it's always
        # 0 (shown, not hidden, so the column stays honest about what isn't
        # tracked) and Total Chicks Placed = Quantity Received + Free Quantity.
        free_quantity = Decimal("0")
        t_ordered = t_mortality = t_shortage = t_culls = t_excess = Decimal("0")
        t_received = t_free = t_placed = t_amount = Decimal("0")
        mort_pct_sum = Decimal("0")
        farm_ids, branch_ids, warehouse_ids = set(), set(), set()
        for t in qs:
            ordered = t.chicks_ordered or Decimal("0")
            mortality = t.transit_mortality or Decimal("0")
            shortage = t.shortage or Decimal("0")
            culls = t.culls or Decimal("0")
            received = t.quantity or Decimal("0")
            placed = received + free_quantity
            amount = (received * (t.rate or Decimal("0"))).quantize(Decimal("0.01"))
            # Excess = birds received beyond what the ordered/loss breakdown expected
            # (only meaningful when Chicks Ordered was actually recorded).
            excess = Decimal("0")
            if ordered > 0:
                expected = max(ordered - mortality - shortage - culls, Decimal("0"))
                excess = max(received - expected, Decimal("0"))
            row_mort_pct = (mortality / ordered * 100).quantize(Decimal("0.01")) if ordered else Decimal("0")
            # Status reflects the linked Batch's own state — a Batch with no
            # end_date is still running (Active); once end_date is set it's
            # Closed. No batch linked means there's nothing to report on.
            if not t.to_batch_id:
                batch_status = ""
            elif t.to_batch.end_date is None:
                batch_status = "Active"
            else:
                batch_status = "Completed"
            rows.append({
                "batch_status": batch_status,
                "date": t.date, "trnum": t.trnum, "dc_no": t.dc_no,
                "branch_name": t.to_farm.branch.branch_name if t.to_farm_id else "",
                "line": t.to_farm.line if t.to_farm_id else "",
                "supervisor_name": t.to_farm.supervisor.name if t.to_farm_id and t.to_farm.supervisor_id else "",
                "farm_code": t.to_farm.farm_code if t.to_farm_id else "",
                "farm_name": t.to_farm.farm_name if t.to_farm_id else "",
                "batch_name": t.to_batch.batch_name if t.to_batch_id else "",
                "source_hatchery_name": t.source_name,
                "warehouse_name": t.from_warehouse.name if t.from_warehouse_id else "",
                "chicks_ordered": ordered, "transit_mortality": mortality,
                "mort_pct": row_mort_pct,
                "shortage": shortage, "culls": culls,
                "culls_pct": (culls / ordered * 100).quantize(Decimal("0.01")) if ordered else Decimal("0"),
                "excess": excess,
                "quantity_received": received, "free_quantity": free_quantity, "total_placed": placed,
                "rate": t.rate or Decimal("0"), "amount": amount,
                "farm_capacity": t.to_farm.farm_capacity if t.to_farm_id else "",
            })
            t_ordered += ordered; t_mortality += mortality; t_shortage += shortage
            t_culls += culls; t_excess += excess
            t_received += received; t_free += free_quantity; t_placed += placed; t_amount += amount
            mort_pct_sum += row_mort_pct
            if t.to_farm_id:
                farm_ids.add(t.to_farm_id)
                branch_ids.add(t.to_farm.branch_id)
            if t.from_warehouse_id:
                warehouse_ids.add(t.from_warehouse_id)

        shortage_pct = (t_shortage / t_ordered * 100).quantize(Decimal("0.01")) if t_ordered else Decimal("0")
        culls_pct = (t_culls / t_ordered * 100).quantize(Decimal("0.01")) if t_ordered else Decimal("0")
        totals = {
            "chicks_ordered": t_ordered, "transit_mortality": t_mortality,
            "mort_pct": (t_mortality / t_ordered * 100).quantize(Decimal("0.01")) if t_ordered else Decimal("0"),
            "shortage": t_shortage, "culls": t_culls, "culls_pct": culls_pct,
            "excess": t_excess,
            "quantity_received": t_received, "free_quantity": t_free, "total_placed": t_placed,
            "amount": t_amount,
        }
        # KPI cards: real, derived-only figures — no fabricated "status" metric,
        # since neither StockTransfer nor BroilerBatch tracks any such state.
        kpi = {
            "total_placed": t_placed,
            "total_ordered": t_ordered,
            "placed_pct": (t_placed / t_ordered * 100).quantize(Decimal("0.1")) if t_ordered else Decimal("100.0"),
            "total_mortality": t_mortality,
            "overall_mort_pct": totals["mort_pct"],
            "total_shortage": t_shortage,
            "shortage_pct": shortage_pct,
            "total_culls": t_culls,
            "culls_pct": culls_pct,
            "average_mort_pct": (mort_pct_sum / len(rows)).quantize(Decimal("0.01")) if rows else Decimal("0"),
            "farms_count": len(farm_ids),
            "branches_count": len(branch_ids),
            "warehouses_count": len(warehouse_ids),
        }

    if not submitted:
        kpi = {"total_placed": 0, "total_ordered": 0, "placed_pct": Decimal("0"),
               "total_mortality": 0, "overall_mort_pct": Decimal("0"), "average_mort_pct": Decimal("0"),
               "total_shortage": 0, "shortage_pct": Decimal("0"),
               "total_culls": 0, "culls_pct": Decimal("0"),
               "farms_count": 0, "branches_count": 0, "warehouses_count": 0}

    lines = (farms_for(request.user).exclude(line="").order_by("line")
             .values_list("line", flat=True).distinct())

    return render(request, "chicks_placement_report.html", {
        "regions": Region.objects.order_by("description"),
        "branches": branches_for(request.user, Branch.objects.order_by("branch_name")),
        "lines": lines,
        "supervisors": supervisors_for(request.user, Supervisor.objects.order_by("name")),
        "farms": farms_for(request.user, BroilerFarm.objects.select_related("branch").order_by("farm_name")),
        "warehouses": warehouses_for(request.user, Warehouse.objects.order_by("name")),
        "sources": _chicks_sources(request.user),
        "region_id": region_id, "branch_id": branch_id, "line": line,
        "supervisor_id": supervisor_id, "farm_id": farm_id,
        "warehouse_id": warehouse_id, "hatchery_id": hatchery_id,
        "from_date": from_date, "to_date": to_date, "status": status,
        "submitted": submitted, "rows": rows, "totals": totals, "kpi": kpi,
        "export": export, "sort": sort,
        "company": CompanyProfile.get_solo(),
    })


def _feed_phase_master_for(batch, on_date, masters):
    """The Feed Phase Master applying to a batch on a date, picked from an
    already-fetched list (same matching rules as ``resolve_feed_phase``:
    breed first, then the breed's bird category, within the effective
    window) so a whole report can match without re-querying per batch."""
    if not batch.breed_id:
        return None

    def eff_ok(m):
        if on_date and m.effective_from and on_date < m.effective_from:
            return False
        if on_date and m.effective_to and on_date > m.effective_to:
            return False
        return True

    cat_id = batch.breed.bird_category_id
    return (next((m for m in masters if m.breed_id == batch.breed_id and eff_ok(m)), None)
            or (next((m for m in masters if cat_id and m.bird_category_id == cat_id and eff_ok(m)), None)))


def _feed_programme_gap(batch, on_date, masters):
    """Why no Feed Phase Master applies to this batch — the sentence that says
    what to go and fix.

    "No feed programme" sends someone hunting for a master that, more often
    than not, already exists and has simply run out of window: the report went
    blank across every live flock because one programme's effective_to had
    passed a week earlier, and nothing on the page said so. The three causes
    need three different fixes, so they are named separately.
    """
    if not batch.breed_id:
        return "Batch has no breed - cannot match a feed programme"

    cat_id = batch.breed.bird_category_id
    # The same two hops the matcher takes, but ignoring the date, so a master
    # that would have matched can be reported as the near miss it is.
    near = [m for m in masters
            if m.breed_id == batch.breed_id
            or (cat_id and m.bird_category_id == cat_id)]
    if not near:
        return f"No feed programme for {batch.breed.description or 'this breed'}"

    for m in near:
        if on_date and m.effective_to and on_date > m.effective_to:
            return f"Feed programme expired {m.effective_to.strftime('%d-%m-%Y')}"
        if on_date and m.effective_from and on_date < m.effective_from:
            return f"Feed programme starts {m.effective_from.strftime('%d-%m-%Y')}"
    return "No feed programme"


def _feed_curve_at(curve, age):
    """Cumulative standard feed (g/bird) at `age`, read off a breed's ordered
    (age, cum_feed, body_weight, feed_intake) curve and carried forward from
    the last defined row. Nothing before the curve starts — cumulative feed
    there is zero, not the first row's value, which is why this doesn't reuse
    ``_breed_standard_at`` (that one carries backwards to keep Std columns
    populated)."""
    if age is None or age < 0 or not curve:
        return Decimal("0")
    value = Decimal("0")
    for row in curve:
        if row[0] > age:
            break
        value = row[1]
    return value


def _std_at(curve, age):
    """(body weight g, daily feed intake g) a standard bird of this breed has
    at `age`, carried forward from the last defined row — (None, None) when
    the breed has no curve."""
    if age is None or age < 0 or not curve:
        return None, None
    found = None
    for row in curve:
        if row[0] > age:
            break
        found = row
    if found is None:
        found = curve[0]
    return found[2], found[3]


def _flock_engine_context(batches, as_of_by_batch, masters=None):
    """What the feed engine needs for many flocks, read in a fixed number of
    queries, and the engine's figures for each.

    ``{batch_id: {...}}`` with ``placed``, ``start``, ``age``, ``departures``,
    ``daily_std``, ``fed`` (kg by feed item), ``lines`` and ``figs`` (the
    ``flock_figures`` answer, or ``None`` for a flock with no programme or no
    chicks placed). Used by the Live Flock Summary and the Batch Daily Card,
    which work a flock at a time; the Batch Wise report gathers the same inputs
    in its own pass and calls the same ``flock_figures``.
    """
    from inventory.models import StockTransfer
    batches = list(batches)
    if not batches:
        return {}
    ids = [b.id for b in batches]
    chick_ids = list(chick_items().values_list("id", flat=True))
    placement = {
        r["to_batch_id"]: (int(r["t"] or 0), r["d"])
        for r in (StockTransfer.objects.filter(to_batch_id__in=ids, item_id__in=chick_ids)
                  .values("to_batch_id").annotate(t=Sum("quantity"), d=Min("date")))
    }
    start = {b.id: (b.start_date or placement.get(b.id, (0, None))[1]) for b in batches}
    departures = fs_bulk.departures_by_age_bulk(
        [(b.id, start[b.id], as_of_by_batch[b.id]) for b in batches])
    std_by_breed = {}
    for breed_id, age_, intake in (BreedStandard.objects
                                   .filter(breed_id__in={b.breed_id for b in batches if b.breed_id})
                                   .values_list("breed_id", "age", "feed_intake")):
        std_by_breed.setdefault(breed_id, {})[age_] = Decimal(str(intake))
    fed = {}
    for slot_item, slot_qty in (("feed_1_id", "feed_1_qty"), ("feed_2_id", "feed_2_qty")):
        for r in (DailyEntry.objects.filter(batch_id__in=ids, **{f"{slot_item}__isnull": False})
                  .values("batch_id", slot_item).annotate(t=Sum(slot_qty))):
            bucket = fed.setdefault(r["batch_id"], {})
            bucket[r[slot_item]] = bucket.get(r[slot_item], Decimal("0")) + (r["t"] or Decimal("0"))
    if masters is None:
        masters = list(FeedPhaseMaster.objects.filter(status="active")
                       .select_related("breed", "bird_category")
                       .prefetch_related("lines__feed_item"))
    out = {}
    for b in batches:
        as_of = as_of_by_batch[b.id]
        placed = placement.get(b.id, (0, None))[0]
        age = (as_of - start[b.id]).days if start[b.id] else None
        master = _feed_phase_master_for(b, as_of, masters)
        lines = ([{"item": x.feed_item_id, "from_age": x.from_age, "to_age": x.to_age,
                   "cap": str(x.max_feed_qty)}
                  for x in sorted(master.lines.all(), key=lambda x: x.from_age) if x.feed_item_id]
                 if master else [])
        daily_std = std_by_breed.get(b.breed_id, {})
        departs = departures.get(b.id, {})
        figs = (fr_engine.flock_figures(lines, placed, departs, daily_std, age, fed.get(b.id, {}))
                if lines and placed else None)
        out[b.id] = {"placed": placed, "start": start[b.id], "age": age, "departures": departs,
                     "daily_std": daily_std, "fed": fed.get(b.id, {}), "lines": lines,
                     "master": master, "figs": figs}
    return out


def _phase_feed_due(curve, pl, age):
    """Feed (g/bird) a phase should have delivered by `age`, and the basis it
    was read from.

    Read off the Feed Phase Master's own Max Feed Qty for this phase, spread
    evenly over the phase's age band ("pro") so a flock still mid-phase is
    compared against how much of the phase has actually elapsed rather than
    the phase's whole-span target — comparing it to the full cap mid-phase
    would always flatter the flock. For an open-ended last phase the cap
    itself is due once the phase is reached ("cap"). Only when the Master
    carries no cap at all does this fall back to the breed standard's
    cumulative curve across the phase's own age band ("std"). Returns
    (None, "") when there's nothing on either source to go on.
    """
    if pl is None or age is None:
        return None, ""
    lo, hi = pl.from_age or 0, pl.to_age
    upto = age if hi is None else min(age, hi)
    if upto < lo:
        return Decimal("0"), "pro" if (pl.max_feed_qty or Decimal("0")) > 0 else ("std" if curve else "")
    cap_g = (pl.max_feed_qty or Decimal("0")) * 1000
    if cap_g > 0:
        if hi is None:
            return cap_g, "cap"
        span = Decimal(hi - lo + 1)
        elapsed = Decimal(min(upto - lo + 1, hi - lo + 1))
        return (cap_g * elapsed / span), "pro"
    if curve:
        due = _feed_curve_at(curve, upto) - _feed_curve_at(curve, lo - 1)
        if due > 0:
            return due, "std"
    return None, ""


def _warehouse_feed_stock(wh_ids, item_ids, as_of):
    """Feed on hand per item across a set of Warehouses, as of a date.

    Reconciled from the movements themselves — the same event set the Feed
    Dispatch & Stock ledger replays — rather than read off
    ``StockTransfer.stock``. That running-balance field is only written by the
    transfer flow, so a warehouse stocked by purchase or stock-receive and not
    since transferred out still carries a stale zero on it; counting the
    movements is the only way this agrees with what is really on the floor.
    """
    from purchase.models import GeneralPurchaseItem
    from inventory.models import (StockTransfer, StockReceiveItem, StockIssueItem,
                                  InventoryAdjustmentItem)
    bal = {}
    if not wh_ids or not item_ids:
        return bal

    def apply(rows, sign, field="t"):
        for r in rows:
            bal[r["item_id"]] = bal.get(r["item_id"], Decimal("0")) + sign * (r[field] or Decimal("0"))

    apply(StockTransfer.objects.filter(item_id__in=item_ids, to_warehouse_id__in=wh_ids, date__lte=as_of)
          .values("item_id").annotate(t=Sum("quantity")), 1)
    apply(StockTransfer.objects.filter(item_id__in=item_ids, from_warehouse_id__in=wh_ids, date__lte=as_of)
          .values("item_id").annotate(t=Sum("quantity")), -1)
    for r in (GeneralPurchaseItem.objects
              .filter(item_id__in=item_ids, farm_warehouse_id__in=wh_ids, purchase__date__lte=as_of)
              .values("item_id").annotate(t=Sum("rcv_qty"), f=Sum("free_qty"))):
        bal[r["item_id"]] = (bal.get(r["item_id"], Decimal("0"))
                             + (r["t"] or Decimal("0")) + (r["f"] or Decimal("0")))
    apply(StockReceiveItem.objects
          .filter(item_id__in=item_ids, location_type="warehouse", warehouse_id__in=wh_ids,
                  receive__date__lte=as_of).values("item_id").annotate(t=Sum("quantity")), 1)
    apply(StockIssueItem.objects
          .filter(item_id__in=item_ids, location_type="warehouse", warehouse_id__in=wh_ids,
                  issue__date__lte=as_of).values("item_id").annotate(t=Sum("quantity")), -1)
    for r in (InventoryAdjustmentItem.objects
              .filter(item_id__in=item_ids, adjustment__location_type="warehouse",
                      adjustment__warehouse_id__in=wh_ids, adjustment__date__lte=as_of)
              .values("item_id", "adjustment_type").annotate(t=Sum("quantity"))):
        sign = 1 if r["adjustment_type"] == "Add" else -1
        bal[r["item_id"]] = bal.get(r["item_id"], Decimal("0")) + sign * (r["t"] or Decimal("0"))
    return bal


def _feed_row_actions(r, *, is_current, next_phase, bag_kg):
    """What to do about one feed item on one flock, worst first.

    Everything here is a decision a scheduler can act on today - send feed,
    change phase, fix a broken stock figure - rather than a verdict on the
    flock. Ordering matters: the list is rendered in place, so the first entry
    is what the row is really telling you.
    """
    out = []
    cover = r["days_cover"]

    if r["avail_qty"] < 0:
        out.append(("urgent", "Stock negative - check transfers"))
    if cover is not None and cover >= 0 and r["daily_rate"] > 0:
        need = r["next_days"]
        bags = f" ({(need / bag_kg).quantize(Decimal('0.1'))} bags)" if bag_kg else ""
        if cover < 1.5:
            out.append(("urgent", f"Dispatch {need:.0f} Kg{bags} - {cover:.1f} d cover"))
        elif cover < 3:
            out.append(("warn", f"Send {need:.0f} Kg{bags} - {cover:.1f} d cover"))
    # The cap is the changeover trigger, so reaching it is an instruction to
    # move the flock on, not merely an overshoot to note.
    #
    # Judged on the engine's requirement, not on feed per surviving bird: the
    # feed eaten by birds that have since left is part of what was eaten, so
    # dividing it by the survivors called a flock that had lost birds "at cap"
    # well before it was. The cap is reached when eaten (carry-over included)
    # meets the requirement - the point the engine's To Feed reaches zero.
    if is_current and r.get("req_raw") is not None:
        reached, ratio = fr_engine.cap_position(r["cons_raw"], r["req_raw"], r["carry_raw"])
        if reached:
            out.append(("urgent", f"Cap reached - change to {next_phase}" if next_phase
                                  else "Cap reached - final phase"))
        elif ratio is not None and ratio >= Decimal("0.9"):
            out.append(("warn", f"Nearing cap - {next_phase} next" if next_phase
                                else "Nearing cap"))
    return out


def _feed_batch_actions(*, is_live, gap_days, no_programme, mort_pct, avg_bwt, std_bwt):
    """Flock-level notes that belong to the whole batch rather than one feed
    item, drawn from the same signals Live Flock Summary reads."""
    out = []
    if no_programme:
        # The reason, not the symptom: an expired window and a breed with no
        # programme at all need different people to fix different records.
        out.append(("warn", f"{no_programme} - nothing to schedule against"))
    if is_live and gap_days is not None and gap_days >= 2:
        out.append(("urgent" if gap_days >= 7 else "warn", f"Entries {gap_days} d stale"))
    if mort_pct is not None and mort_pct >= 5:
        out.append(("urgent" if mort_pct >= 8 else "warn", f"Mortality {mort_pct:.1f}%"))
    if std_bwt and avg_bwt:
        dev = (avg_bwt - std_bwt) / std_bwt * 100
        if dev <= -10:
            out.append(("urgent" if dev <= -20 else "warn", f"B.Wt {abs(dev):.0f}% below std"))
    return out


@login_required
def batch_wise_feed_scheduling_report(request):
    """Broiler > Reports > Batch wise Feed Scheduling Report — one row per feed
    phase of a batch's Feed Phase Master: the feed due by now set against what
    the batch actually received, ate and moved out, the feed still lying at the
    farm, and how long that feed will last at the flock's current rate.

    Live flocks are the default; Closed and All are there to look back at a
    finished batch, which is read as of the day it ended rather than today so
    its age, phase and closing burn rate are the ones it actually had.

    "Scheduled to Date (cumulative intake)" is feed due so far, not the phase's
    whole allowance — the Feed Phase Master's own Max Feed Qty for the phase,
    prorated by how far through the phase's age band the flock has got, where
    "Day's Intake" is the same figure read for today alone. See
    ``_phase_feed_due`` for how it is read and what the basis marker on each row
    means. Difference is that cumulative figure minus consumption, so a positive
    number is a flock behind schedule and a negative one is a flock ahead of
    it; the Phase Cap column keeps the changeover trigger itself in view.

    Every phase of the batch's programme is listed whatever the flock's age —
    a phase it hasn't reached still carries a Total Required Feed to procure
    against — and each row says in the Phase column whether it is the one being
    fed now, one already passed, or one still to come. Feed items used by a
    batch but absent from its programme also get a row (with no schedule), so
    nothing is dropped.

    "Total Required Feed" is the feed engine's lifetime requirement
    (``broiler.services.feed_requirement``) - birds placed x phase cap, less
    what each departed bird will never eat - so it agrees with the Daily Entry
    feed summary. Only feed items count here; a medicine moved to a batch by
    Stock Transfer does not become a feed row.

    Feed quantities are in Kg and per-bird feed in grams. Per-bird figures are
    against birds still alive (placed - mortality - culls - sold), falling back
    to birds placed before any are lost, matching how Live Flock Summary reads
    the same phase cap — scheduling feed for birds that have died would
    over-dispatch, and dividing consumption by them would understate what the
    surviving flock is really eating.

    Daily Rate is the mean of the flock's last three daily entries for that
    feed item within a fortnight, so Days Cover reports on the feed actually
    moving now; a phase the flock has finished, or one whose entries have gone
    stale, gets no rate and no cover rather than a fabricated one.

    Two column meanings worth stating, since both fold several transactions
    into one figure so that In - Consumed - Out always reconciles to Farm
    Stock: "Feed In" counts only Stock Transfers into the batch (feed
    purchases carry no batch/farm, so charging them here would credit every
    batch of the branch with the same feed), and "Transferred Out" counts all
    feed leaving the batch, whether returned to a warehouse or passed to
    another farm.
    """
    from inventory.models import Mapping, StockTransfer

    branch_id = (request.GET.get("branch") or "").strip()
    line = (request.GET.get("line") or "").strip()
    supervisor_id = (request.GET.get("supervisor") or "").strip()
    farm_id = (request.GET.get("farm") or "").strip()
    excess_only = bool(request.GET.get("excess"))
    status = (request.GET.get("status") or "live").strip().lower()
    sort = (request.GET.get("sort") or "farm").strip().lower()
    export = (request.GET.get("export") or "display").strip().lower()
    # How far ahead to project the dispatch. Three days was hardcoded, which
    # answers "what is urgent" but not "what do I order for the week" — the
    # question a feed buyer actually brings to this page.
    try:
        horizon = int(request.GET.get("horizon") or 3)
    except ValueError:
        horizon = 3
    horizon = horizon if horizon in (3, 7, 14) else 3
    submitted = bool(branch_id or line or supervisor_id or farm_id or excess_only
                     or request.GET.get("status") or request.GET.get("submit"))

    today = timezone.localdate()
    q2 = Decimal("0.01")
    rows, totals, feed_summary = [], None, []

    if submitted:
        batches = (BroilerBatch.objects
                   .select_related("broiler_farm__branch", "broiler_farm__supervisor",
                                   "breed__bird_category")
                   .order_by("broiler_farm__farm_name", "batch_name"))
        batches = scope_multi(request.user, batches,
                              farms="broiler_farm_id",
                              branches="broiler_farm__branch_id")
        if status == "closed":
            batches = batches.filter(Q(end_date__isnull=False) | Q(is_closed=True))
        elif status != "all":
            batches = batches.filter(end_date__isnull=True, is_closed=False)
        if branch_id.isdigit():
            batches = batches.filter(broiler_farm__branch_id=branch_id)
        if line:
            batches = batches.filter(broiler_farm__line=line)
        if supervisor_id.isdigit():
            batches = batches.filter(broiler_farm__supervisor_id=supervisor_id)
        if farm_id.isdigit():
            batches = batches.filter(broiler_farm_id=farm_id)
        batches = list(batches)
        batch_ids = [b.id for b in batches]

        # A finished flock is read as of the day it ended, not today: its age,
        # the feed phase it was on and its closing burn rate all belong to that
        # date, and measuring a batch that ended last winter against today would
        # age it into a phase it never saw.
        live_flag, as_of_by_batch = {}, {}
        for b in batches:
            is_live = b.end_date is None and not b.is_closed
            live_flag[b.id] = is_live
            as_of_by_batch[b.id] = today if is_live else min(b.end_date or b.closed_on or today, today)

        # Everything the rows need, in one aggregate per movement type rather
        # than per batch — this report spans every live flock in a branch.
        is_chick = Q(item__in=chick_items())
        # Placement also dates the flock: a batch with no start_date still has
        # a real placement — the chick transfer — to take its age from.
        placement = {
            r["to_batch_id"]: (r["t"] or Decimal("0"), r["d"])
            for r in (StockTransfer.objects.filter(to_batch_id__in=batch_ids).filter(is_chick)
                      .values("to_batch_id").annotate(t=Sum("quantity"), d=Min("date")))
        }
        # Feed items only. Excluding chicks alone let anything else moved to a
        # batch by Stock Transfer (a medicine, a vaccine) turn up as a "feed"
        # with its own stock, sent and farm-stock figures.
        feed_id_list = list(feed_items().values_list("id", flat=True))
        start_by_batch = {b.id: (b.start_date or placement.get(b.id, (None, None))[1]) for b in batches}
        # Every bird that has left each flock, for all flocks at once (three
        # queries, not three per batch), from the same sources the Daily Entry
        # reads.
        departures_all = fs_bulk.departures_by_age_bulk(
            [(b.id, start_by_batch[b.id], as_of_by_batch[b.id]) for b in batches])
        # What each farm holds and what was booked to each batch, from the same
        # movement replay the Daily Entry feed summary uses - replayed once per
        # feed item rather than once per farm and feed.
        positions = fs_bulk.farm_feed_positions(
            {(b.broiler_farm_id, as_of_by_batch[b.id]) for b in batches}, feed_id_list)
        open_flocks = {}
        for fid in (BroilerBatch.objects
                    .filter(broiler_farm_id__in={b.broiler_farm_id for b in batches},
                            end_date__isnull=True, is_closed=False)
                    .values_list("broiler_farm_id", flat=True)):
            open_flocks[fid] = open_flocks.get(fid, 0) + 1
        zero = Decimal("0")
        feed_in, feed_out = {}, {}
        for b in batches:
            # Feed booked to no batch is a lone open flock's own; with two
            # flocks open nobody can say whose it is, so it is left out of both.
            single = live_flag[b.id] and open_flocks.get(b.broiler_farm_id, 0) <= 1
            for item_id in feed_id_list:
                cell = positions.get((b.broiler_farm_id, as_of_by_batch[b.id], item_id))
                if not cell:
                    continue
                for bucket, target in ((cell["in"], feed_in), (cell["out"], feed_out)):
                    qty = bucket.get(b.id, zero) + (bucket.get(None, zero) if single else zero)
                    if qty:
                        target[(b.id, item_id)] = qty
        consumed = {}
        for slot_item, slot_qty in (("feed_1_id", "feed_1_qty"), ("feed_2_id", "feed_2_qty")):
            for r in (DailyEntry.objects.filter(batch_id__in=batch_ids, **{f"{slot_item}__isnull": False})
                      .values("batch_id", slot_item).annotate(t=Sum(slot_qty))):
                key = (r["batch_id"], r[slot_item])
                consumed[key] = consumed.get(key, Decimal("0")) + (r["t"] or Decimal("0"))

        # Birds lost, for the mortality note. The flock still eating is worked
        # out per batch below from the engine's own departure list.
        losses_by_batch = {
            r["batch_id"]: (r["m"] or 0) + (r["c"] or 0)
            for r in (DailyEntry.objects.filter(batch_id__in=batch_ids)
                      .values("batch_id").annotate(m=Sum("mortality"), c=Sum("culls")))
        }
        std_by_breed = {}
        last_entry_by_batch = {
            r["batch_id"]: r["d"]
            for r in (DailyEntry.objects.filter(batch_id__in=batch_ids)
                      .values("batch_id").annotate(d=Max("date")))
        }

        # Each breed's standard curve: cumulative feed drives the feed-due-so-far
        # figure, body weight and daily intake drive the flock notes and the
        # fallback burn rate for a phase with no entries to average.
        curves = {}
        for r in (BreedStandard.objects
                  .filter(breed_id__in={b.breed_id for b in batches if b.breed_id}, is_active=True)
                  .order_by("breed_id", "age")
                  .values("breed_id", "age", "cum_feed", "body_weight", "feed_intake")):
            curves.setdefault(r["breed_id"], []).append(
                (r["age"], r["cum_feed"] or Decimal("0"), r["body_weight"], r["feed_intake"]))

        # Latest weighed entry per batch (days without a weighing are skipped,
        # as in Live Flock Summary) for the body-weight-against-standard note.
        weight_by_batch = {}
        for de in (DailyEntry.objects.filter(batch_id__in=batch_ids, avg_weight_gms__gt=0)
                   .values("batch_id", "avg_weight_gms").order_by("-date", "-id")):
            weight_by_batch.setdefault(de["batch_id"], de["avg_weight_gms"])

        # Burn rate per feed item: the last few daily entries that used it in
        # the fortnight up to each batch's own reference date, so a live flock
        # whose entries have stopped doesn't keep projecting cover off stale
        # numbers and a closed one is rated on the days it was actually fed.
        window = timedelta(days=14)
        floor = min((a - window for a in as_of_by_batch.values()), default=today)
        recent_feed = {}
        for de in (DailyEntry.objects.filter(batch_id__in=batch_ids, date__gte=floor)
                   .values("batch_id", "date", "feed_1_id", "feed_1_qty", "feed_2_id", "feed_2_qty")
                   .order_by("-date", "-id")):
            as_of = as_of_by_batch.get(de["batch_id"], today)
            if not (as_of - window <= de["date"] <= as_of):
                continue
            for slot_item, slot_qty in (("feed_1_id", "feed_1_qty"), ("feed_2_id", "feed_2_qty")):
                if not de[slot_item]:
                    continue
                bucket = recent_feed.setdefault((de["batch_id"], de[slot_item]), [])
                if len(bucket) < 3:
                    bucket.append(de[slot_qty] or Decimal("0"))
        daily_rate = {k: _div(sum(v), len(v)) for k, v in recent_feed.items() if v}

        masters = list(FeedPhaseMaster.objects.filter(status="active")
                       .select_related("breed", "bird_category")
                       .prefetch_related("lines__feed_item"))
        item_meta = {
            r["id"]: r for r in Item.objects.filter(
                id__in={i for _b, i in list(feed_in) + list(feed_out) + list(consumed)}
            ).values("id", "description", "kg_per_bag")
        }

        groups = []
        farm_rate = {}
        for batch in batches:
            farm = batch.broiler_farm
            as_of = as_of_by_batch.get(batch.id, today)
            is_live = live_flag.get(batch.id, True)
            placed, placed_on = placement.get(batch.id, (Decimal("0"), None))
            start = batch.start_date or placed_on
            age = (as_of - start).days if start else None
            # Every bird that has left, by the age it left at - deaths, culls,
            # sales and lifted birds not yet billed, each once. The same list
            # the Daily Entry's feed summary reads, so the two agree.
            departures = departures_all.get(batch.id, {})
            alive = placed - sum(departures.values())
            # Before any bird is lost the two are the same; once a flock is
            # fully sold out, fall back to placed so the phase figures stay
            # readable instead of collapsing to zero.
            birds = alive if alive > 0 else placed
            master = _feed_phase_master_for(batch, as_of, masters)
            # Required is the feed engine's lifetime requirement: birds placed
            # x phase cap, less what each departed bird will never eat. Live
            # birds x cap gave the dead birds' share back in full (they had
            # eaten theirs) and, for a flock sold out, fell back to birds
            # placed and counted nothing back at all.
            required_by_feed, sched, sched_basis, carry_map = {}, {}, {}, {}
            if master and placed:
                if batch.breed_id not in std_by_breed:
                    std_by_breed[batch.breed_id] = {
                        a: Decimal(str(x)) for a, x in BreedStandard.objects
                        .filter(breed_id=batch.breed_id).values_list("age", "feed_intake")}
                engine_lines = [{"item": x.feed_item_id, "from_age": x.from_age,
                                 "to_age": x.to_age, "cap": str(x.max_feed_qty)}
                                for x in sorted(master.lines.all(), key=lambda x: x.from_age)
                                if x.feed_item_id]
                # One call for the requirement, what is scheduled to date, the
                # day's intake and the carry-over: the same function the Live
                # Flock Summary and the Batch Daily Card read, so they agree.
                figs = fr_engine.flock_figures(
                    engine_lines, placed, departures, std_by_breed[batch.breed_id], age,
                    {i: consumed.get((batch.id, i), Decimal("0")) for i in {l["item"] for l in engine_lines}})
                required_by_feed, sched = figs["required"], figs["sched"]
                sched_basis, carry_map = figs["basis"], figs["carry"]
            curve = curves.get(batch.breed_id) or []
            last_entry = last_entry_by_batch.get(batch.id)
            gap_days = (as_of - last_entry).days if last_entry else None
            mort_pct = (_div(losses_by_batch.get(batch.id, 0) * 100, placed)
                        if placed else None)
            std_bwt, std_intake = _std_at(curve, age)
            avg_bwt = weight_by_batch.get(batch.id)

            # Phases of the batch's own programme, in feeding order, then any
            # other feed item it has actually moved or eaten (no schedule to
            # compare against, but its stock still belongs on the farm).
            phase_items, ordered = [], []
            if master:
                for pl in sorted(master.lines.all(), key=lambda x: (x.from_age, x.seq_no)):
                    if pl.status == "active" and pl.feed_item_id and pl.feed_item_id not in phase_items:
                        phase_items.append(pl.feed_item_id)
                        ordered.append((pl.feed_item_id, pl.feed_item.description,
                                        pl.feed_item.kg_per_bag, pl))
            for _b, item_id in [k for k in list(feed_in) + list(feed_out) + list(consumed) if k[0] == batch.id]:
                if item_id not in phase_items:
                    phase_items.append(item_id)
                    meta = item_meta.get(item_id) or {}
                    ordered.append((item_id, meta.get("description") or "", meta.get("kg_per_bag"), None))

            # Which phase the flock is on now, and what follows it — the
            # changeover instruction needs both.
            phase_lines = [o for o in ordered if o[3] is not None]
            current_item, next_phase = None, ""
            for idx, (iid, _nm, _kg, pl) in enumerate(phase_lines):
                if age is not None and pl.from_age <= age and (pl.to_age is None or age <= pl.to_age):
                    current_item = iid
                    next_phase = phase_lines[idx + 1][1] if idx + 1 < len(phase_lines) else ""
                    break

            batch_rows = []
            for item_id, item_name, kg_per_bag, pl in ordered:
                in_qty = feed_in.get((batch.id, item_id), Decimal("0"))
                cons_qty = consumed.get((batch.id, item_id), Decimal("0"))
                out_qty = feed_out.get((batch.id, item_id), Decimal("0"))
                s_row = sched.get(item_id) if pl is not None else None
                due_qty = s_row["to_date"] if s_row else None
                # Per bird placed, so it can never read above the phase cap: the
                # feed birds that have since left ate belongs to the flock's
                # schedule, not to the survivors alone.
                due_bird = (_div(due_qty, placed) * 1000) if (due_qty is not None and placed) else None
                basis = ({"standard": "std", "even_spread": "even"}.get(sched_basis.get(item_id), "")
                         if s_row else "")
                cons_bird = _div(cons_qty, birds) * 1000
                # One pile per farm, shared by every flock on it, as in the
                # Daily Entry: what arrived, less what left, less what every
                # flock there has fed. Never clamped - a farm that fed more
                # than it was sent reads negative, and says so.
                pool = (positions.get((batch.broiler_farm_id, as_of, item_id)) or {}).get("pool", Decimal("0"))
                avail_qty = pool
                sent_qty = in_qty - out_qty
                req_raw = required_by_feed.get(item_id) if (pl is not None and pl.max_feed_qty) else None
                carry_in = carry_map.get(item_id, Decimal("0"))
                net_req = max(Decimal("0"), req_raw - carry_in) if req_raw is not None else None
                pending_qty = max(Decimal("0"), net_req - sent_qty) if net_req is not None else None
                excess_qty = max(Decimal("0"), sent_qty - net_req) if net_req is not None else None
                is_current = pl is not None and item_id == current_item
                rate = daily_rate.get((batch.id, item_id), Decimal("0"))
                # With no entries to average, the phase the flock is on can
                # still be projected from the breed's standard daily intake —
                # which is exactly when cover matters most. Finished phases get
                # no such fallback; they aren't being eaten any more.
                rate_basis = "actual" if rate > 0 else ""
                if rate <= 0 and is_current and s_row:
                    rate = s_row["day"]
                    rate_basis = "std" if rate > 0 else ""
                cap_bird = ((pl.max_feed_qty or Decimal("0")) * 1000) if pl else None
                batch_rows.append({
                    "item": item_name, "item_id": item_id,
                    # Plain hyphen, not an en dash: this string goes out through
                    # CSV, where a non-ASCII character turns to mojibake in Excel.
                    "phase_band": ("" if pl is None else
                                   (f"{pl.from_age}+" if pl.to_age is None else f"{pl.from_age}-{pl.to_age}")),
                    # Every phase of the programme is listed whatever the
                    # flock's age, so each says where it stands: the one being
                    # fed now, one already behind it, or one still to come
                    # (listed so its Total Required can be procured ahead).
                    "phase_state": ("" if pl is None or age is None else
                                    "current" if is_current else
                                    "upcoming" if pl.from_age > age else "done"),
                    # Per-bird feed reads in grams, as everywhere else in the
                    # broiler reports; the phase cap is held per bird in Kg,
                    # so it is scaled here rather than stored that way.
                    "cap_bird": cap_bird.quantize(q2) if cap_bird else None,
                    # The whole phase's requirement for this flock, against
                    # which Scheduled to Date is the part due so far.
                    "req_qty": (required_by_feed[item_id].quantize(q2)
                                if cap_bird and item_id in required_by_feed else None),
                    # What a standard bird of this breed eats on today's day of
                    # age, and what that comes to across the flock — the day's
                    # requirement, shown against the phase actually being fed
                    # since that is the feed the intake applies to.
                    "intake_bird": ((s_row["day_per_bird"] * 1000).quantize(q2)
                                    if is_current and s_row else None),
                    "intake_qty": (s_row["day"].quantize(q2) if is_current and s_row else None),
                    "due_bird": due_bird.quantize(q2) if due_bird is not None else None,
                    "due_qty": due_qty.quantize(q2) if due_qty is not None else None,
                    "basis": basis,
                    "req_raw": req_raw, "cons_raw": cons_qty, "carry_raw": carry_in,
                    "feed_in": in_qty.quantize(q2),
                    "sent_qty": sent_qty.quantize(q2),
                    "carry_in": carry_in.quantize(q2) if req_raw is not None else None,
                    "pending_qty": pending_qty.quantize(q2) if pending_qty is not None else None,
                    "excess_qty": excess_qty.quantize(q2) if excess_qty is not None else None,
                    "cons_bird": cons_bird.quantize(q2), "cons_qty": cons_qty.quantize(q2),
                    "out_qty": out_qty.quantize(q2),
                    "avail_qty": avail_qty.quantize(q2),
                    "bags": _div(avail_qty, kg_per_bag).quantize(q2) if kg_per_bag else None,
                    "diff_bird": ((_div(due_qty - cons_qty, birds) * 1000).quantize(q2)
                                  if due_qty is not None else None),
                    "diff_kgs": (due_qty - cons_qty).quantize(q2) if due_qty is not None else None,
                    "daily_rate": rate.quantize(q2), "rate_basis": rate_basis,
                    # No rate at all means no honest projection — a finished
                    # phase with no standard to fall back on, not "0 days".
                    # Cover is the farm's one pile over every live flock's
                    # rate; it is filled in once every flock has been read.
                    "days_cover": None, "rate_raw": rate,
                    "next_days": (rate * horizon).quantize(q2),
                    "is_current": is_current, "next_phase": next_phase,
                    "bag_kg": kg_per_bag,
                    # Feeding order, so the per-feed summary below lists items
                    # the way the programme runs rather than alphabetically.
                    "sort_age": pl.from_age if pl else 9999,
                })

            for r in batch_rows:
                if r["item_id"] is not None:
                    key = (farm.id, r["item_id"]) if is_live else ("batch", batch.id, r["item_id"])
                    farm_rate[key] = farm_rate.get(key, Decimal("0")) + r["rate_raw"]

            if excess_only:
                # Excess is measured against the phase's requirement (the cap
                # for the birds actually owed it), not against the standard
                # curve the Difference column uses: the cap is the operational
                # allowance a farm shouldn't feed past, while the curve is a
                # performance benchmark a flock can trail either way.
                batch_rows = [r for r in batch_rows
                              if r["req_raw"] is not None
                              and r["cons_raw"] + r["carry_raw"] > r["req_raw"]]
            elif not batch_rows:
                # Keep a placed-but-idle flock visible instead of silently
                # dropping it out of the branch's scheduling picture.
                batch_rows = [{"item": "", "item_id": None, "phase_band": "", "phase_state": "",
                               "cap_bird": None, "req_qty": None,
                               "intake_bird": None, "intake_qty": None,
                               "due_bird": None, "due_qty": None, "basis": "",
                               "feed_in": Decimal("0.00"), "sent_qty": Decimal("0.00"),
                               "carry_in": None, "pending_qty": None, "excess_qty": None,
                               "rate_raw": Decimal("0"), "cons_bird": Decimal("0.00"),
                               "cons_qty": Decimal("0.00"), "out_qty": Decimal("0.00"),
                               "avail_qty": Decimal("0.00"), "bags": None,
                               "diff_bird": None, "diff_kgs": None,
                               "daily_rate": Decimal("0.00"), "rate_basis": "",
                               "days_cover": None, "next_days": Decimal("0.00"),
                               "is_current": False, "next_phase": "", "bag_kg": None,
                               "sort_age": 9999}]
            if not batch_rows:
                continue

            # Anything that would otherwise make a figure look wrong rather
            # than say why: no programme to schedule against, a flock that has
            # stopped reporting, or stock that has gone impossible.
            flags = []
            programme_gap = (_feed_programme_gap(batch, as_of, masters)
                             if master is None else "")
            if programme_gap:
                flags.append(programme_gap)
            if not is_live:
                flags.append(f"Closed {as_of.strftime('%d-%m-%Y')}")
            elif last_entry and (today - last_entry).days > 14:
                # Only a running flock owes daily entries; a finished one
                # having none lately is simply what "finished" looks like.
                flags.append(f"No entry since {last_entry.strftime('%d-%m-%Y')}")
            if any(r["avail_qty"] < 0 for r in batch_rows):
                flags.append("Negative stock")

            batch_actions = _feed_batch_actions(
                is_live=is_live, gap_days=gap_days, no_programme=programme_gap,
                mort_pct=mort_pct, avg_bwt=avg_bwt, std_bwt=std_bwt)
            groups.append({
                "batch": batch, "farm": farm, "rows": batch_rows, "flags": flags,
                "batch_actions": batch_actions, "is_live": is_live,
                "age": age, "placed": placed, "birds": birds, "as_of": as_of,
                "last_entry": last_entry, "gap_days": gap_days,
                "start": start, "min_cover": None,
                "programme_gap": programme_gap,
            })

        # Days cover: the farm's one pile against every live flock's rate on it
        # (a closed flock is read against its own), then the actions that
        # depend on it.
        for g in groups:
            for r in g["rows"]:
                if r["item_id"] is None:
                    continue
                key = ((g["farm"].id, r["item_id"]) if g["is_live"]
                       else ("batch", g["batch"].id, r["item_id"]))
                total_rate = farm_rate.get(key, Decimal("0"))
                r["days_cover"] = (_div(r["avail_qty"], total_rate).quantize(q2)
                                   if total_rate > 0 else None)
            for r in g["rows"]:
                r["actions"] = _feed_row_actions(
                    r, is_current=r["is_current"], next_phase=r["next_phase"],
                    bag_kg=r["bag_kg"])
            if g["rows"]:
                g["rows"][0]["actions"] = g["batch_actions"] + g["rows"][0]["actions"]
            covers = [r["days_cover"] for r in g["rows"] if r["days_cover"] is not None]
            g["min_cover"] = min(covers) if covers else None

        # Urgency ordering is what makes this a dispatch list rather than a
        # register; flocks with no rate to project from sort last either way.
        if sort == "cover":
            groups.sort(key=lambda g: (g["min_cover"] is None,
                                       g["min_cover"] if g["min_cover"] is not None else 0))

        t_req = t_intake = t_due = t_in = t_cons = t_out = t_avail = Decimal("0")
        t_rate = t_next3 = t_bags = Decimal("0")
        t_low_cover = t_negative = t_no_prog = t_urgent = 0
        t_has_req = False
        # A farm's stock is one pile however many flocks share it, so it is
        # added to a total once, not once per flock.
        pool_users, seen_pool, latest_asof = {}, set(), {}
        for g in groups:
            for r in g["rows"]:
                if r["item_id"] is not None:
                    k = (g["farm"].id, r["item_id"], g["as_of"])
                    pool_users[k] = pool_users.get(k, 0) + 1
                    fk = (g["farm"].id, r["item_id"])
                    latest_asof[fk] = max(latest_asof.get(fk, g["as_of"]), g["as_of"])
        for sl_no, g in enumerate(groups, start=1):
            batch, farm = g["batch"], g["farm"]
            search_key = " ".join([farm.farm_name or "", farm.farm_code or "", batch.batch_name or "",
                                   farm.line or "", *(r["item"] for r in g["rows"])]).lower()
            if g["programme_gap"]:
                t_no_prog += 1
            for i, r in enumerate(g["rows"]):
                r.update({
                    "sl_no": sl_no if i == 0 else "",
                    "farm_name": farm.farm_name if i == 0 else "",
                    "batch_name": batch.batch_name if i == 0 else "",
                    "age": (g["age"] if g["age"] is not None else "") if i == 0 else "",
                    "last_entry": g["last_entry"] if i == 0 else "",
                    "gap_days": (g["gap_days"] if g["gap_days"] is not None else "") if i == 0 else "",
                    "placed": g["placed"] if i == 0 else "",
                    "birds": g["birds"] if i == 0 else "",
                    "flags": g["flags"] if i == 0 else [],
                    "is_first": i == 0, "group": sl_no, "search": search_key,
                    "farm_code": farm.farm_code, "branch": farm.branch.branch_name if farm.branch_id else "",
                    "line": farm.line or "",
                    "supervisor": farm.supervisor.name if farm.supervisor_id else "",
                    # Farm name links through to this flock's day-by-day
                    # register, opened over the batch's own life rather than
                    # that report's default last-30-days.
                    "farm_id": farm.id, "batch_id": batch.id,
                    "entry_from": g["start"].isoformat() if g["start"] else "",
                    "entry_to": g["as_of"].isoformat(),
                })
                if r["req_qty"] is not None:
                    t_req += r["req_qty"]
                    t_has_req = True
                t_intake += r["intake_qty"] or Decimal("0")
                t_due += r["due_qty"] or Decimal("0")
                pool_key = (farm.id, r["item_id"])
                # One pile per farm and feed. A finished flock's row shows the
                # pile as it stood the day it ended; only the latest reading of
                # a farm's pile goes into a total, or the same feed would be
                # counted once for every date it was read.
                r["stock_first"] = (r["item_id"] is not None and pool_key not in seen_pool
                                    and g["as_of"] == latest_asof.get(pool_key))
                r["stock_shared"] = pool_users.get((farm.id, r["item_id"], g["as_of"]), 0) > 1
                t_in += r["feed_in"]; t_cons += r["cons_qty"]
                t_out += r["out_qty"]
                if r["stock_first"]:
                    seen_pool.add(pool_key)
                    t_avail += r["avail_qty"]
                    t_bags += r["bags"] or Decimal("0")
                    if r["avail_qty"] < 0:
                        t_negative += 1
                t_rate += r["daily_rate"]; t_next3 += r["next_days"]
                if r["days_cover"] is not None and r["days_cover"] < 3:
                    t_low_cover += 1
                # Flat text so the same actions survive into CSV/Excel.
                r["action_text"] = "; ".join(t for _lvl, t in r["actions"])
                if any(lvl == "urgent" for lvl, _t in r["actions"]):
                    t_urgent += 1
            rows.extend(g["rows"])

        # Per feed type, across everything the filters selected. A single
        # grand total mixes Pre-Starter with Finisher into a figure nobody can
        # order against — what a buyer needs is how much of each feed.
        by_feed = {}
        for r in rows:
            b = by_feed.setdefault(r["item"] or "(no feed item)", {
                "item": r["item"] or "(no feed item)", "item_id": r["item_id"],
                "sort_age": r["sort_age"],
                "batches": set(), "bag_kg": r["bag_kg"],
                "req_qty": Decimal("0"), "intake_qty": Decimal("0"), "next_days": Decimal("0"),
                "feed_in": Decimal("0"), "cons_qty": Decimal("0"), "avail_qty": Decimal("0"),
                "bags": Decimal("0"), "sent_qty": Decimal("0"),
                "pending_qty": Decimal("0"), "excess_qty": Decimal("0"),
                # Whether any flock eating this feed has a programme to be
                # measured against. Without one there is no requirement, and
                # every figure derived from it is guesswork dressed as a total.
                "has_req": False,
            })
            b["has_req"] = b["has_req"] or r["req_qty"] is not None
            b["sort_age"] = min(b["sort_age"], r["sort_age"])
            b["batches"].add(r["group"])
            b["bag_kg"] = b["bag_kg"] or r["bag_kg"]
            for k in ("req_qty", "intake_qty", "next_days", "feed_in", "cons_qty", "sent_qty",
                      "pending_qty", "excess_qty"):
                b[k] += r[k] or Decimal("0")
            if r["stock_first"]:
                b["avail_qty"] += r["avail_qty"]
                b["bags"] += r["bags"] or Decimal("0")
        feed_summary = sorted(by_feed.values(), key=lambda b: (b["sort_age"], b["item"]))
        # What the branch warehouses could actually dispatch against that. A
        # Warehouse reaches its Branch through inventory.Mapping, the same hop
        # the batch report takes.
        branch_ids = {g["farm"].branch_id for g in groups if g["farm"].branch_id}
        wh_ids = list(Mapping.objects.filter(type=Mapping.TYPE_SECTOR_BRANCH, to_id__in=branch_ids)
                      .values_list("from_id", flat=True))
        item_ids = {r["item_id"] for r in rows if r["item_id"]}
        wh_stock = _warehouse_feed_stock(wh_ids, item_ids, today)

        for b in feed_summary:
            b["batches"] = len(b["batches"])
            # What is still to reach the farms for the whole programme; a
            # negative reads as already over-delivered, not as nothing to send.
            #
            # None when no flock eating this feed has a programme. Subtracting
            # deliveries from a requirement of zero produced a large negative —
            # "3 tonnes over-delivered" — for a requirement nobody had worked
            # out, which is the one number on this page a buyer must not be
            # given wrongly.
            # Summed row by row: feed over-sent to one farm does not cover
            # what another still needs. The over-sent feed is shown apart.
            b["to_send"] = b["pending_qty"] if b["has_req"] else None
            b["next_bags"] = (b["next_days"] / b["bag_kg"]).quantize(q2) if b["bag_kg"] else None
            b["wh_stock"] = wh_stock.get(b["item_id"], Decimal("0"))
            # Nothing can be dispatched out of a negative balance, so the
            # shortfall is measured against stock actually on hand: a warehouse
            # whose books have gone negative is a data problem to fix (flagged
            # in red), not extra feed to go and buy.
            b["short_by"] = (max(b["to_send"] - max(b["wh_stock"], Decimal("0")), Decimal("0"))
                             if b["to_send"] is not None else None)

        totals = {"next_bags": sum((b["next_bags"] or Decimal("0") for b in feed_summary),
                                     Decimal("0")),
                  "wh_stock": sum((b["wh_stock"] for b in feed_summary), Decimal("0")),
                  "short_by": sum((b["short_by"] or Decimal("0") for b in feed_summary),
                                  Decimal("0")),
                  # None rather than zero when nothing selected has a
                  # programme: an empty total reads as "nothing needed", which
                  # is the opposite of "not yet worked out".
                  "req_qty": t_req if t_has_req else None,
                  "has_req": t_has_req,
                  "intake_qty": t_intake,
                  "due_qty": t_due, "feed_in": t_in, "cons_qty": t_cons,
                  "sent_qty": sum((b["sent_qty"] for b in feed_summary), Decimal("0")),
                  "excess_qty": sum((b["excess_qty"] for b in feed_summary), Decimal("0")),
                  "out_qty": t_out, "avail_qty": t_avail, "bags": t_bags,
                  "diff_kgs": t_due - t_cons, "daily_rate": t_rate, "next_days": t_next3,
                  "low_cover": t_low_cover, "negative": t_negative, "no_programme": t_no_prog,
                  "urgent": t_urgent, "batches": len(groups)}

        if export in ("csv", "excel"):
            return _feed_scheduling_export(rows, totals, export, feed_summary, horizon)

    lines = (farms_for(request.user).exclude(line="").order_by("line")
             .values_list("line", flat=True).distinct())

    return render(request, "batch_wise_feed_scheduling_report.html", {
        "branches": branches_for(request.user, Branch.objects.order_by("branch_name")),
        "lines": lines,
        "supervisors": supervisors_for(request.user, Supervisor.objects.order_by("name")),
        "farms": farms_for(request.user, BroilerFarm.objects.select_related("branch").order_by("farm_name")),
        "branch_id": branch_id, "line": line, "supervisor_id": supervisor_id, "farm_id": farm_id,
        "excess_only": excess_only, "export": export, "sort": sort, "status": status,
        "horizon": horizon, "horizon_choices": (3, 7, 14),
        "submitted": submitted, "rows": rows, "totals": totals, "feed_summary": feed_summary,
    })


FEED_SCHEDULING_COLUMNS = [
    ("sl_no", "Sl.No"), ("farm_name", "Farm"), ("batch_name", "Batch"), ("age", "Age (days)"),
    ("last_entry", "Latest Entry"), ("gap_days", "Gap (days)"),
    ("item", "Item"), ("placed", "Placed Birds"), ("birds", "Available Birds"),
    ("phase_band", "Phase Age (days)"), ("cap_bird", "Phase Cap (gm)"),
    ("req_qty", "Total Required Feed (Kg)"),
    ("intake_bird", "Day's Intake/Bird (gm)"), ("intake_qty", "Day's Intake Total (Kg)"),
    ("due_bird", "Scheduled to Date (Cumulative Intake)/Bird (gm)"),
    ("due_qty", "Scheduled to Date (Cumulative Intake) Qty (Kg)"),
    ("basis", "Schedule Basis"),
    ("feed_in", "Feed In Qty (Kg)"), ("out_qty", "Transferred Out Qty (Kg)"),
    ("carry_in", "Carried In From Earlier Feed (Kg)"),
    ("pending_qty", "Still To Send (Kg)"), ("excess_qty", "Excess Sent (Kg)"),
    ("cons_bird", "Consumption Feed/Bird (gm)"), ("cons_qty", "Consumed Qty (Kg)"),
    ("avail_qty", "Farm Stock (Kg) - shared by the farm's flocks"),
    ("bags", "Farm Stock (Bags)"),
    ("diff_bird", "Difference Feed/Bird (gm)"), ("diff_kgs", "Difference Feed (Kg)"),
    ("daily_rate", "Daily Rate (Kg)"), ("rate_basis", "Rate Basis"), ("days_cover", "Days Cover"),
    ("next_days", "Next N Days Req. (Kg)"), ("action_text", "Action Required"),
]


FEED_SUMMARY_COLUMNS = [
    ("item", "Feed Item"), ("batches", "Batches"),
    ("req_qty", "Total Required (Kg)"), ("sent_qty", "Already Sent (Kg)"),
    ("to_send", "Still To Send (Kg)"), ("excess_qty", "Excess Sent (Kg)"),
    ("wh_stock", "Branch Warehouse Stock (Kg)"), ("short_by", "Short By (Kg)"),
    ("cons_qty", "Consumed (Kg)"),
    ("avail_qty", "Farm Stock (Kg)"), ("bags", "Farm Stock (Bags)"),
    ("intake_qty", "Day's Intake (Kg/day)"),
    ("next_days", "Next N Days (Kg)"), ("next_bags", "Next N Days (Bags)"),
]


def _feed_scheduling_export(rows, totals, export, feed_summary=(), horizon=3):
    """Batch wise Feed Scheduling rows as a CSV or Excel download. Excel also
    carries the per-feed-type summary on its own sheet, since that is the sheet
    a buyer orders from; CSV stays one table and keeps only the detail.

    The horizon is written into the column heading rather than left as a bare
    "Next Days": the sheet outlives the screen it was run from, and a quantity
    whose period is unstated is a quantity nobody can order against."""
    from django.http import HttpResponse
    import csv as _csv

    def name(label):
        return label.replace("Next N Days", f"Next {horizon} Days")

    headers = [name(label) for _key, label in FEED_SCHEDULING_COLUMNS]
    data = [[("" if r.get(key) is None else r.get(key, "")) for key, _label in FEED_SCHEDULING_COLUMNS]
            for r in rows]
    total_row = ["", "", "", "", "", "", "Total", "", "", "", "", totals["req_qty"],
                 "", totals["intake_qty"], "", totals["due_qty"], "", totals["feed_in"],
                 "", totals["cons_qty"], totals["out_qty"], totals["avail_qty"],
                 totals["bags"], "", totals["diff_kgs"], totals["daily_rate"], "", "",
                 totals["next_days"], ""]

    if export == "csv":
        response = HttpResponse(content_type="text/csv")
        response["Content-Disposition"] = 'attachment; filename="batch_wise_feed_scheduling.csv"'
        writer = _csv.writer(response)
        writer.writerow(headers)
        writer.writerows(data)
        if rows:
            writer.writerow(total_row)
        return response

    from openpyxl import Workbook
    from openpyxl.styles import Font
    wb = Workbook()
    ws = wb.active
    ws.title = "Feed Scheduling"
    ws.append(headers)
    for cell in ws[1]:
        cell.font = Font(bold=True)
    for row in data:
        ws.append([float(v) if isinstance(v, Decimal) else v for v in row])
    if rows:
        ws.append([float(v) if isinstance(v, Decimal) else v for v in total_row])
        for cell in ws[ws.max_row]:
            cell.font = Font(bold=True)
    for i, label in enumerate(headers, start=1):
        ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = max(len(label) + 2, 12)

    if feed_summary:
        ws2 = wb.create_sheet("By Feed Type")
        s_headers = [name(label) for _key, label in FEED_SUMMARY_COLUMNS]
        ws2.append(s_headers)
        for cell in ws2[1]:
            cell.font = Font(bold=True)
        for b in feed_summary:
            ws2.append([float(b[k]) if isinstance(b[k], Decimal) else ("" if b[k] is None else b[k])
                        for k, _label in FEED_SUMMARY_COLUMNS])
        for i, label in enumerate(s_headers, start=1):
            ws2.column_dimensions[ws2.cell(row=1, column=i).column_letter].width = max(len(label) + 2, 12)

    response = HttpResponse(
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response["Content-Disposition"] = 'attachment; filename="batch_wise_feed_scheduling.xlsx"'
    wb.save(response)
    return response


# ---------------------------------------------------------------------------
# Growing Charge Realization Report (Broiler > Growing Charges > Reports)
# ---------------------------------------------------------------------------

@login_required
@require_POST
def gc_realization_medicine_cost_save(request, scheme_id):
    """Save the Standard row's Medicine Cost (₹/bird), edited inline from the
    GC Realization Report itself — the same "edit in place, save on blur, then
    reload" pattern the Production P&L's hand-entered heads already use.

    Lives on the scheme (``GrowingChargeScheme.standard_medicine_cost``), not
    the batch — every batch this scheme applies to reads and edits the same
    number, since it is the scheme's own standard figure. Gated on this
    report's own "edit" right rather than the separate Growing Charge Scheme
    master permission: this page is where the figure is edited, and someone
    who cannot open the scheme master directly should not need to for this.
    """
    from decimal import Decimal, InvalidOperation

    from user.access import user_can

    if not user_can(request.user, "gc_realization_report", "edit"):
        return JsonResponse({"ok": False, "message": "Not permitted."}, status=403)

    scheme = get_object_or_404(GrowingChargeScheme, pk=scheme_id)
    raw = (request.POST.get("value") or "").strip()
    try:
        value = Decimal(raw)
    except (InvalidOperation, ValueError):
        return JsonResponse({"ok": False, "message": "Enter a number."}, status=400)
    if value < 0:
        return JsonResponse({"ok": False, "message": "Cannot be negative."}, status=400)

    scheme.standard_medicine_cost = value
    scheme.save(update_fields=["standard_medicine_cost"])
    return JsonResponse({"ok": True, "value": str(value)})


@login_required
def gc_realization_report(request):
    """Standard vs Farmer Realization vs Management Realization, one triplet
    of rows per farm's batch — see broiler.services.gc_realization for what
    each of the three costing lenses means and where every figure comes from.

    Live (open, unsettled) batches are the default: this report exists to be
    read *before* a batch is settled, so someone can see how much of the gap
    between the scheme's promise and the company's real spend is the farm's
    performance versus the price the company itself paid. Closed and All are
    there to look back afterwards.
    """
    from broiler.services.gc_realization import build_gc_realization_grid

    branch_id = (request.GET.get("branch") or "").strip()
    farm_id = (request.GET.get("farm") or "").strip()
    status = (request.GET.get("status") or "live").strip().lower()
    export = (request.GET.get("export") or "display").strip().lower()
    schema_id = (request.GET.get("schema") or "").strip()
    submitted = bool(branch_id or farm_id or schema_id or request.GET.get("status")
                     or request.GET.get("submit"))

    # Schema dropdown: only schemes for the selected Branch's region — "which
    # schemes could this filter bar's own batches even be under" — same
    # narrowing the Batch History Report's own Schema dropdown already does,
    # just region-wide here since this page filters by branch, not one batch.
    schemes = records_in_reach(request.user,
                               GrowingChargeScheme.objects.filter(is_active=True))
    if branch_id.isdigit():
        schemes = schemes.filter(Q(branch_id=branch_id) | Q(branch__isnull=True),
                                 region_id=Branch.objects.filter(id=branch_id)
                                 .values_list("region_id", flat=True).first())
    schemes = schemes.order_by("schema_name")
    selected_schema_id = int(schema_id) if schema_id.isdigit() else None

    grid = None
    if submitted:
        batches = (BroilerBatch.objects
                   .select_related("broiler_farm__branch", "breed")
                   .order_by("broiler_farm__farm_name", "batch_name"))
        batches = scope_multi(request.user, batches,
                              farms="broiler_farm_id",
                              branches="broiler_farm__branch_id")
        if status == "closed":
            batches = batches.filter(Q(end_date__isnull=False) | Q(is_closed=True))
        elif status != "all":
            batches = batches.filter(end_date__isnull=True, is_closed=False)
        if branch_id.isdigit():
            batches = batches.filter(broiler_farm__branch_id=branch_id)
        if farm_id.isdigit():
            batches = batches.filter(broiler_farm_id=farm_id)
        # Oldest placement first, which is also oldest flock first — the order
        # the Production Cost and Live Flock reports read in, so a farm sits in
        # the same place whichever of the three you have open. Sorted here
        # rather than in the query because the placement is not always
        # start_date: a batch created from a chicks placement can have it
        # blank, and _placement_date falls back to the transfer that filled it.
        # A flock with no placement at all has no age to sort by and goes last,
        # name-ordered, rather than jumping the queue as a null would.
        placed = [(_placement_date(b), b) for b in batches]
        placed.sort(key=lambda pair: (pair[0] is None, pair[0] or date.max,
                                      pair[1].broiler_farm.farm_name,
                                      pair[1].batch_name))
        grid = build_gc_realization_grid([b for _, b in placed],
                                         scheme_override_id=selected_schema_id)

        if export == "excel":
            return _gc_realization_excel(grid)

    return render(request, "gc_realization_report.html", {
        "active_tab": "gc_realization_report",
        "farms": farms_for(request.user, BroilerFarm.objects.order_by("farm_name")),
        "branches": branches_for(request.user, Branch.objects.order_by("branch_name")),
        "schemes": schemes,
        "branch_id": branch_id,
        "farm_id": farm_id,
        "status": status,
        "selected_schema_id": selected_schema_id,
        "submitted": submitted,
        "grid": grid,
    })


def _gc_realization_excel(grid):
    """One flat row per (farm, scenario) — a farm's Standard row, its Farmer
    Realization row and its Management Realization row each stand alone,
    rather than reproducing the on-screen 2-column farm/scenario header,
    which a spreadsheet has no clean way to represent as data."""
    from django.http import HttpResponse
    from openpyxl import Workbook
    from openpyxl.styles import Font

    particulars = grid["particulars"]
    headers = ["Farm", "Batch", "Basis"] + [label for _k, label, _u, _p in particulars]

    wb = Workbook()
    ws = wb.active
    ws.title = "GC Realization"
    ws.append(headers)
    for cell in ws[1]:
        cell.font = Font(bold=True)

    for group in grid["groups"]:
        for scenario in group["scenarios"]:
            row = [group["farm_name"], group["batch_name"], scenario["label"]]
            for key, _label, _unit, _places in particulars:
                v = scenario["values"].get(key)
                row.append(float(v) if isinstance(v, Decimal) else v)
            ws.append(row)

    for total in grid["totals"]:
        row = ["Total", "", total["label"]]
        for key, _label, _unit, _places in particulars:
            v = total["values"].get(key)
            row.append(float(v) if isinstance(v, Decimal) else v)
        ws.append(row)
        for cell in ws[ws.max_row]:
            cell.font = Font(bold=True)

    for i, label in enumerate(headers, start=1):
        ws.column_dimensions[ws.cell(row=1, column=i).column_letter].width = max(len(label) + 2, 12)

    response = HttpResponse(
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response["Content-Disposition"] = 'attachment; filename="gc_realization_report.xlsx"'
    wb.save(response)
    return response


@login_required
def feed_dispatch_stock_report(request):
    """Feed Dispatch & Stock ledger for a single Warehouse (Broiler > Reports
    > Feed Dispatch & Stock Report) — one row per dispatch (Warehouse ->
    Farm), return (Farm -> Warehouse) or purchase receipt (Supplier ->
    Warehouse) of a tracked feed item, in chronological order, carrying a
    running per-feed-type stock balance (in bags) forward after every row —
    matching a feed store's own paper stock register.

    Stock is computed independently, event by event, from the very first
    historical transaction for this warehouse: no single transaction type's
    own running-stock field reflects the *combined* physical balance (see
    StockTransfer.stock / InventoryAdjustmentItem.stock — each only chains
    through its own transaction type), and Purchases don't touch any
    running-stock field at all.

    Freight is only ever real on purchase-receipt rows (GeneralPurchase.
    freight_amount) — Stock Transfer has no freight field, so dispatch/return
    rows show it blank rather than a fabricated 0.
    """
    from account.models import CompanyProfile
    from django.utils.dateparse import parse_date
    from inventory.models import StockTransfer, Mapping
    from purchase.models import GeneralPurchaseItem

    region_id = (request.GET.get("region") or "").strip()
    branch_id = (request.GET.get("branch") or "").strip()
    warehouse_id = (request.GET.get("warehouse") or "").strip()
    from_date = (request.GET.get("from_date") or "").strip()
    to_date = (request.GET.get("to_date") or "").strip()
    export = (request.GET.get("export") or "display").strip().lower()
    submitted = bool(from_date or to_date or request.GET.get("submit"))

    # Feed columns are fully dynamic — every Item under a "Feed" category is
    # its own ledger column, keyed by item id and ordered by item_code. Add a
    # new feed Item and it shows up here automatically, no code change needed.
    feed_items_all = list(feed_items())
    # Every figure here is in bags, converted from kg by the item's bag weight.
    # An item without one divides by nothing, so its columns read 0 however much
    # was actually bought or dispatched — which looks like "no activity" rather
    # than "cannot convert". Name those items instead of leaving zeros to be
    # puzzled over.
    items_missing_bag_weight = [it.description for it in feed_items_all if not it.kg_per_bag]
    label_ids = [it.id for it in feed_items_all]
    label_item = {it.id: it for it in feed_items_all}
    label_name = {it.id: it.description for it in feed_items_all}
    # Fixed (non-feed) columns: Date, Txn No.(ERP), Challan No., Branch,
    # Warehouse, Supplier/Farm Name, Farm Batch No. (7) + Total Bags/Total Kg
    # (2) + Net Total Bag Stock (1) + Vehicle No./Freight Paid/Remarks (3) = 13.
    opening_label_colspan = 7  # Date..Farm Batch No.
    total_columns = 13 + 3 * len(label_ids)

    ledger_rows, opening, ledger_totals, trend = [], None, None, None
    kpi = {"total_dispatched_bags": Decimal("0"), "total_received_bags": Decimal("0"),
           "net_total_bag_stock": Decimal("0"), "total_freight": Decimal("0")}
    top_feed = [{"label": label_name[l], "value": Decimal("0")} for l in label_ids]
    recent_activity = {"dispatched": Decimal("0"), "received": Decimal("0"),
                       "adjustment": Decimal("0"), "returned": Decimal("0")}
    warehouse_snapshot = []

    # A Warehouse (Office) has no direct Branch FK — resolved via inventory.
    # Mapping (TYPE_SECTOR_BRANCH: from_id=warehouse, to_id=branch). Region
    # narrows to every Branch in it, Branch narrows to its mapped Warehouse(s).
    from user.services.scoping import (allowed_ids, branches_for, describe,
                                       warehouses_for)

    # Data scoping. The querystring is not a permission: an id outside the
    # user's scope is dropped rather than honoured, so a hand-typed
    # ?warehouse=<other branch> cannot read another branch's ledger.
    scoped_branches = branches_for(request.user)
    scoped_warehouses = warehouses_for(request.user)
    if branch_id and not scoped_branches.filter(id=branch_id).exists():
        branch_id = ""
    if warehouse_id and not scoped_warehouses.filter(id=warehouse_id).exists():
        warehouse_id = ""

    branch_obj = Branch.objects.filter(id=branch_id).first() if branch_id else None
    region_obj = Region.objects.filter(id=region_id).first() if region_id else None

    warehouse_obj = Warehouse.objects.filter(id=warehouse_id).first() if warehouse_id else None
    # "All Warehouses" combines every location's stock into one running total
    # (a company-wide feed pipeline view) — the Warehouse column is only
    # shown in that mode so each row's origin/destination stays traceable;
    # with one Warehouse picked, the ledger matches the paper register 1:1.
    all_warehouses = submitted and not warehouse_obj

    if submitted:
        tracked_item_ids = label_ids
        item_label = {iid: iid for iid in label_ids}  # event item_id -> column key (identity: 1 item = 1 column)

        from_date_obj = date_from_query(from_date)
        to_date_obj = date_from_query(to_date)

        # Scope every event query to the narrowest filter given: a specific
        # Warehouse wins outright; otherwise Branch (via Mapping) or Region
        # (via every Branch in it) narrows to that set of Warehouses; with
        # none of the three, every Warehouse is in scope (None = no filter).
        if warehouse_obj:
            scoped_warehouse_ids = {warehouse_obj.id}
        elif branch_obj:
            scoped_warehouse_ids = set(Mapping.objects.filter(
                type=Mapping.TYPE_SECTOR_BRANCH, to_id=branch_obj.id).values_list("from_id", flat=True))
        elif region_obj:
            branch_ids_in_region = Branch.objects.filter(region_id=region_obj.id).values_list("id", flat=True)
            scoped_warehouse_ids = set(Mapping.objects.filter(
                type=Mapping.TYPE_SECTOR_BRANCH, to_id__in=branch_ids_in_region).values_list("from_id", flat=True))
        else:
            scoped_warehouse_ids = None

        # ...and "All Warehouses" means all the *user* may see. Without this the
        # unfiltered path would read every warehouse in the company.
        permitted = allowed_ids(request.user, "sectors")
        if permitted is not None:
            scoped_warehouse_ids = (permitted if scoped_warehouse_ids is None
                                    else scoped_warehouse_ids & permitted)

        # Warehouse -> Branch, resolved once per warehouse and cached (a
        # Warehouse/Office has no direct Branch FK — only via inventory.
        # Mapping) so "All Warehouses" mode doesn't re-query per row.
        _branch_cache = {}

        def _branch_for_warehouse(wh):
            if not wh:
                return ""
            if wh.id not in _branch_cache:
                branch_id = (Mapping.objects.filter(type=Mapping.TYPE_SECTOR_BRANCH, from_id=wh.id)
                             .values_list("to_id", flat=True).first())
                branch = Branch.objects.filter(id=branch_id).first() if branch_id else None
                _branch_cache[wh.id] = branch.branch_name if branch else ""
            return _branch_cache[wh.id]

        # ---- gather every event ever recorded for the tracked feed items,
        # scoped to one Warehouse, or every Warehouse when none is chosen ----
        events = []
        transfer_qs = StockTransfer.objects.filter(item_id__in=tracked_item_ids)
        transfer_qs = (transfer_qs.filter(Q(from_warehouse_id__in=scoped_warehouse_ids) | Q(to_warehouse_id__in=scoped_warehouse_ids))
                      if scoped_warehouse_ids is not None
                      else transfer_qs.filter(Q(from_warehouse__isnull=False) | Q(to_warehouse__isnull=False)))
        transfer_qs = transfer_qs.select_related("to_farm__farmer", "from_farm__farmer",
                                                  "from_warehouse", "to_warehouse", "to_batch", "from_batch")
        for t in transfer_qs:
            if t.from_warehouse_id and (scoped_warehouse_ids is None or t.from_warehouse_id in scoped_warehouse_ids):
                events.append({
                    "date": t.date, "sort_key": (t.date, 0, t.id), "kind": "dispatch", "source": "dispatch",
                    "item_id": t.item_id,
                    "qty_kg": t.quantity or Decimal("0"), "challan_no": t.dc_no, "txn_no": t.trnum,
                    "warehouse_id": t.from_warehouse_id,
                    "warehouse_name": t.from_warehouse.name, "branch_name": _branch_for_warehouse(t.from_warehouse),
                    "batch_no": t.to_batch.batch_name if t.to_batch_id else "",
                    "farm_code": t.to_farm.farm_code if t.to_farm_id else "",
                    "name": (t.to_farm.farmer.farmer_name if t.to_farm_id and t.to_farm.farmer_id
                             else (t.to_farm.farm_name if t.to_farm_id else "")),
                    "vehicle_no": t.vehicle_no, "freight": None, "remarks": t.remarks,
                })
            if t.to_warehouse_id and (scoped_warehouse_ids is None or t.to_warehouse_id in scoped_warehouse_ids):
                events.append({
                    "date": t.date, "sort_key": (t.date, 1, t.id), "kind": "receipt", "source": "return",
                    "item_id": t.item_id,
                    "qty_kg": t.quantity or Decimal("0"), "challan_no": t.dc_no, "txn_no": t.trnum,
                    "warehouse_id": t.to_warehouse_id,
                    "warehouse_name": t.to_warehouse.name, "branch_name": _branch_for_warehouse(t.to_warehouse),
                    "batch_no": t.from_batch.batch_name if t.from_batch_id else "",
                    "farm_code": t.from_farm.farm_code if t.from_farm_id else "",
                    "name": (t.from_farm.farmer.farmer_name if t.from_farm_id and t.from_farm.farmer_id
                             else (t.from_farm.farm_name if t.from_farm_id else "")),
                    "vehicle_no": t.vehicle_no, "freight": None, "remarks": t.remarks,
                })

        purchase_qs = GeneralPurchaseItem.objects.filter(item_id__in=tracked_item_ids)
        purchase_qs = (purchase_qs.filter(farm_warehouse_id__in=scoped_warehouse_ids) if scoped_warehouse_ids is not None
                      else purchase_qs.filter(farm_warehouse__isnull=False))
        purchase_qs = purchase_qs.select_related("purchase", "purchase__supplier", "farm_warehouse")
        for p in purchase_qs:
            events.append({
                "date": p.purchase.date, "sort_key": (p.purchase.date, 1, -p.id), "kind": "receipt",
                "source": "purchase", "item_id": p.item_id,
                # Sent or Received per the purchase's own basis: on the Sent
                # basis (the default) rcv_qty stays zero, and reading it alone
                # left every such receipt showing nothing here.
                "qty_kg": (p.effective_qty() or Decimal("0")) + (p.free_qty or Decimal("0")),
                "challan_no": p.purchase.dc_no, "txn_no": p.purchase.purchase_no,
                "warehouse_id": p.farm_warehouse_id,
                "warehouse_name": p.farm_warehouse.name, "branch_name": _branch_for_warehouse(p.farm_warehouse),
                "batch_no": "", "farm_code": "",
                "name": p.purchase.supplier.name if p.purchase.supplier_id else "",
                "vehicle_no": p.purchase.vehicle_no, "freight": p.purchase.freight_amount or Decimal("0"),
                "remarks": p.purchase.remarks,
            })

        # ---- Inventory > Transactions: Stock Received / Stock Issued /
        # Inventory Adjustment — all warehouse-scoped (location_type='warehouse'),
        # none of these carry their own running-stock balance either, so
        # they fold into the same from-scratch reconciliation as everything
        # else here. None of these three have a real Challan/DC field (only
        # an auto ERP trnum), so Challan No. is blank and trnum is shown
        # under Transaction No.(ERP) instead.
        from inventory.models import StockReceiveItem, StockIssueItem, InventoryAdjustmentItem

        receive_qs = StockReceiveItem.objects.filter(item_id__in=tracked_item_ids, location_type="warehouse")
        receive_qs = (receive_qs.filter(warehouse_id__in=scoped_warehouse_ids) if scoped_warehouse_ids is not None
                     else receive_qs.filter(warehouse__isnull=False))
        receive_qs = receive_qs.select_related("receive", "warehouse")
        for r in receive_qs:
            events.append({
                "date": r.receive.date, "sort_key": (r.receive.date, 1, -r.id), "kind": "receipt",
                "source": "stock_receive", "item_id": r.item_id, "qty_kg": r.quantity or Decimal("0"),
                "challan_no": "", "txn_no": r.receive.trnum,
                "warehouse_id": r.warehouse_id,
                "warehouse_name": r.warehouse.name, "branch_name": _branch_for_warehouse(r.warehouse),
                "batch_no": "", "farm_code": "",
                "name": "Stock Received" + (f" — {r.remarks}" if r.remarks else ""),
                "vehicle_no": "", "freight": None, "remarks": r.remarks,
            })

        issue_qs = StockIssueItem.objects.filter(item_id__in=tracked_item_ids, location_type="warehouse")
        issue_qs = (issue_qs.filter(warehouse_id__in=scoped_warehouse_ids) if scoped_warehouse_ids is not None
                   else issue_qs.filter(warehouse__isnull=False))
        issue_qs = issue_qs.select_related("issue", "warehouse")
        for s in issue_qs:
            events.append({
                "date": s.issue.date, "sort_key": (s.issue.date, 0, s.id), "kind": "dispatch",
                "source": "stock_issue", "item_id": s.item_id, "qty_kg": s.quantity or Decimal("0"),
                "challan_no": "", "txn_no": s.issue.trnum,
                "warehouse_id": s.warehouse_id,
                "warehouse_name": s.warehouse.name, "branch_name": _branch_for_warehouse(s.warehouse),
                "batch_no": "", "farm_code": "",
                "name": "Stock Issued",
                "vehicle_no": "", "freight": None, "remarks": "",
            })

        adj_qs = InventoryAdjustmentItem.objects.filter(item_id__in=tracked_item_ids,
                                                         adjustment__location_type="warehouse")
        adj_qs = (adj_qs.filter(adjustment__warehouse_id__in=scoped_warehouse_ids) if scoped_warehouse_ids is not None
                 else adj_qs.filter(adjustment__warehouse__isnull=False))
        adj_qs = adj_qs.select_related("adjustment", "adjustment__warehouse")
        for a in adj_qs:
            is_add = a.adjustment_type == "Add"
            events.append({
                "date": a.adjustment.date, "sort_key": (a.adjustment.date, 1 if is_add else 0, a.id),
                "kind": "receipt" if is_add else "dispatch", "source": "adjustment",
                "item_id": a.item_id, "qty_kg": a.quantity or Decimal("0"),
                "challan_no": "", "txn_no": a.adjustment.trnum,
                "warehouse_id": a.adjustment.warehouse_id,
                "warehouse_name": a.adjustment.warehouse.name, "branch_name": _branch_for_warehouse(a.adjustment.warehouse),
                "batch_no": "", "farm_code": "",
                "name": f"Stock Adjustment ({a.adjustment_type})" + (f" — {a.remarks}" if a.remarks else ""),
                "vehicle_no": "", "freight": None, "remarks": a.remarks,
            })
        events.sort(key=lambda e: e["sort_key"])

        def _bags(qty_kg, item):
            return (qty_kg / item.kg_per_bag).quantize(Decimal("0.01")) if item and item.kg_per_bag else Decimal("0")

        # Opening: replay every event strictly before From Date, from the very
        # start of history. With no From Date given there is no opening period
        # at all — opening stays zero and every event falls in the display
        # window below (guard is essential: without it the loop never breaks
        # and replays all events here, then the display loop replays them
        # again, doubling the running balance).
        running_kg = {label: Decimal("0") for label in label_ids}
        if from_date_obj:
            for e in events:
                if e["date"] >= from_date_obj:
                    break
                label = item_label.get(e["item_id"])
                if not label:
                    continue
                running_kg[label] += e["qty_kg"] if e["kind"] == "receipt" else -e["qty_kg"]

        opening_values = [_bags(running_kg[label], label_item.get(label)) for label in label_ids]
        opening = {"values": opening_values, "net": sum(opening_values)}

        # ---- emit rows within the display window, carrying the running balance ----
        # Events sharing the same Date + Challan No. + Warehouse + direction
        # (dispatch/receipt) are one real document covering several feed
        # types (e.g. one delivery challan with Pre-Starter + Starter both
        # on it) and are merged into a single row — each feed type still
        # gets its own column, but the farm/date/challan aren't repeated.
        # Events with a *different* Challan No. stay on their own row even
        # if same-day/same-farm, since they're genuinely separate documents.
        t_dispatched_bags = t_received_bags = t_freight = Decimal("0")
        dispatch_label_totals = [Decimal("0") for _ in label_ids]
        received_label_totals = [Decimal("0") for _ in label_ids]
        total_bag_sum = total_kg_sum = Decimal("0")
        grouped_rows, group_order = {}, []
        for e in events:
            if from_date_obj and e["date"] < from_date_obj:
                continue
            if to_date_obj and e["date"] > to_date_obj:
                continue
            label = item_label.get(e["item_id"])
            if not label:
                continue
            item = label_item.get(label)
            bags = _bags(e["qty_kg"], item)
            is_receipt = e["kind"] == "receipt"
            running_kg[label] += e["qty_kg"] if is_receipt else -e["qty_kg"]
            bag_weight = item.kg_per_bag if item and item.kg_per_bag else Decimal("0")

            if is_receipt:
                t_received_bags += bags
            else:
                t_dispatched_bags += bags
                total_bag_sum += bags
                total_kg_sum += (bags * bag_weight).quantize(Decimal("0.01"))
            if e["freight"]:
                t_freight += e["freight"]
            label_idx = label_ids.index(label)
            if is_receipt:
                received_label_totals[label_idx] += bags
            else:
                dispatch_label_totals[label_idx] += bags

            # Stock Received/Issued/Adjustment have no real Challan No. (blank
            # for all their lines), so grouping on it directly would merge
            # unrelated same-day documents at the same warehouse together.
            # Fall back to the event's own ERP txn_no (unique per document)
            # as the grouping key whenever there's no real challan.
            doc_key = e["challan_no"] or e["txn_no"]
            group_key = (e["date"], doc_key, e["warehouse_name"], is_receipt)
            row = grouped_rows.get(group_key)
            if row is None:
                row = {
                    "date": e["date"], "challan_no": e["challan_no"], "txn_no": e["txn_no"],
                    "warehouse_name": e["warehouse_name"], "branch_name": e["branch_name"], "batch_no": e["batch_no"],
                    "farm_code": e["farm_code"], "name": e["name"],
                    "dispatch_bags": [Decimal("0")] * len(label_ids),
                    "received_bags": [Decimal("0")] * len(label_ids),
                    "total_bag": Decimal("0"), "total_kg": Decimal("0"),
                    "vehicle_no": e["vehicle_no"], "freight": e["freight"], "remarks": e["remarks"],
                    "is_receipt": is_receipt,
                }
                grouped_rows[group_key] = row
                group_order.append(group_key)
            if is_receipt:
                row["received_bags"][label_idx] += bags
            else:
                row["dispatch_bags"][label_idx] += bags
                row["total_bag"] += bags
                row["total_kg"] += (bags * bag_weight).quantize(Decimal("0.01"))
            if e["freight"]:
                row["freight"] = (row["freight"] or Decimal("0")) + e["freight"]
            # Snapshot the running balance as of the latest event folded into
            # this row, so a merged row shows the state after the whole document.
            row["stock_bags"] = [_bags(running_kg[l], label_item.get(l)) for l in label_ids]
            row["net_stock"] = sum(row["stock_bags"])

        ledger_rows = [grouped_rows[k] for k in group_order]

        current_stock_values = [_bags(running_kg[l], label_item.get(l)) for l in label_ids]
        current_net_stock = sum(current_stock_values)
        kpi = {
            "total_dispatched_bags": t_dispatched_bags, "total_received_bags": t_received_bags,
            "net_total_bag_stock": current_net_stock,
            "total_freight": t_freight,
        }
        ledger_totals = {
            "dispatch_bags": dispatch_label_totals, "received_bags": received_label_totals,
            "total_bag": total_bag_sum, "total_kg": total_kg_sum,
            "stock_bags": current_stock_values, "net_stock": current_net_stock,
        }

        # Top feed by |net stock| — all tracked feed columns, ranked by
        # magnitude (a large negative balance is just as noteworthy as a
        # large positive one).
        top_feed = sorted(
            ({"label": label_name[l], "value": v} for l, v in zip(label_ids, current_stock_values)),
            key=lambda x: abs(x["value"]), reverse=True,
        )

        # Warehouse Snapshot: the same combined balance, split back out per
        # Warehouse — only meaningful in All-Warehouses mode (a single
        # Warehouse view already shows its own net stock in the KPI card).
        # Replays every event up to To Date (same cutoff as the ledger's own
        # current balance), keyed by warehouse this time instead of feed type.
        warehouse_snapshot = []
        if all_warehouses:
            wh_running_kg, wh_names, wh_branches = {}, {}, {}
            for e in events:
                if to_date_obj and e["date"] > to_date_obj:
                    continue
                label = item_label.get(e["item_id"])
                if not label:
                    continue
                wh_id = e["warehouse_id"]
                if wh_id not in wh_running_kg:
                    wh_running_kg[wh_id] = {l: Decimal("0") for l in label_ids}
                    wh_names[wh_id] = e["warehouse_name"]
                    wh_branches[wh_id] = e["branch_name"]
                wh_running_kg[wh_id][label] += e["qty_kg"] if e["kind"] == "receipt" else -e["qty_kg"]
            warehouse_snapshot = sorted(
                ({"name": wh_names[wh_id], "branch_name": wh_branches[wh_id],
                  "net_stock": sum(_bags(kg_map[l], label_item.get(l)) for l in label_ids)}
                 for wh_id, kg_map in wh_running_kg.items()),
                key=lambda x: x["name"],
            )

        # Recent Activity: last 7 days from *today*, independent of the report's
        # own date filter. Classified by each event's explicit `source` tag
        # (not kind/freight heuristics) so Stock Received/Issued/Adjustment
        # from Inventory > Transactions land in the right bucket:
        #   dispatched = Stock Transfer dispatch + Stock Issued
        #   received   = Purchase receipt + Stock Received
        #   returned   = Stock Transfer farm return
        #   adjustment = Inventory Adjustment (Add or Deduct)
        today = timezone.localdate()
        week_ago = today - timedelta(days=6)
        recent_dispatched = recent_received = recent_returned = recent_adjustment = Decimal("0")
        for e in events:
            if not (week_ago <= e["date"] <= today):
                continue
            label = item_label.get(e["item_id"])
            if not label:
                continue
            bags = _bags(e["qty_kg"], label_item.get(label))
            if e["source"] in ("dispatch", "stock_issue"):
                recent_dispatched += bags
            elif e["source"] in ("purchase", "stock_receive"):
                recent_received += bags
            elif e["source"] == "return":
                recent_returned += bags
            elif e["source"] == "adjustment":
                recent_adjustment += bags
        recent_activity = {
            "dispatched": recent_dispatched, "received": recent_received,
            "adjustment": recent_adjustment, "returned": recent_returned,
        }

        # Previous-period trend on the 4 headline KPIs — only computable when
        # both dates are given, since "previous period" needs a defined length.
        trend = None
        if from_date_obj and to_date_obj:
            period_days = (to_date_obj - from_date_obj).days + 1
            prev_to = from_date_obj - timedelta(days=1)
            prev_from = prev_to - timedelta(days=period_days - 1)

            prev_dispatched = prev_received = prev_freight = Decimal("0")
            for e in events:
                if not (prev_from <= e["date"] <= prev_to):
                    continue
                label = item_label.get(e["item_id"])
                if not label:
                    continue
                bags = _bags(e["qty_kg"], label_item.get(label))
                if e["kind"] == "dispatch":
                    prev_dispatched += bags
                else:
                    prev_received += bags
                    if e["freight"]:
                        prev_freight += e["freight"]

            prev_running = {label: Decimal("0") for label in label_ids}
            for e in events:
                if e["date"] > prev_to:
                    break
                label = item_label.get(e["item_id"])
                if not label:
                    continue
                prev_running[label] += e["qty_kg"] if e["kind"] == "receipt" else -e["qty_kg"]
            prev_net_stock = sum(_bags(prev_running[l], label_item.get(l)) for l in label_ids)

            def _pct_change(curr, prev):
                if prev:
                    return ((curr - prev) / abs(prev) * 100).quantize(Decimal("0.01"))
                return Decimal("0") if curr == 0 else Decimal("100.00")

            trend = {
                "dispatched": _pct_change(t_dispatched_bags, prev_dispatched),
                "received": _pct_change(t_received_bags, prev_received),
                "net_stock": _pct_change(current_net_stock, prev_net_stock),
                "freight": _pct_change(t_freight, prev_freight),
            }

    return render(request, "feed_dispatch_stock_report.html", {
        "regions": Region.objects.order_by("description"),
        "branches": scoped_branches.order_by("branch_name"),
        "warehouses": scoped_warehouses.order_by("name"),
        "scope_note": describe(request.user),
        "feed_labels": [label_name[l] for l in label_ids],
        "total_columns": total_columns, "opening_label_colspan": opening_label_colspan,
        "region_id": region_id, "branch_id": branch_id, "warehouse_id": warehouse_id,
        "warehouse_obj": warehouse_obj, "all_warehouses": all_warehouses,
        "from_date": from_date, "to_date": to_date,
        "submitted": submitted, "ledger_rows": ledger_rows, "opening": opening, "kpi": kpi,
        "ledger_totals": ledger_totals, "top_feed": top_feed,
        "recent_activity": recent_activity, "trend": trend, "warehouse_snapshot": warehouse_snapshot,
        "export": export,
        "items_missing_bag_weight": items_missing_bag_weight,
        "company": CompanyProfile.get_solo(),
    })


# ---------------------------------------------------------------------------
# Chicks Placement (Broiler > Transactions)
# ---------------------------------------------------------------------------
# Not a separate model — chick placement is an ordinary inventory Stock
# Transfer (Warehouse -> Farm/Batch) of a "chicks" category item, per the
# same convention the Batch History Report already relies on. This is a
# purpose-built, simplified front end over that same StockTransfer data
# (Warehouse supplier -> Farm, auto-derived active Batch, item restricted to
# the chicks category) so Broiler users don't have to use the generic
# Inventory > Stock Transfer form's full location-type/item-picker.

def _hatcheries_with_warehouse():
    """Hatchery queryset annotated with `warehouse_id` — its mapped Office,
    looked up from inventory.Mapping (Inventory > Office Mapping) rather
    than a direct FK, so templates can keep reading `h.warehouse_id` as
    before."""
    from django.db.models import OuterRef, Subquery
    from inventory.models import Mapping

    mapped_warehouse = Mapping.objects.filter(
        type=Mapping.TYPE_HATCHERY_OFFICE, from_id=OuterRef("pk")
    ).values("to_id")[:1]
    return Hatchery.objects.order_by("hatchery_name").annotate(
        warehouse_id=Subquery(mapped_warehouse)
    )


def _chicks_sources(user=None):
    """Options for the "Source Hatchery / Supplier" picker — every Hatchery
    followed by every Supplier, as one list the templates render in two
    optgroups.

    Values are prefixed ("h:<id>" / "s:<id>") because the two sides are
    separate masters stored in separate columns; the prefix is what lets a
    single select round-trip either without the form tracking which is which.
    Only hatcheries carry a `warehouse_id` (from Inventory > Office Mapping) —
    suppliers have no such mapping, so choosing one just leaves From Warehouse
    to be picked by hand.
    """
    from purchase.models import Supplier

    sources = [{"value": f"h:{h.id}", "label": h.hatchery_name or "",
                "group": "Hatcheries", "warehouse_id": h.warehouse_id or ""}
               for h in _hatcheries_with_warehouse()]
    supplier_qs = Supplier.objects.order_by("name")
    if user is not None:
        supplier_qs = suppliers_for(user, supplier_qs)
    sources += [{"value": f"s:{s.id}", "label": s.name or "",
                 "group": "Suppliers", "warehouse_id": ""}
                for s in supplier_qs]
    return sources


@method_decorator(login_required, name="dispatch")
class ChicksPlacementListTemplateView(View):
    def get(self, request):
        return render(request, "chicks_placement_list.html", {
            **_place_filter_options(request.user, warehouses=True),
            "warehouses": warehouses_for(request.user, Warehouse.objects.order_by("name")),
            "farms": farms_for(request.user, BroilerFarm.objects.order_by("farm_name")),
            # The filter lists every farm, to find old placements. The edit
            # dialog drops the ones with no batch running.
            "open_farm_ids": set(farm_ids_with_open_batch()),
            "chick_items": chick_items(),
            "sources": _chicks_sources(request.user),
        })


@method_decorator(login_required, name="dispatch")
class ChicksPlacementFormTemplateView(View):
    def get(self, request):
        return render(request, "chicks_placement_form.html", {
            "warehouses": warehouses_for(request.user, Warehouse.objects.order_by("name")),
            "farms": entry_farms(request.user),
            "chick_items": chick_items().filter(is_active=True),
            "sources": _chicks_sources(request.user),
            "today": timezone.localdate().isoformat(),
        })


# ---------------------------------------------------------------------------
# Growing Charges Master (Rearing Charge)
# ---------------------------------------------------------------------------

GROWING_CHARGE_LIST_CACHE_KEY = "growing_charge_scheme_list"

# related_name -> (child model, ordered field list). Rows round-trip as JSON
# arrays; string fields (incentive_on / grade) stay as text, the rest default 0.
GC_CHILD_SPECS = [
    ("production_cost_incentives", GCProductionCostIncentive, ["from_production_cost", "to_production_cost", "rate_pct"]),
    ("sales_incentives", GCSalesIncentive, ["sale_rate_from", "sale_rate_to", "sales_incentive"]),
    ("mortality_incentives", GCMortalityIncentive, ["from_mortality_pct", "to_mortality_pct", "incentive_value"]),
    ("fcr_incentives", GCFCRIncentive, ["cfcr_limit", "body_weight", "incentive_value"]),
    ("summer_incentives", GCSummerIncentive, ["min_production_cost", "max_production_cost", "incentive_on", "from_production_cost", "to_production_cost", "incentive_rate"]),
    ("production_cost_decentives", GCProductionCostDecentive, ["from_production_cost", "to_production_cost", "rate_pct"]),
    ("mortality_decentives", GCMortalityDecentive, ["from_mortality_pct", "to_mortality_pct", "decentive_value"]),
    ("fcr_recoveries", GCFCRRecovery, ["cfcr_limit", "production_limit", "recovery_rate"]),
    ("farmer_classifications", GCFarmerClassification, ["production_cost_from", "production_to", "grade"]),
]
GC_STRING_ROW_FIELDS = {"incentive_on", "grade"}


@method_decorator(login_required, name="dispatch")
class GrowingChargeSchemeTemplateView(View):
    """Renders the Rearing / Growing Charge master page."""

    def get(self, request):
        context = {
            "regions": Region.objects.order_by("description"),
            "branches": branches_for(request.user, Branch.objects.select_related("region").order_by("branch_name")),
            "medicine_basis_choices": GrowingChargeScheme.MedicineCostBasis.choices,
            "shortage_basis_choices": GrowingChargeScheme.ShortageBasis.choices,
            "summer_incentive_on_choices": GCSummerIncentive.IncentiveOn.choices,
        }
        return render(request, "growing_charge.html", context)


@method_decorator(login_required, name="dispatch")
class GrowingChargeSchemeAPI(BaseAPIView):
    """CRUD API for the Rearing / Growing Charge master with its nested rows."""

    SCALAR_FIELDS = [
        "schema_name", "from_date", "to_date",
        "chick_cost", "feed_cost", "medicine_cost_basis", "medicine_cost",
        "farmer_admin_cost", "management_admin_cost", "std_production_cost",
        "standard_gc_cost", "minimum_gc_cost", "standard_fcr", "standard_avg_weight",
        "standard_mortality", "unloading_charges", "maximum_prod_cost", "maximum_rate_incentive",
        "mort_dec_first_week_exceeds", "mort_dec_overall_above", "mort_dec_first_week_value",
        "shortage_basis",
    ]
    CHOICE_FIELDS = {"medicine_cost_basis", "shortage_basis"}
    DECIMAL_FIELDS = {
        "chick_cost", "feed_cost", "medicine_cost", "farmer_admin_cost",
        "management_admin_cost", "std_production_cost", "standard_gc_cost",
        "minimum_gc_cost", "standard_fcr", "standard_avg_weight", "standard_mortality",
        "unloading_charges", "maximum_prod_cost", "maximum_rate_incentive",
        "mort_dec_first_week_exceeds", "mort_dec_overall_above", "mort_dec_first_week_value",
    }

    def get(self, request, id: Optional[int] = None) -> JsonResponse:
        try:
            if id:
                scheme = GrowingChargeScheme.objects.select_related("region", "branch").get(id=id)
                data = {f: getattr(scheme, f) for f in self.SCALAR_FIELDS}
                for f in self.DECIMAL_FIELDS:
                    data[f] = str(data[f])
                data["from_date"] = scheme.from_date.isoformat() if scheme.from_date else None
                data["to_date"] = scheme.to_date.isoformat() if scheme.to_date else None
                data.update({
                    "id": scheme.id,
                    "scheme_code": scheme.scheme_code,
                    "region_id": scheme.region_id,
                    "branch_id": scheme.branch_id,
                    "is_active": scheme.is_active,
                    "is_locked": scheme.is_locked,
                })
                for related_name, _model, fields in GC_CHILD_SPECS:
                    rows = list(getattr(scheme, related_name).values(*fields))
                    for row in rows:
                        for k in fields:
                            if k not in GC_STRING_ROW_FIELDS:
                                row[k] = str(row[k])
                    data[related_name] = rows
                return JsonResponse(data)

            shown = (None if limits_for(request.user) is None else set(
                records_in_reach(request.user, GrowingChargeScheme.objects.all())
                .values_list("id", flat=True)))
            cached = self.get_cached_data(GROWING_CHARGE_LIST_CACHE_KEY)
            if cached:
                return JsonResponse(_rows_in_reach(cached, "id", shown), safe=False)

            schemes = []
            for s in GrowingChargeScheme.objects.select_related("branch"):
                schemes.append({
                    "id": s.id,
                    "scheme_code": s.scheme_code,
                    "from_date": s.from_date.strftime("%d-%m-%Y") if s.from_date else "",
                    "to_date": s.to_date.strftime("%d-%m-%Y") if s.to_date else "",
                    "branch_name": s.branch.branch_name if s.branch else "-All-",
                    "schema_name": s.schema_name,
                    "chick_cost": str(s.chick_cost),
                    "feed_cost": str(s.feed_cost),
                    "medicine_cost": str(s.medicine_cost),
                    "farmer_admin_cost": str(s.farmer_admin_cost),
                    "std_production_cost": str(s.std_production_cost),
                    "minimum_gc_cost": str(s.minimum_gc_cost),
                    "standard_fcr": str(s.standard_fcr),
                    "standard_mortality": str(s.standard_mortality),
                    "is_active": s.is_active,
                    "is_locked": s.is_locked,
                })
            self.set_cached_data(GROWING_CHARGE_LIST_CACHE_KEY, schemes)
            return JsonResponse(_rows_in_reach(schemes, "id", shown), safe=False)
        except Exception as e:
            return self.handle_exception(e)

    def _save_children(self, scheme, data):
        """Replace every nested-row set from the posted JSON arrays."""
        for related_name, model, fields in GC_CHILD_SPECS:
            rows = json.loads(data.get(related_name, "[]") or "[]")
            model.objects.filter(scheme=scheme).delete()
            for row in rows:
                kwargs = {}
                blank = True
                for f in fields:
                    val = row.get(f, "")
                    if f in GC_STRING_ROW_FIELDS:
                        kwargs[f] = val or ""
                        if val:
                            blank = False
                    else:
                        kwargs[f] = val if val not in ("", None) else 0
                        if val not in ("", None, "0", "0.00", 0):
                            blank = False
                if blank:
                    continue
                model.objects.create(scheme=scheme, **kwargs)

    def post(self, request, id: Optional[int] = None) -> JsonResponse:
        try:
            data = request.POST
            with transaction.atomic():
                scheme = GrowingChargeScheme.objects.get(id=id) if id else GrowingChargeScheme()
                if id and scheme.is_locked:
                    return JsonResponse({"error": "This scheme is locked."}, status=400)

                scheme.region = Region.objects.get(id=data["region_id"])
                branch_id = data.get("branch_id")
                scheme.branch = Branch.objects.get(id=branch_id) if branch_id else None

                for field in self.SCALAR_FIELDS:
                    if field in data:
                        value = data[field]
                        if value == "" and field in self.DECIMAL_FIELDS:
                            value = 0
                        setattr(scheme, field, value)

                scheme.full_clean(exclude=["scheme_code"])
                scheme.save()

                self._save_children(scheme, data)
                cache.delete(GROWING_CHARGE_LIST_CACHE_KEY)
            return JsonResponse(
                {"message": "Scheme updated" if id else "Scheme created", "id": scheme.id},
                status=200 if id else 201,
            )
        except Exception as e:
            return self.handle_exception(e)

    def delete(self, request, id: int) -> JsonResponse:
        try:
            scheme = GrowingChargeScheme.objects.get(id=id)
            if scheme.is_locked:
                return JsonResponse({"error": "This scheme is locked."}, status=400)
            with transaction.atomic():
                scheme.delete()
                cache.delete(GROWING_CHARGE_LIST_CACHE_KEY)
            return JsonResponse({"message": "Scheme deleted"})
        except Exception as e:
            return self.handle_exception(e)


@login_required
def growing_charge_duplicate(request, id):
    """Clone a scheme (header + all nested rows) into a new draft record."""
    if request.method != "POST":
        return JsonResponse({"error": "Invalid request method."}, status=400)
    try:
        src = GrowingChargeScheme.objects.get(id=id)
    except GrowingChargeScheme.DoesNotExist:
        return JsonResponse({"error": "Scheme not found."}, status=404)
    with transaction.atomic():
        children = [(rn, m, list(getattr(src, rn).all())) for rn, m, _f in GC_CHILD_SPECS]
        clone = src
        clone.pk = None
        clone.scheme_code = ""
        clone.schema_name = f"{src.schema_name} (Copy)"
        clone.is_locked = False
        clone._state.adding = True
        clone.save()
        for related_name, model, rows in children:
            for row in rows:
                row.pk = None
                row.scheme = clone
                row._state.adding = True
                row.save()
        cache.delete(GROWING_CHARGE_LIST_CACHE_KEY)
    return JsonResponse({"message": "Scheme duplicated", "id": clone.id}, status=201)


@login_required
def toggle_growing_charge_active(request, id):
    """Toggle a scheme's active/inactive status."""
    if request.method != "POST":
        return JsonResponse({"error": "Invalid request method."}, status=400)
    try:
        scheme = GrowingChargeScheme.objects.get(id=id)
        if scheme.is_locked:
            return JsonResponse({"error": "This scheme is locked."}, status=400)
        scheme.is_active = not scheme.is_active
        scheme.save(update_fields=["is_active"])
        cache.delete(GROWING_CHARGE_LIST_CACHE_KEY)
        return JsonResponse({"message": "Scheme updated", "is_active": scheme.is_active})
    except GrowingChargeScheme.DoesNotExist:
        return JsonResponse({"error": "Scheme not found."}, status=404)


@login_required
def toggle_growing_charge_lock(request, id):
    """Toggle a scheme's locked status."""
    if request.method != "POST":
        return JsonResponse({"error": "Invalid request method."}, status=400)
    try:
        scheme = GrowingChargeScheme.objects.get(id=id)
        scheme.is_locked = not scheme.is_locked
        scheme.save(update_fields=["is_locked"])
        cache.delete(GROWING_CHARGE_LIST_CACHE_KEY)
        return JsonResponse({"message": "Scheme updated", "is_locked": scheme.is_locked})
    except GrowingChargeScheme.DoesNotExist:
        return JsonResponse({"error": "Scheme not found."}, status=404)


# ---------------------------------------------------------------------------
# Farmer Growing Charge Settlement / Batch Closing (Broiler > Growing Charges)
# ---------------------------------------------------------------------------
# The "Add Rearing Charges" transaction. Auto-loads a batch's computed figures
# from the same engine the Growing Charge Statement report uses
# (_build_batch_report), applies the scheme's incentive/deduction slabs to
# arrive at a Farmer Payable, and — on save — closes the batch. Every field is
# override-able, so the slab units/chain below are sensible defaults, not a
# hard contract (see the plan's Notes/risks).

FEED_KG_PER_BAG = Decimal("50")  # feed items are 50kg/bag across this system

# Manual-entry fields (not slab-derived): default 0 on autofill, user fills.
GC_SETTLEMENT_MANUAL_FIELDS = [
    "other_incentives", "ifft_charges", "farmer_sales_deduction", "feed_transfer_charges",
    "vaccinator_charges", "transportation_charges", "other_deductions", "equipment_charges",
    "advance_deductions",
]
# Fields the scheme fills in as a default but the form still lets a person
# override (gcs-edit, not gcs-ro, on the Add/Edit page) -- a dispute with one
# farmer, say, settled at a different rate than the scheme's own slab says.
# Once saved, the row cannot tell "typed over deliberately" from "left as the
# scheme suggested it": both look exactly like the stored figure. So a re-run
# cannot silently overwrite these the way it does the fields nobody can touch
# -- it would stand an equal chance of restoring a number someone chose on
# purpose as of correcting one nobody chose at all. Recheck instead works out
# what the *current* scheme would suggest and shows that figure next to the
# stored one, same as any other difference, but under its own heading: a
# suggestion to weigh, not a correction to accept on faith.
GC_SETTLEMENT_SCHEME_DEFAULT_FIELDS = [
    "mortality_incentives", "fcr_incentives", "summer_incentives",
    "birds_shortage_rate", "fcr_deduction", "mortality_deduction",
]
# Every persisted numeric field the POST accepts (the client sends final values;
# the server recomputes the authoritative running totals from them on save).
GC_SETTLEMENT_INPUT_FIELDS = (GC_SETTLEMENT_MANUAL_FIELDS + GC_SETTLEMENT_SCHEME_DEFAULT_FIELDS + [
    "standard_growing_charges", "actual_growing_charges", "sales_incentives",
    "birds_shortage_amount",
])


def _num(x):
    """Coerce a batch_costing value (Decimal, int, or the 'No Data' string used
    when no scheme matches) to a Decimal — 'No Data'/blank become 0."""
    if x is None or x == "No Data" or x == "":
        return Decimal("0")
    return x if isinstance(x, Decimal) else Decimal(str(x))


def _slab_match(rows, value, lo_attr, hi_attr, val_attr):
    """First row whose [lo, hi] band contains ``value`` → its ``val_attr`` (0 if none)."""
    v = _num(value)
    for r in rows:
        if _num(getattr(r, lo_attr)) <= v <= _num(getattr(r, hi_attr)):
            return _num(getattr(r, val_attr))
    return Decimal("0")


def _actual_gc_rate(scheme, std_cost, actual_cost, base_rate):
    """Actual Growing Charge rate (Rs./kg): the standard GC rate adjusted by the
    gap between the batch's actual production cost/kg and the scheme's standard
    production cost, spread PROGRESSIVELY across the per-rupee Production-Cost
    slab bands (tax-bracket style).

    actual > std -> decentive bands (ascending, keyed on to_production_cost):
        each ₹ segment of the excess above std, up to that band's ceiling, is
        multiplied by band.rate_pct/100 and SUBTRACTED.
    actual < std -> incentive bands (descending, keyed on from_production_cost):
        each ₹ segment of the shortfall below std is multiplied by rate_pct/100
        and ADDED.

    e.g. std=90, actual=91.89, both bands 50%: (1.00 + 0.89) tiered ->
        1.00*0.5 + 0.89*0.5 = 0.945 subtracted, so 7.50 -> 6.555.
    """
    if not scheme or std_cost <= 0:
        return base_rate
    adj = Decimal("0")
    if actual_cost > std_cost:
        decentives = sorted(scheme.production_cost_decentives.all(),
                            key=lambda r: _num(r.to_production_cost))
        # Beyond the highest defined decentive slab, the growing charge is
        # wiped entirely (production cost too high -> no GC).
        if decentives and actual_cost > _num(decentives[-1].to_production_cost):
            return Decimal("0")
        prev = std_cost
        for band in decentives:
            top = _num(band.to_production_cost)
            if top <= std_cost:
                continue
            seg = min(actual_cost, top) - prev
            if seg <= 0:
                break
            adj -= seg * _num(band.rate_pct) / Decimal("100")
            prev = top
            if prev >= actual_cost:
                break
    elif actual_cost < std_cost:
        # Incentive accrues only through the defined slabs; below the lowest
        # one the bonus is capped at the first slab (no further increase).
        prev = std_cost
        for band in sorted(scheme.production_cost_incentives.all(),
                           key=lambda r: _num(r.from_production_cost), reverse=True):
            bottom = _num(band.from_production_cost)
            if bottom >= std_cost:
                continue
            seg = prev - max(actual_cost, bottom)
            if seg <= 0:
                break
            adj += seg * _num(band.rate_pct) / Decimal("100")
            prev = bottom
            if prev <= actual_cost:
                break
    # GC rate never goes negative.
    return max(Decimal("0"), base_rate + adj)


def _sales_incentive_per_kg(scheme, avg_sale_rate, production_cost_per_kg=None):
    """Sales incentive per kg of sold weight, within the scheme's own limits.

    The slab's ``sales_incentive`` is a rate PER RUPEE of sale rate above the
    band floor, accrued progressively across bands (like the growing-charge
    tiers): e.g. band 105-140 @ 0.10 and a ₹115 sale rate -> (115-105) x 0.10 =
    ₹1.00/kg. Below the lowest band's floor there is no incentive; above the
    highest band's ceiling it stops accruing.

    Two limits sit beside the bands in the Growing Charge master, and until
    this read them they were captured, stored and ignored — a scheme could be
    configured with both and neither changed a rupee:

    ``maximum_prod_cost``
        The most a batch may have cost to produce and still earn this
        incentive at all. A good sale rate on a flock that cost too much to
        grow is not the farmer's to share in, so past this the incentive is
        nothing rather than less.

    ``maximum_rate_incentive``
        The ceiling on what the bands may add up to per kg, however far the
        sale rate climbs through them.

    Both are optional and both are stored as 0 when nobody fills them in,
    which is why neither is applied at zero: read literally, a blank Maximum
    Prod. Cost would mean no batch ever qualifies, and every scheme that never
    set one would quietly stop paying the incentive it does define.
    """
    if not scheme:
        return Decimal("0")

    ceiling = _num(getattr(scheme, "maximum_prod_cost", 0))
    if ceiling > 0 and _num(production_cost_per_kg) > ceiling:
        return Decimal("0")

    v = _num(avg_sale_rate)
    per_kg = Decimal("0")
    for band in sorted(scheme.sales_incentives.all(), key=lambda r: _num(r.sale_rate_from)):
        lo, hi, rate = _num(band.sale_rate_from), _num(band.sale_rate_to), _num(band.sales_incentive)
        if v <= lo:
            break
        per_kg += (min(v, hi) - lo) * rate
        if v <= hi:
            break

    cap = _num(getattr(scheme, "maximum_rate_incentive", 0))
    if cap > 0:
        per_kg = min(per_kg, cap)
    return per_kg


def _shortage_rate(scheme, bc):
    """Per-bird shortage recovery rate per the scheme's shortage_basis."""
    if not scheme:
        return Decimal("0")
    basis = scheme.shortage_basis
    prod = _num(bc.get("production_cost_per_kg"))
    std_prod = _num(bc.get("std_prod_per_kg"))
    avg_rate = _num(bc.get("avg_sale_rate"))
    B = GrowingChargeScheme.ShortageBasis
    if basis == B.STD_PRODUCTION_COST:
        return std_prod
    if basis == B.PRODUCTION_COST:
        return prod
    if basis == B.AVG_SALE_RATE:
        return avg_rate
    if basis == B.MAX_SALE_RATE:
        return avg_rate  # no per-sale max tracked; avg is the best available proxy
    return max(std_prod, prod, avg_rate)  # WHICH_IS_HIGHER


#: Every table in a batch report that records something happening on a date.
#: Weekly subtotal rows in "mortality" carry no date and fall out on their own.
_BATCH_ACTIVITY_TABLES = (
    "chick_placement", "feed_purchase", "feed_transfer_in", "feed_return",
    "feed_transfer_out", "other_transfer_out", "medicine_transfer_in",
    "medicine_consumption",
    "medicine_return", "medicine_transfer_out", "bird_sales", "mortality",
)


def _names_this_batch(row) -> bool:
    """Whether this row is certainly this flock's, not merely near it in time.

    Feed Purchase is the one table that reaches beyond the batch: it collects
    the farm's purchases and keeps those that name no flock at all, so an entry
    made before anyone typed the batch number is not lost from the history.
    That is right for a history and wrong for a closing date. Batches are left
    without an end date until they are settled, so the window has no upper
    bound, and an untagged purchase for the *next* flock would otherwise decide
    when the last one finished — settling one flock on another's dates.

    Every other table is built from this batch's own rows and carries no
    ``batch_id`` to check, which is why the default is to trust it.
    """
    return row.get("batch_id", True) is not None


def _last_activity_date(report):
    """The last day anything happened on this batch.

    A sale, a daily entry, stock in or stock out — the settlement closes after
    all of it, so it has to look at all of it. A batch's last movement is
    routinely days after its last sale: the birds are lifted, and the feed left
    over goes back to the warehouse or on to a farm still running. One reported
    batch sold out on 30 August and returned feed on 9 September, and closed
    dated 31 August, before two of the transfers it was settling.

    Returns ``None`` for a batch with no dated rows at all, which is a batch
    nothing has been done to yet.
    """
    dates = [row["date"] for table in _BATCH_ACTIVITY_TABLES
             for row in (report.get(table) or [])
             if isinstance(row, dict) and row.get("date") and _names_this_batch(row)]
    return max(dates) if dates else None


def _pending_item_balances(report):
    """Feed and medicine still sitting on the farm, item by item.

    A batch is closed by settling it, and closing it with stock still on hand
    leaves that stock belonging to nothing: the flock is finished, the next one
    has not been placed, and the feed or medicine is neither eaten, nor back in
    the warehouse, nor on another farm's books. So a settlement is refused
    until every item has been consumed, returned or transferred out.

    Per item, not per batch. A total can come to nothing while one feed is 100
    kg over and another 100 kg short, and "any item balance left" means any
    item.

    Feed reads the Feed Summary's own per-item balance, which already subtracts
    both ways stock leaves a farm. Medicine has no summary, so it is balanced
    here the same way: in, less used, less returned, less transferred out.

    A negative balance holds the close too. It means more was recorded as used
    or sent out than was ever received, so the records are wrong somewhere, and
    a batch should not be settled on figures that do not add up.
    """
    q2 = Decimal("0.01")
    pending = []

    for row in report.get("feed_summary") or []:
        balance = Decimal(str(row.get("balance") or 0)).quantize(q2)
        if balance != 0:
            pending.append({"kind": "Feed", "item": row.get("item") or "",
                            "balance": balance})

    medicine = {}

    def bucket(row):
        key = row.get("item_id")
        return medicine.setdefault(key, {"item": row.get("item") or "",
                                         "balance": Decimal("0")})

    for row in report.get("medicine_transfer_in") or []:
        bucket(row)["balance"] += Decimal(str(row.get("quantity") or 0))
    for table in ("medicine_consumption", "medicine_return", "medicine_transfer_out"):
        for row in report.get(table) or []:
            bucket(row)["balance"] -= Decimal(str(row.get("quantity") or 0))

    for key, b in medicine.items():
        balance = b["balance"].quantize(q2)
        if key is not None and balance != 0:
            pending.append({"kind": "Medicine", "item": b["item"], "balance": balance})

    return pending


def _gc_settlement_autofill(batch, scheme, report=None):
    """All settlement field defaults for a batch, keyed by the model's field
    names. Read-only figures come from _build_batch_report; incentive/deduction
    defaults from the scheme's slab tables. Returns Decimals.

    ``report`` lets a caller that has already built this batch's report hand it
    over rather than pay for a second pass. It must be a farmer-basis report —
    the growing charge is what the farmer is paid, so it is settled on the
    farmer's admin share whoever happens to be reading the statement."""
    report = report or _build_batch_report(batch, fetch_type="farmer", scheme_override=scheme)
    bc = report["batch_costing"]
    q2 = Decimal("0.01")

    # Final liquidation = the LAST bird-sale date. GC closing = the last day
    # anything at all happened on this batch, which is usually later: the birds
    # go, and then over the following days the leftover feed is sent back or
    # passed to a farm still running. Closing on the day after the last sale
    # dated the settlement before movements it is supposed to account for.
    sale_dates = [r["date"] for r in report.get("bird_sales", []) if r.get("date")]
    last_sale_date = max(sale_dates) if sale_dates else bc.get("sale_start_date")
    gc_date_default = _last_activity_date(report) or last_sale_date

    sold_weight = _num(bc.get("sold_weight"))
    sold_birds = _num(bc.get("sold_birds"))
    placed = _num(bc.get("chicks_placed"))
    live_birds = placed - _num(bc.get("mortality")) - _num(bc.get("culls"))

    # ---- slab-derived incentives (treated as per-kg of sold live weight,
    #      except summer which is per-bird on its `incentive_on` basis) ----
    if scheme:
        sales_rate = _sales_incentive_per_kg(
            scheme, bc.get("avg_sale_rate"), bc.get("production_cost_per_kg"))
        mort_rate = _slab_match(scheme.mortality_incentives.all(), bc.get("total_mort_pct"),
                                "from_mortality_pct", "to_mortality_pct", "incentive_value")
        fcr_rate = _slab_match(scheme.fcr_incentives.all(), bc.get("cfcr"),
                               "cfcr_limit", "cfcr_limit", "incentive_value") \
            if scheme.fcr_incentives.exists() else Decimal("0")
        # FCR incentive slab is a limit, not a band: reward when CFCR <= limit.
        fcr_rate = Decimal("0")
        for r in scheme.fcr_incentives.all().order_by("cfcr_limit"):
            if _num(bc.get("cfcr")) <= _num(r.cfcr_limit):
                fcr_rate = _num(r.incentive_value)
                break

        summer_amount = Decimal("0")
        for r in scheme.summer_incentives.all():
            if _num(r.from_production_cost) <= _num(bc.get("production_cost_per_kg")) <= _num(r.to_production_cost):
                basis_birds = {"sold_birds": sold_birds, "placed_birds": placed,
                               "live_birds": live_birds}.get(r.incentive_on, sold_birds)
                summer_amount = _num(r.incentive_rate) * basis_birds
                break

        sales_incentives = (sales_rate * sold_weight)
        mortality_incentives = (mort_rate * sold_weight)
        fcr_incentives = (fcr_rate * sold_weight)
        summer_incentives = summer_amount

        # ---- slab-derived deductions ----
        fcr_recovery_rate = Decimal("0")
        for r in scheme.fcr_recoveries.all().order_by("cfcr_limit"):
            if _num(bc.get("cfcr")) >= _num(r.cfcr_limit):
                fcr_recovery_rate = _num(r.recovery_rate)
        fcr_deduction = fcr_recovery_rate * sold_weight
        mort_dec_rate = _slab_match(scheme.mortality_decentives.all(), bc.get("total_mort_pct"),
                                    "from_mortality_pct", "to_mortality_pct", "decentive_value")
        mortality_deduction = mort_dec_rate * sold_weight

        # ---- Standard vs Actual GC ----
        # Standard GC rate (Rs./kg) comes from the master; the Actual GC rate
        # adjusts it by how far the batch's actual production cost/kg is from the
        # scheme's standard production cost, distributed PROGRESSIVELY across the
        # per-rupee Production-Cost slab bands (like tax brackets):
        #   actual > std  -> walk the decentive bands upward, subtract each
        #                    segment x (band rate/100) from the GC rate
        #   actual < std  -> walk the incentive bands downward, add each segment
        # Amounts are rate x sold weight.
        std_gc_rate = _num(bc.get("base_gc_rate"))               # scheme.standard_gc_cost
        std_cost = _num(bc.get("std_prod_per_kg"))               # scheme.std_production_cost
        actual_cost = _num(bc.get("production_cost_per_kg"))
        actual_gc_rate = _actual_gc_rate(scheme, std_cost, actual_cost, std_gc_rate)
        # Standard + Incentive/Decentive = Actual (the net the farmer is paid).
        incdec_rate = actual_gc_rate - std_gc_rate               # +ve incentive, -ve decentive
        standard_gc = std_gc_rate * sold_weight
        gc_incdec = incdec_rate * sold_weight
        actual_gc = actual_gc_rate * sold_weight
    else:
        sales_incentives = mortality_incentives = fcr_incentives = summer_incentives = Decimal("0")
        fcr_deduction = mortality_deduction = standard_gc = actual_gc = Decimal("0")
        std_gc_rate = incdec_rate = actual_gc_rate = gc_incdec = Decimal("0")

    shortage_birds = _num(bc.get("shortage_birds"))
    shortage_rate = _shortage_rate(scheme, bc)
    shortage_amount = shortage_rate * shortage_birds

    # Stock that left this batch, by either route. See the note on "feed_out"
    # below for why both count.
    _feed_out = _num(bc.get("feed_return")) + _num(bc.get("feed_transfer_out"))
    _feed_balance = _num(bc.get("feed_sent")) - _num(bc.get("feed_consumed")) - _feed_out
    _med_out = _num(bc.get("med_return")) + _num(bc.get("med_transfer_out"))
    _med_closing = _num(bc.get("med_sent")) - _num(bc.get("med_consumed")) - _med_out

    data = {
        "placement_date": bc.get("placement_date"),
        "liquidation_date": last_sale_date,
        "gc_date_default": gc_date_default,
        # Bird details
        "placed_birds": placed, "mortality": _num(bc.get("mortality")),
        "sold_birds": sold_birds, "sold_weight": sold_weight,
        "excess": _num(bc.get("excess_birds")), "shortage": shortage_birds,
        "sale_amount": _num(bc.get("sold_amount")), "sale_rate": _num(bc.get("avg_sale_rate")),
        "age": _num(bc.get("mean_age")),
        # Performance
        "first_week_mortality_pct": _num(bc.get("first_week_mort_pct")),
        "days30_mortality_pct": _num(bc.get("upto_30_mort_pct")),
        "after30_mortality_pct": _num(bc.get("after_30_mort_pct")),
        "total_mortality_pct": _num(bc.get("total_mort_pct")),
        "fcr": _num(bc.get("fcr")), "cfcr": _num(bc.get("cfcr")),
        "avg_weight": _num(bc.get("avg_body_weight")), "mean_age": _num(bc.get("mean_age")),
        "day_gain": _num(bc.get("day_gain")), "eef": _num(bc.get("eef")),
        "grade": bc.get("grade") if bc.get("grade") not in (None, "No Data") else "",
        # Feed / medicine
        # Feed Out is everything that left the farm: returned to the warehouse
        # *and* passed on to another farm. Counting only the return left a
        # batch closing with a balance of feed it had given away — the Batch
        # History Report's Feed Summary said 0 for the same flock, because its
        # own balance has always subtracted both (see the feed_summary_rows
        # balance in _build_batch_report). The two now read one definition.
        "feed_in": _num(bc.get("feed_sent")), "feed_consumption": _num(bc.get("feed_consumed")),
        "feed_out": _feed_out, "feed_balance": _feed_balance,
        "med_transfer_in": _num(bc.get("med_sent")), "med_consumption": _num(bc.get("med_consumed")),
        "med_transfer_out": _med_out, "med_closing": _med_closing,
        # Costing (per-unit = per kg of sold live weight)
        "chick_cost": _num(bc.get("chick_cost")), "chick_cost_per_unit": _div(_num(bc.get("chick_cost")), sold_weight),
        "feed_cost": _num(bc.get("feed_cost")), "feed_cost_per_unit": _div(_num(bc.get("feed_cost")), sold_weight),
        "admin_cost": _num(bc.get("admin_cost")), "admin_cost_per_unit": _div(_num(bc.get("admin_cost")), sold_weight),
        "medicine_cost": _num(bc.get("med_cost")), "medicine_cost_per_unit": _div(_num(bc.get("med_cost")), sold_weight),
        "total_cost": _num(bc.get("total_production_cost")),
        "total_cost_per_unit": _num(bc.get("production_cost_per_kg")),
        # Production Cost is quoted per kg of live weight (Rs./kg) — standard
        # comes from the scheme's per-kg rate, actual is this batch's own
        # per-kg cost (== Total Cost's per-unit).
        "standard_production_cost": _num(bc.get("std_prod_per_kg")),
        "actual_production_cost": _num(bc.get("production_cost_per_kg")),
        # Rearing charges (incentives) — Standard + Incentive/Decentive = Actual
        "standard_growing_charges": standard_gc, "gc_incentive_decentive": gc_incdec,
        "actual_growing_charges": actual_gc,
        # per-kg rates for the "Rs." column of the three GC rows
        "std_gc_rate": std_gc_rate, "gc_incdec_rate": incdec_rate, "actual_gc_rate": actual_gc_rate,
        "sales_incentives": sales_incentives, "mortality_incentives": mortality_incentives,
        "fcr_incentives": fcr_incentives, "summer_incentives": summer_incentives,
        # Deductions (slab-derived)
        "birds_shortage_rate": shortage_rate, "birds_shortage_amount": shortage_amount,
        "fcr_deduction": fcr_deduction, "mortality_deduction": mortality_deduction,
    }
    for f in GC_SETTLEMENT_MANUAL_FIELDS:
        data[f] = Decimal("0")

    # Farmer sales deduction: birds this farmer bought from the batch
    # (sale_type='farmer') that are still UNPAID — i.e. the batch's farmer
    # bird-sale amount capped by the farmer's overall unpaid balance
    # (total farmer sales minus receipts; receipts aren't batch-scoped).
    # Auto-picked here; still editable on the form.
    from django.db.models import Sum
    farmer = batch.broiler_farm.farmer
    Z = Decimal("0")

    def _sum(qs):
        return qs.aggregate(t=Sum("amount"))["t"] or Z

    batch_farmer_sales = _sum(BirdSale.objects.filter(batch=batch, sale_type="farmer", farmer=farmer))
    total_farmer_sales = _sum(BirdSale.objects.filter(sale_type="farmer", farmer=farmer))
    total_farmer_receipts = _sum(BirdSaleReceipt.objects.filter(sale_type="farmer", farmer=farmer))
    unpaid = total_farmer_sales - total_farmer_receipts
    data["farmer_sales_deduction"] = max(Z, min(batch_farmer_sales, unpaid))

    # Running totals (recomputed identically on save from whatever values stand).
    data.update(_gc_settlement_totals(data, sold_birds, sold_weight))
    return {k: (v.quantize(q2) if isinstance(v, Decimal) else v) for k, v in data.items()}


def _gc_settlement_totals(d, sold_birds, sold_weight):
    """The dependent running totals of the settlement, from the current field
    values — the single source of truth used by both autofill and save."""
    g = lambda k: _num(d.get(k))
    total_incentives = (g("sales_incentives") + g("mortality_incentives") + g("fcr_incentives")
                        + g("summer_incentives") + g("other_incentives") + g("ifft_charges"))
    total_deduction = g("birds_shortage_amount") + g("fcr_deduction") + g("mortality_deduction")
    amount_payable = g("actual_growing_charges") + total_incentives - total_deduction
    total_amount_payable = (amount_payable - g("farmer_sales_deduction") - g("feed_transfer_charges")
                            - g("vaccinator_charges") - g("other_deductions") + g("transportation_charges"))
    tds = (total_amount_payable * Decimal("0.01"))
    farmer_payable = total_amount_payable - tds - g("equipment_charges") - g("advance_deductions")
    return {
        "total_incentives": total_incentives,
        "gc_paid_per_kg": _div(g("actual_growing_charges"), _num(sold_weight)),
        "total_deduction": total_deduction,
        "amount_payable": amount_payable,
        "total_amount_payable": total_amount_payable,
        "tds": tds,
        "farmer_payable": farmer_payable,
        "per_bird_cost": _div(farmer_payable, _num(sold_birds)),
    }


def _scoped_settlements(user):
    """Settlements on the farms and branches this user may see.

    Every way in narrows by it — the list, and each lookup by id — because an
    id in the url is not a permission, and the list is not the only door.
    """
    return _scope_rows(user, GrowingChargeSettlement.objects.all())


@method_decorator(login_required, name="dispatch")
class GCSettlementTemplateView(View):
    """Renders the Farmer GC Settlement / batch-closing form page."""

    def get(self, request):
        return render(request, "gc_settlement_form.html", {
            "farms": farms_for(request.user, BroilerFarm.objects.select_related("branch", "supervisor").order_by("farm_name")),
            "today": timezone.localdate().isoformat(),
            **_place_filter_options(request.user),
        })


@login_required
def gc_settlement_batches(request):
    """Open (not-yet-closed) batches for a farm, for the Batch dropdown."""
    farm_id = (request.GET.get("farm") or "").strip()
    if not farm_id:
        return JsonResponse([], safe=False)
    batches = (BroilerBatch.objects.filter(broiler_farm_id=farm_id, is_closed=False)
               .order_by("-start_date", "-id"))
    return JsonResponse([{"id": b.id, "batch_name": b.batch_name} for b in batches], safe=False)


@login_required
def gc_settlement_schemes(request):
    """Schemes open to this batch — for the Scheme Name dropdown.

    Narrowed to the branch the farm sits in, plus any scheme left open to every
    branch, which is the same rule ``_match_growing_charge_scheme`` applies when
    it picks one. Region alone was too wide: two branches in one region each had
    a scheme called "Summer GC 2026", so a Bahraich farm was offered Akbarpur's
    as well and the list read as the same scheme twice. They are only told apart
    by their codes, which is not something anyone should have to do to avoid
    settling a batch against another branch's rates."""
    # An empty "batch=" is what an unchosen dropdown sends, and it reached the
    # integer lookup as "" and raised before the not-found branch below could
    # answer — a 500 where the view already knew what to say.
    batch_id = (request.GET.get("batch") or "").strip()
    batch = (BroilerBatch.objects.select_related("broiler_farm__branch")
             .filter(id=batch_id).first() if batch_id.isdigit() else None)
    if not batch:
        return JsonResponse({"schemes": [], "selected": None}, safe=False)
    placement = _placement_date(batch)
    branch = batch.broiler_farm.branch
    qs = GrowingChargeScheme.objects.filter(
        region_id=branch.region_id, is_active=True,
    ).filter(Q(branch=branch) | Q(branch__isnull=True))
    if placement:
        qs = qs.filter(from_date__lte=placement, to_date__gte=placement)
    matched = _match_growing_charge_scheme(batch, placement)
    return JsonResponse({
        "schemes": [{"id": s.id, "name": f"{s.scheme_code} - {s.schema_name}"}
                    for s in qs.order_by("schema_name")],
        "selected": matched.id if matched else None,
    })


@login_required
def gc_settlement_autofill_api(request):
    """All auto-computed settlement figures for a batch + scheme, as JSON."""
    batch_id = (request.GET.get("batch") or "").strip()
    scheme_id = (request.GET.get("scheme") or "").strip()
    batch = (BroilerBatch.objects
             .select_related("broiler_farm__branch", "broiler_farm__supervisor")
             .filter(id=batch_id).first() if batch_id.isdigit() else None)
    if not batch:
        return JsonResponse({"error": "Batch not found"}, status=404)
    if batch.is_closed:
        return JsonResponse({"error": "This batch is already closed/settled."}, status=400)
    scheme = GrowingChargeScheme.objects.filter(id=scheme_id).first() if scheme_id.isdigit() else \
        _match_growing_charge_scheme(batch, _placement_date(batch))

    farm = batch.broiler_farm
    data = _gc_settlement_autofill(batch, scheme)
    out = {}
    for k, v in data.items():
        if hasattr(v, "isoformat"):
            out[k] = v.isoformat()
        elif isinstance(v, Decimal):
            out[k] = str(v)
        else:
            out[k] = v
    out.update({
        "branch": farm.branch.branch_name if farm.branch_id else "",
        "line": farm.line or "",
        "supervisor": farm.supervisor.name if farm.supervisor_id else "",
        "batch_name": batch.batch_name,
        "scheme_id": scheme.id if scheme else None,
        "scheme_name": (f"{scheme.scheme_code} - {scheme.schema_name}") if scheme else "",
        "kg_per_bag": str(FEED_KG_PER_BAG),
    })
    return JsonResponse(out)


def _gc_apply_shortage_rate(data, fields):
    """Birds Shortage Recovery is the rate on the form times the birds short.

    The form shows that amount but posts only the rate, so without this a
    changed rate was saved beside the scheme's old amount.
    """
    rate = data.get("birds_shortage_rate")
    if rate in (None, ""):
        return
    fields["birds_shortage_amount"] = (
        Decimal(str(rate)) * Decimal(str(fields.get("shortage") or 0))
    ).quantize(Decimal("0.01"))


@method_decorator(login_required, name="dispatch")
class GCSettlementAPI(View):
    """List / retrieve / create / delete Farmer GC settlements."""

    def get(self, request, id=None):
        if id:
            s = get_object_or_404(_scoped_settlements(request.user).select_related(
                "batch__broiler_farm", "farm", "scheme"), id=id)
            return JsonResponse(_gc_settlement_detail(s))
        # Scoped first: "All Branches" means every branch this user may see,
        # not every branch there is.
        rows = (_scoped_settlements(request.user)
                .select_related("batch__broiler_farm", "farm", "scheme")
                .prefetch_related("attachments")
                .annotate(attachment_count=Count("attachments"))
                .order_by("-gc_date", "-id"))
        rows = _apply_place_filters(request, rows, branch="farm__branch")
        from_date = (request.GET.get("from_date") or "").strip()
        to_date = (request.GET.get("to_date") or "").strip()
        if from_date:
            rows = rows.filter(gc_date__gte=date_from_query(from_date))
        if to_date:
            rows = rows.filter(gc_date__lte=date_from_query(to_date))
        def fmt(d):
            return d.strftime("%d-%m-%Y") if d else ""
        return JsonResponse([{
            "id": s.id,
            "closed_date": fmt(timezone.localtime(s.created_at).date() if s.created_at else None),
            "settlement_code": s.settlement_code,
            "gc_date": fmt(s.gc_date),
            "farm_name": s.farm.farm_name, "batch_name": s.batch.batch_name,
            "start_date": fmt(s.placement_date or s.batch.start_date),
            "liquidation_date": fmt(s.liquidation_date),
            "gc_amount": str(s.farmer_payable),
            "grade": s.grade or "-",
            # Read from the batch, not assumed True: Unlock (Growing Charges
            # page) reopens it without touching this settlement row, so a
            # settlement can exist against a batch that is not, right now,
            # actually closed.
            "batch_locked": bool(s.batch.end_date),
            "attachment_count": s.attachment_count,
            # Full list, not just the count: the row's own thumbnail strip
            # (see Bird Sale/Daily Entry's photo columns) renders straight
            # from this, no second request per row to open it.
            "attachments": [{"id": a.id, "url": a.file.url,
                            "name": a.file.name.rsplit("/", 1)[-1], "caption": a.caption}
                           for a in s.attachments.all()],
        } for s in rows], safe=False)

    @transaction.atomic
    def post(self, request):
        try:
            data = json.loads(request.body)
        except json.JSONDecodeError:
            return JsonResponse({"error": "Invalid JSON"}, status=400)

        batch = (_scope_rows(request.user, BroilerBatch.objects.select_related("broiler_farm"),
                             farm_field="broiler_farm")
                 .filter(id=data.get("batch")).first())
        if not batch:
            return JsonResponse({"error": "Select a Batch."}, status=400)
        if batch.is_closed or GrowingChargeSettlement.objects.filter(batch=batch).exists():
            return JsonResponse({"error": "This batch is already settled/closed."}, status=400)

        # The form sends an empty string when no scheme is picked, which the
        # id lookup below cannot take.
        if data.get("scheme") == "":
            return JsonResponse({"error": "Select a Scheme Name."}, status=400)
        scheme = GrowingChargeScheme.objects.filter(id=data.get("scheme")).first()
        gc_date = timezone.datetime.fromisoformat(data["gc_date"]).date() if data.get("gc_date") \
            else timezone.localdate()

        # The report is built once and read twice: for the closing-stock check
        # below, and for the autofill.
        report = _build_batch_report(batch, fetch_type="farmer", scheme_override=scheme)

        # Closing a batch with stock still on the farm leaves that stock
        # belonging to nothing. Refused until it is consumed, returned or
        # transferred out — see _pending_item_balances.
        pending = _pending_item_balances(report)
        if pending:
            left = [p for p in pending if p["balance"] > 0]
            short = [p for p in pending if p["balance"] < 0]
            parts = []
            if left:
                parts.append(
                    "Stock still on the farm: " + "; ".join(
                        "%s %s %s" % (p["kind"], p["item"], format(p["balance"], "f"))
                        for p in left)
                    + ". Consume it, return it to the warehouse, or transfer "
                      "it to another farm.")
            if short:
                parts.append(
                    "More used or sent out than received: " + "; ".join(
                        "%s %s %s" % (p["kind"], p["item"], format(p["balance"], "f"))
                        for p in short)
                    + ". Correct the entries or transfers so the balance is zero.")
            return JsonResponse({
                "error": "This batch cannot be closed until every item balances "
                         "to zero. " + " ".join(parts),
                "pending": [{"kind": p["kind"], "item": p["item"],
                             "balance": format(p["balance"], "f")} for p in pending],
            }, status=400)

        # Start from a fresh autofill (authoritative read-only figures), then
        # overlay the user's editable inputs, then recompute the running totals.
        fields = _gc_settlement_autofill(batch, scheme, report=report)
        for f in GC_SETTLEMENT_INPUT_FIELDS:
            if f in data and data[f] not in (None, ""):
                fields[f] = Decimal(str(data[f]))
        _gc_apply_shortage_rate(data, fields)
        sold_birds = fields.get("sold_birds") or Decimal("0")
        sold_weight = fields.get("sold_weight") or Decimal("0")
        fields.update(_gc_settlement_totals(fields, sold_birds, sold_weight))

        settlement = GrowingChargeSettlement(
            batch=batch, farm=batch.broiler_farm, scheme=scheme,
            gc_date=gc_date, remarks=data.get("remarks") or "", created_by=request.user,
            # Snapshotted, not looked up later: changing a farmer's rate must
            # not restate what was deducted on settlements already made.
            tds_percent=(batch.broiler_farm.farmer.tds_percent or 0)
            if batch.broiler_farm.farmer_id else 0,
        )
        model_field_names = {f.name for f in GrowingChargeSettlement._meta.get_fields()}
        for k, v in fields.items():
            if k in model_field_names:
                setattr(settlement, k, v)
        settlement.save()

        # Close the batch.
        batch.is_closed = True
        batch.closed_on = gc_date
        if not batch.end_date:
            batch.end_date = gc_date
        batch.save(update_fields=["is_closed", "closed_on", "end_date"])
        # The Batch tab caches this list; its Status/active-guard depend on the
        # closed flag we just changed, so drop the stale snapshot.
        cache.delete("broiler_batch_list")

        # The charge is now owed, so the books should say so. A posting failure
        # is not swallowed: this method is atomic, so it takes the settlement
        # with it rather than leaving one that exists without its voucher.
        gc_posting.post_settlement_if_enabled(settlement, user=request.user)

        return JsonResponse({"message": "Settlement saved and batch closed",
                             "id": settlement.id, "code": settlement.settlement_code}, status=201)

    @transaction.atomic
    def put(self, request, id):
        s = get_object_or_404(_scoped_settlements(request.user), id=id)
        try:
            data = json.loads(request.body)
        except json.JSONDecodeError:
            return JsonResponse({"error": "Invalid JSON"}, status=400)

        # An edit normally touches the manual/override inputs + gc_date/remarks
        # and leaves the auto-computed figures exactly as stored -- a settled
        # document should not quietly restate itself because something upstream
        # moved. But a batch that has been unlocked and had its Daily Entry rows
        # corrected is precisely the case where it should: the figures on the
        # form are then right and the stored ones are not, and saving used to
        # keep the stale ones while answering "Settlement updated", which read
        # as though the correction had been filed.
        #
        # So the refresh is offered rather than assumed: before submitting, the
        # form asks the recalculate endpoint what would change, shows the
        # difference, and only sends refresh_derived when the person accepts.
        # Without that flag this behaves exactly as it always has.
        #
        # Note the editable figures still win over the fresh ones below: the
        # form posts whatever is on screen for those, so a rate somebody typed
        # to settle a dispute survives a refresh rather than being quietly
        # replaced by what the scheme would have said.
        refresh_derived = bool(data.get("refresh_derived"))
        scheme = None
        if data.get("scheme"):
            scheme = GrowingChargeScheme.objects.filter(id=data["scheme"]).first()

        if refresh_derived:
            # The scheme may have been reselected on the form; honour it, since
            # it decides every slab-derived figure below.
            if scheme and scheme.id != s.scheme_id:
                s.scheme = scheme
            fields = _gc_settlement_autofill(s.batch, s.scheme)
            # The person's typed inputs still win over the fresh defaults.
            for f in GC_SETTLEMENT_INPUT_FIELDS:
                if f in data and data[f] not in (None, ""):
                    fields[f] = Decimal(str(data[f]))
            _gc_apply_shortage_rate(data, fields)
        else:
            fields = {f.name: getattr(s, f.name) for f in GrowingChargeSettlement._meta.fields}
            for f in GC_SETTLEMENT_INPUT_FIELDS:
                if f in data and data[f] not in (None, ""):
                    fields[f] = Decimal(str(data[f]))
            # Only for a rate that was actually changed: editing something else
            # must not restate the recovery on a settled document.
            rate = data.get("birds_shortage_rate")
            if rate not in (None, "") and Decimal(str(rate)) != (s.birds_shortage_rate or 0):
                _gc_apply_shortage_rate(data, fields)

        sold_birds = fields.get("sold_birds") if refresh_derived else s.sold_birds
        sold_weight = fields.get("sold_weight") if refresh_derived else s.sold_weight
        totals = _gc_settlement_totals(fields, sold_birds or 0, sold_weight or 0)

        if refresh_derived:
            model_field_names = {f.name for f in GrowingChargeSettlement._meta.get_fields()}
            skip = {"id", "settlement_code", "batch", "batch_id", "farm", "farm_id",
                    "scheme", "scheme_id", "created_by", "created_by_id", "created_at",
                    "updated_at", "remarks", "gc_date", "tds_percent"}
            for k, v in {**fields, **totals}.items():
                if k in model_field_names and k not in skip:
                    setattr(s, k, v)
        else:
            for k, v in {**{f: fields[f] for f in GC_SETTLEMENT_INPUT_FIELDS}, **totals}.items():
                setattr(s, k, v)

        if data.get("gc_date"):
            s.gc_date = timezone.datetime.fromisoformat(data["gc_date"]).date()
        s.remarks = data.get("remarks", s.remarks) or ""
        s.save()
        # Re-posting cancels the previous voucher and writes a fresh one, rather
        # than amending a posted figure in place.
        gc_posting.post_settlement_if_enabled(s, user=request.user)
        return JsonResponse({
            "message": "Settlement updated" + (" (figures refreshed)" if refresh_derived else ""),
            "id": s.id, "code": s.settlement_code,
        })

    @transaction.atomic
    def delete(self, request, id):
        s = get_object_or_404(_scoped_settlements(request.user).select_related("batch"), id=id)
        batch = s.batch
        # Take the charge off the books before the document that raised it goes.
        # Reopening a batch is the path most likely to be forgotten, and missing
        # it would leave an expense and a liability behind for a settlement that
        # no longer exists.
        gc_posting.reverse_if_posted(s, user=request.user,
                                     reason="Settlement deleted, batch reopened")
        # Reopen the batch — clear the end/closed marks the settlement set so
        # the flock counts as live again.
        s.delete()
        batch.is_closed = False
        batch.closed_on = None
        batch.end_date = None
        batch.save(update_fields=["is_closed", "closed_on", "end_date"])
        # Reopening flips the batch back to active — invalidate the Batch tab's
        # cached list so it no longer shows the flock as Closed.
        cache.delete("broiler_batch_list")
        return JsonResponse({"message": "Settlement deleted and batch reopened"})


def _gc_settlement_detail(s):
    """Full field dict of a saved settlement (all numeric fields as strings)."""
    farm = s.farm
    out = {"id": s.id, "settlement_code": s.settlement_code,
           "farm_id": s.farm_id, "batch_id": s.batch_id, "scheme_id": s.scheme_id,
           "farm_name": farm.farm_name, "batch_name": s.batch.batch_name,
           "scheme_name": (f"{s.scheme.scheme_code} - {s.scheme.schema_name}") if s.scheme_id else "",
           "branch": farm.branch.branch_name if farm.branch_id else "",
           "line": farm.line or "", "supervisor": farm.supervisor.name if farm.supervisor_id else "",
           "gc_date": s.gc_date.isoformat() if s.gc_date else "",
           "placement_date": s.placement_date.isoformat() if s.placement_date else "",
           "liquidation_date": s.liquidation_date.isoformat() if s.liquidation_date else "",
           "grade": s.grade, "remarks": s.remarks}
    for f in GrowingChargeSettlement._meta.get_fields():
        val = getattr(s, f.name, None)
        if isinstance(val, Decimal):
            out[f.name] = str(val)
        elif isinstance(val, int) and not isinstance(val, bool):
            out[f.name] = val
    return out


@login_required
def gc_settlement_recalculate(request, id):
    """Re-derive a settled batch's figures from its records as they stand.

    GET answers what would change and writes nothing; POST applies it and
    leaves an audit row. Split that way on purpose — this alters a document a
    farmer was paid against, so the difference has to be readable before
    anybody accepts it.

    Which fields move, and why the person's own entries do not, is in
    :mod:`broiler.services.gc_recalc`.
    """
    from broiler.services import gc_recalc

    settlement = get_object_or_404(
        _scoped_settlements(request.user).select_related("batch", "scheme", "farm"), id=id)
    include_date = (request.GET.get("include_date", "1") != "0"
                    if request.method == "GET" else True)

    # Moving a settlement onto the scheme the master now matches. The target
    # is never read from the request: it is whatever the master picks for this
    # batch, worked out here, so a crafted id cannot point a farmer's payment
    # at a scheme nobody matched to it. When there is nothing to move to, the
    # flag simply does nothing.
    wants_move = (request.GET.get("move_scheme") == "1" if request.method == "GET"
                  else False)
    if request.method == "POST":
        try:
            _body = json.loads(request.body or "{}")
        except json.JSONDecodeError:
            _body = {}
        wants_move = bool(_body.get("move_scheme"))
    else:
        _body = {}
    target = gc_recalc.matched_scheme_if_different(settlement) if wants_move else None

    if request.method == "GET":
        changes, review, _merged = gc_recalc.plan(
            settlement, include_date=include_date, to_scheme=target)
        return JsonResponse({
            "settlement": settlement.settlement_code,
            "batch": settlement.batch.batch_name,
            "changes": changes,
            # Scheme-suggested figures that no longer match what is stored --
            # shown, never applied: see GC_SETTLEMENT_SCHEME_DEFAULT_FIELDS.
            "review": review,
            # Set when the master would now pick a different scheme, so the
            # form can offer the move rather than only describing it.
            "can_move_scheme": bool(
                target or gc_recalc.matched_scheme_if_different(settlement)),
            "moving_scheme": bool(target),
            "up_to_date": not changes and not review,
        })

    if request.method != "POST":
        return JsonResponse({"error": "GET to preview, POST to apply."}, status=405)

    if target is not None:
        from user.access import user_can

        # A different scheme changes what a farmer was paid on, which is more
        # than correcting a figure, so it is held to the page's edit right
        # rather than whatever let someone press Recheck.
        if not user_can(request.user, "gc_settlement", "edit"):
            return JsonResponse({"error": "Not permitted."}, status=403)

    result = gc_recalc.recalculate(
        settlement, user=request.user,
        include_date=_body.get("include_date", True),
        note=_body.get("note") or "", to_scheme=target)
    if not result:
        return JsonResponse({"message": "Already up to date — nothing changed.",
                             "changes": {}, "up_to_date": True})
    moved = "scheme" in result["changes"]
    return JsonResponse({
        "message": ("Moved to %s; %d figure(s) corrected." % (
            result["changes"]["scheme"]["to"], len(result["changes"]) - 1)
            if moved else "%d figure(s) corrected." % len(result["changes"])),
        "changes": result["changes"], "up_to_date": False})


@login_required
def gc_settlement_toggle_lock(request, id):
    """Unlock: reopens the batch (same effect on BroilerBatch as deleting the
    settlement) without deleting the settlement record itself, so its Daily
    Entry rows can be corrected. Lock: re-derives the settlement's figures
    from those corrected records (gc_recalc.recalculate) and closes the
    batch again — unlocking and relocking with no edit made in between is a
    no-op on the figures, only the batch's open/closed state moves.

    Gated on this page's own edit right, not a separate one: a settlement
    already requires it to create or delete, and this sits between those two
    in how much it changes.
    """
    from user.access import user_can

    from broiler.services import gc_recalc

    if request.method != "POST":
        return JsonResponse({"error": "POST required."}, status=405)
    if not user_can(request.user, "gc_settlement", "edit"):
        return JsonResponse({"error": "Not permitted."}, status=403)

    settlement = get_object_or_404(
        _scoped_settlements(request.user).select_related("batch"), id=id)
    batch = settlement.batch

    # end_date is the authoritative "closed" signal everywhere else reads
    # (DailyEntry.is_batch_active) — is_closed/closed_on are set alongside it
    # so the two never disagree about whether the batch is open. A batch
    # currently closed offers "unlock"; an open one offers "lock".
    current_action = "unlock" if batch.end_date else "lock"
    requested_action = request.POST.get("action") or current_action
    if requested_action != current_action:
        # The button sends what it is asking for; a stale page re-reading a
        # batch someone else just toggled must not do the opposite of what
        # was clicked.
        return JsonResponse(
            {"error": "This batch's lock state changed — reload and try again."}, status=409)
    action = current_action

    with transaction.atomic():
        if action == "unlock":
            batch.is_closed = False
            batch.closed_on = None
            batch.end_date = None
            batch.save(update_fields=["is_closed", "closed_on", "end_date"])
            message = "Batch unlocked — its Daily Entry rows can now be edited."
        else:
            gc_recalc.recalculate(settlement, user=request.user, include_date=True,
                                  note="Re-closed via Lock on the Growing Charges page.")
            batch.is_closed = True
            batch.closed_on = settlement.gc_date
            batch.end_date = settlement.gc_date
            batch.save(update_fields=["is_closed", "closed_on", "end_date"])
            message = "Batch locked — figures recalculated and the batch closed again."
    cache.delete("broiler_batch_list")
    return JsonResponse({"message": message, "action": action, "is_closed": batch.is_closed})


@login_required
def gc_settlement_attachments(request, id):
    """List (GET) / upload (POST) / delete (DELETE ?attachment=<id>) the
    physical-register scans filed against one settlement. Multiple files per
    upload, image or PDF — whatever the office has to hand for that farmer's
    paper entries."""
    from user.access import user_can

    settlement = get_object_or_404(_scoped_settlements(request.user), id=id)

    if request.method == "GET":
        return JsonResponse([{
            "id": a.id, "url": a.file.url, "name": a.file.name.rsplit("/", 1)[-1],
            "caption": a.caption,
            "uploaded_by": a.uploaded_by.username if a.uploaded_by_id else "",
            "uploaded_at": timezone.localtime(a.uploaded_at).strftime("%d-%b-%Y %H:%M"),
        } for a in settlement.attachments.select_related("uploaded_by")], safe=False)

    if request.method == "POST":
        if not user_can(request.user, "gc_settlement", "add"):
            return JsonResponse({"error": "Not permitted."}, status=403)
        uploads = request.FILES.getlist("files")
        if not uploads:
            return JsonResponse({"error": "Choose at least one file."}, status=400)
        caption = (request.POST.get("caption") or "").strip()
        created = [GCSettlementAttachment.objects.create(
            settlement=settlement, file=upload, caption=caption, uploaded_by=request.user)
            for upload in uploads]
        return JsonResponse({"message": "%d file(s) uploaded." % len(created)}, status=201)

    if request.method == "DELETE":
        if not user_can(request.user, "gc_settlement", "edit"):
            return JsonResponse({"error": "Not permitted."}, status=403)
        attachment_id = request.GET.get("attachment")
        attachment = get_object_or_404(settlement.attachments, id=attachment_id)
        attachment.file.delete(save=False)
        attachment.delete()
        return JsonResponse({"message": "Attachment deleted."})

    return JsonResponse({"error": "Unsupported method."}, status=405)


@login_required
def gc_settlement_print(request, id):
    """Farmer-facing printable Growing Charges / Batch Closing report for a
    saved settlement (the "Shalimar" field set). Shows performance + the
    farmer's growing-charge payment breakdown ONLY — no company revenue,
    profitability or margin (in contract growing the company owns/sells the
    birds; the farmer is paid growing charges)."""
    from account.models import CompanyProfile
    s = get_object_or_404(_scoped_settlements(request.user).select_related(
        "batch__broiler_farm__branch", "batch__broiler_farm__supervisor",
        "batch__broiler_farm__farmer", "scheme"), id=id)
    batch = s.batch
    farm = batch.broiler_farm

    sw = s.sold_weight or Decimal("0")
    sb = Decimal(str(s.sold_birds or 0))
    q3 = Decimal("0.001")

    def rate(amount, by):
        return (Decimal(str(amount)) / by).quantize(q3) if by else Decimal("0")

    # Derived per-kg / per-bird rearing-charge rates (not stored on the model).
    d = {
        "rc_per_kg": rate(s.actual_growing_charges, sw),           # Rearing Charges/Kg
        "std_rc_per_kg": rate(s.standard_growing_charges, sw),     # Std Rearing Charges/Kg
        "prod_cost_incentive_rate": rate(s.gc_incentive_decentive, sw),  # Prod Cost Incentives
        "rc_per_bird": rate(s.actual_growing_charges, sb),         # Rearing Charges/Bird
        "std_fcr": s.scheme.standard_fcr if s.scheme_id else None,
        # net earning (+) / deduction (-) for the FCR & mortality lines
        "fcr_net": s.fcr_incentives - s.fcr_deduction,
        "mortality_net": s.mortality_incentives - s.mortality_deduction,
    }
    return render(request, "gc_settlement_print.html", {
        "s": s, "batch": batch, "farm": farm, "farmer": farm.farmer,
        "supervisor": farm.supervisor.name if farm.supervisor_id else "", "branch": farm.branch, "scheme": s.scheme,
        "company": CompanyProfile.get_solo(), "d": d,
    })


# ---------------------------------------------------------------------------
# Feed Phase Master (Broiler > Master) — a feeding program header with feed
# phase line items (Pre-Starter, Starter, Grower, Finisher…).
# ---------------------------------------------------------------------------
def _feed_phase_line_to_dict(line):
    return {
        "id": line.id, "seq_no": line.seq_no,
        "from_age": line.from_age, "to_age": line.to_age,
        "category": line.category_id,
        "category_name": line.category.name if line.category_id else "",
        "feed_item": line.feed_item_id,
        "feed_phase": line.feed_item.description if line.feed_item_id else "",
        "phase_code": line.phase_code,
        "max_feed_qty": str(line.max_feed_qty), "priority": line.priority,
        "status": line.status,
    }


def _feed_phase_master_to_dict(m, with_lines=False):
    data = {
        "id": m.id, "program": m.program,
        "bird_category": m.bird_category_id,
        "bird_category_name": m.bird_category.name if m.bird_category_id else "",
        "breed": m.breed_id, "breed_name": m.breed.description if m.breed_id else "",
        "effective_from": m.effective_from.isoformat() if m.effective_from else "",
        "effective_to": m.effective_to.isoformat() if m.effective_to else "",
        "status": m.status, "description": m.description,
        "line_count": m.lines.count(),
        "phases": [l.feed_item.description for l in m.lines.all() if l.feed_item_id],
    }
    if with_lines:
        data["lines"] = [_feed_phase_line_to_dict(l) for l in m.lines.all()]
    return data


def _validate_feed_phase(data):
    """Return an error message if the feed phase master is invalid, else None:
    effective dates ordered, at least one item line, each From<=To, at most one
    open-ended ('& above') phase and it must be last, and no overlapping ages."""
    ef, et = data.get("effective_from"), data.get("effective_to")
    if ef and et and str(ef) > str(et):
        return "Effective From must be on or before Effective To."
    lines = [r for r in (data.get("lines") or []) if r.get("feed_item")]
    if not lines:
        return "Add at least one feed phase with an item selected."
    ranges, open_count = [], 0
    for r in lines:
        try:
            fa = int(r.get("from_age") or 0)
        except (TypeError, ValueError):
            fa = 0
        to_raw = r.get("to_age")
        ta = None if to_raw in (None, "", 0, "0") else int(to_raw)
        if ta is not None and ta < fa:
            return f"A phase starting at day {fa} has To Age ({ta}) before From Age ({fa})."
        if ta is None:
            open_count += 1
        ranges.append((fa, ta))
    if open_count > 1:
        return "Only one phase can be open-ended ('& above')."
    ranges.sort(key=lambda x: x[0])
    for i, (fa, ta) in enumerate(ranges):
        if ta is None and i != len(ranges) - 1:
            return "The open-ended ('& above') phase must be the last one."
        if i > 0:
            prev_ta = ranges[i - 1][1]
            if prev_ta is None or fa <= prev_ta:
                return f"Age ranges overlap around day {fa}. Each phase must start after the previous one ends."
    return None


def _apply_feed_phase_master(instance, data):
    instance.program = (data.get("program") or "").strip()
    instance.bird_category_id = data.get("bird_category") or None
    instance.breed_id = data.get("breed") or None
    instance.effective_from = data.get("effective_from") or None
    instance.effective_to = data.get("effective_to") or None
    instance.status = data.get("status") or "active"
    instance.description = data.get("description") or ""


def _save_feed_phase_lines(master, rows):
    master.lines.all().delete()
    for i, r in enumerate(rows, start=1):
        if not r.get("feed_item"):
            continue
        FeedPhaseLine.objects.create(
            master=master,
            seq_no=r.get("seq_no") or i,
            from_age=r.get("from_age") or 0,
            to_age=r.get("to_age") if r.get("to_age") not in (None, "", 0, "0") else None,
            category_id=r.get("category") or None,
            feed_item_id=r.get("feed_item"),
            phase_code=(r.get("phase_code") or "").strip(),
            max_feed_qty=Decimal(str(r.get("max_feed_qty") or 0)),
            priority=r.get("priority") or i,
            status=r.get("status") or "active",
        )


@method_decorator(login_required, name="dispatch")
class FeedPhaseMasterListTemplateView(View):
    def get(self, request):
        return render(request, "feed_phase_master_list.html")


@method_decorator(login_required, name="dispatch")
class FeedPhaseMasterFormTemplateView(View):
    def get(self, request, id=None):
        from inventory.models import Item, ItemCategory
        instance = FeedPhaseMaster.objects.filter(id=id).first() if id else None
        return render(request, "feed_phase_master_form.html", {
            "instance": instance,
            "lines_json": json.dumps([_feed_phase_line_to_dict(l)
                                      for l in instance.lines.select_related("feed_item", "category").all()]) if instance else "[]",
            "breeds": Breed.objects.filter(is_active=True).select_related("bird_category").order_by("description"),
            "bird_categories": BirdCategory.objects.filter(is_active=True).order_by("sort_order", "name"),
            "categories": ItemCategory.objects.order_by("name"),
            # every item with its category, so the form can filter items by the chosen category
            "items_json": json.dumps(list(Item.objects.for_entry(
                keep=[line.feed_item_id for line in instance.lines.all()] if instance else [])
                                          .order_by("description")
                                          .values("id", "description", "category_id", "item_code"))),
            "programs": list(FeedPhaseMaster.objects.order_by("program")
                             .values_list("program", flat=True).distinct()),
            "today": timezone.localdate().isoformat(),
        })


@method_decorator(login_required, name="dispatch")
class FeedPhaseMasterAPI(BaseAPIView):
    def get(self, request, id: Optional[int] = None) -> JsonResponse:
        try:
            if id:
                m = FeedPhaseMaster.objects.prefetch_related("lines").select_related("breed").get(id=id)
                return JsonResponse(_feed_phase_master_to_dict(m, with_lines=True))
            masters = (FeedPhaseMaster.objects.select_related("breed")
                       .prefetch_related("lines__feed_item").order_by("-created_at"))
            return JsonResponse([_feed_phase_master_to_dict(m) for m in masters], safe=False)
        except FeedPhaseMaster.DoesNotExist:
            raise Http404("Feed Phase Master not found")
        except Exception as e:
            return self.handle_exception(e)

    def post(self, request) -> JsonResponse:
        try:
            data = json.loads(request.body or "{}")
            if not (data.get("program") or "").strip():
                return JsonResponse({"error": "Program is required"}, status=400)
            err = _validate_feed_phase(data)
            if err:
                return JsonResponse({"error": err}, status=400)
            with transaction.atomic():
                instance = FeedPhaseMaster()
                _apply_feed_phase_master(instance, data)
                instance.save()
                _save_feed_phase_lines(instance, data.get("lines") or [])
            return JsonResponse({"message": "Feed Phase Master created", "id": instance.id}, status=201)
        except Exception as e:
            return self.handle_exception(e)

    def put(self, request, id: int) -> JsonResponse:
        try:
            instance = FeedPhaseMaster.objects.get(id=id)
            data = json.loads(request.body or "{}")
            err = _validate_feed_phase(data)
            if err:
                return JsonResponse({"error": err}, status=400)
            with transaction.atomic():
                _apply_feed_phase_master(instance, data)
                instance.save()
                _save_feed_phase_lines(instance, data.get("lines") or [])
            return JsonResponse({"message": "Feed Phase Master updated"})
        except FeedPhaseMaster.DoesNotExist:
            raise Http404("Feed Phase Master not found")
        except Exception as e:
            return self.handle_exception(e)

    def delete(self, request, id: int) -> JsonResponse:
        try:
            FeedPhaseMaster.objects.get(id=id).delete()
            return JsonResponse({"message": "Feed Phase Master deleted"})
        except FeedPhaseMaster.DoesNotExist:
            raise Http404("Feed Phase Master not found")
        except Exception as e:
            return self.handle_exception(e)


@method_decorator(login_required, name="dispatch")
class FeedPhaseMasterDuplicateAPI(BaseAPIView):
    """Clone a Feed Phase Master and all its lines into a new '(Copy)' record."""
    def post(self, request, id: int) -> JsonResponse:
        try:
            src = FeedPhaseMaster.objects.prefetch_related("lines").get(id=id)
            with transaction.atomic():
                dup = FeedPhaseMaster.objects.create(
                    program=f"{src.program} (Copy)", bird_category_id=src.bird_category_id,
                    breed_id=src.breed_id, effective_from=src.effective_from,
                    effective_to=src.effective_to, status=src.status,
                    description=src.description,
                )
                for l in src.lines.all():
                    FeedPhaseLine.objects.create(
                        master=dup, seq_no=l.seq_no, from_age=l.from_age, to_age=l.to_age,
                        category_id=l.category_id, feed_item_id=l.feed_item_id,
                        phase_code=l.phase_code, max_feed_qty=l.max_feed_qty,
                        priority=l.priority, status=l.status,
                    )
            return JsonResponse({"message": "Feed Phase Master duplicated", "id": dup.id}, status=201)
        except FeedPhaseMaster.DoesNotExist:
            raise Http404("Feed Phase Master not found")
        except Exception as e:
            return self.handle_exception(e)


# ---------------------------------------------------------------------------
# Bird Category master (Broiler > Growing Charges) — simple lookup.
# ---------------------------------------------------------------------------
@method_decorator(login_required, name="dispatch")
class BirdCategoryTemplateView(View):
    def get(self, request):
        return render(request, "bird_category.html")


@method_decorator(login_required, name="dispatch")
class BirdCategoryAPI(BaseAPIView):
    def get(self, request, id: Optional[int] = None) -> JsonResponse:
        try:
            if id:
                c = BirdCategory.objects.get(id=id)
                return JsonResponse({"id": c.id, "name": c.name, "is_active": c.is_active})
            cats = BirdCategory.objects.all()
            return JsonResponse([{"id": c.id, "name": c.name, "is_active": c.is_active} for c in cats], safe=False)
        except BirdCategory.DoesNotExist:
            return JsonResponse({"error": "Bird category not found."}, status=404)
        except Exception as e:
            return self.handle_exception(e)

    def post(self, request) -> JsonResponse:
        try:
            name = (request.POST.get("name") or "").strip()
            if not name:
                return JsonResponse({"error": "Name is required."}, status=400)
            with transaction.atomic():
                nxt = (BirdCategory.objects.order_by("-sort_order").values_list("sort_order", flat=True).first() or 0) + 1
                BirdCategory.objects.create(name=name, sort_order=nxt)
            return JsonResponse({"message": "Bird category created"}, status=201)
        except Exception as e:
            return self.handle_exception(e)

    def put(self, request, id: int) -> JsonResponse:
        try:
            c = BirdCategory.objects.get(id=id)
            data = json.loads(request.body)
            name = (data.get("name") or "").strip()
            if not name:
                return JsonResponse({"error": "Name is required."}, status=400)
            with transaction.atomic():
                c.name = name
                c.save(update_fields=["name", "updated_at"])
            return JsonResponse({"message": "Bird category updated"})
        except BirdCategory.DoesNotExist:
            return JsonResponse({"error": "Bird category not found."}, status=404)
        except Exception as e:
            return self.handle_exception(e)

    def delete(self, request, id: int) -> JsonResponse:
        try:
            with transaction.atomic():
                BirdCategory.objects.get(id=id).delete()
            return JsonResponse({"message": "Bird category deleted"})
        except BirdCategory.DoesNotExist:
            return JsonResponse({"error": "Bird category not found."}, status=404)
        except Exception as e:
            return self.handle_exception(e)


@login_required
def toggle_bird_category_active(request, id):
    if request.method != "POST":
        return JsonResponse({"error": "Invalid request method."}, status=400)
    try:
        c = BirdCategory.objects.get(id=id)
        c.is_active = not c.is_active
        c.save(update_fields=["is_active"])
        return JsonResponse({"message": "Bird category updated", "is_active": c.is_active})
    except BirdCategory.DoesNotExist:
        return JsonResponse({"error": "Bird category not found."}, status=404)


# ------------------------------------------- farm location & photo captures

def _capture_row(c):
    farmer = c.farmer
    files = list(c.files.all())
    return {
        "id": c.id,
        "capture_no": c.capture_no,
        "date": c.date.isoformat() if c.date else "",
        "farm": c.farm.farm_name if c.farm_id else "",
        "farm_code": c.farm.farm_code if c.farm_id else "",
        "farmer": farmer.farmer_name if farmer else "",
        "branch": (c.farm.branch.branch_name
                   if c.farm_id and c.farm.branch_id else ""),
        "latitude": c.latitude, "longitude": c.longitude,
        "has_location": c.has_location,
        "state": c.state or "", "district": c.district or "", "area": c.area or "",
        "address": c.address or "",
        "photos": sum(1 for f in files if f.kind == FarmCaptureFile.KIND_PHOTO),
        "documents": sum(1 for f in files if f.kind != FarmCaptureFile.KIND_PHOTO),
        "remarks": c.remarks or "",
        "captured_by": ((c.captured_by.get_full_name() or c.captured_by.username)
                        if c.captured_by_id else ""),
        "files": [{
            "id": f.id, "kind": f.kind, "label": f.get_kind_display(),
            "url": f.file.url if f.file else "",
            "name": f.file.name.rsplit("/", 1)[-1] if f.file else "",
            "is_image": (f.file.name or "").lower().endswith(
                (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp")),
            "caption": f.caption or "",
        } for f in files],
    }


@login_required(login_url="login")
def farm_location_capture_list(request):
    """Broiler > Transactions > Farm Location & Photos — the register."""
    return render(request, "farm_location_capture_list.html", {
        **_place_filter_options(request.user),
        "farms": farms_for(request.user, BroilerFarm.objects.select_related("farmer", "branch").order_by("farm_name")),
        "slots": [(k, dict(FarmCaptureFile.KIND_CHOICES)[k])
                  for k in FarmCaptureFile.SLOT_TARGETS
                  if k != FarmCaptureFile.KIND_DOCUMENT],
    })


@login_required
def farm_location_capture_api(request):
    """JSON rows for the register, filtered by date range / farm / farmer."""
    qs = (FarmLocationCapture.objects
          .select_related("farm", "farm__farmer", "farm__branch", "captured_by")
          .prefetch_related("files"))
    qs = scope_multi(request.user, qs,
                     farms="farm_id", branches="farm__branch_id")
    qs = _apply_place_filters(request, qs, branch="farm__branch")
    from_date = (request.GET.get("from_date") or "").strip()
    to_date = (request.GET.get("to_date") or "").strip()
    farm_id = (request.GET.get("farm") or "").strip()
    if from_date:
        qs = qs.filter(date__gte=date_from_query(from_date))
    if to_date:
        qs = qs.filter(date__lte=date_from_query(to_date))
    if farm_id.isdigit():
        qs = qs.filter(farm_id=farm_id)
    return JsonResponse([_capture_row(c) for c in qs.order_by("-date", "-id")], safe=False)


def _capture_form_context(user, instance=None):
    grouped = _capture_files_by_slot(instance)
    # A farm already captured drops off the picker — a second visit belongs
    # on Edit, not a second Add. Excluding every OTHER capture's farm (rather
    # than every captured farm outright) keeps the farm this instance itself
    # already holds selectable while editing it.
    captured_elsewhere = FarmLocationCapture.objects.exclude(
        pk=instance.pk if instance else None).values_list("farm_id", flat=True)
    farms_qs = (farms_for(user, BroilerFarm.objects.select_related("farmer", "branch"))
                .exclude(id__in=captured_elsewhere).order_by("farm_name"))
    return {
        "capture": instance,
        "next_no": FarmLocationCapture._next_no() if not instance else None,
        "farms": farms_qs,
        "branches": branches_for(user, Branch.objects.order_by("branch_name")),
        "today": timezone.localdate().isoformat(),
        # (code, label, files) per slot: carrying the files in the row lets the
        # template show each one under its own input without indexing a dict by
        # a loop variable, which Django templates cannot do.
        "slot_rows": [
            (k, dict(FarmCaptureFile.KIND_CHOICES)[k], grouped.get(k, []))
            for k in FarmCaptureFile.SLOT_TARGETS
            if k != FarmCaptureFile.KIND_DOCUMENT
        ],
        "farm_pictures": grouped.get(FarmCaptureFile.KIND_PHOTO, []),
        "other_documents": grouped.get(FarmCaptureFile.KIND_DOCUMENT, []),
    }


def _capture_files_by_slot(instance):
    grouped = {}
    if instance is None:
        return grouped
    for f in instance.files.all():
        grouped.setdefault(f.kind, []).append({
            "id": f.id, "kind": f.kind, "label": f.get_kind_display(),
            "name": f.file.name.rsplit("/", 1)[-1] if f.file else "",
            "url": f.file.url if f.file else "",
            "is_image": (f.file.name or "").lower().endswith(
                (".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp")),
        })
    return grouped


def _save_capture(request, instance):
    """Create or update a capture, attaching any newly uploaded files."""
    def blank_to_none(value):
        value = (value or "").strip()
        return value or None

    instance.date = request.POST.get("date") or timezone.localdate()
    instance.farm_id = request.POST.get("farm") or None
    instance.latitude = blank_to_none(request.POST.get("latitude"))
    instance.longitude = blank_to_none(request.POST.get("longitude"))
    instance.state = (request.POST.get("state") or "").strip()
    instance.district = (request.POST.get("district") or "").strip()
    instance.area = (request.POST.get("area") or "").strip()
    instance.address = (request.POST.get("address") or "").strip()
    instance.remarks = (request.POST.get("remarks") or "").strip()
    if instance.captured_by_id is None:
        instance.captured_by = request.user
    if not instance.farm_id:
        raise ValidationError("Select a farm.")
    instance.full_clean(exclude=["capture_no", "captured_by"])
    instance.save()

    # Farm pictures and other documents take any number of files; the master
    # fields behind the remaining slots hold one each, so those take one.
    for upload in request.FILES.getlist("photos"):
        FarmCaptureFile.objects.create(
            capture=instance, kind=FarmCaptureFile.KIND_PHOTO, file=upload)
    for upload in request.FILES.getlist("documents"):
        FarmCaptureFile.objects.create(
            capture=instance, kind=FarmCaptureFile.KIND_DOCUMENT, file=upload)
    for kind in FarmCaptureFile.SLOT_TARGETS:
        if kind == FarmCaptureFile.KIND_DOCUMENT:
            continue                      # handled above, many allowed
        upload = request.FILES.get("slot_%s" % kind)
        if upload:
            FarmCaptureFile.objects.create(capture=instance, kind=kind, file=upload)
    return instance


@login_required(login_url="login")
def farm_location_capture_add(request):
    if request.method == "POST":
        try:
            with transaction.atomic():
                _save_capture(request, FarmLocationCapture())
            messages.success(request, "Farm location capture saved successfully.")
            return redirect("farm_location_capture_list")
        except ValidationError as e:
            messages.error(request, " ".join(e.messages) if hasattr(e, "messages") else str(e))
    return render(request, "farm_location_capture_form.html", _capture_form_context(request.user))


def _stage_capture_files(request):
    """A JSONField payload can't carry file bytes, so any newly-posted photo/
    document/slot upload is written to its own storage right now (against an
    unsaved scratch FarmCaptureFile, purely to get the right upload_to/
    storage), and the resulting paths ride in the payload as a plain list.
    Approval later just creates the real FarmCaptureFile rows from that list —
    no re-upload, no new endpoint shape. Unlike the purchase modules' one
    field per slot, uploads here are additive, so a list is natural instead of
    named fields.

    A rejected/never-reviewed request leaves those files orphaned on disk; a
    low risk accepted here, consistent with how uploaded reference docs
    already behave elsewhere in this codebase."""
    staged = []
    for upload in request.FILES.getlist("photos"):
        scratch = FarmCaptureFile(kind=FarmCaptureFile.KIND_PHOTO)
        scratch.file.save(upload.name, upload, save=False)
        staged.append({"kind": FarmCaptureFile.KIND_PHOTO, "path": scratch.file.name})
    for upload in request.FILES.getlist("documents"):
        scratch = FarmCaptureFile(kind=FarmCaptureFile.KIND_DOCUMENT)
        scratch.file.save(upload.name, upload, save=False)
        staged.append({"kind": FarmCaptureFile.KIND_DOCUMENT, "path": scratch.file.name})
    for kind in FarmCaptureFile.SLOT_TARGETS:
        if kind == FarmCaptureFile.KIND_DOCUMENT:
            continue
        upload = request.FILES.get("slot_%s" % kind)
        if upload:
            scratch = FarmCaptureFile(kind=kind)
            scratch.file.save(upload.name, upload, save=False)
            staged.append({"kind": kind, "path": scratch.file.name})
    return staged


@login_required(login_url="login")
def farm_location_capture_edit(request, id, request_mode=False):
    instance = get_object_or_404(FarmLocationCapture, id=id)
    if request.method == "POST":
        try:
            if request_mode:
                # No edit right on this tab — propose the values rather than
                # saving them.
                from hatchery.models import ChangeRequest

                payload = {
                    "date": request.POST.get("date") or "",
                    "farm": request.POST.get("farm") or "",
                    "latitude": request.POST.get("latitude") or "",
                    "longitude": request.POST.get("longitude") or "",
                    "state": request.POST.get("state") or "",
                    "district": request.POST.get("district") or "",
                    "area": request.POST.get("area") or "",
                    "address": request.POST.get("address") or "",
                    "remarks": request.POST.get("remarks") or "",
                    "files": _stage_capture_files(request),
                }
                ChangeRequest.objects.create(
                    module="farm_location_capture", object_id=instance.id,
                    object_label=instance.capture_no,
                    action="edit", payload=payload,
                    note=(request.POST.get("request_note") or "").strip(),
                    requested_by=request.user,
                )
                messages.success(request, "Change request submitted for approval.")
                return redirect("farm_location_capture_list")
            with transaction.atomic():
                _save_capture(request, instance)
            messages.success(request, "Farm location capture updated successfully.")
            return redirect("farm_location_capture_list")
        except ValidationError as e:
            messages.error(request, " ".join(e.messages) if hasattr(e, "messages") else str(e))
    return render(request, "farm_location_capture_form.html",
                 dict(_capture_form_context(request.user, instance), request_mode=request_mode))


@login_required(login_url="login")
@require_POST
def farm_location_capture_clear(request, id):
    """Clear = drop the location only. Photos and documents are kept.

    Deliberately narrow: a wrong GPS reading is the thing that needs undoing,
    and the pictures taken on that visit are still good. Removing a file is a
    separate action on the file itself, and Delete removes the whole visit.
    The farm falls back to whatever earlier capture still holds a reading.
    """
    capture = get_object_or_404(FarmLocationCapture, id=id)
    with transaction.atomic():
        capture.latitude = None
        capture.longitude = None
        capture.address = ""
        capture.save(update_fields=["latitude", "longitude", "address", "updated_at"])
        FarmLocationCapture.sync_farm_from_latest(capture.farm)
    messages.success(request, "Location cleared; the attached files were kept.")
    return redirect("farm_location_capture_list")


@login_required(login_url="login")
@require_POST
def farm_location_capture_delete(request, id):
    capture = get_object_or_404(FarmLocationCapture, id=id)
    capture.delete()
    messages.success(request, "Farm location capture deleted successfully.")
    return redirect("farm_location_capture_list")


@login_required
@require_POST
def farm_capture_file_delete(request, id):
    """Remove one attachment from a capture (used by the View dialog)."""
    f = get_object_or_404(FarmCaptureFile, id=id)
    f.delete()
    return JsonResponse({"message": "File removed."})

@login_required
@require_POST
def farm_location_capture_complete(request, id):
    """Fill in what a capture is still missing, from the register's + button.

    Only blanks are written. The dialog locks what is already there, but the
    check lives here as well: the browser deciding what may be overwritten
    would let a hand-made request quietly replace a document or a GPS reading.
    """
    capture = get_object_or_404(FarmLocationCapture, id=id)
    filled = []

    with transaction.atomic():
        # Location goes in as a pair or not at all, and only if none is held.
        if capture.latitude is None and capture.longitude is None:
            lat = (request.POST.get("latitude") or "").strip()
            lng = (request.POST.get("longitude") or "").strip()
            if lat and lng:
                capture.latitude, capture.longitude = float(lat), float(lng)
                filled.append("location")
        for field in ("state", "district", "area", "address"):
            posted = (request.POST.get(field) or "").strip()
            if posted and not getattr(capture, field):
                setattr(capture, field, posted)
                filled.append(field)
        if filled:
            capture.full_clean(exclude=["capture_no", "captured_by"])
            capture.save()

        # A slot already holding a file on this capture is left alone.
        taken = set(capture.files.values_list("kind", flat=True))
        for kind in FarmCaptureFile.SLOT_TARGETS:
            if kind == FarmCaptureFile.KIND_DOCUMENT or kind in taken:
                continue
            upload = request.FILES.get("slot_%s" % kind)
            if upload:
                FarmCaptureFile.objects.create(capture=capture, kind=kind, file=upload)
                filled.append(kind)

        # Pictures and other documents are never "full" — more can always come.
        for upload in request.FILES.getlist("photos"):
            FarmCaptureFile.objects.create(
                capture=capture, kind=FarmCaptureFile.KIND_PHOTO, file=upload)
            filled.append("photo")
        for upload in request.FILES.getlist("documents"):
            FarmCaptureFile.objects.create(
                capture=capture, kind=FarmCaptureFile.KIND_DOCUMENT, file=upload)
            filled.append("document")

    if not filled:
        return JsonResponse({"error": "Nothing pending was filled in."}, status=400)
    return JsonResponse({"message": "Capture updated (%d item(s) filled in)." % len(filled)})


# --- Farmer & Farm combined report ------------------------------------------

# The report's columns are the master's inputs, in the master's own order, so
# what a clerk typed on Broiler > Master > Farm is what the register shows
# back. Anything not collected there has been dropped: a column that nothing
# can ever fill is a column that teaches people to ignore blanks.
FFR_COLUMNS = [
    "Sr No",
    # --- farmer, as the master collects it ---
    "Farmer Name", "Phone No", "Mobile-1", "Mobile-2", "Address",
    "PAN No", "PAN Upload", "Aadhar No", "Aadhar Front", "Aadhar Back",
    "National ID", "USC", "Service No", "Farmer Photo", "Farmer Group",
    "TDS %", "Account Holder", "Acc No", "IFSC Code", "Bank Name", "Bank Branch",
    # --- farm ---
    "Region", "Branch", "Line", "Supervisor", "Farm Code", "Farm Name",
    "Farm Type", "Farm Capacity", "Farm Sqft", "Pincode", "State", "District",
    "Area Name", "Farm Address", "Farm Location", "Farm Image",
    "Agreement Start", "Agreement End", "Agreement Months", "Agreement Copy",
    "Security Cheque-1", "Security Cheque-2", "Security Cheque-3",
    "Security Cheque-4", "Other Docs", "Remarks",
]


@login_required(login_url="login")
def farmer_farm_report(request):
    """Broiler > Reports > Farmer & Farm.

    One row per farm, carrying its farmer's details alongside — the two
    registers merged, because the question is always about the pair: whose
    farm is this, is their paperwork in order, is the agreement live.

    A farmer with no farm still gets a row, with the farm half blank. "Signed
    up and nothing placed" is exactly the gap a register like this is read to
    find, and dropping those rows would hide it.
    """
    def g(key):
        return (request.GET.get(key) or "").strip()

    group_id = g("farmer_group")
    branch_id, line, supervisor_id, farm_id = (
        g("branch"), g("line"), g("supervisor"), g("farm"))
    farm_filtered = any([branch_id, line, supervisor_id, farm_id])

    farms = (BroilerFarm.objects
             .select_related("branch", "supervisor", "farmer", "farmer__farmer_group")
             .prefetch_related("images")
             .order_by("farmer__farmer_name", "farm_name"))
    farms = scope_multi(request.user, farms, branches="branch_id", farms="id")
    if branch_id.isdigit():
        farms = farms.filter(branch_id=branch_id)
    if line:
        farms = farms.filter(line=line)
    if supervisor_id.isdigit():
        farms = farms.filter(supervisor_id=supervisor_id)
    if farm_id.isdigit():
        farms = farms.filter(id=farm_id)
    if group_id.isdigit():
        farms = farms.filter(farmer__farmer_group_id=group_id)

    farms = list(farms)
    rows = [{"farmer": f.farmer, "farm": f} for f in farms]

    # Farmers with nothing on the ground, appended only while no farm filter is
    # in play — under one they are not "missing", they simply do not match, and
    # listing them there would read as a gap that is not there.
    if not farm_filtered:
        # Checked against every farm, not only the ones listed: a farmer whose
        # farm is outside this user's limit is not a farmer without one.
        loose = Farmer.objects.select_related("farmer_group").exclude(
            id__in=BroilerFarm.objects.exclude(farmer=None).values("farmer_id"))
        if group_id.isdigit():
            loose = loose.filter(farmer_group_id=group_id)
        rows += [{"farmer": f, "farm": None} for f in loose.order_by("farmer_name")]

    criteria = [c for c in (
        f"Farmer Group: {FarmerGroup.objects.filter(id=group_id).first()}" if group_id.isdigit() else "",
        f"Branch: {Branch.objects.filter(id=branch_id).first()}" if branch_id.isdigit() else "",

    ) if c]

    return render(request, "farmer_farm_report.html", {
        "rows": rows,
        "columns": FFR_COLUMNS,
        "summary": {
            "rows": len(rows),
            "farmers": len({r["farmer"].id for r in rows if r["farmer"]}),
            "farms": len(farms),
            "capacity": sum(f.farm_capacity or 0 for f in farms),
            "unplaced": sum(1 for r in rows if r["farm"] is None),
        },
        "criteria": " | ".join(criteria),
        "group_id": group_id,
        "branch_id": branch_id, "line": line, "supervisor_id": supervisor_id,
        "farm_id": farm_id,
        "farmer_groups": FarmerGroup.objects.order_by("description"),
        "branches": branches_for(request.user),
        "supervisors": supervisors_for(request.user, Supervisor.objects.order_by("name")),
        "all_farms": farms_for(request.user, BroilerFarm.objects.order_by("farm_name")),
        "lines": (farms_for(request.user).exclude(line="")
                  .values_list("line", flat=True).distinct().order_by("line")),
    })


# --------------------------------------------------------------------------
# Change requests: this app's own entries into the ERP-wide registry (see
# hatchery/change_requests.py) — a user without edit/delete on one of these
# tabs proposes a change, one who holds the right reviews it.
# --------------------------------------------------------------------------
from hatchery.change_requests import CHANGE_REQUEST_HANDLERS as _CR_HANDLERS  # noqa: E402


def _save_farm_location_capture(data, oid):
    """What an approved Farm Location Capture change request replays — same
    field application as _save_capture(), dict-in rather than request-in.
    Files arrive pre-staged as a list of {kind, path} (see
    _stage_capture_files) rather than as uploads."""
    instance = get_object_or_404(FarmLocationCapture, id=oid) if oid else FarmLocationCapture()

    def blank_to_none(value):
        value = (value or "").strip()
        return value or None

    instance.date = data.get("date") or timezone.localdate()
    instance.farm_id = data.get("farm") or None
    instance.latitude = blank_to_none(data.get("latitude"))
    instance.longitude = blank_to_none(data.get("longitude"))
    instance.state = (data.get("state") or "").strip()
    instance.district = (data.get("district") or "").strip()
    instance.area = (data.get("area") or "").strip()
    instance.address = (data.get("address") or "").strip()
    instance.remarks = (data.get("remarks") or "").strip()
    if not instance.farm_id:
        raise ValidationError("Select a farm.")
    instance.full_clean(exclude=["capture_no", "captured_by"])
    instance.save()
    for entry in data.get("files") or []:
        FarmCaptureFile.objects.create(
            capture=instance, kind=entry["kind"], file=entry["path"])
    return instance


@transaction.atomic
def _save_daily_entry(data, oid):
    """What an approved Daily Entry (or Single Batch Daily Entry — same model,
    a different tab) change request replays — same field application as
    DailyEntryAPI.put(), dict-in rather than request-in. Add is never
    requested through this path (a user needs the add right for that), so oid
    is always given in practice.

    Atomic in its own right: the reviewing view catches errors inside its own
    transaction, which would otherwise keep a half-applied change."""
    from broiler.services.daily_entry_rules import feed_chains, recompute_chains

    instance = get_object_or_404(DailyEntry, id=oid) if oid else DailyEntry()
    old_chains = feed_chains([instance]) if instance.pk else set()
    if data.get("supervisor"):
        instance.supervisor_id = _row_id(data["supervisor"], "supervisor")
    entry_date = instance.date if instance.pk else timezone.localdate()
    _lock_farms({instance.farm_id, _row_id(data.get("farm"), "farm")})
    # Farm isn't editable from the edit modal (it's the grouping key), so fall
    # back to the row's existing farm rather than letting a payload without
    # "farm" wipe it out.
    _apply_daily_entry_row(instance, data, entry_date, None, default_farm_id=instance.farm_id)
    instance.full_clean(exclude=["entry_no", "batch"])
    instance.save()
    recompute_chains(old_chains | feed_chains([instance]))
    return instance


@transaction.atomic
def _delete_daily_entry(instance):
    """Re-checks the closed-batch and newest-first rules at approval time rather
    than trusting they held when the request was submitted — a newer entry may
    have landed, or the batch closed, in the meantime. Raising leaves the
    request pending for a reviewer to reject or revisit."""
    from broiler.services.daily_entry_rules import delete_entries, delete_refusal

    _lock_farms({instance.farm_id})
    refusal = delete_refusal(instance)
    if refusal:
        raise ValidationError(refusal)
    delete_entries([instance])


def _save_medicine_entry(data, oid):
    """What an approved Medicine Entry change request replays — same field
    application as MedicineEntryAPI.put(), dict-in rather than request-in."""
    instance = get_object_or_404(MedicineVaccineEntry, id=oid) if oid else MedicineVaccineEntry()
    old_item_id = instance.item_id
    if data.get("supervisor"):
        instance.supervisor_id = data["supervisor"]
    entry_date = instance.date if instance.pk else timezone.localdate()
    if data.get("date"):
        entry_date = timezone.datetime.fromisoformat(data["date"]).date()
    _apply_medicine_entry_row(instance, data, entry_date, None)
    instance.full_clean(exclude=["entry_no", "batch"])
    instance.save()
    for item_id in {old_item_id, instance.item_id}:
        _recompute_medicine_stock_chain(instance.farm_id, item_id)
    return instance


def _delete_medicine_entry(instance):
    """Same tail-only re-check as Daily Entry — see _delete_daily_entry."""
    group_filter = ({"batch_id": instance.batch_id} if instance.batch_id
                     else {"farm_id": instance.farm_id, "batch_id": None})
    newer_exists = (MedicineVaccineEntry.objects.filter(**group_filter).exclude(id=instance.id)
                     .filter(Q(date__gt=instance.date) | (Q(date=instance.date) & Q(id__gt=instance.id)))
                     .exists())
    if newer_exists:
        raise ValidationError(
            "Only the most recent entry in this batch can be deleted. Delete newer entries first.")
    instance.delete()


_CR_HANDLERS.update({
    "bird_sale": {
        "api": "/bird_sale_api/",
        "label": "Bird Sale", "tab": "bird_sale_list", "model": BirdSale,
        "save": lambda data, oid: BirdSaleAPI()._save(data, oid),
        "number": lambda obj: obj.sale_no,
    },
    "bird_sale_receipt": {
        "api": "/bird_sale_receipt_api/",
        "label": "Bird Receipt", "tab": "bird_sale_receipt_list", "model": BirdSaleReceipt,
        "save": lambda data, oid: BirdSaleReceiptAPI()._save(data, oid),
        "number": lambda obj: obj.receipt_no,
    },
    "farm_location_capture": {
        "api": "",
        "label": "Farm Geo Positioning & Photos", "tab": "farm_location_capture_list",
        "model": FarmLocationCapture,
        "save": _save_farm_location_capture,
        "number": lambda obj: obj.capture_no,
    },
    "daily_entry": {
        "api": "/daily_entry_api/",
        "label": "Daily Entry", "tab": "daily_entry_list", "model": DailyEntry,
        "save": _save_daily_entry, "delete": _delete_daily_entry,
        "number": lambda obj: obj.entry_no,
    },
    # Single Batch Daily Entry is the same DailyEntry model and API, shown
    # under its own tab for a different set of users — same facade
    # relationship as Chicks Placement is to Stock Transfer (see
    # inventory/views.py's own "chicks_placement" entry).
    "daily_entry_single": {
        "api": "/daily_entry_api/",
        "label": "Single Batch Daily Entry", "tab": "daily_entry_single_list", "model": DailyEntry,
        "save": _save_daily_entry, "delete": _delete_daily_entry,
        "number": lambda obj: obj.entry_no,
    },
    "medicine_entry": {
        "api": "/medicine_entry_api/",
        "label": "Medicine/Vaccine Entry", "tab": "medicine_entry_list", "model": MedicineVaccineEntry,
        "save": _save_medicine_entry, "delete": _delete_medicine_entry,
        "number": lambda obj: obj.entry_no,
    },
})


# ---------------------------------------------------------------------------
# Recent Activity Log (Broiler > Reports)
# ---------------------------------------------------------------------------

@login_required
def activity_log(request):
    """The full register behind the dashboard's Recent Activity card.

    Server-rendered shell, client-rendered body: the filters, the pills, the
    charts and the detail panel all read one JSON payload, so a filter can
    narrow every one of them together instead of each re-asking the server
    for its own slice.
    """
    return render(request, "broiler_activity_log.html")


@login_required
def activity_log_api(request):
    """Events plus everything drawn from them: the headline figures, the type
    split, the day-by-day trend and the busiest people. Computed here rather
    than in the browser so the page and the dashboard card, which share the
    same gathering engine, also share the arithmetic on top of it."""
    from datetime import date as _date, timedelta as _timedelta

    from django.utils.dateparse import parse_date

    from broiler.services.activity_log import (CATEGORIES, activity_ago,
                                               as_datetime, gather_events)

    today = timezone.localdate()
    to_date = parse_date((request.GET.get("to_date") or "").strip()) or today
    from_date = parse_date((request.GET.get("from_date") or "").strip()) or (to_date - _timedelta(days=6))
    if from_date > to_date:
        from_date, to_date = to_date, from_date

    window = gather_events({"date": to_date, "branch": None, "line": None,
                            "supervisor": None, "farm": None},
                           request.user, window_days=(to_date - from_date).days)
    window = [e for e in window if from_date <= as_datetime(e["when"]).date() <= to_date]

    # Offered before the narrowing filters are applied, so choosing a farm
    # does not empty the list you would use to choose a different one.
    options = {
        "farms": sorted({(e["farm_id"], e["farm"]) for e in window if e["farm_id"]},
                        key=lambda p: p[1]),
        "batches": sorted({(e["batch_id"], e["batch"]) for e in window if e["batch_id"]},
                          key=lambda p: p[1]),
        "users": sorted({(e["user_id"], e["user_name"]) for e in window if e["user_id"]},
                        key=lambda p: p[1]),
    }

    def as_int(name):
        raw = (request.GET.get(name) or "").strip()
        return int(raw) if raw.isdigit() else None

    farm_id, batch_id, user_id = as_int("farm"), as_int("batch"), as_int("user")
    category = (request.GET.get("type") or "").strip()
    search = (request.GET.get("q") or "").strip().lower()

    rows = window
    if farm_id:
        rows = [e for e in rows if e["farm_id"] == farm_id]
    if batch_id:
        rows = [e for e in rows if e["batch_id"] == batch_id]
    if user_id:
        rows = [e for e in rows if e["user_id"] == user_id]
    if category and category != "all":
        rows = [e for e in rows if e["category"] == category]
    if search:
        def matches(e):
            haystack = " ".join(str(e.get(k) or "") for k in
                                ("title", "subtitle", "farm", "batch", "metric",
                                 "metric_sub", "user_name"))
            return search in haystack.lower()
        rows = [e for e in rows if matches(e)]

    # Counts for the pills come from everything the other filters allow, not
    # from the current type — otherwise picking one pill zeroes the rest.
    pill_source = rows if not category or category == "all" else [
        e for e in window
        if (not farm_id or e["farm_id"] == farm_id)
        and (not batch_id or e["batch_id"] == batch_id)
        and (not user_id or e["user_id"] == user_id)
    ]
    counts = {"all": len(pill_source)}
    for key, _label, _colour in CATEGORIES:
        counts[key] = sum(1 for e in pill_source if e["category"] == key)

    on_day = lambda day: [e for e in rows if as_datetime(e["when"]).date() == day]
    today_rows, yesterday_rows = on_day(today), on_day(today - _timedelta(days=1))

    def delta(now_count, before_count):
        if not before_count:
            return None
        return round((now_count - before_count) / before_count * 100)

    stats = {
        "total": len(rows),
        "total_delta": delta(len(today_rows), len(yesterday_rows)),
        "farms": len({e["farm_id"] for e in rows if e["farm_id"]}),
        "farms_delta_abs": (len({e["farm_id"] for e in today_rows if e["farm_id"]})
                            - len({e["farm_id"] for e in yesterday_rows if e["farm_id"]})),
        "users": len({e["user_id"] for e in rows if e["user_id"]}),
        "users_delta_abs": (len({e["user_id"] for e in today_rows if e["user_id"]})
                            - len({e["user_id"] for e in yesterday_rows if e["user_id"]})),
        # The mockup asked for an average response time. Nothing in this
        # database records when anything was responded to, so this reports
        # what is actually known instead: how many of these want looking at.
        "attention": sum(1 for e in rows if e["tone"] in ("warn", "bad")),
    }

    total = len(rows) or 1
    distribution = [
        {"key": key, "label": label, "colour": colour,
         "count": sum(1 for e in rows if e["category"] == key),
         "pct": round(sum(1 for e in rows if e["category"] == key) / total * 100, 1)}
        for key, label, colour in CATEGORIES
    ]
    distribution = [d for d in distribution if d["count"]]

    # A bar per day while the range is short enough to draw one; past that the
    # whole range is bucketed into even blocks rather than the tail of it
    # being drawn and passed off as the period — a quarter's chart that
    # silently showed only its last month was the bug this replaces.
    span_days = (to_date - from_date).days + 1
    if span_days <= 31:
        bucket_days = 1
        buckets = [(to_date - _timedelta(days=i), to_date - _timedelta(days=i))
                   for i in range(span_days - 1, -1, -1)]
        title = f"Activity Trend · last {span_days} days" if span_days > 1 else "Activity Trend · today"
    else:
        bucket_days = -(-span_days // 15)          # ceil: at most 15 blocks
        buckets = []
        start = from_date
        while start <= to_date:
            end = min(start + _timedelta(days=bucket_days - 1), to_date)
            buckets.append((start, end))
            start = end + _timedelta(days=1)
        title = f"Activity Trend · {bucket_days}-day blocks"

    def bucket_label(start, end):
        return start.strftime("%d %b") if start == end else f"{start.strftime('%d %b')}–{end.strftime('%d %b')}"

    trend = {
        "title": title,
        "days": [bucket_label(s, e) for s, e in buckets],
        "series": [
            {"key": key, "label": label, "colour": colour,
             "values": [sum(1 for ev in rows
                            if ev["category"] == key
                            and s <= as_datetime(ev["when"]).date() <= e)
                        for s, e in buckets]}
            for key, label, colour in CATEGORIES
        ],
    }
    trend["series"] = [s for s in trend["series"] if any(s["values"])]

    tally = {}
    for e in rows:
        if not e["user_id"]:
            continue
        entry = tally.setdefault(e["user_id"], {"name": e["user_name"],
                                                "initials": e["user_initials"], "count": 0})
        entry["count"] += 1
    top = sorted(tally.values(), key=lambda r: -r["count"])[:5]
    busiest = top[0]["count"] if top else 1
    leaderboard = [{**r, "pct": round(r["count"] / busiest * 100)} for r in top]

    # Every figure above is computed over the whole result; only the table's
    # own rows are capped. At roughly half a kilobyte each an unbounded range
    # would otherwise ship megabytes to draw ten visible rows — and a capped
    # table with honest charts beats a complete table nobody can load. The
    # client says so when this bites.
    ROW_CAP = 1000
    truncated = max(0, len(rows) - ROW_CAP)
    rows = rows[:ROW_CAP]

    payload = []
    for e in rows:
        when = as_datetime(e["when"])
        payload.append({k: v for k, v in e.items() if k != "when"} | {
            "when": when.isoformat(),
            "date_time": timezone.localtime(when).strftime("%d-%m-%Y %I:%M %p"),
            "time_ago": activity_ago(when),
        })

    return JsonResponse({
        "events": payload, "truncated": truncated,
        "stats": stats, "distribution": distribution,
        "trend": trend, "leaderboard": leaderboard, "counts": counts,
        "options": {k: [{"id": i, "label": lbl} for i, lbl in v]
                    for k, v in options.items()},
        "categories": [{"key": k, "label": lbl, "colour": c} for k, lbl, c in CATEGORIES],
        "from_date": from_date.isoformat(), "to_date": to_date.isoformat(),
    })
