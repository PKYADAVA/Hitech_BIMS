from Hitech_BIMS.entry_dates import reject_future_date, date_from_query
from decimal import Decimal, InvalidOperation

from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.db.models import F, Q
from django.db.models.deletion import ProtectedError
from django.http import Http404, JsonResponse
from django.shortcuts import get_object_or_404, render

# Data scoping: user-facing option lists are narrowed to the branches,
# farms and warehouses the signed-in user is scoped to.
from user.services.scoping import (allowed_ids, branches_for, farm_ids_for,
                                   farms_for, scope_any, scope_or_null, supervisors_for,
                                   warehouses_for)
from user.services.record_reach import records_in_reach


def _scope_transfer(user, qs):
    """A transfer is visible when either end is in the user's scope.

    Requiring both would hide a movement out of their own warehouse to
    somewhere else — the movement they most need to see, and hiding it makes
    their own store's ledger wrong rather than restricted.
    """
    return scope_any(user, qs,
                     sectors=("from_warehouse_id", "to_warehouse_id"),
                     farms=("from_farm_id", "to_farm_id"))


def _scope_adjustment(user, qs):
    """An adjustment sits at one location, recorded as either a warehouse or a
    farm — so still an either/or, over one pair of columns."""
    return scope_any(user, qs, sectors="warehouse_id", farms="farm_id")


def _scope_by_items(user, qs):
    """Issues and receives keep their location on the lines, not the header."""
    return scope_any(user, qs, sectors="items__warehouse_id",
                     farms="items__farm_id")
from django.utils import timezone
from django.utils.decorators import method_decorator
from django.views import View
from django.contrib.auth.decorators import login_required
from django.views.decorators.clickjacking import xframe_options_sameorigin
from .item_families import filter_by_item_family
from .models import (
    ItemCategory, Item, ItemPriceList, Mapping, Sector, UnitOfMeasurement, Warehouse, StockTransfer, MedicineTransfer,
    MedicineTransferItem, InventoryAdjustment, InventoryAdjustmentItem, StockIssue, StockIssueItem, StockReceive,
    StockReceiveItem, warehouse_item_stock, ChargeType, TransferChargeHeader, TransferChargeLine,
    TransferChargeAllocation, TransferChargeAttachment,
    StockTransferAttachment, MedicineTransferAttachment, InventoryAdjustmentAttachment,
    StockIssueAttachment, StockReceiveAttachment,
)
from inventory.services import transfer_charges as tc_service
from hatchery_master.models import Hatchery
from broiler.services.open_batches import (batch_choices, entry_farms,
                                           farm_ids_with_open_batch)
from broiler.models import Branch, BroilerFarm, BroilerBatch
from account.models import BankCashMaster, ChartOfAccount, OrganizationCentre
import json


def _flag(value, default=True):
    """A JSON or form value read as a yes/no, with a default for missing."""
    if value is None:
        return default
    return str(value).strip().lower() not in ("false", "0", "no", "off", "")


def _uom_label(uom):
    """Display text for a UnitOfMeasurement FK (symbol if set, else name)."""
    if not uom:
        return ""
    return uom.symbol or uom.name


# Create your views here.
@login_required
def items(request):
    categories  = ItemCategory.objects.all()
    warehouses = Warehouse.objects.all()
    uoms = UnitOfMeasurement.objects.order_by('name')
    return render(request, 'item.html', {
        'categories': categories, 'warehouses': warehouses, 'uoms': uoms,
        'source_choices': Item.SOURCE_CHOICES,
        'item_account_choices': Item.ITEM_AC_CHOICES,
    })


@login_required
def item_category(request):
    return render(request, 'item_category.html')

@login_required
def item_price_list(request):
    from user.access import user_can

    items = Item.objects.active().order_by('item_code')
    return render(request, 'item_price_list.html', {
        'can_toggle_items': user_can(request.user, 'items', 'edit'),
        'items_json': [{'id': i.id, 'label': f"{i.item_code} - {i.description}"} for i in items],
        'categories': ItemCategory.objects.order_by('name'),
    })

@login_required
def warehouse(request):
    from account.models import CompanyProfile
    return render(request, 'sector_offices.html', {
        'sectors': Sector.objects.order_by('name'),
        'companies': CompanyProfile.objects.order_by('-is_default', 'name'),
    })

@login_required
def sector(request):
    return render(request, 'sector.html')

@login_required
def unit_of_measurement(request):
    return render(request, 'unit_of_measurement.html')



@method_decorator(login_required, name="dispatch")
class CategoryAPI(View):

    def get(self, request, id=None):
        if id:
            try:
                category = ItemCategory.objects.get(id=id)
                return JsonResponse({"id": category.id, "code": category.code, "name": category.name})
            except ItemCategory.DoesNotExist:
                raise Http404("Category not found")
        else:
            categories = list(ItemCategory.objects.order_by("name").values("id", "code", "name"))
            return JsonResponse(categories, safe=False)

    def post(self, request):
        try:
            data = json.loads(request.body)  # Expect JSON payload
        except json.JSONDecodeError as e:
            return JsonResponse({"error": "Invalid JSON"}, status=400)

        if not data.get("name"):
            return JsonResponse({"error": "Name is required"}, status=400)

        ItemCategory.objects.create(name=data["name"])
        return JsonResponse({"message": "Category created"}, status=201)

    def put(self, request, id):
        try:
            category = ItemCategory.objects.get(id=id)
        except ItemCategory.DoesNotExist:
            raise Http404("Category not found")

        try:
            data = json.loads(request.body)  # Expect JSON payload
        except json.JSONDecodeError:
            return JsonResponse({"error": "Invalid JSON"}, status=400)

        if "name" in data:
            category.name = data["name"]
            category.save()
            return JsonResponse({"message": "Category updated"})

        return JsonResponse({"error": "No updates provided"}, status=400)

    def delete(self, request, id):
        try:
            category = ItemCategory.objects.get(id=id)
        except ItemCategory.DoesNotExist:
            raise Http404("Category not found")

        category.delete()
        return JsonResponse({"message": "Category deleted"})


@method_decorator(login_required, name="dispatch")
class ItemAPI(View):

    @staticmethod
    def _resolve_warehouses(raw_ids):
        """(warehouses, error) for a list of warehouse ids — "All" is just
        every Warehouse id being present in that list, no special sentinel."""
        # Drop the "All" UI sentinel and coerce to ints; "All" is expanded to
        # every real warehouse id client-side, so only real ids should arrive.
        ids = []
        for raw in (raw_ids or []):
            if raw in ("__all__", "", None):
                continue
            try:
                ids.append(int(raw))
            except (TypeError, ValueError):
                return None, "Invalid warehouse ID"
        warehouses = list(Warehouse.objects.filter(id__in=ids))
        if len(warehouses) != len(set(ids)):
            return None, "Invalid warehouse ID"
        # Warehouse is optional (model field is blank=True) — an item may have
        # none assigned, so an empty selection is valid.
        return warehouses, None

    def get(self, request, id=None):
        if id:
            try:
                item = Item.objects.get(id=id)
                from inventory.services.item_summary import stock_on_hand_by_item
                from inventory.services.price_list import current_prices

                price_now = current_prices([item.id]).get(item.id) or {}
                on_hand = stock_on_hand_by_item(item_id=item.id).get(item.id, Decimal("0"))
                return JsonResponse({
                    "id": item.id,
                    "item_code": item.item_code,
                    "description": item.description,
                    "category": item.category.id,
                    "warehouse": list(item.warehouse.values_list("id", flat=True)),
                    "valuation_method": item.valuation_method,
                    "standard_cost_per_unit": str(item.standard_cost_per_unit),
                    "storage_uom": item.storage_uom_id,
                    "consumption_uom": item.consumption_uom_id,
                    "usage": item.usage,
                    "source": item.source,
                    "type": item.type,
                    "item_account": item.item_account,
                    "lot_serial_control": item.lot_serial_control,
                    "kg_per_bag": str(item.kg_per_bag) if item.kg_per_bag else None,
                    "hsn_code": item.hsn_code,
                    "is_active": item.is_active,
                    "category_name": item.category.name,
                    "storage_uom_label": _uom_label(item.storage_uom),
                    "consumption_uom_label": _uom_label(item.consumption_uom),
                    "warehouse_names": list(item.warehouse.order_by("name").values_list("name", flat=True)),
                    "updated_at": item.updated_at.isoformat() if item.updated_at else None,
                    "current_price": price_now.get("price"),
                    "price_date": price_now.get("date"),
                    "stock_on_hand": str(on_hand.quantize(Decimal("0.01"))),
                })
            except Item.DoesNotExist:
                raise Http404("Item not found")
        else:
            items = []
            total_warehouses = Warehouse.objects.count()
            from inventory.services.item_summary import stock_on_hand_by_item
            from inventory.services.price_list import current_prices

            prices = current_prices(Item.objects.values_list("id", flat=True))
            stock = stock_on_hand_by_item()
            for item in (Item.objects.select_related("category", "storage_uom", "consumption_uom")
                         .prefetch_related("warehouse")):
                item_warehouses = list(item.warehouse.all())
                # Show "All" when every warehouse is assigned, else list the names.
                warehouse_name = ("All" if total_warehouses and len(item_warehouses) == total_warehouses
                                  else ", ".join(w.name for w in item_warehouses))
                items.append({
                    "id": item.id, "item_code": item.item_code, "description": item.description,
                    "category": item.category_id,
                    "category__name": item.category.name,
                    "warehouse__name": warehouse_name,
                    "warehouse_ids": [w.id for w in item_warehouses],
                    "valuation_method": item.valuation_method,
                    "standard_cost_per_unit": str(item.standard_cost_per_unit),
                    "storage_uom": item.storage_uom_id,
                    "storage_uom__name": item.storage_uom.name if item.storage_uom_id else "",
                    "storage_uom__symbol": item.storage_uom.symbol if item.storage_uom_id else "",
                    "consumption_uom": item.consumption_uom_id,
                    "consumption_uom__name": item.consumption_uom.name if item.consumption_uom_id else "",
                    "consumption_uom__symbol": item.consumption_uom.symbol if item.consumption_uom_id else "",
                    "usage": item.usage, "source": item.source, "type": item.type,
                    "item_account": item.item_account, "lot_serial_control": item.lot_serial_control,
                    "kg_per_bag": str(item.kg_per_bag) if item.kg_per_bag else None,
                    "hsn_code": item.hsn_code,
                    "is_active": item.is_active,
                    "warehouse_names": [w.name for w in item_warehouses],
                    "current_price": (prices.get(item.id) or {}).get("price"),
                    "price_date": (prices.get(item.id) or {}).get("date"),
                    "stock_on_hand": str(stock.get(item.id, Decimal("0")).quantize(Decimal("0.01"))),
                    "updated_at": item.updated_at.isoformat() if item.updated_at else None,
                })
            return JsonResponse(items, safe=False)

    def post(self, request):
        try:
            data = json.loads(request.body)  # Expect JSON payload
        except json.JSONDecodeError:
            return JsonResponse({"error": "Invalid JSON"}, status=400)

        # Named per field, so the form can show the message under the field
        # rather than a missing key failing the whole request.
        required = (("description", "Enter a description."), ("category", "Choose a category."),
                    ("valuation_method", "Choose a valuation method."),
                    ("standard_cost_per_unit", "Enter the standard cost."),
                    ("usage", "Choose the usage."))
        for field, message in required:
            if data.get(field) is None or str(data.get(field)).strip() == "":
                return JsonResponse({"error": message, "field": field}, status=400)

        try:
            category = ItemCategory.objects.get(id=data["category"])
        except (ItemCategory.DoesNotExist, ValueError, TypeError):
            return JsonResponse({"error": "Invalid category ID", "field": "category"}, status=400)

        warehouses, error = self._resolve_warehouses(data.get("warehouse"))
        if error:
            return JsonResponse({"error": error}, status=400)

        item = Item.objects.create(
            description=data["description"],
            category=category,
            valuation_method=data["valuation_method"],
            standard_cost_per_unit=data["standard_cost_per_unit"],
            usage=data["usage"],
            storage_uom_id=data.get("storage_uom") or None,
            consumption_uom_id=data.get("consumption_uom") or None,
            hsn_code=data.get("hsn_code") or None,
            # Create accepted everything except this, so a bag weight typed on
            # the Add form was dropped and only stuck if the item was edited
            # afterwards — which silently zeroed the bag-denominated reports.
            kg_per_bag=data.get("kg_per_bag") or None,
            source=data.get("source") or "",
            item_account=data.get("item_account") or "",
            is_active=_flag(data.get("is_active"), default=True),
        )
        item.warehouse.set(warehouses)
        return JsonResponse({"message": "Item created", "id": item.id,
                             "item_code": item.item_code}, status=201)

    def put(self, request, id):
        try:
            item = Item.objects.get(id=id)
        except Item.DoesNotExist:
            raise Http404("Item not found")

        try:
            data = json.loads(request.body)  # Expect JSON payload
        except json.JSONDecodeError:
            return JsonResponse({"error": "Invalid JSON"}, status=400)

        for field in [
            "description", "valuation_method", "standard_cost_per_unit",
            "usage", "source", "type", "item_account", "lot_serial_control",
            "kg_per_bag", "hsn_code"
        ]:
            if field in data:
                setattr(item, field, data[field])

        if "is_active" in data:
            item.is_active = _flag(data["is_active"], default=item.is_active)
        if "storage_uom" in data:
            item.storage_uom_id = data["storage_uom"] or None
        if "consumption_uom" in data:
            item.consumption_uom_id = data["consumption_uom"] or None

        if "category" in data:
            try:
                item.category = ItemCategory.objects.get(id=data["category"])
            except (ItemCategory.DoesNotExist, ValueError, TypeError):
                return JsonResponse({"error": "Invalid category ID"}, status=400)

        warehouses = None
        if "warehouse" in data:
            warehouses, error = self._resolve_warehouses(data["warehouse"])
            if error:
                return JsonResponse({"error": error}, status=400)

        item.save()
        if warehouses is not None:
            item.warehouse.set(warehouses)
        return JsonResponse({"message": "Item updated"})

    def delete(self, request, id):
        try:
            item = Item.objects.get(id=id)
        except Item.DoesNotExist:
            raise Http404("Item not found")

        try:
            item.delete()
        except ProtectedError as e:
            related = sorted({str(obj._meta.verbose_name) for obj in list(e.protected_objects)[:50]})
            names = ", ".join(related) if related else "other records"
            return JsonResponse(
                {"error": f"Cannot delete: this item is used in {names}."},
                status=400,
            )
        return JsonResponse({"message": "Item deleted"})


@method_decorator(login_required, name="dispatch")
class WarehouseAPI(View):

    @staticmethod
    def _to_dict(warehouse):
        return {
            "id": warehouse.id, "code": warehouse.code, "name": warehouse.name,
            "sector": warehouse.sector_id,
            "sector_name": warehouse.sector.name if warehouse.sector_id else "",
            "address": warehouse.address, "location": warehouse.location,
            "company": warehouse.company_id,
            "company_name": warehouse.company.name if warehouse.company_id else "",
        }

    def get(self, request, id=None):
        if id:
            try:
                warehouse = Warehouse.objects.select_related("sector", "company").get(id=id)
                return JsonResponse(self._to_dict(warehouse))
            except Warehouse.DoesNotExist:
                raise Http404("Warehouse not found")
        else:
            warehouses = [self._to_dict(w) for w in warehouses_for(
                request.user, Warehouse.objects.select_related("sector", "company").all())]
            return JsonResponse(warehouses, safe=False)

    def post(self, request):
        try:
            data = json.loads(request.body)  # Expect JSON payload
        except json.JSONDecodeError as e:
            return JsonResponse({"error": "Invalid JSON"}, status=400)

        if not data.get("name"):
            return JsonResponse({"error": "Sector Description is required"}, status=400)
        if not data.get("sector"):
            return JsonResponse({"error": "Sector Type is required"}, status=400)
        if not data.get("address"):
            return JsonResponse({"error": "Address is required"}, status=400)
        if not data.get("location"):
            return JsonResponse({"error": "Location is required"}, status=400)

        Warehouse.objects.create(
            name=data["name"], sector_id=data["sector"],
            address=data["address"], location=data["location"],
            company_id=data.get("company") or None,
        )
        return JsonResponse({"message": "Office created"}, status=201)

    def put(self, request, id):
        try:
            warehouse = Warehouse.objects.get(id=id)
        except Warehouse.DoesNotExist:
            raise Http404("Warehouse not found")

        try:
            data = json.loads(request.body)  # Expect JSON payload
        except json.JSONDecodeError:
            return JsonResponse({"error": "Invalid JSON"}, status=400)

        if "name" in data:
            warehouse.name = data["name"]
        if "sector" in data:
            warehouse.sector_id = data["sector"] or None
        if "address" in data:
            warehouse.address = data["address"]
        if "location" in data:
            warehouse.location = data["location"]
        if "company" in data:
            warehouse.company_id = data.get("company") or None
        warehouse.save()
        return JsonResponse({"message": "Office updated"})

    def delete(self, request, id):
        try:
            warehouse = Warehouse.objects.get(id=id)
        except Warehouse.DoesNotExist:
            raise Http404("Warehouse not found")

        warehouse.delete()
        return JsonResponse({"message": "Warehouse deleted"})


@method_decorator(login_required, name="dispatch")
class SectorAPI(View):

    def get(self, request, id=None):
        if id:
            try:
                sector = Sector.objects.get(id=id)
                return JsonResponse({"id": sector.id, "code": sector.code, "name": sector.name})
            except Sector.DoesNotExist:
                raise Http404("Sector not found")
        else:
            sectors = list(Sector.objects.values("id", "code", "name"))
            return JsonResponse(sectors, safe=False)

    def post(self, request):
        try:
            data = json.loads(request.body)
        except json.JSONDecodeError:
            return JsonResponse({"error": "Invalid JSON"}, status=400)

        if not data.get("name"):
            return JsonResponse({"error": "Name is required"}, status=400)

        Sector.objects.create(name=data["name"])
        return JsonResponse({"message": "Sector created"}, status=201)

    def put(self, request, id):
        try:
            sector = Sector.objects.get(id=id)
        except Sector.DoesNotExist:
            raise Http404("Sector not found")

        try:
            data = json.loads(request.body)
        except json.JSONDecodeError:
            return JsonResponse({"error": "Invalid JSON"}, status=400)

        if "name" in data:
            sector.name = data["name"]
        sector.save()
        return JsonResponse({"message": "Sector updated"})

    def delete(self, request, id):
        try:
            sector = Sector.objects.get(id=id)
        except Sector.DoesNotExist:
            raise Http404("Sector not found")

        sector.delete()
        return JsonResponse({"message": "Sector deleted"})


@method_decorator(login_required, name="dispatch")
class UnitOfMeasurementAPI(View):

    def get(self, request, id=None):
        if id:
            try:
                uom = UnitOfMeasurement.objects.get(id=id)
                return JsonResponse({"id": uom.id, "name": uom.name, "symbol": uom.symbol})
            except UnitOfMeasurement.DoesNotExist:
                raise Http404("Unit of Measurement not found")
        else:
            uoms = list(UnitOfMeasurement.objects.order_by("name").values("id", "name", "symbol"))
            return JsonResponse(uoms, safe=False)

    def post(self, request):
        try:
            data = json.loads(request.body)
        except json.JSONDecodeError:
            return JsonResponse({"error": "Invalid JSON"}, status=400)

        if not data.get("name"):
            return JsonResponse({"error": "Name is required"}, status=400)

        UnitOfMeasurement.objects.create(name=data["name"], symbol=data.get("symbol", ""))
        return JsonResponse({"message": "Unit of Measurement created"}, status=201)

    def put(self, request, id):
        try:
            uom = UnitOfMeasurement.objects.get(id=id)
        except UnitOfMeasurement.DoesNotExist:
            raise Http404("Unit of Measurement not found")

        try:
            data = json.loads(request.body)
        except json.JSONDecodeError:
            return JsonResponse({"error": "Invalid JSON"}, status=400)

        if "name" in data:
            uom.name = data["name"]
        if "symbol" in data:
            uom.symbol = data["symbol"]
        uom.save()
        return JsonResponse({"message": "Unit of Measurement updated"})

    def delete(self, request, id):
        try:
            uom = UnitOfMeasurement.objects.get(id=id)
        except UnitOfMeasurement.DoesNotExist:
            raise Http404("Unit of Measurement not found")

        uom.delete()
        return JsonResponse({"message": "Unit of Measurement deleted"})


@method_decorator(login_required, name="dispatch")
class ItemPriceListAPI(View):

    @staticmethod
    def _to_dict(entry):
        return {
            "id": entry.id, "item": entry.item_id,
            "item_label": f"{entry.item.item_code} - {entry.item.description}",
            "price": str(entry.price), "effective_date": entry.effective_date.isoformat(),
        }

    def get(self, request, id=None):
        if id:
            try:
                entry = ItemPriceList.objects.select_related("item").get(id=id)
                return JsonResponse(self._to_dict(entry))
            except ItemPriceList.DoesNotExist:
                raise Http404("Price list entry not found")
        else:
            entries = ItemPriceList.objects.select_related("item").all()
            return JsonResponse([self._to_dict(e) for e in entries], safe=False)

    def post(self, request):
        """Create price entries. Accepts the bulk shape — one shared
        effective_date plus a `rows` list of item/price pairs — or the single
        entry shape (item/price/effective_date at the top level). Either way
        the whole payload is saved or none of it is."""
        try:
            data = json.loads(request.body)
        except json.JSONDecodeError:
            return JsonResponse({"error": "Invalid JSON"}, status=400)

        rows = data.get("rows")
        if rows is None:
            rows = [{"item": data.get("item"), "price": data.get("price")}]
        if not isinstance(rows, list) or not rows:
            return JsonResponse({"error": "At least one price row is required"}, status=400)

        effective_date = data.get("effective_date") or timezone.now().date()

        item_ids = []
        for index, row in enumerate(rows, start=1):
            row = row or {}
            if not row.get("item"):
                return JsonResponse({"error": f"Row {index}: item is required"}, status=400)
            if not row.get("price"):
                return JsonResponse({"error": f"Row {index}: rate is required"}, status=400)
            item_ids.append(str(row["item"]))

        duplicates = {i for i in item_ids if item_ids.count(i) > 1}
        if duplicates:
            return JsonResponse({"error": "The same item appears on more than one row"}, status=400)

        items_by_id = {str(i.id): i for i in Item.objects.filter(id__in=item_ids)}
        missing = [i for i in item_ids if i not in items_by_id]
        if missing:
            return JsonResponse({"error": "Invalid item ID"}, status=400)

        entries = []
        for index, row in enumerate(rows, start=1):
            try:
                price = Decimal(str(row["price"]))
            except (InvalidOperation, TypeError):
                return JsonResponse({"error": f"Row {index}: rate is not a valid number"}, status=400)
            entries.append(ItemPriceList(
                item=items_by_id[str(row["item"])], price=price, effective_date=effective_date,
            ))

        clashing = list(
            ItemPriceList.objects.filter(effective_date=effective_date, item_id__in=item_ids)
            .values_list("item__description", flat=True)
        )
        if clashing:
            return JsonResponse(
                {"error": f"Already priced on that date: {', '.join(clashing)}"}, status=400)

        try:
            with transaction.atomic():
                for entry in entries:
                    entry.save()
                created = entries
        except IntegrityError:
            return JsonResponse({"error": "This item already has a price entry for that date"}, status=400)
        return JsonResponse({
            "message": f"{len(created)} price list {'entry' if len(created) == 1 else 'entries'} created",
            "ids": [e.id for e in created],
        }, status=201)

    def put(self, request, id):
        try:
            entry = ItemPriceList.objects.get(id=id)
        except ItemPriceList.DoesNotExist:
            raise Http404("Price list entry not found")

        try:
            data = json.loads(request.body)
        except json.JSONDecodeError:
            return JsonResponse({"error": "Invalid JSON"}, status=400)

        if "item" in data:
            try:
                entry.item = Item.objects.get(id=data["item"])
            except Item.DoesNotExist:
                return JsonResponse({"error": "Invalid item ID"}, status=400)
        if "price" in data:
            entry.price = data["price"]
        if "effective_date" in data:
            entry.effective_date = data["effective_date"]

        try:
            entry.save()
        except IntegrityError:
            return JsonResponse({"error": "This item already has a price entry for that date"}, status=400)
        return JsonResponse({"message": "Price list entry updated"})

    def delete(self, request, id):
        try:
            entry = ItemPriceList.objects.get(id=id)
        except ItemPriceList.DoesNotExist:
            raise Http404("Price list entry not found")

        entry.delete()
        return JsonResponse({"message": "Price list entry deleted"})


# --- Item Price List: current prices, history, bulk revision, upload ---------


def _price_list_json(request):
    try:
        return json.loads(request.body or b"{}"), None
    except json.JSONDecodeError:
        return None, JsonResponse({"error": "Invalid JSON"}, status=400)


@login_required
def item_price_list_overview(request):
    """Every item once, with the price in force today: the page's main table.

    Asked by DataTables (a draw parameter) it answers one page at a time;
    with ids=1 it lists every matching item id; otherwise the whole list."""
    from inventory.services.price_list import last_price_change, price_overview
    from inventory.services.price_list import matching_item_ids, price_overview_page

    params = request.GET
    below_cost = params.get("below_cost") == "1"
    if "draw" in params:
        try:
            start = int(params.get("start") or 0)
            length = int(params.get("length") or 25)
            draw = int(params.get("draw") or 0)
        except ValueError:
            start, length, draw = 0, 25, 0
        if length == 0 or length > 1000:
            length = 1000
        column = params.get("order[0][column]")
        result = price_overview_page(
            category=params.get("category"), status=params.get("status"),
            search=params.get("search[value]"), below_cost=below_cost,
            start=start, length=length,
            order_by=params.get(f"columns[{column}][data]") if column else "item_code",
            descending=params.get("order[0][dir]") == "desc")
        last = last_price_change()
        return JsonResponse({
            "draw": draw,
            "recordsTotal": result["records_total"],
            "recordsFiltered": result["records_filtered"],
            "data": result["rows"],
            "counts": result["counts"],
            "last_updated": last.strftime("%d %b %Y %I:%M %p") if last else None,
        })
    if params.get("ids") == "1":
        return JsonResponse({"ids": matching_item_ids(
            category=params.get("category"), status=params.get("status"),
            search=params.get("search"), below_cost=below_cost)})

    rows = price_overview(category=request.GET.get("category"),
                          search=request.GET.get("search"))
    counts = {"active": 0, "upcoming": 0, "not_priced": 0, "inactive": 0, "all": len(rows)}
    for row in rows:
        counts[row["status"]] += 1
    status = (request.GET.get("status") or "").strip()
    if status and status != "all":
        rows = [row for row in rows if row["status"] == status]
    last = last_price_change()
    return JsonResponse({
        "today": timezone.localdate().isoformat(),
        "rows": rows,
        "counts": counts,
        "last_updated": last.strftime("%d %b %Y %I:%M %p") if last else None,
    })


@login_required
def item_price_list_items(request):
    """The active items, for the Add Prices dropdown."""
    from inventory.services.price_list import active_item_options

    return JsonResponse({"items": active_item_options()})


@login_required
def item_price_list_history(request, item_id):
    from inventory.services.price_list import item_price_history

    item = get_object_or_404(
        Item.objects.select_related("category", "storage_uom", "consumption_uom"), id=item_id)
    return JsonResponse(item_price_history(item))


@login_required
def item_price_list_audit(request):
    from inventory.services.price_list import audit_filter_options, audit_rows

    filters = {key: (request.GET.get(key) or "").strip()
               for key in ("date_from", "date_to", "action", "source", "user")}
    # The latest 500 on opening; up to 2,000 once narrowed by a filter.
    limit = 2000 if any(filters.values()) else 500
    rows = audit_rows(item_id=request.GET.get("item"), limit=limit, **filters)
    return JsonResponse({"rows": rows, "limited": len(rows) >= limit,
                         "options": audit_filter_options()})


@login_required
def item_price_list_usage(request, id):
    """How many saved transfers are dated inside one price's span."""
    from inventory.services.price_list import price_usage

    return JsonResponse(price_usage(get_object_or_404(ItemPriceList, id=id)))


@login_required
def item_price_list_revise_preview(request):
    """What a bulk revision would set, item by item. Saves nothing."""
    from inventory.services.price_list import PriceRowError, revise_preview

    if request.method != "POST":
        return JsonResponse({"error": "POST required"}, status=405)
    data, error = _price_list_json(request)
    if error:
        return error
    try:
        return JsonResponse(revise_preview(data.get("items"), data.get("mode"),
                                           data.get("value"), data.get("effective_date")))
    except PriceRowError as exc:
        return JsonResponse({"error": str(exc)}, status=400)


@login_required
def item_price_list_upload_preview(request):
    """What an uploaded price file would set, row by row. Saves nothing."""
    from inventory.services.price_list import PriceRowError, parse_price_upload

    if request.method != "POST":
        return JsonResponse({"error": "POST required"}, status=405)
    upload = request.FILES.get("file")
    if not upload:
        return JsonResponse({"error": "Choose a file to upload."}, status=400)
    try:
        return JsonResponse(parse_price_upload(upload, default_date=request.POST.get("effective_date")))
    except PriceRowError as exc:
        return JsonResponse({"error": str(exc)}, status=400)


@login_required
def item_price_list_apply(request):
    """Save the rows of a previewed bulk revision or upload, all or none.

    Adding a dated price needs Add on the Item Price List (this url's own
    right); changing a price already set for that date also needs Edit."""
    from inventory.price_audit import SOURCE_BULK, SOURCE_UPLOAD
    from inventory.services.price_list import PriceRowError, apply_price_rows
    from user.access import user_can

    if request.method != "POST":
        return JsonResponse({"error": "POST required"}, status=405)
    data, error = _price_list_json(request)
    if error:
        return error
    source = SOURCE_UPLOAD if data.get("source") == "upload" else SOURCE_BULK
    try:
        result = apply_price_rows(
            data.get("rows"), source=source, note=str(data.get("note") or ""),
            can_replace=user_can(request.user, "item_price_list", "edit"))
    except PriceRowError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    saved = result["created"] + result["updated"]
    message = f"{saved} price{'' if saved == 1 else 's'} saved"
    if result["updated"]:
        message += f" ({result['updated']} replaced a price already set for that date)"
    return JsonResponse({"message": message, **result}, status=201)


@login_required
def item_price_list_template(request):
    """Every item with its current price and an empty New Price column, to
    fill in and upload."""
    from django.http import HttpResponse

    from inventory.services.price_list import price_template_workbook

    response = HttpResponse(
        price_template_workbook(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response["Content-Disposition"] = 'attachment; filename="item_price_list_template.xlsx"'
    return response


@login_required
def toggle_item_active(request, id):
    """Make an item Active or Inactive. Inactive items drop out of the item
    pickers on new entries; nothing already recorded against one changes."""
    if request.method != "POST":
        return JsonResponse({"error": "POST required"}, status=405)
    item = get_object_or_404(Item, id=id)
    item.is_active = not item.is_active
    item.save(update_fields=["is_active", "updated_at"])
    state = "Active" if item.is_active else "Inactive"
    return JsonResponse({"message": f"{item.item_code} is now {state}", "is_active": item.is_active})


@login_required
def items_bulk_status(request):
    """Make the ticked items Active or Inactive together."""
    if request.method != "POST":
        return JsonResponse({"error": "POST required"}, status=405)
    try:
        data = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)
    ids = [int(i) for i in (data.get("ids") or []) if str(i).isdigit()]
    if not ids:
        return JsonResponse({"error": "Tick at least one item."}, status=400)
    active = bool(data.get("active"))
    changed = Item.objects.filter(id__in=ids).update(is_active=active, updated_at=timezone.now())
    state = "Active" if active else "Inactive"
    return JsonResponse({"message": f"{changed} item{'' if changed == 1 else 's'} made {state}",
                         "changed": changed})


@login_required
def items_import_preview(request):
    """What an uploaded item sheet would create, row by row. Saves nothing."""
    from inventory.services.item_import import ItemImportError, parse_item_upload

    if request.method != "POST":
        return JsonResponse({"error": "POST required"}, status=405)
    upload = request.FILES.get("file")
    if not upload:
        return JsonResponse({"error": "Choose a file to upload."}, status=400)
    try:
        return JsonResponse(parse_item_upload(upload))
    except ItemImportError as exc:
        return JsonResponse({"error": str(exc)}, status=400)


@login_required
def items_import_apply(request):
    """Create the items of a previewed sheet, all of them or none."""
    from inventory.services.item_import import ItemImportError, import_items

    if request.method != "POST":
        return JsonResponse({"error": "POST required"}, status=405)
    try:
        data = json.loads(request.body or b"{}")
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)
    try:
        created = import_items(data.get("rows"))
    except ItemImportError as exc:
        return JsonResponse({"error": str(exc)}, status=400)
    n = len(created)
    return JsonResponse({"message": f"{n} item{'' if n == 1 else 's'} imported",
                         "created": n, "codes": [item.item_code for item in created]}, status=201)


@login_required
def items_import_template(request):
    """The item sheet to fill in, with the accepted names on a second sheet."""
    from django.http import HttpResponse

    from inventory.services.item_import import item_template_workbook

    response = HttpResponse(
        item_template_workbook(),
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response["Content-Disposition"] = 'attachment; filename="item_import_template.xlsx"'
    return response


@login_required
def warehouse_mapping(request):
    return render(request, "warehouse_mapping.html")


# Registry driving the generic Mapping model: for each mapping type, which
# models "from"/"to" refer to. Kept here (not on Mapping itself, which lives
# in inventory.models) because resolving broiler.Branch and
# hatchery_master.Hatchery from inventory/models.py would risk a circular
# import — those apps only ever reference inventory via lazy string FKs.
#
# Sector -> Branch and Hatchery -> Office are BOTH keyed one-row-per-Office
# (from_model=Warehouse): many offices can point at the same Branch, and
# separately many offices can point at the same Hatchery — an office maps to
# exactly one Branch and one Hatchery, but a Branch/Hatchery can have several
# offices. (Office -> Cost Center, registered separately in account/views.py,
# follows the same shape.)
def _mapping_types():
    return {
        Mapping.TYPE_SECTOR_BRANCH: {
            "from_model": Warehouse, "from_label": "name",
            "to_model": Branch, "to_label": "branch_name",
        },
        Mapping.TYPE_HATCHERY_OFFICE: {
            "from_model": Warehouse, "from_label": "name",
            "to_model": Hatchery, "to_label": "hatchery_name",
        },
    }


@login_required
def warehouse_mapping_data(request):
    types = _mapping_types()

    def _rows(mapping_type, id_key, name_key, mapped_id_key, mapped_name_key):
        spec = types[mapping_type]
        to_names = dict(spec["to_model"].objects.values_list("id", spec["to_label"]))
        mappings = dict(
            Mapping.objects.filter(type=mapping_type).values_list("from_id", "to_id")
        )
        rows = []
        for obj_id, name in spec["from_model"].objects.values_list("id", spec["from_label"]):
            to_id = mappings.get(obj_id)
            rows.append({
                id_key: obj_id, name_key: name,
                mapped_id_key: to_id,
                mapped_name_key: to_names.get(to_id, "") if to_id else "",
            })
        return rows

    offices = _rows(Mapping.TYPE_SECTOR_BRANCH, "id", "name", "branch_id", "branch_name")

    # Hatchery rows are still shown one-per-hatchery (not one-per-office) on
    # this page, since that's the more natural unit to browse/edit — each
    # hatchery just now lists ALL its offices instead of a single one.
    office_names = dict(Warehouse.objects.values_list("id", "name"))
    hatchery_names = dict(Hatchery.objects.values_list("id", "hatchery_name"))
    office_to_hatchery = dict(
        Mapping.objects.filter(type=Mapping.TYPE_HATCHERY_OFFICE, to_id__isnull=False)
        .values_list("from_id", "to_id")
    )
    # Each office row also carries its own Hatchery, so the Sector edit
    # modal can set both Branch and Hatchery for that one office together.
    for row in offices:
        h_id = office_to_hatchery.get(row["id"])
        row["hatchery_id"] = h_id
        row["hatchery_name"] = hatchery_names.get(h_id, "") if h_id else ""

    offices_by_hatchery = {}
    for office_id, hatchery_id in office_to_hatchery.items():
        offices_by_hatchery.setdefault(hatchery_id, []).append(office_id)
    hatcheries = []
    for h_id, h_name in Hatchery.objects.values_list("id", "hatchery_name"):
        office_ids = offices_by_hatchery.get(h_id, [])
        hatcheries.append({
            "id": h_id, "hatchery_name": h_name,
            "office_ids": office_ids,
            "office_names": ", ".join(office_names.get(o, "") for o in office_ids),
        })

    branches = list(Branch.objects.values("id", "branch_name"))

    # Bank/Cash -> Office(s) is a many-to-many on BankCashMaster (Account >
    # Bank / Cash Masters; empty means "All Offices"), not a row in the
    # generic Mapping table — it's shown here read-only, for one-place
    # visibility, but only ever edited from that page (single source of
    # truth).
    def _bank_cash_row(record):
        offices = list(record.sectors.values_list("name", flat=True))
        return {
            "id": record.id, "name": record.name,
            "office_name": "All Offices" if not offices else ", ".join(offices),
        }

    bank_cash_records = list(BankCashMaster.objects.prefetch_related("sectors"))
    banks = [_bank_cash_row(r) for r in bank_cash_records if not r.is_cash]
    cash_locations = [_bank_cash_row(r) for r in bank_cash_records if r.is_cash]

    return JsonResponse({
        "offices": offices, "branches": branches, "hatcheries": hatcheries,
        "banks": banks, "cash_locations": cash_locations,
    })


@login_required
def linked_tree(request):
    return render(request, "linked_tree.html")


@login_required
def linked_tree_data(request):
    """Region -> Branch -> Office -> {Hatcheries, Bank/Cash} in one read-only
    tree, pulling together every cross-app link built so far: Branch's
    auto-linked Cost Center, Sector->Branch and Hatchery->Office (Mapping),
    and Bank/Cash's Office(s) (All-or-Limited). Nothing here is editable —
    each link is still only ever changed from its own screen; this page just
    answers "what's linked to what" in one place."""
    office_to_branch = dict(
        Mapping.objects.filter(type=Mapping.TYPE_SECTOR_BRANCH, to_id__isnull=False)
        .values_list("from_id", "to_id")
    )
    # from_id=office, to_id=hatchery — one office belongs to one hatchery,
    # but (unlike office_to_branch) several offices can share the same
    # hatchery, so this is office -> hatchery, not the other way round.
    office_to_hatchery = dict(
        Mapping.objects.filter(type=Mapping.TYPE_HATCHERY_OFFICE, to_id__isnull=False)
        .values_list("from_id", "to_id")
    )
    office_to_cost_center = dict(
        Mapping.objects.filter(type=Mapping.TYPE_OFFICE_COST_CENTER, to_id__isnull=False)
        .values_list("from_id", "to_id")
    )
    cost_center_names = dict(OrganizationCentre.objects.values_list("id", "name"))

    offices = list(Warehouse.objects.all())
    branches = list(Branch.objects.select_related("region", "organization_centre"))
    hatcheries = list(Hatchery.objects.all())
    bank_cash_records = list(BankCashMaster.objects.prefetch_related("sectors"))

    hatchery_names = {h.id: h.hatchery_name for h in hatcheries}
    hatcheries_by_office = {}
    mapped_hatchery_ids = set()
    for office_id, hatchery_id in office_to_hatchery.items():
        hatcheries_by_office.setdefault(office_id, []).append(
            {"id": hatchery_id, "name": hatchery_names.get(hatchery_id, "")}
        )
        mapped_hatchery_ids.add(hatchery_id)
    unmapped_hatcheries = [
        {"id": h.id, "name": h.hatchery_name} for h in hatcheries if h.id not in mapped_hatchery_ids
    ]

    bank_cash_by_office = {}
    all_office_bank_cash = []
    for bc in bank_cash_records:
        sector_ids = [s.id for s in bc.sectors.all()]
        entry = {"id": bc.id, "code": bc.code, "name": bc.name, "is_cash": bc.is_cash}
        if not sector_ids:
            all_office_bank_cash.append(entry)
        else:
            for sid in sector_ids:
                bank_cash_by_office.setdefault(sid, []).append(entry)

    def _office_node(office):
        cost_center_id = office_to_cost_center.get(office.id)
        return {
            "id": office.id, "name": office.name,
            "hatcheries": hatcheries_by_office.get(office.id, []),
            "bank_cash": bank_cash_by_office.get(office.id, []),
            "cost_center_name": cost_center_names.get(cost_center_id) if cost_center_id else None,
        }

    offices_by_branch = {}
    unmapped_offices = []
    for office in offices:
        branch_id = office_to_branch.get(office.id)
        (offices_by_branch.setdefault(branch_id, []) if branch_id else unmapped_offices).append(office)

    regions = {}
    for branch in branches:
        region = regions.setdefault(branch.region_id, {
            "id": branch.region_id, "name": branch.region.description, "branches": [],
        })
        cost_center = getattr(branch, "organization_centre", None)
        region["branches"].append({
            "id": branch.id, "name": branch.branch_name,
            "cost_center_code": cost_center.code if cost_center else None,
            "offices": [_office_node(o) for o in offices_by_branch.get(branch.id, [])],
        })

    return JsonResponse({
        "regions": list(regions.values()),
        "unmapped_offices": [_office_node(o) for o in unmapped_offices],
        "unmapped_hatcheries": unmapped_hatcheries,
        "all_office_bank_cash": all_office_bank_cash,
    })


def _save_mapping(mapping_type, from_id, to_id):
    """Create/update/clear the single Mapping row for (mapping_type, from_id)."""
    if to_id is None:
        Mapping.objects.filter(type=mapping_type, from_id=from_id).delete()
        return
    Mapping.objects.update_or_create(
        type=mapping_type, from_id=from_id, defaults={"to_id": to_id}
    )


@login_required
def warehouse_mapping_save_office_hatchery(request):
    """Set (or clear) which Hatchery ONE Office/Warehouse belongs to — the
    office-centric counterpart to warehouse_mapping_save_hatchery's
    hatchery-centric multi-select, writing the exact same Mapping rows, so
    a warehouse's own Branch and Hatchery can both be set from its own row
    without switching Type."""
    if request.method != "POST":
        return JsonResponse({"error": "POST required."}, status=405)
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)

    office_id = data.get("warehouse")
    hatchery_id = data.get("hatchery") or None
    if not office_id:
        return JsonResponse({"error": "Office is required"}, status=400)
    if not Warehouse.objects.filter(id=office_id).exists():
        return JsonResponse({"error": "Office not found"}, status=404)
    if hatchery_id and not Hatchery.objects.filter(id=hatchery_id).exists():
        return JsonResponse({"error": "Hatchery not found"}, status=404)

    _save_mapping(Mapping.TYPE_HATCHERY_OFFICE, office_id, hatchery_id)
    return JsonResponse({"message": "Mapping saved"})


@login_required
def warehouse_mapping_save_branch(request):
    """Sector Mapping: set which broiler Branch one Warehouse/Sector belongs
    to — e.g. Akbarpur Warehouse -> Akbarpur Branch. Many warehouses can
    point to the same branch."""
    if request.method != "POST":
        return JsonResponse({"error": "POST required."}, status=405)
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)

    office_id = data.get("warehouse")
    branch_id = data.get("branch") or None
    if not office_id:
        return JsonResponse({"error": "Office is required"}, status=400)
    if not Warehouse.objects.filter(id=office_id).exists():
        return JsonResponse({"error": "Office not found"}, status=404)
    if branch_id and not Branch.objects.filter(id=branch_id).exists():
        return JsonResponse({"error": "Branch not found"}, status=404)

    _save_mapping(Mapping.TYPE_SECTOR_BRANCH, office_id, branch_id)
    return JsonResponse({"message": "Mapping saved"})


@login_required
def warehouse_mapping_save_hatchery(request):
    """Map one Hatchery to one or more Warehouses/Offices. Kept one-row-per-
    office under the hood (Mapping.TYPE_HATCHERY_OFFICE, from_id=office),
    so an office can only ever belong to one hatchery at a time — picking an
    office already mapped elsewhere is rejected rather than silently
    reassigned, same as Broiler > Branch's Office picker."""
    if request.method != "POST":
        return JsonResponse({"error": "POST required."}, status=405)
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)

    hatchery_id = data.get("hatchery")
    office_ids = data.get("warehouses") or []
    if not hatchery_id:
        return JsonResponse({"error": "Hatchery is required"}, status=400)
    if not Hatchery.objects.filter(id=hatchery_id).exists():
        return JsonResponse({"error": "Hatchery not found"}, status=404)

    try:
        office_ids = [int(o) for o in office_ids]
    except (TypeError, ValueError):
        return JsonResponse({"error": "Invalid office selection"}, status=400)
    valid_ids = set(Warehouse.objects.filter(id__in=office_ids).values_list("id", flat=True))
    if len(valid_ids) != len(set(office_ids)):
        return JsonResponse({"error": "One or more offices were not found"}, status=404)

    conflicts = list(
        Mapping.objects.filter(type=Mapping.TYPE_HATCHERY_OFFICE, from_id__in=office_ids)
        .exclude(to_id=hatchery_id)
        .values_list("from_id", flat=True)
    )
    if conflicts:
        names = ", ".join(Warehouse.objects.filter(id__in=conflicts).values_list("name", flat=True))
        return JsonResponse({"error": f"{names} already mapped to another hatchery"}, status=400)

    with transaction.atomic():
        Mapping.objects.filter(
            type=Mapping.TYPE_HATCHERY_OFFICE, to_id=hatchery_id
        ).exclude(from_id__in=office_ids).delete()
        for office_id in office_ids:
            Mapping.objects.update_or_create(
                type=Mapping.TYPE_HATCHERY_OFFICE, from_id=office_id,
                defaults={"to_id": hatchery_id},
            )
    return JsonResponse({"message": "Mapping saved"})


# ---------------------------------------------------------------------------
# Stock Transfer (Inventory > Transactions)
# ---------------------------------------------------------------------------

def _location_dict(location_type, warehouse, farm):
    if location_type == 'farm':
        return {
            "type": "farm", "id": farm.id if farm else None,
            "name": farm.farm_name if farm else "",
        }
    return {
        "type": "warehouse", "id": warehouse.id if warehouse else None,
        "name": warehouse.name if warehouse else "",
    }


def _stock_transfer_to_dict(row):
    from_loc = _location_dict(row.from_location_type, row.from_warehouse, row.from_farm)
    to_loc = _location_dict(row.to_location_type, row.to_warehouse, row.to_farm)
    return {
        "id": row.id, "date": row.date.isoformat(), "trnum": row.trnum, "dc_no": row.dc_no,
        "item": row.item_id, "item_code": row.item.item_code if row.item_id else "",
        "item_name": row.item.description if row.item_id else "",
        "item_category_name": row.item.category.name if row.item_id and row.item.category_id else "",
        "unit": _uom_label(row.item.storage_uom) if row.item_id else "",
        "quantity": str(row.quantity), "purchase_rate": str(row.purchase_rate), "rate": str(row.rate),
        "stock": str(row.stock),
        "chicks_ordered": str(row.chicks_ordered) if row.chicks_ordered is not None else "",
        "transit_mortality": str(row.transit_mortality) if row.transit_mortality is not None else "",
        "shortage": str(row.shortage) if row.shortage is not None else "",
        "culls": str(row.culls) if row.culls is not None else "",
        "from_location_type": from_loc["type"], "from_location_id": from_loc["id"],
        "from_location_name": from_loc["name"],
        "from_batch": row.from_batch_id, "from_batch_name": row.from_batch.batch_name if row.from_batch_id else "",
        "to_location_type": to_loc["type"], "to_location_id": to_loc["id"], "to_location_name": to_loc["name"],
        "to_batch": row.to_batch_id, "to_batch_name": row.to_batch.batch_name if row.to_batch_id else "",
        "source_hatchery": row.source_hatchery_id,
        "source_hatchery_name": row.source_hatchery.hatchery_name if row.source_hatchery_id else "",
        "source_supplier": row.source_supplier_id,
        "source_supplier_name": row.source_supplier.name or "" if row.source_supplier_id else "",
        # Prefixed key the Chicks Placement source picker round-trips, so one
        # select can offer Hatcheries and Suppliers without the form having to
        # track which column a value belongs in.
        "source": (f"h:{row.source_hatchery_id}" if row.source_hatchery_id
                   else f"s:{row.source_supplier_id}" if row.source_supplier_id else ""),
        "source_name": row.source_name,
        "vehicle_no": row.vehicle_no, "driver_name": row.driver_name,
        "remarks": row.remarks,
        "attachments": [{"id": a.id, "url": a.file.url,
                        "name": a.file.name.rsplit("/", 1)[-1], "caption": a.caption}
                       for a in row.attachments.all()],
    }


def _apply_stock_transfer_row(instance, row, user):
    if row.get("date"):
        instance.date = reject_future_date(timezone.datetime.fromisoformat(row["date"]).date())
    instance.dc_no = row.get("dc_no") or ""
    instance.item_id = row.get("item") or None
    instance.quantity = Decimal(str(row.get("quantity") or 0))
    # Reference-only breakdown (Broiler > Chicks Placement) — never read
    # back into `quantity`/`stock`; the client already folded them into
    # `quantity` before sending it.
    for field in ("chicks_ordered", "transit_mortality", "shortage", "culls"):
        value = row.get(field)
        setattr(instance, field, Decimal(str(value)) if value not in (None, "") else None)
    # Purchase Rate was dropped from the form; leave any stored value alone.
    if "purchase_rate" in row:
        instance.purchase_rate = Decimal(str(row.get("purchase_rate") or 0))
    instance.rate = Decimal(str(row.get("rate") or 0))

    from_type = row.get("from_location_type") or "warehouse"
    from_id = row.get("from_location_id") or None
    instance.from_location_type = from_type
    instance.from_warehouse_id = from_id if from_type == "warehouse" else None
    instance.from_farm_id = from_id if from_type == "farm" else None
    instance.from_batch_id = row.get("from_batch") if from_type == "farm" else None

    to_type = row.get("to_location_type") or "warehouse"
    to_id = row.get("to_location_id") or None
    instance.to_location_type = to_type
    instance.to_warehouse_id = to_id if to_type == "warehouse" else None
    instance.to_farm_id = to_id if to_type == "farm" else None
    instance.to_batch_id = row.get("to_batch") if to_type == "farm" else None

    # Chicks Placement sends one prefixed "source" ("h:<id>" / "s:<id>"); the
    # generic Stock Transfer screens still send source_hatchery on its own.
    # Whichever arrives, only one of the two columns ends up set.
    source = (row.get("source") or "").strip()
    if source:
        kind, _, source_id = source.partition(":")
        instance.source_hatchery_id = source_id if kind == "h" and source_id else None
        instance.source_supplier_id = source_id if kind == "s" and source_id else None
    else:
        instance.source_hatchery_id = row.get("source_hatchery") or None
        instance.source_supplier_id = row.get("source_supplier") or None
    instance.vehicle_no = row.get("vehicle_no") or ""
    instance.driver_name = row.get("driver_name") or ""
    instance.remarks = row.get("remarks") or ""
    if not instance.pk:
        instance.created_by = user
    prev = StockTransfer.previous_stock(from_type, from_id, instance.item_id, instance.date, instance.pk)
    instance.stock = (Decimal(str(prev)) - instance.quantity if from_id and instance.item_id else 0)


def _recompute_stock_transfer_chain(location_type, location_id, item_id):
    """Recomputes running stock for every transfer out of this source
    location (Warehouse or Farm) that touches item_id, walking chronologically
    from what the location actually holds (see StockTransfer.previous_stock).

    Receipts are read per row, so stock arriving between two transfers shows on
    the day it arrived rather than never."""
    if not location_type or not location_id or not item_id:
        return
    from inventory.services.item_summary import balance_excluding

    filters = {"from_location_type": location_type, "item_id": item_id}
    filters["from_farm_id" if location_type == "farm" else "from_warehouse_id"] = location_id
    qs = StockTransfer.objects.filter(**filters).order_by('date', 'id')
    taken, received_on = Decimal('0'), {}
    for r in qs:
        if r.date not in received_on:
            received_on[r.date] = balance_excluding(
                location_type, location_id, item_id, r.date, {"stock_transfer_out"})
        taken += r.quantity or 0
        closing = received_on[r.date] - taken
        if r.stock != closing:
            r.stock = closing
            r.save(update_fields=["stock"])


def _edited_id(request):
    """The record an add form was opened to edit (``?id=``), or None."""
    value = (request.GET.get("id") or "").strip()
    return int(value) if value.isdigit() else None


def _farm_batches(request):
    """A farm's batches for an entry form's Batch box: the open ones, plus
    ``keep``, the batch a record being edited was saved with."""
    return JsonResponse(batch_choices(request.GET.get("farm"), request.GET.get("keep")),
                        safe=False)


@method_decorator(login_required, name="dispatch")
class StockTransferListTemplateView(View):
    def get(self, request):
        return render(request, "stock_transfer_list.html", {
            "categories": ItemCategory.objects.order_by("name"),
            "items": Item.objects.order_by("item_code"),
            "warehouses": warehouses_for(request.user, Warehouse.objects.order_by("name")),
            "farms": farms_for(request.user, BroilerFarm.objects.order_by("farm_name")),
            # The filters list every farm, to find old transfers. The edit
            # dialog drops the ones with no batch running.
            "open_farm_ids": set(farm_ids_with_open_batch()),
        })


@method_decorator(login_required, name="dispatch")
class StockTransferFormTemplateView(View):
    def get(self, request):
        return render(request, "stock_transfer_form.html", {
            "items": Item.objects.active().select_related("category", "storage_uom").order_by("item_code"),
            "categories": ItemCategory.objects.order_by("name"),
            "warehouses": warehouses_for(request.user, Warehouse.objects.order_by("name")),
            "farms": entry_farms(request.user),
            "today": timezone.localdate().isoformat(),
        })


@method_decorator(login_required, name="dispatch")
class StockTransferPreviewView(View):
    """Read-only UI concept for reviewing the multi-farm transfer layout."""
    def get(self, request):
        return render(request, "stock_transfer_ui_preview.html")


def stock_transfer_history_rows(transfer):
    """The Transaction History rows for one StockTransfer, oldest first.

    Shared by the printed report and the phone, so both list the same events.
    """
    from alerts.models import AuditLog

    pk = transfer.pk
    logs = AuditLog.objects.filter(
        model_name="inventory.StockTransfer", object_id=str(pk)
    ).order_by("created_at")

    ACTION_LABELS = {
        "create": "Entry Added", "update": "Edit", "delete": "Deleted",
        "bulk_create": "Entry Added", "bulk_update": "Edit", "bulk_delete": "Deleted",
        "soft_delete": "Deleted",
    }
    # Report column -> the field name(s) that back it, so an edit row can
    # highlight only the values that actually changed rather than painting
    # the whole row red for a one-field correction.
    COLUMN_FIELDS = {
        "date": ("date",),
        "mortality": ("transit_mortality", "mortality"),
        "culls": ("culls",),
        "quantity": ("quantity",),
        "rate": ("rate",),
        "amount": ("quantity", "rate"),
    }
    logs = list(logs)
    # A handful of older rows were never given a real `create` audit entry
    # (seeded before this model was wired into the audit signal, or by a
    # script) — their first logged event is an `update`. That earliest log
    # is still the first *known* state of the record, so it is always shown
    # as "Entry Added" rather than the report having nothing to say about
    # how the transaction came to exist.
    first_log_id = logs[0].pk if logs else None

    rows = []
    sl_no = 0
    for log in logs:
        changed = {
            column for column, fields in COLUMN_FIELDS.items()
            if any(f in log.changed_fields for f in fields)
        }
        is_origin = log.action == "create" or log.pk == first_log_id
        # A save that only touched fields this report doesn't show (stock
        # balance, the DC number, remarks, ...) isn't a transaction edit as
        # far as this report is concerned — skip it rather than list an
        # "Edit" row where nothing visible actually changed. The origin row
        # always shows: it is the transaction existing, not a revision of it.
        if not is_origin and not changed:
            continue

        snapshot = log.after or log.before
        quantity = Decimal(str(snapshot.get("quantity") or transfer.quantity or 0))
        rate = Decimal(str(snapshot.get("rate") or transfer.rate or 0))
        sl_no += 1
        rows.append({
            "sl_no": sl_no,
            "log": log,
            "activity_type": "Entry Added" if is_origin else ACTION_LABELS.get(log.action, log.get_action_display()),
            "is_origin": is_origin,
            "date": snapshot.get("date") or transfer.date,
            "mortality": snapshot.get("transit_mortality") or snapshot.get("mortality") or 0,
            "culls": snapshot.get("culls") or 0,
            "quantity": quantity,
            "rate": rate,
            "amount": quantity * rate,
            "changed": changed,
        })
    return rows


@login_required
@xframe_options_sameorigin
def stock_transfer_transaction_history(request, pk):
    """Transaction History Report — every alerts.AuditLog entry for one
    StockTransfer, printed in the same letterhead as the app's other reports.

    Reuses the audit trail every model already writes to (see
    alerts.signals), rather than adding separate change-tracking: the data
    this report needs has existed since the row was first created.
    """
    transfer = get_object_or_404(StockTransfer, pk=pk)
    rows = stock_transfer_history_rows(transfer)
    from_loc = _location_dict(transfer.from_location_type, transfer.from_warehouse, transfer.from_farm)
    to_loc = _location_dict(transfer.to_location_type, transfer.to_warehouse, transfer.to_farm)

    return render(request, "stock_transfer_transaction_history.html", {
        "transfer": transfer,
        "from_location_name": from_loc["name"],
        "to_location_name": to_loc["name"],
        "rows": rows,
    })


@login_required
def stock_transfer_attachments(request, id):
    """List (GET) / upload (POST) / delete (DELETE ?attachment=<id>) proof
    filed against a Stock Transfer — also reachable from Chicks Placement,
    which is the same StockTransfer model under a farm-facing UI. Same
    pattern as bird_sale_receipt_attachments."""
    from user.access import user_can
    transfer = get_object_or_404(StockTransfer, id=id)
    screens = ["stock_transfer_list"]
    if _placement_in_reach(request.user, transfer):
        screens.append("chicks_placement_list")

    def may(*actions):
        # All from one screen: a tick on one row does not complete another's.
        return any(all(user_can(request.user, screen, a) for a in actions)
                   for screen in screens)

    if request.method == "GET":
        return JsonResponse([{
            "id": a.id, "url": a.file.url, "name": a.file.name.rsplit("/", 1)[-1],
            "caption": a.caption,
            "uploaded_by": a.uploaded_by.username if a.uploaded_by_id else "",
            "uploaded_at": timezone.localtime(a.uploaded_at).strftime("%d-%b-%Y %H:%M"),
        } for a in transfer.attachments.select_related("uploaded_by")], safe=False)
    if request.method == "POST":
        if not may("add", "upload"):
            return JsonResponse({"error": "Not permitted."}, status=403)
        uploads = request.FILES.getlist("files")
        if not uploads:
            return JsonResponse({"error": "Choose at least one file."}, status=400)
        caption = (request.POST.get("caption") or "").strip()
        created = [StockTransferAttachment.objects.create(
            transfer=transfer, file=upload, caption=caption, uploaded_by=request.user)
            for upload in uploads]
        return JsonResponse({"message": "%d file(s) uploaded." % len(created)}, status=201)
    if request.method == "DELETE":
        if not may("edit"):
            return JsonResponse({"error": "Not permitted."}, status=403)
        attachment_id = request.GET.get("attachment")
        attachment = get_object_or_404(transfer.attachments, id=attachment_id)
        attachment.file.delete(save=False)
        attachment.delete()
        return JsonResponse({"message": "Attachment deleted."})
    return JsonResponse({"error": "Unsupported method."}, status=405)


# ---------------------------------------------------------------------------
# Chicks placements, for someone who holds Chicks Placement and not (or not
# fully) Stock Transfer. See user.access.LIMITED_ACCESS.
# ---------------------------------------------------------------------------

PLACEMENT_ONLY = "Your Chicks Placement permission covers chicks placements only."


def _limited_to_placements(request):
    return getattr(request, "limited_to", None) == "chicks_placement_list"


def _is_placement(transfer):
    """Chicks moved on to a farm: what the Chicks Placement register lists."""
    from .item_families import chick_items

    return (transfer.to_location_type == "farm" and bool(transfer.item_id)
            and chick_items().filter(pk=transfer.item_id).exists())


def _placement_in_reach(user, transfer):
    """A placement, at a place this user's data scope covers."""
    return (_is_placement(transfer)
            and _scope_transfer(user, StockTransfer.objects.filter(pk=transfer.pk)).exists())


def _farm_in_reach(user, farm_id):
    from broiler.models import BroilerFarm

    text = str(farm_id or "")
    return text.isdigit() and farms_for(user, BroilerFarm.objects.filter(pk=int(text))).exists()


def _new_placement_row(user, row):
    """Whether a row asked for is a placement: chicks, warehouse to farm."""
    from .item_families import chick_items

    item = str(row.get("item") or "")
    return (row.get("to_location_type") == "farm"
            and row.get("from_location_type") == "warehouse"
            and item.isdigit() and chick_items().filter(pk=int(item)).exists()
            and _farm_in_reach(user, row.get("to_location_id")))


def _placement_refusal():
    return JsonResponse({"error": PLACEMENT_ONLY}, status=403)


def _alert_feed_over_need(transfer_ids):
    """Report feed sent to a farm past its need, once the save has committed.

    After the commit so a failure here can never undo the transfer, and so the
    farm's balance it is judged against is the saved one.
    """
    from broiler.services.feed_over_need import raise_over_need_alerts

    transaction.on_commit(lambda: raise_over_need_alerts(list(transfer_ids)))


@method_decorator(login_required, name="dispatch")
class StockTransferAPI(View):

    def get(self, request, id=None):
        if id:
            try:
                row = StockTransfer.objects.select_related(
                    "item__category", "from_warehouse", "from_farm", "from_batch",
                    "to_warehouse", "to_farm", "to_batch",
                    "source_hatchery", "source_supplier").prefetch_related("attachments").get(id=id)
                if _limited_to_placements(request) and not _placement_in_reach(request.user, row):
                    return _placement_refusal()
                return JsonResponse(_stock_transfer_to_dict(row))
            except StockTransfer.DoesNotExist:
                raise Http404("Stock transfer not found")

        qs = _scope_transfer(request.user, StockTransfer.objects.select_related(
            "item__category", "from_warehouse", "from_farm", "from_batch", "to_warehouse", "to_farm", "to_batch",
            "source_hatchery", "source_supplier").prefetch_related("attachments"))
        if _limited_to_placements(request):
            from .item_families import chick_items

            qs = qs.filter(to_location_type="farm", item__in=chick_items())
        # Branch and Warehouse, for the Chicks Placement list. A transfer
        # has two ends, so a warehouse matches either of them.
        from user.services.list_filters import apply_place_filters

        qs = apply_place_filters(
            request, qs, branch="to_farm__branch",
            warehouse=["from_warehouse", "to_warehouse"])
        from_date = (request.GET.get("from_date") or "").strip()
        to_date = (request.GET.get("to_date") or "").strip()
        category = (request.GET.get("category") or "").strip()
        item_id = (request.GET.get("item") or "").strip()
        from_location_type = (request.GET.get("from_location_type") or "").strip()
        from_location_id = (request.GET.get("from_location_id") or "").strip()
        to_location_type = (request.GET.get("to_location_type") or "").strip()
        to_location_id = (request.GET.get("to_location_id") or "").strip()
        item_family = (request.GET.get("item_family") or "").strip()
        if from_date:
            qs = qs.filter(date__gte=date_from_query(from_date))
        if to_date:
            qs = qs.filter(date__lte=date_from_query(to_date))
        if category:
            qs = qs.filter(item__category_id=category)
        if item_id:
            qs = qs.filter(item_id=item_id)
        # The type narrows on its own; the id narrows further when one is
        # given. Requiring both meant "everything that went to a farm" was
        # answered with every transfer there is, and this register was left
        # discarding the rest in the browser.
        if from_location_type:
            qs = qs.filter(from_location_type=from_location_type)
        if from_location_id:
            qs = qs.filter(**{
                ("from_farm_id" if from_location_type == "farm" else "from_warehouse_id"): from_location_id,
            })
        if to_location_type:
            qs = qs.filter(to_location_type=to_location_type)
        if to_location_id:
            qs = qs.filter(**{
                ("to_farm_id" if to_location_type == "farm" else "to_warehouse_id"): to_location_id,
            })
        # A placement is a chick-category transfer onto a farm — two
        # conditions, not one. Farm-bound alone also catches the feed a farm
        # is dispatched, which is what put feed rows on the phone's Chicks
        # Placement tab.
        if item_family:
            qs = filter_by_item_family(qs, item_family)
        rows = list(qs.order_by("-date", "-id"))
        # One batched query for "how many times has this transfer been
        # edited" rather than a query per row — the Transaction History icon
        # reads the count to flag rows with heavier edit history differently
        # from a once-touched one.
        from collections import Counter

        from alerts.models import AuditLog

        # Same "did a field the report shows actually change" rule as
        # stock_transfer_transaction_history — a save that only touched the
        # stock balance or a remark shouldn't turn this icon amber/red.
        displayed_fields = {"date", "transit_mortality", "mortality", "culls", "quantity", "rate"}
        edit_counts = Counter(
            object_id for object_id, changed_fields in AuditLog.objects.filter(
                model_name="inventory.StockTransfer",
                object_id__in=[str(r.id) for r in rows],
                action="update",
            ).values_list("object_id", "changed_fields")
            if displayed_fields & set(changed_fields)
        )
        dicts = []
        for r in rows:
            d = _stock_transfer_to_dict(r)
            d["edit_count"] = edit_counts.get(str(r.id), 0)
            dicts.append(d)
        return JsonResponse(dicts, safe=False)

    @transaction.atomic
    def post(self, request):
        try:
            data = json.loads(request.body)
        except json.JSONDecodeError:
            return JsonResponse({"error": "Invalid JSON"}, status=400)

        rows = data.get("rows") or []
        if not rows:
            return JsonResponse({"error": "Add at least one transfer row"}, status=400)

        # Judged before anything is saved, so one bad line refuses the lot.
        if _limited_to_placements(request) and not all(
                _new_placement_row(request.user, row) for row in rows):
            return _placement_refusal()

        created = []
        try:
            for row in rows:
                if not row.get("item") or not row.get("from_location_id") or not row.get("to_location_id"):
                    continue
                instance = StockTransfer()
                _apply_stock_transfer_row(instance, row, request.user)
                instance.full_clean(exclude=["trnum"])
                instance.save()
                created.append(instance.id)
                _recompute_stock_transfer_chain(instance.from_location_type, instance.from_warehouse_id
                                                or instance.from_farm_id, instance.item_id)
        except ValidationError as e:
            return JsonResponse({"error": " ".join(e.messages) if hasattr(e, "messages") else str(e)}, status=400)

        if not created:
            return JsonResponse(
                {"error": "Add at least one row with Item, From Location and To Location selected"}, status=400)
        _alert_feed_over_need(created)
        return JsonResponse({"message": "Stock transfer created", "ids": created}, status=201)

    @transaction.atomic
    def put(self, request, id):
        try:
            instance = StockTransfer.objects.get(id=id)
        except StockTransfer.DoesNotExist:
            raise Http404("Stock transfer not found")

        limited = _limited_to_placements(request)
        if limited and not _placement_in_reach(request.user, instance):
            return _placement_refusal()
        old_source = instance.from_location_type
        old_key = (instance.from_location_type, instance.from_warehouse_id or instance.from_farm_id)
        try:
            data = json.loads(request.body)
        except json.JSONDecodeError:
            return JsonResponse({"error": "Invalid JSON"}, status=400)

        try:
            _apply_stock_transfer_row(instance, data, request.user)
            # Still a placement afterwards, at a farm they cover.
            if limited and not (_is_placement(instance)
                                and instance.from_location_type == old_source
                                and _farm_in_reach(request.user, instance.to_farm_id)):
                return _placement_refusal()
            instance.full_clean(exclude=["trnum"])
            instance.save()
        except ValidationError as e:
            return JsonResponse({"error": " ".join(e.messages) if hasattr(e, "messages") else str(e)}, status=400)

        new_key = (instance.from_location_type, instance.from_warehouse_id or instance.from_farm_id)
        for location_type, location_id in {old_key, new_key}:
            _recompute_stock_transfer_chain(location_type, location_id, instance.item_id)
        _alert_feed_over_need([instance.id])
        return JsonResponse({"message": "Stock transfer updated"})

    def delete(self, request, id):
        try:
            instance = StockTransfer.objects.get(id=id)
        except StockTransfer.DoesNotExist:
            raise Http404("Stock transfer not found")

        if _limited_to_placements(request) and not _placement_in_reach(request.user, instance):
            return _placement_refusal()

        location_type = instance.from_location_type
        location_id = instance.from_warehouse_id or instance.from_farm_id
        item_id = instance.item_id
        try:
            instance.delete()
        except ValidationError as e:
            # A placement a Chicks Purchase made is deleted with that purchase.
            return JsonResponse({"error": " ".join(e.messages)}, status=400)
        _recompute_stock_transfer_chain(location_type, location_id, item_id)
        return JsonResponse({"message": "Stock transfer deleted"})

    def _save(self, data, oid=None):
        """Same field application as put(), but dict-in rather than
        request-in — what an approved change request replays.

        Unlike put(), this recomputes the *old* item's chain too when an
        edit changes the item, not only the new one — a row moved onto a
        different item still leaves the old item's later rows one entry
        short, and nothing else would ever notice.
        """
        instance = get_object_or_404(StockTransfer, id=oid) if oid else StockTransfer()
        old_key = (instance.from_location_type, instance.from_warehouse_id or instance.from_farm_id)
        old_item_id = instance.item_id
        _apply_stock_transfer_row(instance, data, instance.created_by if oid else None)
        instance.full_clean(exclude=["trnum"])
        instance.save()
        new_key = (instance.from_location_type, instance.from_warehouse_id or instance.from_farm_id)
        for location_type, location_id in {old_key, new_key}:
            for item_id in {old_item_id, instance.item_id}:
                _recompute_stock_transfer_chain(location_type, location_id, item_id)
        _alert_feed_over_need([instance.id])
        return instance

    @staticmethod
    def _delete(instance):
        """What delete() does, but taking the instance directly — the change
        request review path already has it in hand rather than an id."""
        location_type = instance.from_location_type
        location_id = instance.from_warehouse_id or instance.from_farm_id
        item_id = instance.item_id
        instance.delete()
        _recompute_stock_transfer_chain(location_type, location_id, item_id)


@login_required
def stock_transfer_item_lookup(request):
    """UOM and issue price for a selected item, for the Add form's auto-filled
    UOM / Rate fields. The rate is the Item Price Master price effective on the
    row's date; when none exists the form is told so it can flag the row."""
    from inventory.services.pricing import item_issue_price, missing_price_message

    item_id = request.GET.get("item")
    item = Item.objects.filter(id=item_id).first() if item_id else None
    on_date = None
    raw_date = (request.GET.get("date") or "").strip()
    if raw_date:
        try:
            on_date = timezone.datetime.fromisoformat(raw_date).date()
        except ValueError:
            on_date = None
    price = item_issue_price(item, on_date)
    return JsonResponse({
        "unit": _uom_label(item.storage_uom) if item else "",
        "rate": "" if price is None else str(price),
        "price_missing": bool(item) and price is None,
        "message": missing_price_message(item, on_date) if (item and price is None) else "",
    })


@login_required
def stock_transfer_stock_lookup(request):
    """True stock of an item at a source location (Warehouse or Farm) as of a
    date, reconciled across every transaction type.

    This used to report the running balance carried on the most recent prior
    *transfer*, which ignored purchases, stock received, issues and
    adjustments — so the Stock column showed 0 for items that plainly had
    stock. It now uses the same figure StockTransfer.clean() enforces on save,
    so the preview and the validation can no longer disagree.
    """
    from inventory.services.item_summary import location_item_stock

    location_type = request.GET.get("location_type")
    location_id = request.GET.get("location_id")
    item_id = request.GET.get("item")
    entry_date = request.GET.get("date")
    if not location_type or not location_id or not item_id or not entry_date:
        return JsonResponse({"stock": "0"})
    d = timezone.datetime.fromisoformat(entry_date).date()
    if location_type == "warehouse":
        stock = warehouse_item_stock(int(item_id), int(location_id), as_of_date=d)
    else:
        stock = location_item_stock(location_type, int(location_id), int(item_id), as_of_date=d)
    return JsonResponse({"stock": str(stock)})


@login_required
def stock_transfer_farm_batches(request):
    """The Batch box on Stock Transfer and Chicks Placement, and the phone's
    farm batch list."""
    return _farm_batches(request)


@login_required
def stock_transfer_farm_need(request):
    """What a farm still needs of a feed, for the warning under a Stock Transfer
    row. ``sent`` is what earlier rows of the same form already send, so a feed
    split over two rows is judged together. Advice only: nothing refuses a save."""
    from broiler.services import feed_over_need as fon
    from .item_families import feed_items

    try:
        farm_id = int(request.GET.get("farm"))
        item_id = int(request.GET.get("item"))
        on_date = timezone.datetime.fromisoformat(request.GET.get("date")).date()
        quantity = Decimal(request.GET.get("quantity") or "0")
        earlier = Decimal(request.GET.get("sent") or "0")
        batch_id = int(request.GET.get("batch")) if request.GET.get("batch") else None
    except (TypeError, ValueError, ArithmeticError):
        return JsonResponse({"applies": False})
    if not feed_items().filter(pk=item_id).exists():
        return JsonResponse({"applies": False})
    found = fon.need_before(farm_id, item_id, on_date, batch_id, already_sent=-earlier)
    if found is None:
        return JsonResponse({"applies": False})
    verdict = fon.judge(found["need"], quantity, bag=fon.bag_kg(item_id))
    two = Decimal("0.01")
    return JsonResponse({
        "applies": True, "name": found["name"],
        "need": str(verdict["need"].quantize(two)),
        "over": str(verdict["over"].quantize(two)),
        "over_percent": str(verdict["over_percent"].quantize(Decimal("0.1"))),
        "margin_percent": str(verdict["margin_percent"].quantize(Decimal("0.1"))),
        "room": str(verdict["room"].quantize(two)),
        "bag_kg": str(verdict["bag_kg"].quantize(two)),
        "above_need": verdict["above_need"], "beyond_margin": verdict["beyond_margin"],
    })


# ---------------------------------------------------------------------------
# Medicine Vaccine Transfer (Inventory > Transactions)
# ---------------------------------------------------------------------------

def _medicine_transfer_list_dict(header):
    from_loc = _location_dict(header.from_location_type, header.from_warehouse, header.from_farm)
    to_loc = _location_dict(header.to_location_type, header.to_warehouse, header.to_farm)
    lines = list(header.items.all())
    return {
        "id": header.id, "date": header.date.isoformat(), "trnum": header.trnum, "dc_no": header.dc_no,
        "from_location_type": from_loc["type"], "from_location_id": from_loc["id"],
        "from_location_name": from_loc["name"],
        "from_batch": header.from_batch_id, "from_batch_name": header.from_batch.batch_name if header.from_batch_id else "",
        "to_location_type": to_loc["type"], "to_location_id": to_loc["id"], "to_location_name": to_loc["name"],
        "to_batch": header.to_batch_id, "to_batch_name": header.to_batch.batch_name if header.to_batch_id else "",
        "description": ", ".join(l.item.description for l in lines if l.item_id),
        "quantity": str(sum((l.quantity for l in lines), Decimal('0'))),
        # The units of the lines, each once, so a one-item transfer reads "Kg" and a mixed one "Kg, Nos".
        "uom": ", ".join(dict.fromkeys(
            _uom_label(l.item.storage_uom) for l in lines if l.item_id and l.item.storage_uom_id)),
        "vehicle_no": header.vehicle_no, "driver_name": header.driver_name,
        "attachments": [{"id": a.id, "url": a.file.url,
                        "name": a.file.name.rsplit("/", 1)[-1], "caption": a.caption}
                       for a in header.attachments.all()],
    }


def _medicine_transfer_detail_dict(header):
    detail = _medicine_transfer_list_dict(header)
    detail.update({
        "transport_cost": str(header.transport_cost),
        "paid_by": header.paid_by_id,
        "paid_by_label": f"{header.paid_by.code} - {header.paid_by.description}" if header.paid_by_id else "",
        "items": [
            {
                "id": l.id, "item": l.item_id, "item_code": l.item.item_code if l.item_id else "",
                "item_name": l.item.description if l.item_id else "",
                "unit": _uom_label(l.item.storage_uom) if l.item_id else "",
                "quantity": str(l.quantity), "rate": str(l.rate), "remarks": l.remarks, "stock": str(l.stock),
            }
            for l in header.items.all()
        ],
    })
    return detail


def _apply_medicine_transfer_header(instance, data, user):
    if data.get("date"):
        instance.date = reject_future_date(timezone.datetime.fromisoformat(data["date"]).date())
    instance.dc_no = data.get("dc_no") or ""

    from_type = data.get("from_location_type") or "warehouse"
    from_id = data.get("from_location_id") or None
    instance.from_location_type = from_type
    instance.from_warehouse_id = from_id if from_type == "warehouse" else None
    instance.from_farm_id = from_id if from_type == "farm" else None
    instance.from_batch_id = data.get("from_batch") if from_type == "farm" else None

    to_type = data.get("to_location_type") or "warehouse"
    to_id = data.get("to_location_id") or None
    instance.to_location_type = to_type
    instance.to_warehouse_id = to_id if to_type == "warehouse" else None
    instance.to_farm_id = to_id if to_type == "farm" else None
    instance.to_batch_id = data.get("to_batch") if to_type == "farm" else None

    instance.vehicle_no = data.get("vehicle_no") or ""
    instance.driver_name = data.get("driver_name") or ""
    instance.transport_cost = Decimal(str(data.get("transport_cost") or 0))
    instance.paid_by_id = data.get("paid_by") or None
    if not instance.pk:
        instance.created_by = user


def _save_medicine_transfer_items(transfer, items_data):
    """Replaces every line of ``transfer`` with ``items_data``, computing
    each line's running stock as it goes (seeded from the last saved line
    for that item at this source location, then chained locally so two
    lines of the same item within one submission stack correctly). Returns
    the set of item ids the transfer now touches."""
    from inventory.services.pricing import item_issue_price, missing_price_message

    transfer.items.all().delete()
    location_type = transfer.from_location_type
    location_id = transfer.from_warehouse_id or transfer.from_farm_id
    running_by_item = {}
    touched_item_ids = set()
    for row in items_data:
        if not row.get("item"):
            continue
        item_id = int(row["item"])
        quantity = Decimal(str(row.get("quantity") or 0))
        rate = Decimal(str(row.get("rate") or 0))
        remarks = row.get("remarks") or ""
        # Lines are valued at the Item Price Master rate, so refuse one whose
        # item has no price for this date rather than storing a guess. These
        # rows are created directly, so the check cannot live on the model.
        line_item = Item.objects.filter(id=item_id).first()
        if item_issue_price(line_item, transfer.date) is None:
            raise ValidationError(missing_price_message(line_item, transfer.date))
        if item_id not in running_by_item:
            running_by_item[item_id] = Decimal(str(
                MedicineTransferItem.previous_stock(location_type, location_id, item_id, transfer.date, None)))
        running_by_item[item_id] -= quantity
        MedicineTransferItem.objects.create(
            transfer=transfer, item_id=item_id, quantity=quantity, rate=rate, remarks=remarks,
            stock=running_by_item[item_id])
        touched_item_ids.add(item_id)
    return touched_item_ids


def _recompute_medicine_stock_chain(location_type, location_id, item_id):
    """Recomputes running stock for every line moved out of this source
    location (Warehouse or Farm) that touches item_id, walking chronologically
    from what the location actually holds. See _recompute_stock_transfer_chain."""
    if not location_type or not location_id or not item_id:
        return
    from inventory.services.item_summary import balance_excluding

    filters = {"transfer__from_location_type": location_type, "item_id": item_id}
    filters["transfer__from_farm_id" if location_type == "farm" else "transfer__from_warehouse_id"] = location_id
    qs = MedicineTransferItem.objects.filter(**filters).order_by('transfer__date', 'id')
    taken, received_on = Decimal('0'), {}
    for r in qs:
        on = r.transfer.date
        if on not in received_on:
            received_on[on] = balance_excluding(
                location_type, location_id, item_id, on, {"medicine_transfer_out"})
        taken += r.quantity or 0
        closing = received_on[on] - taken
        if r.stock != closing:
            r.stock = closing
            r.save(update_fields=["stock"])


@method_decorator(login_required, name="dispatch")
class MedicineTransferListTemplateView(View):
    def get(self, request):
        return render(request, "medicine_transfer_list.html", {
            "categories": ItemCategory.objects.order_by("name"),
            "items": Item.objects.order_by("item_code"),
            "warehouses": warehouses_for(request.user, Warehouse.objects.order_by("name")),
            "farms": farms_for(request.user, BroilerFarm.objects.order_by("farm_name")),
            "accounts": ChartOfAccount.objects.order_by("code"),
        })


@method_decorator(login_required, name="dispatch")
class MedicineTransferFormTemplateView(View):
    def get(self, request):
        saved = (MedicineTransfer.objects.filter(id=_edited_id(request))
                 .values_list("from_farm_id", "to_farm_id"))
        keep = [farm_id for pair in saved for farm_id in pair]
        return render(request, "medicine_transfer_form.html", {
            "items": Item.objects.active().order_by("item_code"),
            "warehouses": warehouses_for(request.user, Warehouse.objects.order_by("name")),
            "farms": entry_farms(request.user, keep),
            "accounts": ChartOfAccount.objects.order_by("code"),
            "today": timezone.localdate().isoformat(),
        })


@login_required
def medicine_transfer_attachments(request, id):
    """List (GET) / upload (POST) / delete (DELETE ?attachment=<id>) proof
    filed against a Medicine Vaccine Transfer. Same pattern as
    bird_sale_receipt_attachments."""
    from user.access import user_can
    transfer = get_object_or_404(MedicineTransfer, id=id)
    if request.method == "GET":
        return JsonResponse([{
            "id": a.id, "url": a.file.url, "name": a.file.name.rsplit("/", 1)[-1],
            "caption": a.caption,
            "uploaded_by": a.uploaded_by.username if a.uploaded_by_id else "",
            "uploaded_at": timezone.localtime(a.uploaded_at).strftime("%d-%b-%Y %H:%M"),
        } for a in transfer.attachments.select_related("uploaded_by")], safe=False)
    if request.method == "POST":
        if not user_can(request.user, "medicine_transfer_list", "add"):
            return JsonResponse({"error": "Not permitted."}, status=403)
        uploads = request.FILES.getlist("files")
        if not uploads:
            return JsonResponse({"error": "Choose at least one file."}, status=400)
        caption = (request.POST.get("caption") or "").strip()
        created = [MedicineTransferAttachment.objects.create(
            transfer=transfer, file=upload, caption=caption, uploaded_by=request.user)
            for upload in uploads]
        return JsonResponse({"message": "%d file(s) uploaded." % len(created)}, status=201)
    if request.method == "DELETE":
        if not user_can(request.user, "medicine_transfer_list", "edit"):
            return JsonResponse({"error": "Not permitted."}, status=403)
        attachment_id = request.GET.get("attachment")
        attachment = get_object_or_404(transfer.attachments, id=attachment_id)
        attachment.file.delete(save=False)
        attachment.delete()
        return JsonResponse({"message": "Attachment deleted."})
    return JsonResponse({"error": "Unsupported method."}, status=405)


@method_decorator(login_required, name="dispatch")
class MedicineTransferAPI(View):

    def get(self, request, id=None):
        if id:
            try:
                header = MedicineTransfer.objects.select_related(
                    "from_warehouse", "from_farm", "from_batch", "to_warehouse", "to_farm", "to_batch", "paid_by"
                ).prefetch_related("items__item__storage_uom", "attachments").get(id=id)
                return JsonResponse(_medicine_transfer_detail_dict(header))
            except MedicineTransfer.DoesNotExist:
                raise Http404("Medicine transfer not found")

        qs = _scope_transfer(request.user, MedicineTransfer.objects.select_related(
            "from_warehouse", "from_farm", "from_batch", "to_warehouse", "to_farm", "to_batch"
        ).prefetch_related("items__item__storage_uom", "attachments"))
        from_date = (request.GET.get("from_date") or "").strip()
        to_date = (request.GET.get("to_date") or "").strip()
        category = (request.GET.get("category") or "").strip()
        item_id = (request.GET.get("item") or "").strip()
        from_location_type = (request.GET.get("from_location_type") or "").strip()
        from_location_id = (request.GET.get("from_location_id") or "").strip()
        to_location_type = (request.GET.get("to_location_type") or "").strip()
        to_location_id = (request.GET.get("to_location_id") or "").strip()
        if from_date:
            qs = qs.filter(date__gte=date_from_query(from_date))
        if to_date:
            qs = qs.filter(date__lte=date_from_query(to_date))
        if category:
            qs = qs.filter(items__item__category_id=category)
        if item_id:
            qs = qs.filter(items__item_id=item_id)
        # Same rule as StockTransferAPI above: the type narrows on its own,
        # the id narrows further. No page sends either of these today — the
        # register filters on dates alone — but the two APIs are siblings over
        # near-identical models, and a caller that reads one and reaches for
        # the other should not get a filter that quietly does not apply.
        if from_location_type:
            qs = qs.filter(from_location_type=from_location_type)
        if from_location_id:
            qs = qs.filter(**{
                ("from_farm_id" if from_location_type == "farm" else "from_warehouse_id"): from_location_id,
            })
        if to_location_type:
            qs = qs.filter(to_location_type=to_location_type)
        if to_location_id:
            qs = qs.filter(**{
                ("to_farm_id" if to_location_type == "farm" else "to_warehouse_id"): to_location_id,
            })
        rows = qs.order_by("-date", "-id").distinct()
        return JsonResponse([_medicine_transfer_list_dict(r) for r in rows], safe=False)

    @transaction.atomic
    def post(self, request):
        try:
            data = json.loads(request.body)
        except json.JSONDecodeError:
            return JsonResponse({"error": "Invalid JSON"}, status=400)

        items_data = data.get("items") or []
        if not items_data:
            return JsonResponse({"error": "Add at least one item line"}, status=400)

        instance = MedicineTransfer()
        try:
            _apply_medicine_transfer_header(instance, data, request.user)
            instance.full_clean(exclude=["trnum"])
            instance.save()
            touched = _save_medicine_transfer_items(instance, items_data)
        except ValidationError as e:
            return JsonResponse({"error": " ".join(e.messages) if hasattr(e, "messages") else str(e)}, status=400)

        if not touched:
            # instance.save() already committed the header — undo it so a
            # request with no valid item lines doesn't leave an orphan.
            instance.delete()
            return JsonResponse({"error": "Add at least one item line with an Item selected"}, status=400)

        location_type = instance.from_location_type
        location_id = instance.from_warehouse_id or instance.from_farm_id
        for item_id in touched:
            _recompute_medicine_stock_chain(location_type, location_id, item_id)
        return JsonResponse({"message": "Medicine transfer created", "id": instance.id}, status=201)

    @transaction.atomic
    def put(self, request, id):
        try:
            instance = MedicineTransfer.objects.get(id=id)
        except MedicineTransfer.DoesNotExist:
            raise Http404("Medicine transfer not found")

        old_key = (instance.from_location_type, instance.from_warehouse_id or instance.from_farm_id)
        old_item_ids = set(instance.items.values_list('item_id', flat=True))
        try:
            data = json.loads(request.body)
        except json.JSONDecodeError:
            return JsonResponse({"error": "Invalid JSON"}, status=400)

        items_data = data.get("items") or []
        try:
            _apply_medicine_transfer_header(instance, data, request.user)
            instance.full_clean(exclude=["trnum"])
            instance.save()
            touched = _save_medicine_transfer_items(instance, items_data)
        except ValidationError as e:
            return JsonResponse({"error": " ".join(e.messages) if hasattr(e, "messages") else str(e)}, status=400)

        new_key = (instance.from_location_type, instance.from_warehouse_id or instance.from_farm_id)
        for item_id in old_item_ids | touched:
            _recompute_medicine_stock_chain(old_key[0], old_key[1], item_id)
            _recompute_medicine_stock_chain(new_key[0], new_key[1], item_id)
        return JsonResponse({"message": "Medicine transfer updated"})

    def delete(self, request, id):
        try:
            instance = MedicineTransfer.objects.get(id=id)
        except MedicineTransfer.DoesNotExist:
            raise Http404("Medicine transfer not found")

        location_type = instance.from_location_type
        location_id = instance.from_warehouse_id or instance.from_farm_id
        item_ids = list(instance.items.values_list('item_id', flat=True))
        instance.delete()
        for item_id in item_ids:
            _recompute_medicine_stock_chain(location_type, location_id, item_id)
        return JsonResponse({"message": "Medicine transfer deleted"})

    def _save(self, data, oid=None):
        """Same field application as put()/post(), but dict-in rather than
        request-in — what an approved change request replays."""
        instance = get_object_or_404(MedicineTransfer, id=oid) if oid else MedicineTransfer()
        old_key = (instance.from_location_type, instance.from_warehouse_id or instance.from_farm_id)
        old_item_ids = set(instance.items.values_list('item_id', flat=True)) if oid else set()
        items_data = data.get("items") or []
        if not items_data:
            raise ValidationError("Add at least one item line")
        _apply_medicine_transfer_header(instance, data, instance.created_by if oid else None)
        instance.full_clean(exclude=["trnum"])
        instance.save()
        touched = _save_medicine_transfer_items(instance, items_data)
        new_key = (instance.from_location_type, instance.from_warehouse_id or instance.from_farm_id)
        for item_id in old_item_ids | touched:
            _recompute_medicine_stock_chain(old_key[0], old_key[1], item_id)
            _recompute_medicine_stock_chain(new_key[0], new_key[1], item_id)
        return instance

    @staticmethod
    def _delete(instance):
        location_type = instance.from_location_type
        location_id = instance.from_warehouse_id or instance.from_farm_id
        item_ids = list(instance.items.values_list('item_id', flat=True))
        instance.delete()
        for item_id in item_ids:
            _recompute_medicine_stock_chain(location_type, location_id, item_id)


@login_required
def medicine_transfer_bulk_update(request):
    """Applies a shared set of header field changes to several selected
    transfers at once (list page's "Edit-Multiple"). Only keys present in
    ``fields`` are touched; the rest of each transfer is left as-is."""
    if request.method != "POST":
        return JsonResponse({"error": "POST required."}, status=405)
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)

    ids = data.get("ids") or []
    fields = data.get("fields") or {}
    if not ids:
        return JsonResponse({"error": "Select at least one transfer"}, status=400)
    if not fields:
        return JsonResponse({"error": "Select at least one field to change"}, status=400)

    allowed = {"dc_no", "from_location_type", "from_location_id", "to_location_type", "to_location_id",
               "vehicle_no", "driver_name", "transport_cost", "paid_by"}
    unknown = set(fields) - allowed
    if unknown:
        return JsonResponse({"error": f"Unsupported field(s): {', '.join(unknown)}"}, status=400)

    updated = 0
    errors = []
    with transaction.atomic():
        for instance in MedicineTransfer.objects.filter(id__in=ids):
            old_key = (instance.from_location_type, instance.from_warehouse_id or instance.from_farm_id)
            item_ids = list(instance.items.values_list('item_id', flat=True))

            if "dc_no" in fields:
                instance.dc_no = fields["dc_no"] or ""
            if "from_location_type" in fields and "from_location_id" in fields:
                from_type = fields["from_location_type"]
                from_id = fields["from_location_id"]
                instance.from_location_type = from_type
                instance.from_warehouse_id = from_id if from_type == "warehouse" else None
                instance.from_farm_id = from_id if from_type == "farm" else None
            if "to_location_type" in fields and "to_location_id" in fields:
                to_type = fields["to_location_type"]
                to_id = fields["to_location_id"]
                instance.to_location_type = to_type
                instance.to_warehouse_id = to_id if to_type == "warehouse" else None
                instance.to_farm_id = to_id if to_type == "farm" else None
            if "vehicle_no" in fields:
                instance.vehicle_no = fields["vehicle_no"] or ""
            if "driver_name" in fields:
                instance.driver_name = fields["driver_name"] or ""
            if "transport_cost" in fields:
                instance.transport_cost = Decimal(str(fields["transport_cost"] or 0))
            if "paid_by" in fields:
                instance.paid_by_id = fields["paid_by"] or None

            try:
                instance.full_clean(exclude=["trnum"])
                instance.save()
            except ValidationError as e:
                errors.append(f"{instance.trnum}: " + (" ".join(e.messages) if hasattr(e, "messages") else str(e)))
                continue

            new_key = (instance.from_location_type, instance.from_warehouse_id or instance.from_farm_id)
            if new_key != old_key:
                for item_id in item_ids:
                    _recompute_medicine_stock_chain(old_key[0], old_key[1], item_id)
                    _recompute_medicine_stock_chain(new_key[0], new_key[1], item_id)
            updated += 1

    if errors and not updated:
        return JsonResponse({"error": "; ".join(errors)}, status=400)
    response = {"message": f"Updated {updated} transfer(s)"}
    if errors:
        response["warnings"] = errors
    return JsonResponse(response)


@login_required
def medicine_transfer_item_lookup(request):
    """UOM and issue price for a selected item, for the Add form's auto-filled
    Unit / Rate fields. The rate is the Item Price Master price effective on
    the transfer's date; when none exists the form is told so it can flag it."""
    from inventory.services.pricing import item_issue_price, missing_price_message

    item_id = request.GET.get("item")
    item = Item.objects.filter(id=item_id).first() if item_id else None
    on_date = None
    raw_date = (request.GET.get("date") or "").strip()
    if raw_date:
        try:
            on_date = timezone.datetime.fromisoformat(raw_date).date()
        except ValueError:
            on_date = None
    price = item_issue_price(item, on_date)
    return JsonResponse({
        "unit": _uom_label(item.storage_uom) if item else "",
        "rate": "" if price is None else str(price),
        "price_missing": bool(item) and price is None,
        "message": missing_price_message(item, on_date) if (item and price is None) else "",
    })


@login_required
def medicine_transfer_stock_lookup(request):
    """True stock of an item at a source location (Warehouse or Farm) as of a
    date, reconciled across every transaction type.

    This used to report the running balance carried on the most recent prior
    medicine line, which ignored purchases, stock received, issues, adjustments
    and ordinary stock transfers — so the Stock column read 0 for items that
    plainly had stock.
    """
    from inventory.services.item_summary import location_item_stock

    location_type = request.GET.get("location_type")
    location_id = request.GET.get("location_id")
    item_id = request.GET.get("item")
    entry_date = request.GET.get("date")
    if not location_type or not location_id or not item_id or not entry_date:
        return JsonResponse({"stock": "0"})
    d = timezone.datetime.fromisoformat(entry_date).date()
    if location_type == "warehouse":
        stock = warehouse_item_stock(int(item_id), int(location_id), as_of_date=d)
    else:
        stock = location_item_stock(location_type, int(location_id), int(item_id), as_of_date=d)
    return JsonResponse({"stock": str(stock)})


@login_required
def medicine_transfer_farm_batches(request):
    """The Batch box beside From Location / To Location when that side is a
    Farm."""
    return _farm_batches(request)


# ---------------------------------------------------------------------------
# Inventory Adjustment (Inventory > Transactions)
# ---------------------------------------------------------------------------

def _inventory_adjustment_list_dict(header):
    loc = _location_dict(header.location_type, header.warehouse, header.farm)
    lines = list(header.items.all())
    types = sorted({l.adjustment_type for l in lines})
    rates = {l.rate for l in lines}
    return {
        "id": header.id, "date": header.date.isoformat(), "trnum": header.trnum, "bill_no": header.bill_no,
        "location_type": loc["type"], "location_id": loc["id"], "location_name": loc["name"],
        "batch": header.batch_id, "batch_name": header.batch.batch_name if header.batch_id else "",
        "chart_of_account": header.chart_of_account_id,
        "chart_of_account_label": (f"{header.chart_of_account.code} - {header.chart_of_account.description}"
                                   if header.chart_of_account_id else ""),
        "type": "/".join(types),
        "item": ", ".join(l.item.description for l in lines if l.item_id),
        "quantity": str(sum((l.quantity for l in lines), Decimal('0'))),
        "price": str(next(iter(rates))) if len(rates) == 1 else "",
        "amount": str(sum((l.amount for l in lines), Decimal('0'))),
        "attachments": [{"id": a.id, "url": a.file.url,
                        "name": a.file.name.rsplit("/", 1)[-1], "caption": a.caption}
                       for a in header.attachments.all()],
    }


def _inventory_adjustment_detail_dict(header):
    detail = _inventory_adjustment_list_dict(header)
    detail.update({
        "items": [
            {
                "id": l.id, "item": l.item_id, "item_code": l.item.item_code if l.item_id else "",
                "item_name": l.item.description if l.item_id else "",
                "unit": _uom_label(l.item.storage_uom) if l.item_id else "",
                "adjustment_type": l.adjustment_type, "quantity": str(l.quantity), "rate": str(l.rate),
                "amount": str(l.amount), "remarks": l.remarks, "stock": str(l.stock),
            }
            for l in header.items.all()
        ],
    })
    return detail


def _apply_inventory_adjustment_header(instance, data, user):
    if data.get("date"):
        instance.date = reject_future_date(timezone.datetime.fromisoformat(data["date"]).date())
    instance.bill_no = data.get("bill_no") or ""

    location_type = data.get("location_type") or "warehouse"
    location_id = data.get("location_id") or None
    instance.location_type = location_type
    instance.warehouse_id = location_id if location_type == "warehouse" else None
    instance.farm_id = location_id if location_type == "farm" else None
    instance.batch_id = data.get("batch") if location_type == "farm" else None

    instance.chart_of_account_id = data.get("chart_of_account") or None
    if not instance.pk:
        instance.created_by = user


def _save_inventory_adjustment_items(adjustment, items_data):
    """Replaces every line of ``adjustment`` with ``items_data``, computing
    each line's running stock as it goes (seeded from the last saved line
    for that item at this location, then chained locally so two lines of
    the same item within one submission stack correctly). Returns the set
    of item ids the adjustment now touches."""
    adjustment.items.all().delete()
    location_type = adjustment.location_type
    location_id = adjustment.warehouse_id or adjustment.farm_id
    running_by_item = {}
    touched_item_ids = set()
    for row in items_data:
        if not row.get("item") or not row.get("adjustment_type"):
            continue
        item_id = int(row["item"])
        adjustment_type = row["adjustment_type"]
        quantity = Decimal(str(row.get("quantity") or 0))
        rate = Decimal(str(row.get("rate") or 0))
        remarks = row.get("remarks") or ""
        if item_id not in running_by_item:
            running_by_item[item_id] = Decimal(str(
                InventoryAdjustmentItem.previous_stock(location_type, location_id, item_id, adjustment.date, None)))
        running_by_item[item_id] += quantity if adjustment_type == 'Add' else -quantity
        InventoryAdjustmentItem.objects.create(
            adjustment=adjustment, item_id=item_id, adjustment_type=adjustment_type, quantity=quantity,
            rate=rate, remarks=remarks, stock=running_by_item[item_id])
        touched_item_ids.add(item_id)
    return touched_item_ids


def _recompute_inventory_adjustment_chain(location_type, location_id, item_id):
    """Recomputes running stock for every line at this location (Warehouse or
    Farm) that touches item_id, walking chronologically from what the location
    actually holds. See _recompute_stock_transfer_chain.

    Adjustments move both ways, so the chain nets rather than subtracts."""
    if not location_type or not location_id or not item_id:
        return
    from inventory.services.item_summary import balance_excluding

    filters = {"adjustment__location_type": location_type, "item_id": item_id}
    filters["adjustment__farm_id" if location_type == "farm" else "adjustment__warehouse_id"] = location_id
    qs = InventoryAdjustmentItem.objects.filter(**filters).order_by('adjustment__date', 'id')
    applied, held_on = Decimal('0'), {}
    for r in qs:
        on = r.adjustment.date
        if on not in held_on:
            held_on[on] = balance_excluding(
                location_type, location_id, item_id, on, {"adjustment"})
        applied += r.signed_quantity
        closing = held_on[on] + applied
        if r.stock != closing:
            r.stock = closing
            r.save(update_fields=["stock"])


@method_decorator(login_required, name="dispatch")
class InventoryAdjustmentListTemplateView(View):
    def get(self, request):
        return render(request, "inventory_adjustment_list.html", {
            "categories": ItemCategory.objects.order_by("name"),
            "items": Item.objects.order_by("item_code"),
            "warehouses": warehouses_for(request.user, Warehouse.objects.order_by("name")),
            "accounts": ChartOfAccount.objects.order_by("code"),
        })


@method_decorator(login_required, name="dispatch")
class InventoryAdjustmentFormTemplateView(View):
    def get(self, request):
        keep = list(InventoryAdjustment.objects.filter(id=_edited_id(request))
                    .values_list("farm_id", flat=True))
        return render(request, "inventory_adjustment_form.html", {
            "items": Item.objects.active().order_by("item_code"),
            "warehouses": warehouses_for(request.user, Warehouse.objects.order_by("name")),
            "farms": entry_farms(request.user, keep),
            "accounts": ChartOfAccount.objects.order_by("code"),
            "today": timezone.localdate().isoformat(),
        })


@login_required
def inventory_adjustment_attachments(request, id):
    """List (GET) / upload (POST) / delete (DELETE ?attachment=<id>) proof
    filed against an Inventory Adjustment. Same pattern as
    bird_sale_receipt_attachments."""
    from user.access import user_can
    adjustment = get_object_or_404(InventoryAdjustment, id=id)
    if request.method == "GET":
        return JsonResponse([{
            "id": a.id, "url": a.file.url, "name": a.file.name.rsplit("/", 1)[-1],
            "caption": a.caption,
            "uploaded_by": a.uploaded_by.username if a.uploaded_by_id else "",
            "uploaded_at": timezone.localtime(a.uploaded_at).strftime("%d-%b-%Y %H:%M"),
        } for a in adjustment.attachments.select_related("uploaded_by")], safe=False)
    if request.method == "POST":
        if not user_can(request.user, "inventory_adjustment_list", "add"):
            return JsonResponse({"error": "Not permitted."}, status=403)
        uploads = request.FILES.getlist("files")
        if not uploads:
            return JsonResponse({"error": "Choose at least one file."}, status=400)
        caption = (request.POST.get("caption") or "").strip()
        created = [InventoryAdjustmentAttachment.objects.create(
            adjustment=adjustment, file=upload, caption=caption, uploaded_by=request.user)
            for upload in uploads]
        return JsonResponse({"message": "%d file(s) uploaded." % len(created)}, status=201)
    if request.method == "DELETE":
        if not user_can(request.user, "inventory_adjustment_list", "edit"):
            return JsonResponse({"error": "Not permitted."}, status=403)
        attachment_id = request.GET.get("attachment")
        attachment = get_object_or_404(adjustment.attachments, id=attachment_id)
        attachment.file.delete(save=False)
        attachment.delete()
        return JsonResponse({"message": "Attachment deleted."})
    return JsonResponse({"error": "Unsupported method."}, status=405)


@method_decorator(login_required, name="dispatch")
class InventoryAdjustmentAPI(View):

    def get(self, request, id=None):
        if id:
            try:
                header = InventoryAdjustment.objects.select_related(
                    "warehouse", "farm", "batch", "chart_of_account").prefetch_related(
                    "items__item", "attachments").get(id=id)
                return JsonResponse(_inventory_adjustment_detail_dict(header))
            except InventoryAdjustment.DoesNotExist:
                raise Http404("Inventory adjustment not found")

        qs = _scope_adjustment(request.user, InventoryAdjustment.objects.select_related(
            "warehouse", "farm", "batch", "chart_of_account").prefetch_related("items__item", "attachments"))
        from_date = (request.GET.get("from_date") or "").strip()
        to_date = (request.GET.get("to_date") or "").strip()
        category = (request.GET.get("category") or "").strip()
        item_id = (request.GET.get("item") or "").strip()
        warehouse_id = (request.GET.get("warehouse") or "").strip()
        if from_date:
            qs = qs.filter(date__gte=date_from_query(from_date))
        if to_date:
            qs = qs.filter(date__lte=date_from_query(to_date))
        if category:
            qs = qs.filter(items__item__category_id=category)
        if item_id:
            qs = qs.filter(items__item_id=item_id)
        if warehouse_id:
            qs = qs.filter(location_type="warehouse", warehouse_id=warehouse_id)
        rows = qs.order_by("-date", "-id").distinct()
        return JsonResponse([_inventory_adjustment_list_dict(r) for r in rows], safe=False)

    @transaction.atomic
    def post(self, request):
        try:
            data = json.loads(request.body)
        except json.JSONDecodeError:
            return JsonResponse({"error": "Invalid JSON"}, status=400)

        items_data = data.get("items") or []
        if not items_data:
            return JsonResponse({"error": "Add at least one item line"}, status=400)

        instance = InventoryAdjustment()
        try:
            _apply_inventory_adjustment_header(instance, data, request.user)
            instance.full_clean(exclude=["trnum"])
            instance.save()
            touched = _save_inventory_adjustment_items(instance, items_data)
        except ValidationError as e:
            return JsonResponse({"error": " ".join(e.messages) if hasattr(e, "messages") else str(e)}, status=400)

        if not touched:
            # instance.save() already committed the header — undo it so a
            # request with no valid item lines doesn't leave an orphan.
            instance.delete()
            return JsonResponse(
                {"error": "Add at least one item line with an Item and Add/Deduct selected"}, status=400)

        location_id = instance.warehouse_id or instance.farm_id
        for item_id in touched:
            _recompute_inventory_adjustment_chain(instance.location_type, location_id, item_id)
        return JsonResponse({"message": "Inventory adjustment created", "id": instance.id}, status=201)

    @transaction.atomic
    def put(self, request, id):
        try:
            instance = InventoryAdjustment.objects.get(id=id)
        except InventoryAdjustment.DoesNotExist:
            raise Http404("Inventory adjustment not found")

        old_key = (instance.location_type, instance.warehouse_id or instance.farm_id)
        old_item_ids = set(instance.items.values_list('item_id', flat=True))
        try:
            data = json.loads(request.body)
        except json.JSONDecodeError:
            return JsonResponse({"error": "Invalid JSON"}, status=400)

        items_data = data.get("items") or []
        try:
            _apply_inventory_adjustment_header(instance, data, request.user)
            instance.full_clean(exclude=["trnum"])
            instance.save()
            touched = _save_inventory_adjustment_items(instance, items_data)
        except ValidationError as e:
            return JsonResponse({"error": " ".join(e.messages) if hasattr(e, "messages") else str(e)}, status=400)

        new_key = (instance.location_type, instance.warehouse_id or instance.farm_id)
        for item_id in old_item_ids | touched:
            _recompute_inventory_adjustment_chain(old_key[0], old_key[1], item_id)
            _recompute_inventory_adjustment_chain(new_key[0], new_key[1], item_id)
        return JsonResponse({"message": "Inventory adjustment updated"})

    def delete(self, request, id):
        try:
            instance = InventoryAdjustment.objects.get(id=id)
        except InventoryAdjustment.DoesNotExist:
            raise Http404("Inventory adjustment not found")

        location_type = instance.location_type
        location_id = instance.warehouse_id or instance.farm_id
        item_ids = list(instance.items.values_list('item_id', flat=True))
        instance.delete()
        for item_id in item_ids:
            _recompute_inventory_adjustment_chain(location_type, location_id, item_id)
        return JsonResponse({"message": "Inventory adjustment deleted"})

    def _save(self, data, oid=None):
        """Same field application as put()/post(), but dict-in rather than
        request-in — what an approved change request replays."""
        instance = get_object_or_404(InventoryAdjustment, id=oid) if oid else InventoryAdjustment()
        old_key = (instance.location_type, instance.warehouse_id or instance.farm_id)
        old_item_ids = set(instance.items.values_list('item_id', flat=True)) if oid else set()
        items_data = data.get("items") or []
        if not items_data:
            raise ValidationError("Add at least one item line")
        _apply_inventory_adjustment_header(instance, data, instance.created_by if oid else None)
        instance.full_clean(exclude=["trnum"])
        instance.save()
        touched = _save_inventory_adjustment_items(instance, items_data)
        new_key = (instance.location_type, instance.warehouse_id or instance.farm_id)
        for item_id in old_item_ids | touched:
            _recompute_inventory_adjustment_chain(old_key[0], old_key[1], item_id)
            _recompute_inventory_adjustment_chain(new_key[0], new_key[1], item_id)
        return instance

    @staticmethod
    def _delete(instance):
        location_type = instance.location_type
        location_id = instance.warehouse_id or instance.farm_id
        item_ids = list(instance.items.values_list('item_id', flat=True))
        instance.delete()
        for item_id in item_ids:
            _recompute_inventory_adjustment_chain(location_type, location_id, item_id)


@login_required
def inventory_adjustment_item_lookup(request):
    """UOM and default rate for a selected item, for the Add form's
    auto-filled Unit / Rate fields."""
    item_id = request.GET.get("item")
    item = Item.objects.filter(id=item_id).first() if item_id else None
    return JsonResponse({
        "unit": _uom_label(item.storage_uom) if item else "",
        "rate": str(item.standard_cost_per_unit) if item else "0",
    })


@login_required
def inventory_adjustment_stock_lookup(request):
    """Opening stock of an item at a location (Warehouse or Farm) as of a
    given date — the closing balance of the most recent saved line before
    that date (0 if none)."""
    location_type = request.GET.get("location_type")
    location_id = request.GET.get("location_id")
    item_id = request.GET.get("item")
    entry_date = request.GET.get("date")
    if not location_type or not location_id or not item_id or not entry_date:
        return JsonResponse({"stock": "0"})
    d = timezone.datetime.fromisoformat(entry_date).date()
    stock = InventoryAdjustmentItem.previous_stock(location_type, int(location_id), int(item_id), d, None)
    return JsonResponse({"stock": str(stock)})


@login_required
def inventory_adjustment_farm_batches(request):
    """The Batch box beside Location when it is a Farm."""
    return _farm_batches(request)


# ---------------------------------------------------------------------------
# Stock Issued (Inventory > Transactions)
# ---------------------------------------------------------------------------

def _stock_issue_list_dict(header):
    lines = list(header.items.all())
    rates = {l.rate for l in lines}
    locations = []
    for l in lines:
        loc = _location_dict(l.location_type, l.warehouse, l.farm)
        if loc["name"] and loc["name"] not in locations:
            locations.append(loc["name"])
    return {
        "id": header.id, "date": header.date.isoformat(), "trnum": header.trnum,
        "chart_of_account": header.chart_of_account_id,
        "chart_of_account_label": (f"{header.chart_of_account.code} - {header.chart_of_account.description}"
                                   if header.chart_of_account_id else ""),
        "item": ", ".join(l.item.description for l in lines if l.item_id),
        "quantity": str(sum((l.quantity for l in lines), Decimal('0'))),
        "price": str(next(iter(rates))) if len(rates) == 1 else "",
        "amount": str(sum((l.amount for l in lines), Decimal('0'))),
        "farm_warehouse": ", ".join(locations),
        "attachments": [{"id": a.id, "url": a.file.url,
                        "name": a.file.name.rsplit("/", 1)[-1], "caption": a.caption}
                       for a in header.attachments.all()],
    }


def _stock_issue_detail_dict(header):
    detail = _stock_issue_list_dict(header)
    detail.update({
        "items": [
            {
                "id": l.id, "item": l.item_id, "item_code": l.item.item_code if l.item_id else "",
                "item_name": l.item.description if l.item_id else "",
                "unit": _uom_label(l.item.storage_uom) if l.item_id else "",
                "quantity": str(l.quantity), "rate": str(l.rate), "amount": str(l.amount),
                "location_type": l.location_type,
                "location_id": (l.farm_id if l.location_type == 'farm' else l.warehouse_id),
                "location_name": _location_dict(l.location_type, l.warehouse, l.farm)["name"],
                "batch": l.batch_id, "batch_name": l.batch.batch_name if l.batch_id else "",
                "remarks": l.remarks,
            }
            for l in header.items.all()
        ],
    })
    return detail


def _apply_stock_issue_header(instance, data, user):
    if data.get("date"):
        instance.date = reject_future_date(timezone.datetime.fromisoformat(data["date"]).date())
    instance.chart_of_account_id = data.get("chart_of_account") or None
    if not instance.pk:
        instance.created_by = user


def _save_stock_issue_items(issue, items_data):
    """Replaces every line of ``issue`` with ``items_data``. Returns the
    number of valid lines created. Rejects (ValidationError) any warehouse
    line that would drive that item's warehouse stock negative — this issue's
    own old lines are already deleted above, so they don't count against it,
    and multiple lines drawing on the same warehouse+item within one
    submission are tracked cumulatively via ``consumed``."""
    from collections import defaultdict

    from inventory.services.valuation import compute_issue_rate

    issue.items.all().delete()
    consumed = defaultdict(lambda: Decimal("0"))  # (warehouse_id, item_id) -> qty taken so far this submission
    created = 0
    for row in items_data:
        location_type = row.get("location_type") or "warehouse"
        location_id = row.get("location_id") or None
        if not row.get("item") or not location_id:
            continue
        item_id = int(row["item"])
        quantity = Decimal(str(row.get("quantity") or 0))
        remarks = row.get("remarks") or ""
        batch_id = row.get("batch") if location_type == "farm" else None
        item = Item.objects.get(id=item_id)

        if location_type == "warehouse":
            wh_id = int(location_id)
            if quantity > 0:
                available = warehouse_item_stock(item_id, wh_id, as_of_date=issue.date,
                                                 exclude_issue_id=issue.pk)
                remaining = available - consumed[(wh_id, item_id)]
                if quantity > remaining:
                    wh = Warehouse.objects.get(id=location_id)
                    raise ValidationError(
                        f"Not enough stock: only {remaining} of {item} available at "
                        f"{wh} as of {issue.date} — cannot issue {quantity}.")
            # Cost this issue by the item's valuation method (authoritative for
            # management/COGS reporting), drawing down cumulatively within this
            # submission via ``consumed``.
            rate = compute_issue_rate(item, wh_id, issue.date, quantity,
                                      exclude_issue_id=issue.pk,
                                      prior_consumed=consumed[(wh_id, item_id)])
            if quantity > 0:
                consumed[(wh_id, item_id)] += quantity
        else:
            # Farm-location issue: no warehouse cost pool, use standard cost.
            rate = compute_issue_rate(item, None, issue.date, quantity)

        StockIssueItem.objects.create(
            issue=issue, item_id=item_id, quantity=quantity, rate=rate, remarks=remarks,
            location_type=location_type,
            warehouse_id=location_id if location_type == "warehouse" else None,
            farm_id=location_id if location_type == "farm" else None,
            batch_id=batch_id,
        )
        created += 1
    return created


@method_decorator(login_required, name="dispatch")
class StockIssueListTemplateView(View):
    def get(self, request):
        return render(request, "stock_issued_list.html", {
            "categories": ItemCategory.objects.order_by("name"),
            "items": Item.objects.order_by("item_code"),
            "warehouses": warehouses_for(request.user, Warehouse.objects.order_by("name")),
        })


@method_decorator(login_required, name="dispatch")
class StockIssueFormTemplateView(View):
    def get(self, request):
        keep = list(StockIssueItem.objects.filter(issue_id=_edited_id(request))
                    .values_list("farm_id", flat=True))
        return render(request, "stock_issued_form.html", {
            "items": Item.objects.active().order_by("item_code"),
            "warehouses": warehouses_for(request.user, Warehouse.objects.order_by("name")),
            "farms": entry_farms(request.user, keep),
            "accounts": ChartOfAccount.objects.order_by("code"),
            "today": timezone.localdate().isoformat(),
        })


@login_required
def stock_issue_attachments(request, id):
    """List (GET) / upload (POST) / delete (DELETE ?attachment=<id>) proof
    filed against a Stock Issue. Same pattern as bird_sale_receipt_attachments."""
    from user.access import user_can
    issue = get_object_or_404(StockIssue, id=id)
    if request.method == "GET":
        return JsonResponse([{
            "id": a.id, "url": a.file.url, "name": a.file.name.rsplit("/", 1)[-1],
            "caption": a.caption,
            "uploaded_by": a.uploaded_by.username if a.uploaded_by_id else "",
            "uploaded_at": timezone.localtime(a.uploaded_at).strftime("%d-%b-%Y %H:%M"),
        } for a in issue.attachments.select_related("uploaded_by")], safe=False)
    if request.method == "POST":
        if not user_can(request.user, "stock_issue_list", "add"):
            return JsonResponse({"error": "Not permitted."}, status=403)
        uploads = request.FILES.getlist("files")
        if not uploads:
            return JsonResponse({"error": "Choose at least one file."}, status=400)
        caption = (request.POST.get("caption") or "").strip()
        created = [StockIssueAttachment.objects.create(
            issue=issue, file=upload, caption=caption, uploaded_by=request.user)
            for upload in uploads]
        return JsonResponse({"message": "%d file(s) uploaded." % len(created)}, status=201)
    if request.method == "DELETE":
        if not user_can(request.user, "stock_issue_list", "edit"):
            return JsonResponse({"error": "Not permitted."}, status=403)
        attachment_id = request.GET.get("attachment")
        attachment = get_object_or_404(issue.attachments, id=attachment_id)
        attachment.file.delete(save=False)
        attachment.delete()
        return JsonResponse({"message": "Attachment deleted."})
    return JsonResponse({"error": "Unsupported method."}, status=405)


@method_decorator(login_required, name="dispatch")
class StockIssueAPI(View):

    def get(self, request, id=None):
        if id:
            try:
                header = StockIssue.objects.select_related("chart_of_account").prefetch_related(
                    "items__item", "items__warehouse", "items__farm", "items__batch", "attachments").get(id=id)
                return JsonResponse(_stock_issue_detail_dict(header))
            except StockIssue.DoesNotExist:
                raise Http404("Stock issue not found")

        qs = _scope_by_items(request.user, StockIssue.objects.select_related(
            "chart_of_account").prefetch_related(
            "items__item", "items__warehouse", "items__farm", "items__batch", "attachments"))
        from_date = (request.GET.get("from_date") or "").strip()
        to_date = (request.GET.get("to_date") or "").strip()
        category = (request.GET.get("category") or "").strip()
        item_id = (request.GET.get("item") or "").strip()
        warehouse_id = (request.GET.get("warehouse") or "").strip()
        if from_date:
            qs = qs.filter(date__gte=date_from_query(from_date))
        if to_date:
            qs = qs.filter(date__lte=date_from_query(to_date))
        if category:
            qs = qs.filter(items__item__category_id=category)
        if item_id:
            qs = qs.filter(items__item_id=item_id)
        if warehouse_id:
            qs = qs.filter(items__location_type="warehouse", items__warehouse_id=warehouse_id)
        rows = qs.order_by("-date", "-id").distinct()
        return JsonResponse([_stock_issue_list_dict(r) for r in rows], safe=False)

    @transaction.atomic
    def post(self, request):
        try:
            data = json.loads(request.body)
        except json.JSONDecodeError:
            return JsonResponse({"error": "Invalid JSON"}, status=400)

        items_data = data.get("items") or []
        if not items_data:
            return JsonResponse({"error": "Add at least one item line"}, status=400)

        instance = StockIssue()
        try:
            _apply_stock_issue_header(instance, data, request.user)
            instance.full_clean(exclude=["trnum"])
            instance.save()
            created = _save_stock_issue_items(instance, items_data)
        except ValidationError as e:
            return JsonResponse({"error": " ".join(e.messages) if hasattr(e, "messages") else str(e)}, status=400)

        if not created:
            # instance.save() already committed the header — undo it so a
            # request with no valid item lines doesn't leave an orphan.
            instance.delete()
            return JsonResponse(
                {"error": "Add at least one item line with an Item and Location selected"}, status=400)
        return JsonResponse({"message": "Stock issue created", "id": instance.id}, status=201)

    @transaction.atomic
    def put(self, request, id):
        try:
            instance = StockIssue.objects.get(id=id)
        except StockIssue.DoesNotExist:
            raise Http404("Stock issue not found")

        try:
            data = json.loads(request.body)
        except json.JSONDecodeError:
            return JsonResponse({"error": "Invalid JSON"}, status=400)

        items_data = data.get("items") or []
        try:
            _apply_stock_issue_header(instance, data, request.user)
            instance.full_clean(exclude=["trnum"])
            instance.save()
            created = _save_stock_issue_items(instance, items_data)
        except ValidationError as e:
            return JsonResponse({"error": " ".join(e.messages) if hasattr(e, "messages") else str(e)}, status=400)

        if not created:
            return JsonResponse(
                {"error": "Add at least one item line with an Item and Location selected"}, status=400)
        return JsonResponse({"message": "Stock issue updated"})

    def delete(self, request, id):
        try:
            instance = StockIssue.objects.get(id=id)
        except StockIssue.DoesNotExist:
            raise Http404("Stock issue not found")
        instance.delete()
        return JsonResponse({"message": "Stock issue deleted"})

    def _save(self, data, oid=None):
        """Same field application as put()/post(), but dict-in rather than
        request-in. No recompute chain to re-run afterward — unlike Stock
        Transfer/Medicine Transfer/Inventory Adjustment, availability here is
        checked live against other transactions at save time rather than
        cached in a stored running-balance column, so a plain delete (the
        registry's default when no "delete" handler is given) is safe."""
        instance = get_object_or_404(StockIssue, id=oid) if oid else StockIssue()
        items_data = data.get("items") or []
        if not items_data:
            raise ValidationError("Add at least one item line")
        _apply_stock_issue_header(instance, data, instance.created_by if oid else None)
        instance.full_clean(exclude=["trnum"])
        instance.save()
        created = _save_stock_issue_items(instance, items_data)
        if not created:
            raise ValidationError("Add at least one item line with an Item and Location selected")
        return instance


@login_required
def stock_issue_item_lookup(request):
    """UOM and valuation-method rate for a selected item, for the Add form's
    auto-filled Unit / Rate fields. When a warehouse Location and date are
    given the rate is the item's valuation-method cost there; otherwise it
    falls back to the item's standard cost."""
    from inventory.services.valuation import compute_issue_rate

    item_id = request.GET.get("item")
    item = Item.objects.filter(id=item_id).first() if item_id else None
    if not item:
        return JsonResponse({"unit": "", "rate": "0", "method": ""})

    location_type = request.GET.get("location_type") or "warehouse"
    location_id = request.GET.get("location_id") or None
    quantity = request.GET.get("quantity") or 0
    as_of = request.GET.get("date") or None
    if as_of:
        try:
            as_of = timezone.datetime.fromisoformat(as_of).date()
        except ValueError:
            as_of = None

    warehouse_id = int(location_id) if (location_type == "warehouse" and location_id) else None
    rate = compute_issue_rate(item, warehouse_id, as_of, quantity)
    return JsonResponse({
        "unit": _uom_label(item.storage_uom),
        "rate": str(rate),
        "method": item.valuation_method,
    })


@login_required
def stock_issue_farm_batches(request):
    """The Batch box on a line whose Location is a Farm."""
    return _farm_batches(request)


# ---------------------------------------------------------------------------
# Stock Received (Inventory > Transactions)
# ---------------------------------------------------------------------------

def _stock_receive_list_dict(header):
    lines = list(header.items.all())
    rates = {l.rate for l in lines}
    locations = []
    for l in lines:
        loc = _location_dict(l.location_type, l.warehouse, l.farm)
        if loc["name"] and loc["name"] not in locations:
            locations.append(loc["name"])
    return {
        "id": header.id, "date": header.date.isoformat(), "trnum": header.trnum,
        "chart_of_account": header.chart_of_account_id,
        "chart_of_account_label": (f"{header.chart_of_account.code} - {header.chart_of_account.description}"
                                   if header.chart_of_account_id else ""),
        "item": ", ".join(l.item.description for l in lines if l.item_id),
        "quantity": str(sum((l.quantity for l in lines), Decimal('0'))),
        "price": str(next(iter(rates))) if len(rates) == 1 else "",
        "amount": str(sum((l.amount for l in lines), Decimal('0'))),
        "farm_warehouse": ", ".join(locations),
        "attachments": [{"id": a.id, "url": a.file.url,
                        "name": a.file.name.rsplit("/", 1)[-1], "caption": a.caption}
                       for a in header.attachments.all()],
    }


def _stock_receive_detail_dict(header):
    detail = _stock_receive_list_dict(header)
    detail.update({
        "items": [
            {
                "id": l.id, "item": l.item_id, "item_code": l.item.item_code if l.item_id else "",
                "item_name": l.item.description if l.item_id else "",
                "unit": _uom_label(l.item.storage_uom) if l.item_id else "",
                "quantity": str(l.quantity), "rate": str(l.rate), "amount": str(l.amount),
                "location_type": l.location_type,
                "location_id": (l.farm_id if l.location_type == 'farm' else l.warehouse_id),
                "location_name": _location_dict(l.location_type, l.warehouse, l.farm)["name"],
                "batch": l.batch_id, "batch_name": l.batch.batch_name if l.batch_id else "",
                "remarks": l.remarks,
            }
            for l in header.items.all()
        ],
    })
    return detail


def _apply_stock_receive_header(instance, data, user):
    if data.get("date"):
        instance.date = reject_future_date(timezone.datetime.fromisoformat(data["date"]).date())
    instance.chart_of_account_id = data.get("chart_of_account") or None
    if not instance.pk:
        instance.created_by = user


def _save_stock_receive_items(receive, items_data):
    """Replaces every line of ``receive`` with ``items_data``. Returns the
    number of valid lines created."""
    receive.items.all().delete()
    created = 0
    for row in items_data:
        location_type = row.get("location_type") or "warehouse"
        location_id = row.get("location_id") or None
        if not row.get("item") or not location_id:
            continue
        item_id = int(row["item"])
        quantity = Decimal(str(row.get("quantity") or 0))
        rate = Decimal(str(row.get("rate") or 0))
        remarks = row.get("remarks") or ""
        batch_id = row.get("batch") if location_type == "farm" else None
        StockReceiveItem.objects.create(
            receive=receive, item_id=item_id, quantity=quantity, rate=rate, remarks=remarks,
            location_type=location_type,
            warehouse_id=location_id if location_type == "warehouse" else None,
            farm_id=location_id if location_type == "farm" else None,
            batch_id=batch_id,
        )
        created += 1
    return created


@method_decorator(login_required, name="dispatch")
class StockReceiveListTemplateView(View):
    def get(self, request):
        return render(request, "stock_received_list.html", {
            "categories": ItemCategory.objects.order_by("name"),
            "items": Item.objects.order_by("item_code"),
            "warehouses": warehouses_for(request.user, Warehouse.objects.order_by("name")),
        })


@method_decorator(login_required, name="dispatch")
class StockReceiveFormTemplateView(View):
    def get(self, request):
        keep = list(StockReceiveItem.objects.filter(receive_id=_edited_id(request))
                    .values_list("farm_id", flat=True))
        return render(request, "stock_received_form.html", {
            "items": Item.objects.active().order_by("item_code"),
            "warehouses": warehouses_for(request.user, Warehouse.objects.order_by("name")),
            "farms": entry_farms(request.user, keep),
            "accounts": ChartOfAccount.objects.order_by("code"),
            "today": timezone.localdate().isoformat(),
        })


@login_required
def stock_receive_attachments(request, id):
    """List (GET) / upload (POST) / delete (DELETE ?attachment=<id>) proof
    filed against a Stock Received entry. Same pattern as
    bird_sale_receipt_attachments."""
    from user.access import user_can
    receive = get_object_or_404(StockReceive, id=id)
    if request.method == "GET":
        return JsonResponse([{
            "id": a.id, "url": a.file.url, "name": a.file.name.rsplit("/", 1)[-1],
            "caption": a.caption,
            "uploaded_by": a.uploaded_by.username if a.uploaded_by_id else "",
            "uploaded_at": timezone.localtime(a.uploaded_at).strftime("%d-%b-%Y %H:%M"),
        } for a in receive.attachments.select_related("uploaded_by")], safe=False)
    if request.method == "POST":
        if not user_can(request.user, "stock_receive_list", "add"):
            return JsonResponse({"error": "Not permitted."}, status=403)
        uploads = request.FILES.getlist("files")
        if not uploads:
            return JsonResponse({"error": "Choose at least one file."}, status=400)
        caption = (request.POST.get("caption") or "").strip()
        created = [StockReceiveAttachment.objects.create(
            receive=receive, file=upload, caption=caption, uploaded_by=request.user)
            for upload in uploads]
        return JsonResponse({"message": "%d file(s) uploaded." % len(created)}, status=201)
    if request.method == "DELETE":
        if not user_can(request.user, "stock_receive_list", "edit"):
            return JsonResponse({"error": "Not permitted."}, status=403)
        attachment_id = request.GET.get("attachment")
        attachment = get_object_or_404(receive.attachments, id=attachment_id)
        attachment.file.delete(save=False)
        attachment.delete()
        return JsonResponse({"message": "Attachment deleted."})
    return JsonResponse({"error": "Unsupported method."}, status=405)


@method_decorator(login_required, name="dispatch")
class StockReceiveAPI(View):

    def get(self, request, id=None):
        if id:
            try:
                header = StockReceive.objects.select_related("chart_of_account").prefetch_related(
                    "items__item", "items__warehouse", "items__farm", "items__batch", "attachments").get(id=id)
                return JsonResponse(_stock_receive_detail_dict(header))
            except StockReceive.DoesNotExist:
                raise Http404("Stock receive not found")

        qs = _scope_by_items(request.user, StockReceive.objects.select_related(
            "chart_of_account").prefetch_related(
            "items__item", "items__warehouse", "items__farm", "items__batch", "attachments"))
        from_date = (request.GET.get("from_date") or "").strip()
        to_date = (request.GET.get("to_date") or "").strip()
        category = (request.GET.get("category") or "").strip()
        item_id = (request.GET.get("item") or "").strip()
        warehouse_id = (request.GET.get("warehouse") or "").strip()
        if from_date:
            qs = qs.filter(date__gte=date_from_query(from_date))
        if to_date:
            qs = qs.filter(date__lte=date_from_query(to_date))
        if category:
            qs = qs.filter(items__item__category_id=category)
        if item_id:
            qs = qs.filter(items__item_id=item_id)
        if warehouse_id:
            qs = qs.filter(items__location_type="warehouse", items__warehouse_id=warehouse_id)
        rows = qs.order_by("-date", "-id").distinct()
        return JsonResponse([_stock_receive_list_dict(r) for r in rows], safe=False)

    @transaction.atomic
    def post(self, request):
        try:
            data = json.loads(request.body)
        except json.JSONDecodeError:
            return JsonResponse({"error": "Invalid JSON"}, status=400)

        items_data = data.get("items") or []
        if not items_data:
            return JsonResponse({"error": "Add at least one item line"}, status=400)

        instance = StockReceive()
        try:
            _apply_stock_receive_header(instance, data, request.user)
            instance.full_clean(exclude=["trnum"])
            instance.save()
            created = _save_stock_receive_items(instance, items_data)
        except ValidationError as e:
            return JsonResponse({"error": " ".join(e.messages) if hasattr(e, "messages") else str(e)}, status=400)

        if not created:
            # instance.save() already committed the header — undo it so a
            # request with no valid item lines doesn't leave an orphan.
            instance.delete()
            return JsonResponse(
                {"error": "Add at least one item line with an Item and Location selected"}, status=400)
        return JsonResponse({"message": "Stock receive created", "id": instance.id}, status=201)

    @transaction.atomic
    def put(self, request, id):
        try:
            instance = StockReceive.objects.get(id=id)
        except StockReceive.DoesNotExist:
            raise Http404("Stock receive not found")

        try:
            data = json.loads(request.body)
        except json.JSONDecodeError:
            return JsonResponse({"error": "Invalid JSON"}, status=400)

        items_data = data.get("items") or []
        try:
            _apply_stock_receive_header(instance, data, request.user)
            instance.full_clean(exclude=["trnum"])
            instance.save()
            created = _save_stock_receive_items(instance, items_data)
        except ValidationError as e:
            return JsonResponse({"error": " ".join(e.messages) if hasattr(e, "messages") else str(e)}, status=400)

        if not created:
            return JsonResponse(
                {"error": "Add at least one item line with an Item and Location selected"}, status=400)
        return JsonResponse({"message": "Stock receive updated"})

    def delete(self, request, id):
        try:
            instance = StockReceive.objects.get(id=id)
        except StockReceive.DoesNotExist:
            raise Http404("Stock receive not found")
        instance.delete()
        return JsonResponse({"message": "Stock receive deleted"})

    def _save(self, data, oid=None):
        """Same field application as put()/post(), but dict-in rather than
        request-in. No running-balance column here either (see StockIssue's
        _save) — a plain delete is safe."""
        instance = get_object_or_404(StockReceive, id=oid) if oid else StockReceive()
        items_data = data.get("items") or []
        if not items_data:
            raise ValidationError("Add at least one item line")
        _apply_stock_receive_header(instance, data, instance.created_by if oid else None)
        instance.full_clean(exclude=["trnum"])
        instance.save()
        created = _save_stock_receive_items(instance, items_data)
        if not created:
            raise ValidationError("Add at least one item line with an Item and Location selected")
        return instance


@login_required
def stock_receive_item_lookup(request):
    """UOM and default rate for a selected item, for the Add form's
    auto-filled Unit / Rate fields."""
    item_id = request.GET.get("item")
    item = Item.objects.filter(id=item_id).first() if item_id else None
    return JsonResponse({
        "unit": _uom_label(item.storage_uom) if item else "",
        "rate": str(item.standard_cost_per_unit) if item else "0",
    })


@login_required
def stock_receive_farm_batches(request):
    """The Batch box on a line whose Location is a Farm."""
    return _farm_batches(request)


def _location_label(location):
    """A warehouse has `name`, a farm has `farm_name`; the page wants one
    label whichever it is looking at."""
    if location is None:
        return ""
    return getattr(location, "farm_name", None) or getattr(location, "name", "")


@login_required
def item_ledger_report(request):
    """Inventory > Reports > Item Ledger — an item's full stock movement at one
    stock point over a date range. A farm is one as much as a warehouse is:
    feed and medicine sit there for weeks, and a farm was previously visible
    only as the far side of somebody else's transfer.

    Over the range: opening stock, every IN (purchase received,
    transfer in, stock received, 'Add' adjustment) and OUT (transfer out, stock
    issued, 'Deduct' adjustment) movement, and the running closing quantity /
    weighted-average price / value after each one."""
    from django.utils.dateparse import parse_date
    from account.models import CompanyProfile
    from inventory.services.valuation import item_ledger

    item_id = (request.GET.get("item") or "").strip()
    warehouse_id = (request.GET.get("warehouse") or "").strip()
    # One select, two kinds of stock point: the option carries its own type,
    # as "farm:5" or "warehouse:12". A single control is what the label on the
    # page has always promised ("Farm/Sector"), and it keeps the two lists from
    # being separately settable into a contradiction.
    #
    # The bare ?warehouse= form still works — it is what every existing link,
    # bookmark and Excel export on this page uses.
    location_raw = (request.GET.get("location") or "").strip()
    if ":" in location_raw:
        location_type, _, loc_id = location_raw.partition(":")
        location_type = location_type.strip().lower()
    else:
        location_type, loc_id = "warehouse", (location_raw or warehouse_id)
    if location_type not in ("warehouse", "farm"):
        location_type = "warehouse"
    farm_id = loc_id if location_type == "farm" else ""
    warehouse_id = loc_id if location_type == "warehouse" else ""
    from_date = (request.GET.get("from_date") or "").strip()
    to_date = (request.GET.get("to_date") or "").strip()
    export = (request.GET.get("export") or "").strip().lower()

    item = Item.objects.filter(id=item_id).first() if item_id.isdigit() else None
    # Scoped: a querystring is not a permission, so a location outside the
    # user's scope resolves to None rather than being read.
    warehouse = (warehouses_for(request.user).filter(id=warehouse_id).first()
                 if warehouse_id.isdigit() else None)
    # A farm holds stock the same way a store does — feed and medicine sit
    # there for weeks — so it gets a ledger of its own rather than being
    # visible only as the far side of somebody else's transfer.
    farm = (farms_for(request.user, BroilerFarm.objects.all())
            .filter(id=farm_id).first() if farm_id.isdigit() else None)
    location = farm if location_type == "farm" else warehouse
    fd = date_from_query(from_date)
    td = date_from_query(to_date)

    ledger = None
    if item and location:
        ledger = item_ledger(item.id, location.id, from_date=fd, to_date=td,
                             location_type=location_type)

    criteria = ""
    if location:
        criteria = "From: %s   To: %s   Item: %s   %s: %s" % (
            from_date or "Beginning", to_date or "Date",
            item.description if item else "All",
            "Farm" if location_type == "farm" else "Warehouse",
            _location_label(location))

    context = {
        "items": Item.objects.select_related("storage_uom").order_by("description"),
        "warehouses": warehouses_for(request.user, Warehouse.objects.order_by("name")),
        "farms": farms_for(request.user, BroilerFarm.objects.order_by("farm_name")),
        "item": item, "warehouse": warehouse, "farm": farm,
        "location": location, "location_type": location_type,
        # What the select posts back, so the chosen option stays chosen.
        "location_key": f"{location_type}:{loc_id}" if loc_id else "",
        "location_name": _location_label(location), "criteria": criteria,
        "item_id": item_id, "warehouse_id": warehouse_id, "farm_id": farm_id,
        "from_date": from_date, "to_date": to_date,
        "ledger": ledger,
        "uom": _uom_label(item.storage_uom) if item else "",
        "company": CompanyProfile.get_solo(),
    }
    if export == "excel" and ledger:
        return _item_ledger_excel(context)
    return render(request, "item_ledger_report.html", context)


def _item_ledger_excel(ctx):
    """Stream the Item Ledger as an .xlsx workbook (openpyxl)."""
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    from django.http import HttpResponse

    ledger, item, warehouse = ctx["ledger"], ctx["item"], ctx["warehouse"]
    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Item Ledger"

    bold = Font(bold=True)
    head_font = Font(bold=True, color="FFFFFF")
    head_fill = PatternFill("solid", fgColor="1B3A6B")
    centre = Alignment(horizontal="center")

    ws.append([ctx["company"].name if ctx["company"] else ""])
    ws["A1"].font = Font(bold=True, size=14)
    ws.append([f"Item Ledger Report — {item.description} @ {warehouse.name}"])
    ws["A2"].font = bold
    ws.append([f"Period: {ctx['from_date'] or 'Beginning'} to {ctx['to_date'] or 'Date'}"])
    ws.append([])

    headers = ["Sl. No.", "Date", "Type", "Trnum", "Location", "Remarks",
               "IN Qty", "IN Price", "IN Amount",
               "OUT Qty", "OUT Price", "OUT Amount",
               "Closing Qty", "Closing Price", "Closing Amount"]
    ws.append(headers)
    for col in range(1, len(headers) + 1):
        cell = ws.cell(row=ws.max_row, column=col)
        cell.font = head_font
        cell.fill = head_fill
        cell.alignment = centre

    def num(v):
        return float(v) if v is not None else None

    op = ledger["opening"]
    ws.append(["", "", "Opening Stock", "", "", "", num(op["qty"]), num(op["price"]), num(op["amount"]),
               None, None, None, num(op["qty"]), num(op["price"]), num(op["amount"])])
    for cell in ws[ws.max_row]:
        cell.font = bold

    for i, r in enumerate(ledger["rows"], start=1):
        ws.append([i, r["date"].strftime("%d-%m-%Y") if r["date"] else "", r["type"], r["trnum"],
                   r["location"], r["remarks"],
                   num(r["in_qty"]), num(r["in_price"]), num(r["in_amount"]),
                   num(r["out_qty"]), num(r["out_price"]), num(r["out_amount"]),
                   num(r["close_qty"]), num(r["close_price"]), num(r["close_amount"])])

    t, cl = ledger["totals"], ledger["closing"]
    ws.append(["", "", "Total", "", "", "",
               num(t["in_qty"]), None, num(t["in_amount"]),
               num(t["out_qty"]), None, num(t["out_amount"]),
               num(cl["qty"]), num(cl["price"]), num(cl["amount"])])
    for cell in ws[ws.max_row]:
        cell.font = bold

    for col, width in enumerate([8, 12, 18, 18, 30, 28, 12, 10, 14, 12, 10, 14, 12, 10, 14], start=1):
        ws.column_dimensions[get_column_letter(col)].width = width

    response = HttpResponse(
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response["Content-Disposition"] = 'attachment; filename="item_ledger_report.xlsx"'
    wb.save(response)
    return response


def _st_bag_figures(transfer):
    """(bag_qty, price_per_bag, amount) for a transfer line.

    ``rate`` is stored per storage unit (e.g. per kg), so the line's value is
    quantity x rate. Bagged items additionally show how many bags that is and
    the equivalent price per bag; unbagged items report 0 bags and the plain
    per-unit rate.
    """
    qty = Decimal(str(transfer.quantity or 0))
    rate = Decimal(str(transfer.rate or 0))
    kg_per_bag = transfer.item.kg_per_bag if transfer.item_id else None
    amount = qty * rate
    if kg_per_bag and Decimal(str(kg_per_bag)) > 0:
        kpb = Decimal(str(kg_per_bag))
        return (qty / kpb), (rate * kpb), amount
    return Decimal("0"), rate, amount


def _st_batch_no(batch):
    """Trailing sequence of a batch name (AKB-0215-3 -> 3)."""
    if not batch or not batch.batch_name:
        return ""
    tail = batch.batch_name.rsplit("-", 1)[-1]
    return tail if tail.isdigit() else ""


@login_required
def stock_transfer_report(request):
    """Inventory > Reports > Stock Transfer Report — every stock transfer in a
    date range with its from/to location (Warehouse or Farm, with farm code and
    batch), item, quantity/bags/price/value, vehicle, driver and the user who
    recorded it."""
    from django.utils.dateparse import parse_date
    from account.models import CompanyProfile

    def g(key):
        return (request.GET.get(key) or "").strip()

    from_date, to_date = g("from_date"), g("to_date")
    from_region, to_region = g("from_region"), g("to_region")
    from_branch, to_branch = g("from_branch"), g("to_branch")
    category, item_id = g("category"), g("item")
    from_warehouse, to_warehouse = g("from_warehouse"), g("to_warehouse")
    vehicle, driver = g("vehicle"), g("driver")
    export = g("export").lower()

    qs = (StockTransfer.objects
          .select_related("item", "item__category", "created_by",
                          "from_warehouse", "from_farm", "from_farm__branch", "from_batch",
                          "to_warehouse", "to_farm", "to_farm__branch", "to_batch")
          .order_by("date", "id"))
    qs = records_in_reach(request.user, qs)

    fd = date_from_query(from_date)
    td = date_from_query(to_date)
    if fd:
        qs = qs.filter(date__gte=fd)
    if td:
        qs = qs.filter(date__lte=td)
    if category:
        qs = qs.filter(item__category_id=category)
    if item_id:
        qs = qs.filter(item_id=item_id)
    if from_warehouse:
        qs = qs.filter(from_location_type="warehouse", from_warehouse_id=from_warehouse)
    if to_warehouse:
        qs = qs.filter(to_location_type="warehouse", to_warehouse_id=to_warehouse)
    if from_region:
        qs = qs.filter(from_farm__region=from_region)
    if to_region:
        qs = qs.filter(to_farm__region=to_region)
    if from_branch:
        qs = qs.filter(from_farm__branch_id=from_branch)
    if to_branch:
        qs = qs.filter(to_farm__branch_id=to_branch)
    if vehicle:
        qs = qs.filter(vehicle_no=vehicle)
    if driver:
        qs = qs.filter(driver_name=driver)

    rows = []
    totals = {"quantity": Decimal("0"), "bag_qty": Decimal("0"), "amount": Decimal("0")}
    for t in qs:
        bag_qty, price, amount = _st_bag_figures(t)
        branch = ((t.from_farm.branch if t.from_farm_id else None)
                  or (t.to_farm.branch if t.to_farm_id else None))
        rows.append({
            "date": t.date,
            "branch": branch.branch_name if branch else "",
            "trnum": t.trnum, "dc_no": t.dc_no,
            "from_location": _location_dict(t.from_location_type, t.from_warehouse, t.from_farm)["name"],
            "from_farm_code": t.from_farm.farm_code if t.from_farm_id else "",
            "from_batch": t.from_batch.batch_name if t.from_batch_id else "",
            "to_location": _location_dict(t.to_location_type, t.to_warehouse, t.to_farm)["name"],
            "to_farm_code": t.to_farm.farm_code if t.to_farm_id else "",
            "to_batch": t.to_batch.batch_name if t.to_batch_id else "",
            "item_code": t.item.item_code if t.item_id else "",
            "item": t.item.description if t.item_id else "",
            "quantity": t.quantity, "bag_qty": bag_qty, "price": price, "amount": amount,
            "vehicle": t.vehicle_no, "driver": t.driver_name,
            "line": ((t.to_farm.line if t.to_farm_id else "")
                     or (t.from_farm.line if t.from_farm_id else "")),
            "batch_no": _st_batch_no(t.to_batch) or _st_batch_no(t.from_batch),
            "narration": t.remarks,
            "user": ((t.created_by.get_full_name() or t.created_by.username)
                     if t.created_by_id else ""),
        })
        totals["quantity"] += Decimal(str(t.quantity or 0))
        totals["bag_qty"] += bag_qty
        totals["amount"] += amount

    regions = sorted(set(BroilerFarm.objects.exclude(region="").values_list("region", flat=True)))
    criteria = "From: %s   To: %s   %d transfer(s)" % (
        from_date or "Beginning", to_date or "Date", len(rows))

    context = {
        "rows": rows, "totals": totals, "criteria": criteria,
        "from_date": from_date, "to_date": to_date,
        "from_region": from_region, "to_region": to_region,
        "from_branch": from_branch, "to_branch": to_branch,
        "category": category, "item_id": item_id,
        "from_warehouse": from_warehouse, "to_warehouse": to_warehouse,
        "vehicle": vehicle, "driver": driver,
        "regions": regions,
        "branches": branches_for(request.user, Branch.objects.order_by("branch_name")),
        "categories": ItemCategory.objects.order_by("name"),
        "items": Item.objects.order_by("description"),
        "warehouses": warehouses_for(request.user, Warehouse.objects.order_by("name")),
        "vehicles": sorted(set(records_in_reach(request.user, StockTransfer.objects.all())
                               .exclude(vehicle_no="")
                               .values_list("vehicle_no", flat=True))),
        "drivers": sorted(set(records_in_reach(request.user, StockTransfer.objects.all())
                              .exclude(driver_name="")
                              .values_list("driver_name", flat=True))),
        "company": CompanyProfile.get_solo(),
    }
    if export == "excel":
        return _stock_transfer_excel(context)
    return render(request, "stock_transfer_report.html", context)


def _stock_transfer_excel(ctx):
    """Stream the Inventory Stock Transfer Report as an .xlsx workbook (openpyxl)."""
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    from django.http import HttpResponse

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Stock Transfer"
    bold = Font(bold=True)

    ws.append([ctx["company"].name if ctx["company"] else ""])
    ws["A1"].font = Font(bold=True, size=14)
    ws.append(["Inventory Stock Transfer Report"])
    ws["A2"].font = bold
    period_from = ctx["from_date"] or "Beginning"
    period_to = ctx["to_date"] or "Date"
    ws.append(["Period: %s to %s" % (period_from, period_to)])
    ws.append([])

    headers = ["Date", "Branch", "Transaction No.", "Dc No.", "From Warehouse", "Farm Code",
               "From Batch", "To Warehouse", "Farm Code", "To Batch", "Item Code", "Item",
               "Quantity", "Bag Qty", "Price", "Amount", "Vehicle", "Driver", "Line",
               "Bag/Kg Rate", "Transport Cost", "Batch", "Narration", "User"]
    ws.append(headers)
    for col in range(1, len(headers) + 1):
        cell = ws.cell(row=ws.max_row, column=col)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1B3A6B")
        cell.alignment = Alignment(horizontal="center")

    for r in ctx["rows"]:
        ws.append([
            r["date"].strftime("%d-%m-%Y") if r["date"] else "", r["branch"], r["trnum"], r["dc_no"],
            r["from_location"], r["from_farm_code"], r["from_batch"],
            r["to_location"], r["to_farm_code"], r["to_batch"],
            r["item_code"], r["item"],
            float(r["quantity"] or 0), float(r["bag_qty"] or 0),
            float(r["price"] or 0), float(r["amount"] or 0),
            r["vehicle"], r["driver"], r["line"], 0, 0, r["batch_no"], r["narration"], r["user"],
        ])

    t = ctx["totals"]
    ws.append(["", "", "Total", "", "", "", "", "", "", "", "", "",
               float(t["quantity"]), float(t["bag_qty"]), None, float(t["amount"])])
    for cell in ws[ws.max_row]:
        cell.font = bold

    widths = [11, 16, 16, 10, 26, 11, 14, 30, 11, 14, 11, 20, 11, 9, 11, 13,
              12, 12, 16, 11, 13, 8, 20, 14]
    for col, width in enumerate(widths, start=1):
        ws.column_dimensions[get_column_letter(col)].width = width

    response = HttpResponse(
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response["Content-Disposition"] = 'attachment; filename="stock_transfer_report.xlsx"'
    wb.save(response)
    return response


@login_required
def stock_report(request):
    """Inventory > Reports > Stock Report — a per-item stock summary at one
    warehouse: opening, purchases/transfers in, consumption/transfers out,
    sold, sale returns and closing, each in the item's storage unit and its
    bag equivalent."""
    from django.utils.dateparse import parse_date
    from account.models import CompanyProfile
    from inventory.services.valuation import warehouse_stock_summary

    def g(key):
        return (request.GET.get(key) or "").strip()

    from_date, to_date = g("from_date"), g("to_date")
    item_id, warehouse_id, export = g("item"), g("warehouse"), g("export").lower()

    # Scoped: a querystring is not a permission, so a warehouse outside the
    # user's scope resolves to None rather than being read.
    warehouse = (warehouses_for(request.user).filter(id=warehouse_id).first()
                 if warehouse_id.isdigit() else None)
    item = Item.objects.filter(id=item_id).first() if item_id.isdigit() else None
    fd = date_from_query(from_date)
    td = date_from_query(to_date)

    rows = []
    if warehouse:
        rows = warehouse_stock_summary(warehouse.id, from_date=fd, to_date=td,
                                       item_id=item.id if item else None)

    criteria = ""
    if warehouse:
        criteria = "From: %s   To: %s   Item: %s   Warehouse: %s" % (
            from_date or "Beginning", to_date or "Date",
            item.description if item else "All", warehouse.name)

    context = {
        "rows": rows, "criteria": criteria,
        "from_date": from_date, "to_date": to_date,
        "item": item, "item_id": item_id,
        "warehouse": warehouse, "warehouse_id": warehouse_id,
        "items": Item.objects.order_by("description"),
        "warehouses": warehouses_for(request.user, Warehouse.objects.order_by("name")),
        "company": CompanyProfile.get_solo(),
    }
    if export == "excel" and warehouse:
        return _stock_report_excel(context)
    return render(request, "stock_report.html", context)


def _stock_report_excel(ctx):
    """Stream the Stock Report as an .xlsx workbook (openpyxl)."""
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    from django.http import HttpResponse

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Stock Report"
    bold = Font(bold=True)
    centre = Alignment(horizontal="center")

    ws.append([ctx["company"].name if ctx["company"] else ""])
    ws["A1"].font = Font(bold=True, size=14)
    ws.append(["Stock Report"])
    ws["A2"].font = bold
    ws.append(["Period: %s to %s" % (ctx["from_date"] or "Beginning", ctx["to_date"] or "Date")])
    ws.append(["Warehouse: %s    Item: %s" % (
        ctx["warehouse"].name if ctx["warehouse"] else "",
        ctx["item"].description if ctx["item"] else "All")])
    ws.append([])

    groups = ["Opening", "Purchase/Transfer In", "Consumption/Transferout",
              "Sold", "Sale Return", "Closing"]
    top = ["Category", "Item Name", "Unit"]
    for label in groups:
        top += [label, ""]
    ws.append(top)
    ws.append(["", "", ""] + ["Kgs", "Bags"] * len(groups))
    header_top, header_sub = ws.max_row - 1, ws.max_row
    for col in range(1, 3 + 2 * len(groups) + 1):
        for row in (header_top, header_sub):
            cell = ws.cell(row=row, column=col)
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="1B3A6B")
            cell.alignment = centre
    for i in range(len(groups)):
        start = 4 + i * 2
        ws.merge_cells(start_row=header_top, start_column=start,
                       end_row=header_top, end_column=start + 1)
    for col in range(1, 4):
        ws.merge_cells(start_row=header_top, start_column=col,
                       end_row=header_sub, end_column=col)

    keys = ["opening", "opening_bags", "in", "in_bags", "out", "out_bags",
            "sold", "sold_bags", "sale_return", "sale_return_bags",
            "closing", "closing_bags"]
    for r in ctx["rows"]:
        ws.append([r["category"], r["item"], r["unit"]] + [float(r[k]) for k in keys])

    for col, width in enumerate([16, 30, 13] + [12] * 12, start=1):
        ws.column_dimensions[get_column_letter(col)].width = width

    response = HttpResponse(
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response["Content-Disposition"] = 'attachment; filename="stock_report.xlsx"'
    wb.save(response)
    return response


@login_required
def item_summary_report(request):
    """Inventory > Reports > Item Summary Report — per storage location
    (Warehouse or Farm) and item: opening, purchases/transfers in,
    consumption/sales/transfers out and closing, each as quantity, weighted
    average price and value."""
    from django.utils.dateparse import parse_date
    from account.models import CompanyProfile
    from inventory.services.item_summary import item_summary

    def g(key):
        return (request.GET.get(key) or "").strip()

    from_date, to_date = g("from_date"), g("to_date")
    category, item_id, location, export = g("category"), g("item"), g("location"), g("export").lower()

    loc_type = loc_id = None
    if location and ":" in location:
        loc_type, loc_id = location.split(":", 1)

    fd = date_from_query(from_date)
    td = date_from_query(to_date)

    groups = item_summary(from_date=fd, to_date=td,
                          category_id=category or None, item_id=item_id or None,
                          location_type=loc_type, location_id=loc_id,
                          allowed_locations={
                              "warehouse": allowed_ids(request.user, "sectors"),
                              "farm": farm_ids_for(request.user),
                          })

    item = Item.objects.filter(id=item_id).first() if item_id.isdigit() else None
    row_count = sum(len(grp["rows"]) for grp in groups)
    criteria = "From: %s   To: %s   Item: %s   %d location(s), %d row(s)" % (
        from_date or "Beginning", to_date or "Date",
        item.description if item else "All", len(groups), row_count)

    context = {
        "groups": groups, "criteria": criteria, "row_count": row_count,
        "from_date": from_date, "to_date": to_date,
        "category": category, "item_id": item_id, "location": location,
        "categories": ItemCategory.objects.order_by("name"),
        "items": Item.objects.order_by("description"),
        "warehouses": warehouses_for(request.user, Warehouse.objects.order_by("name")),
        "farms": farms_for(request.user, BroilerFarm.objects.order_by("farm_name")),
        "company": CompanyProfile.get_solo(),
    }
    if export == "excel":
        return _item_summary_excel(context)
    return render(request, "item_summary_report.html", context)


def _item_summary_excel(ctx):
    """Stream the Item Summary Report as an .xlsx workbook (openpyxl)."""
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    from django.http import HttpResponse

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Item Summary"
    bold = Font(bold=True)
    centre = Alignment(horizontal="center")

    ws.append([ctx["company"].name if ctx["company"] else ""])
    ws["A1"].font = Font(bold=True, size=14)
    ws.append(["Item Summary Report"])
    ws["A2"].font = bold
    ws.append([ctx["criteria"]])
    ws.append([])

    groups = ["Opening", "Purchase/Transferred IN", "Consume/Sale/Transferred OUT", "Closing"]
    top = ["Storage Location", "Item Category", "Item Description"]
    for label in groups:
        top += [label, "", ""]
    ws.append(top)
    ws.append(["", "", ""] + ["Quantity", "Price", "Amount"] * len(groups))
    header_top, header_sub = ws.max_row - 1, ws.max_row
    for col in range(1, 3 + 3 * len(groups) + 1):
        for row in (header_top, header_sub):
            cell = ws.cell(row=row, column=col)
            cell.font = Font(bold=True, color="FFFFFF")
            cell.fill = PatternFill("solid", fgColor="1B3A6B")
            cell.alignment = centre
    for i in range(len(groups)):
        start = 4 + i * 3
        ws.merge_cells(start_row=header_top, start_column=start,
                       end_row=header_top, end_column=start + 2)
    for col in range(1, 4):
        ws.merge_cells(start_row=header_top, start_column=col,
                       end_row=header_sub, end_column=col)

    keys = ["open_qty", "open_price", "open_amount", "in_qty", "in_price", "in_amount",
            "out_qty", "out_price", "out_amount", "close_qty", "close_price", "close_amount"]
    for grp in ctx["groups"]:
        for r in grp["rows"]:
            ws.append([r["location"], r["category"], r["item"]] + [float(r[k]) for k in keys])
        t = grp["total"]
        ws.append(["", "", "Total"] + [float(t[k]) for k in keys])
        for cell in ws[ws.max_row]:
            cell.font = bold

    for col, width in enumerate([34, 16, 22] + [13] * 12, start=1):
        ws.column_dimensions[get_column_letter(col)].width = width

    response = HttpResponse(
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response["Content-Disposition"] = 'attachment; filename="item_summary_report.xlsx"'
    wb.save(response)
    return response


@login_required
def negative_stock_report(request):
    """Inventory > Reports > Negative Stock Check — locations/items whose stock
    balance is negative as of a date, i.e. more was issued/transferred out than
    was ever recorded in. Each row shows when the balance first went negative."""
    from django.utils.dateparse import parse_date
    from account.models import CompanyProfile
    from inventory.services.item_summary import negative_stock
    from broiler.models import BroilerFarm

    def g(key):
        return (request.GET.get(key) or "").strip()

    from_date, to_date = g("from_date"), g("to_date")
    item_id, location, export = g("item"), g("location"), g("export").lower()

    loc_type = loc_id = None
    if location and ":" in location:
        loc_type, loc_id = location.split(":", 1)

    td = date_from_query(to_date)
    rows = negative_stock(as_of_date=td, item_id=item_id or None,
                          location_type=loc_type, location_id=loc_id)

    # Negative stock is reported per location, so the warehouse and farm scopes
    # apply to the rows. Filtered here rather than inside negative_stock, which
    # is shared with the dashboard widget and has no request to scope by.
    from user.services.scoping import allowed_ids, farm_ids_for

    limits = {"warehouse": allowed_ids(request.user, "sectors"),
              "farm": farm_ids_for(request.user)}
    if any(v is not None for v in limits.values()):
        rows = [r for r in rows
                if limits.get(r["location_type"]) is None
                or r["location_id"] in limits[r["location_type"]]]

    # `from_date` narrows the report to breaches that started inside the window;
    # the balance itself is always the running one as of the To Date.
    fd = date_from_query(from_date)
    if fd:
        rows = [r for r in rows if r["since"] and r["since"] >= fd]

    item = Item.objects.filter(id=item_id).first() if item_id.isdigit() else None
    criteria = "As on: %s   Item: %s   %d negative balance(s)" % (
        to_date or "Date", item.description if item else "All", len(rows))

    context = {
        "rows": rows, "criteria": criteria,
        "from_date": from_date, "to_date": to_date,
        "item_id": item_id, "location": location, "item": item,
        "items": Item.objects.order_by("description"),
        "warehouses": warehouses_for(request.user, Warehouse.objects.order_by("name")),
        "farms": farms_for(request.user, BroilerFarm.objects.order_by("farm_name")),
        "company": CompanyProfile.get_solo(),
    }
    if export == "excel":
        return _negative_stock_excel(context)
    return render(request, "negative_stock_report.html", context)


def _negative_stock_excel(ctx):
    """Stream the Negative Stock Check as an .xlsx workbook (openpyxl)."""
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    from django.http import HttpResponse

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Negative Stock"
    bold = Font(bold=True)

    ws.append([ctx["company"].name if ctx["company"] else ""])
    ws["A1"].font = Font(bold=True, size=14)
    ws.append(["Negative Stock Check"])
    ws["A2"].font = bold
    ws.append([ctx["criteria"]])
    ws.append([])

    headers = ["S.No", "Farm/Sector", "Item Name", "Date", "Negative Since", "Quantity"]
    ws.append(headers)
    for col in range(1, len(headers) + 1):
        cell = ws.cell(row=ws.max_row, column=col)
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = PatternFill("solid", fgColor="1B3A6B")
        cell.alignment = Alignment(horizontal="center")

    as_on = ctx["to_date"] or ""
    for i, r in enumerate(ctx["rows"], start=1):
        ws.append([i, r["location"], r["item"], as_on,
                   r["since"].strftime("%d-%m-%Y") if r["since"] else "",
                   float(r["quantity"])])

    for col, width in enumerate([8, 34, 28, 13, 15, 14], start=1):
        ws.column_dimensions[get_column_letter(col)].width = width

    response = HttpResponse(
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response["Content-Disposition"] = 'attachment; filename="negative_stock_check.xlsx"'
    wb.save(response)
    return response


# --------------------------------------------------- inventory line reports
#
# Inventory Adjustment / Received / Issued share one shape: a row per item line
# with date, transaction no., item, quantity, price, amount, location and
# remarks. They differ only in the model, where the location lives (on the
# header for Adjustment, on the line for the other two) and Adjustment's extra
# Type column. One config and one template keep the three from drifting apart.

INVENTORY_LINE_REPORTS = {
    "adjustment": {
        "model": InventoryAdjustmentItem,
        "header": "adjustment",
        "location_on_header": True,
        "type_field": "adjustment_type",
        "title": "Inventory Adjustment Report",
        "url_name": "inventory_adjustment_report",
        "active_tab": "inventory_adjustment_report",
        "icon": "fa-sliders",
        "noun": "adjustment line",
        "sheet": "Adjustments",
        "filename": "inventory_adjustment_report.xlsx",
    },
    "receive": {
        "model": StockReceiveItem,
        "header": "receive",
        "location_on_header": False,
        "type_field": None,
        "title": "Inventory Received Report",
        "url_name": "inventory_received_report",
        "active_tab": "inventory_received_report",
        "icon": "fa-arrow-down",
        "noun": "receipt line",
        "sheet": "Received",
        "filename": "inventory_received_report.xlsx",
    },
    "issue": {
        "model": StockIssueItem,
        "header": "issue",
        "location_on_header": False,
        "type_field": None,
        "title": "Inventory Issued Report",
        "url_name": "inventory_issued_report",
        "active_tab": "inventory_issued_report",
        "icon": "fa-arrow-up",
        "noun": "issue line",
        "sheet": "Issued",
        "filename": "inventory_issued_report.xlsx",
    },
}


def _inventory_line_columns(cfg):
    """(header, key, kind) per column; kind drives alignment and formatting."""
    cols = [("Date", "date", "date"), ("Transaction No.", "trnum", "text")]
    if cfg["type_field"]:
        cols.append(("Type", "type", "text"))
    cols += [
        ("Item", "item", "text"),
        ("Quantity", "quantity", "num"),
        ("Price", "price", "num"),
        ("Amount", "amount", "num"),
        ("Warehouse/Location", "location", "text"),
        ("Remarks", "remarks", "text"),
    ]
    return cols


def _inventory_line_report(request, kind):
    """Shared engine for the three Inventory line reports."""
    from django.utils.dateparse import parse_date
    from account.models import CompanyProfile

    cfg = INVENTORY_LINE_REPORTS[kind]
    model, header = cfg["model"], cfg["header"]
    on_header = cfg["location_on_header"]

    def g(key):
        return (request.GET.get(key) or "").strip()

    from_date, to_date = g("from_date"), g("to_date")
    category, item_id = g("category"), g("item")
    export = g("export").lower()

    related = ["item", "item__category", header]
    related += ([header + "__warehouse", header + "__farm"] if on_header
                else ["warehouse", "farm"])
    qs = (model.objects.select_related(*related)
          .order_by(header + "__date", header + "__id", "id"))
    # Each line sits in one place, a warehouse or a farm: it has to be inside
    # the limit for the kind it is, and the empty box for the other kind passes.
    place = header + "__" if on_header else ""
    qs = scope_or_null(request.user, qs, "farms", place + "farm_id")
    qs = scope_or_null(request.user, qs, "sectors", place + "warehouse_id")

    fd = date_from_query(from_date)
    td = date_from_query(to_date)
    if fd:
        qs = qs.filter(**{header + "__date__gte": fd})
    if td:
        qs = qs.filter(**{header + "__date__lte": td})
    if category:
        qs = qs.filter(item__category_id=category)
    if item_id:
        qs = qs.filter(item_id=item_id)

    columns = _inventory_line_columns(cfg)
    rows = []
    totals = {"quantity": Decimal("0"), "amount": Decimal("0")}
    for line in qs:
        head = getattr(line, header)
        owner = head if on_header else line
        quantity = Decimal(str(line.quantity or 0))
        amount = Decimal(str(line.amount or 0))
        row = {
            "date": head.date,
            "trnum": head.trnum,
            "item": line.item.description if line.item_id else "",
            "quantity": quantity,
            "price": line.rate,
            "amount": amount,
            "location": _location_dict(owner.location_type, owner.warehouse,
                                       owner.farm)["name"],
            "remarks": line.remarks,
        }
        if cfg["type_field"]:
            row["type"] = getattr(line, cfg["type_field"], "")
        # Ordered cells so the shared template can render any column set
        # without needing a dictionary-lookup filter.
        row["cells"] = [(row.get(key, ""), kind, key) for _l, key, kind in columns]
        rows.append(row)
        totals["quantity"] += quantity
        totals["amount"] += amount

    # Total Price is the weighted average (value / quantity), not a sum of
    # rates - adding per-unit rates together would be meaningless.
    totals["price"] = (totals["amount"] / totals["quantity"]
                       if totals["quantity"] else Decimal("0"))

    context = {
        "columns": columns,
        "rows": rows,
        "totals": totals,
        # Total row: the label spans the leading text columns, then the three
        # figures, then location + remarks stay blank.
        "total_colspan": len(columns) - 5,
        "trailing_colspan": 2,
        "title": cfg["title"],
        "url_name": cfg["url_name"],
        "active_tab": cfg["active_tab"],
        "icon": cfg["icon"],
        "noun": cfg["noun"],
        "criteria": "From: %s   To: %s   %d %s(s)" % (
            from_date or "Beginning", to_date or "Date", len(rows), cfg["noun"]),
        "from_date": from_date, "to_date": to_date,
        "category": category, "item_id": item_id,
        "categories": ItemCategory.objects.order_by("name"),
        "items": Item.objects.order_by("description"),
        "company": CompanyProfile.get_solo(),
    }
    if export == "excel":
        return _inventory_line_excel(context, cfg)
    return render(request, "inventory_line_report.html", context)


def _inventory_line_excel(ctx, cfg):
    """Stream an Inventory line report as an .xlsx workbook (openpyxl)."""
    import openpyxl
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter
    from django.http import HttpResponse

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = cfg["sheet"]
    bold = Font(bold=True)

    ws.append([ctx["company"].name if ctx["company"] else ""])
    ws["A1"].font = Font(bold=True, size=14)
    ws.append([cfg["title"]])
    ws["A2"].font = bold
    ws.append([ctx["criteria"]])
    ws.append([])

    head_row = ws.max_row + 1
    ws.append([label for label, _key, _kind in ctx["columns"]])
    fill = PatternFill("solid", fgColor="1B3A6B")
    for cell in ws[head_row]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = fill
        cell.alignment = Alignment(horizontal="center", wrap_text=True)

    for row in ctx["rows"]:
        line = []
        for _label, key, kind in ctx["columns"]:
            value = row.get(key, "")
            line.append(value.strftime("%d-%m-%Y") if kind == "date" and value else value)
        ws.append(line)

    total = []
    for _label, key, _kind in ctx["columns"]:
        if key in ("quantity", "price", "amount"):
            total.append(ctx["totals"][key])
        else:
            total.append("Total" if key == "date" else "")
    ws.append(total)
    for cell in ws[ws.max_row]:
        cell.font = bold

    for idx, (label, _key, _kind) in enumerate(ctx["columns"], start=1):
        ws.column_dimensions[get_column_letter(idx)].width = max(12, len(label) + 4)

    response = HttpResponse(
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response["Content-Disposition"] = 'attachment; filename="' + cfg["filename"] + '"'
    wb.save(response)
    return response


@login_required(login_url="login")
def inventory_adjustment_report(request):
    """Inventory > Reports > Inventory Adjustment Report - every stock
    correction line in a date range with its type (Add/Deduct), item,
    quantity, price, value, location and remarks."""
    return _inventory_line_report(request, "adjustment")


@login_required(login_url="login")
def inventory_received_report(request):
    """Inventory > Reports > Inventory Received Report - every stock receipt
    line in a date range with its item, quantity, price, value, location and
    remarks."""
    return _inventory_line_report(request, "receive")


@login_required(login_url="login")
def inventory_issued_report(request):
    """Inventory > Reports > Inventory Issued Report - every stock issue line
    in a date range with its item, quantity, price, value, location and
    remarks."""
    return _inventory_line_report(request, "issue")


# --------------------------------------------------------------------------
# Change requests: this app's own entries into the ERP-wide registry (see
# hatchery/change_requests.py). The three with a stored running-balance
# column (Stock Transfer, Medicine Transfer, Inventory Adjustment) carry a
# "delete" handler too, not just "save" — a bare model .delete() would leave
# every later row's balance stale, since none of these has a post_delete
# signal. Stock Issue and Stock Received check availability live at save
# time instead, so the registry's plain-delete default is fine for them.
# --------------------------------------------------------------------------
from hatchery.change_requests import CHANGE_REQUEST_HANDLERS as _CR_HANDLERS  # noqa: E402


def _save_item_price_change_request(data, oid):
    """What an approved Item Price List change request replays: the price and
    effective date, checked the way an edit on the page is, and recorded in
    the change log as coming through a change request (with the reviewer as
    the one who made it)."""
    from inventory.price_audit import SOURCE_CHANGE_REQUEST, price_change
    from inventory.services.price_list import PriceRowError, parse_date, parse_price

    entry = get_object_or_404(ItemPriceList, id=oid)
    try:
        price = parse_price(data.get("price"))
    except PriceRowError:
        raise ValidationError("The proposed price is not a number.")
    if price is None or price <= 0:
        raise ValidationError("The proposed price must be more than zero.")
    on_date = parse_date(data.get("effective_date")) or entry.effective_date
    if (ItemPriceList.objects.filter(item_id=entry.item_id, effective_date=on_date)
            .exclude(id=entry.id).exists()):
        raise ValidationError("This item already has a price entry for that date.")
    with price_change(SOURCE_CHANGE_REQUEST):
        entry.price = price
        entry.effective_date = on_date
        entry.save()
    return entry


def _delete_item_price_change_request(entry):
    from inventory.price_audit import SOURCE_CHANGE_REQUEST, price_change

    with price_change(SOURCE_CHANGE_REQUEST):
        entry.delete()


_CR_HANDLERS.update({
    # Item Price List: a user without Edit or Delete proposes a price change
    # or a deletion; one who holds the right approves it. New prices are not
    # requested this way (they need the Add right), the same as every other
    # register.
    "item_price_list": {
        "api": "/item-price-list/",
        "label": "Item Price List", "tab": "item_price_list", "model": ItemPriceList,
        "save": _save_item_price_change_request,
        "delete": _delete_item_price_change_request,
        "number": lambda obj: f"{obj.item.item_code} from {obj.effective_date:%d-%m-%Y}",
    },
    "stock_transfer": {
        "api": "/stock_transfer_api/",
        "label": "Stock Transfer", "tab": "stock_transfer_list", "model": StockTransfer,
        "save": lambda data, oid: StockTransferAPI()._save(data, oid),
        "delete": StockTransferAPI._delete,
        "number": lambda obj: obj.trnum,
    },
    "medicine_transfer": {
        "api": "/medicine_transfer_api/",
        "label": "Medicine Vaccine Transfer", "tab": "medicine_transfer_list", "model": MedicineTransfer,
        "save": lambda data, oid: MedicineTransferAPI()._save(data, oid),
        "delete": MedicineTransferAPI._delete,
        "number": lambda obj: obj.trnum,
    },
    "inventory_adjustment": {
        "api": "/inventory_adjustment_api/",
        "label": "Inventory Adjustment", "tab": "inventory_adjustment_list", "model": InventoryAdjustment,
        "save": lambda data, oid: InventoryAdjustmentAPI()._save(data, oid),
        "delete": InventoryAdjustmentAPI._delete,
        "number": lambda obj: obj.trnum,
    },
    # No "delete" handler for these two — neither carries a stored running
    # balance (availability is checked live at save time), so the registry's
    # plain-delete default is correct as-is.
    "stock_issue": {
        "api": "/stock_issue_api/",
        "label": "Stock Issued", "tab": "stock_issue_list", "model": StockIssue,
        "save": lambda data, oid: StockIssueAPI()._save(data, oid),
        "number": lambda obj: obj.trnum,
    },
    "stock_receive": {
        "api": "/stock_receive_api/",
        "label": "Stock Received", "tab": "stock_receive_list", "model": StockReceive,
        "save": lambda data, oid: StockReceiveAPI()._save(data, oid),
        "number": lambda obj: obj.trnum,
    },
    # Chicks Placement (Broiler > Transactions) is a facade over this same
    # StockTransfer model/API — its own page, its own tab/reviewers, but the
    # identical save/delete logic as "stock_transfer" above. A separate module
    # key (rather than reusing "stock_transfer") is what lets its own tab gate
    # its own reviewers, matching how its permissions already work today.
    "chicks_placement": {
        "api": "/stock_transfer_api/",
        "label": "Chicks Placement", "tab": "chicks_placement_list", "model": StockTransfer,
        "save": lambda data, oid: StockTransferAPI()._save(data, oid),
        "delete": StockTransferAPI._delete,
        "number": lambda obj: obj.trnum,
    },
})


# ==========================================================================
# Transfer Charges
# ==========================================================================

def _scope_transfer_charge(user, qs):
    """Scope a ``TransferChargeHeader`` queryset -- ``stock_transfers`` is its
    own M2M to ``StockTransfer``, so this reaches each linked transfer's
    destination farm."""
    return scope_any(user, qs, farms="stock_transfers__to_farm_id")


def _scope_stock_transfer(user, qs):
    """The transfers this user may see, by the same rule as opening one.

    Asked of the transfer's own places.  It cannot share
    ``_scope_transfer_charge``'s field path: ``stock_transfers`` is not a field
    on ``StockTransfer`` itself (only ``Item`` has a reverse relation of that
    name), so that path scopes by every *other* transfer of the same item.
    """
    return records_in_reach(user, qs)


def _charge_type_options():
    return list(ChargeType.objects.filter(is_active=True).order_by("sort_order", "name")
                .values("id", "name"))


def _existing_charge_nos_by_transfer_id(stock_transfer_ids, exclude_header_id=None):
    """Which of these StockTransfer ids are already covered by a POSTED
    Transfer Charge, and which charge_no(s) -- one batch query for however
    many rows are on screen, so the Select Stock Transfer table can flag
    'already charged' without an N+1 query per row."""
    if not stock_transfer_ids:
        return {}
    qs = TransferChargeHeader.objects.filter(
        status=TransferChargeHeader.STATUS_POSTED, stock_transfers__id__in=stock_transfer_ids,
    )
    if exclude_header_id:
        qs = qs.exclude(pk=exclude_header_id)
    by_transfer = {}
    for charge_no, transfer_id in qs.values_list("charge_no", "stock_transfers__id"):
        by_transfer.setdefault(transfer_id, set()).add(charge_no)
    return by_transfer


def _stock_transfer_group_to_dict(trnum_rows, dc_no, on_date, charged_by_transfer_id=None):
    summary = tc_service.transfer_summary(trnum_rows)
    first = trnum_rows[0]
    charged_by_transfer_id = charged_by_transfer_id or {}
    existing_charge_nos = sorted({cn for r in trnum_rows for cn in charged_by_transfer_id.get(r.id, ())})
    # One trip (one dc_no + date) is recorded as several StockTransfer rows
    # -- one per item-per-destination -- each with its own trnum and batch,
    # same as it's listed on the Stock Transfer list page. Shown joined so
    # the trip-grouped row here still surfaces that detail.
    trnums = sorted({r.trnum for r in trnum_rows if r.trnum})
    batches = sorted({str(r.to_batch or r.from_batch) for r in trnum_rows if (r.to_batch_id or r.from_batch_id)})
    item_codes = sorted({r.item.item_code for r in trnum_rows if r.item_id})
    item_names = sorted({r.item.description for r in trnum_rows if r.item_id})
    to_locations = sorted({str(r.to_location) for r in trnum_rows if r.to_location})
    return {
        "dc_no": dc_no, "date": on_date.isoformat(),
        "stock_transfer_ids": [r.id for r in trnum_rows],
        "from_location": str(first.from_location) if first.from_location else "",
        "vehicle_no": first.vehicle_no, "driver_name": first.driver_name,
        "trnums": trnums, "batches": batches,
        "item_codes": item_codes, "item_names": item_names, "to_locations": to_locations,
        "farm_count": summary["farm_count"], "item_count": summary["item_count"],
        "total_quantity": summary["total_quantity"], "total_stock_value": summary["total_stock_value"],
        "farms": summary["farms"],
        "already_charged": bool(existing_charge_nos), "existing_charge_nos": existing_charge_nos,
    }


@login_required
def transfer_charge_stock_transfer_lookup(request):
    """Search for the trip ('Stock Transfer No.') a Transfer Charge will be
    costed against — resolved as every Stock Transfer row sharing one DC No.
    on one date, since that is how one physical trip with several
    items/farms is actually recorded (one row per item-per-destination)."""
    q = (request.GET.get("q") or "").strip()
    dc_no = (request.GET.get("dc_no") or "").strip()
    on_date = (request.GET.get("date") or "").strip()
    ids = (request.GET.get("ids") or "").strip()
    from_date = (request.GET.get("from_date") or "").strip()
    to_date = (request.GET.get("to_date") or "").strip()

    qs = _scope_stock_transfer(request.user, StockTransfer.objects.exclude(dc_no="")
                                .select_related("from_warehouse", "from_farm", "to_farm", "item",
                                                "from_batch", "to_batch"))

    editing_header_id = int(request.GET.get("exclude_header") or 0) or None

    if dc_no and on_date:
        rows = list(qs.filter(dc_no=dc_no, date=on_date))
        if not rows:
            raise Http404("Stock transfer not found")
        charged = _existing_charge_nos_by_transfer_id([r.id for r in rows], editing_header_id)
        return JsonResponse(_stock_transfer_group_to_dict(rows, dc_no, rows[0].date, charged))

    if ids:
        # Re-expand a saved Transfer Charge's stock_transfer_ids back into its
        # original (dc_no, date) groups, so editing a draft can re-show the
        # same picked chips instead of one merged blob.
        id_list = [int(i) for i in ids.split(",") if i.strip().isdigit()]
        rows = list(qs.filter(id__in=id_list))
        charged = _existing_charge_nos_by_transfer_id(id_list, editing_header_id)
        groups = {}
        order = []
        for row in rows:
            key = (row.dc_no, row.date)
            if key not in groups:
                groups[key] = []
                order.append(key)
            groups[key].append(row)
        results = [_stock_transfer_group_to_dict(groups[k], k[0], k[1], charged) for k in order]
        return JsonResponse(results, safe=False)

    if q:
        # Comma-separated DC numbers match any of them (OR) -- filtering
        # for several specific trips at once, not one combined substring.
        terms = [t.strip() for t in q.split(",") if t.strip()]
        if len(terms) > 1:
            term_filter = Q()
            for term in terms:
                term_filter |= Q(dc_no__icontains=term)
            qs = qs.filter(term_filter)
        elif terms:
            qs = qs.filter(dc_no__icontains=terms[0])
    if from_date:
        qs = qs.filter(date__gte=date_from_query(from_date))
    if to_date:
        qs = qs.filter(date__lte=date_from_query(to_date))
    # With no filter at all, show nothing rather than an unbounded scan —
    # the date-range picker is the normal way to narrow this down.
    if not (q or from_date or to_date):
        return JsonResponse([], safe=False)

    groups = {}
    order = []
    all_rows = list(qs.order_by("-date", "dc_no")[:500])
    for row in all_rows:
        key = (row.dc_no, row.date)
        if key not in groups:
            groups[key] = []
            order.append(key)
        groups[key].append(row)
    order = order[:100]
    visible_ids = [r.id for k in order for r in groups[k]]
    charged = _existing_charge_nos_by_transfer_id(visible_ids, editing_header_id)
    results = [_stock_transfer_group_to_dict(groups[k], k[0], k[1], charged) for k in order]
    return JsonResponse(results, safe=False)


@method_decorator(login_required, name="dispatch")
class TransferChargeListTemplateView(View):
    def get(self, request):
        return render(request, "transfer_charge_list.html", {
            "charge_types": _charge_type_options(),
            "farms": farms_for(request.user, BroilerFarm.objects.order_by("farm_name")),
            "branches": branches_for(request.user, Branch.objects.order_by("branch_name")),
            "statuses": [c[0] for c in TransferChargeHeader.STATUS_CHOICES],
        })


@method_decorator(login_required, name="dispatch")
class TransferChargeFormTemplateView(View):
    def get(self, request):
        return render(request, "transfer_charge_form.html", {
            "charge_types": _charge_type_options(),
            "charge_types_json": json.dumps(_charge_type_options()),
            "allocation_methods_json": json.dumps([c[0] for c in TransferChargeLine.METHOD_CHOICES]),
            "treatments": [c[0] for c in TransferChargeHeader.TREATMENT_CHOICES],
            "bank_cash_accounts": list(BankCashMaster.objects.order_by("name")
                                      .values("id", "name", "is_cash")),
            "payable_accounts": tc_service.payable_accounts(),
            "today": timezone.localdate().isoformat(),
            "pk": request.GET.get("id") or "",
        })


@login_required
def transfer_charge_next_number_preview(request):
    """What the Transaction No. will look like if saved against the given
    Charge Date — not reserved, so a concurrent save can still take it
    first; the actual number is only locked in on save (next_charge_no)."""
    charge_date = (request.GET.get("charge_date") or "").strip()
    on_date = date_from_query(charge_date) if charge_date else timezone.localdate()
    preview = TransferChargeHeader.next_charge_no(tc_service.company(), on_date)
    return JsonResponse({"preview": preview})


@method_decorator(login_required, name="dispatch")
class TransferChargeReportTemplateView(View):
    def get(self, request):
        return render(request, "transfer_charge_report.html", {
            "charge_types": _charge_type_options(),
            "farms": farms_for(request.user, BroilerFarm.objects.order_by("farm_name")),
            "branches": branches_for(request.user, Branch.objects.order_by("branch_name")),
        })


def _post_error_response(e, header):
    """A failed post, as JSON — flagged `duplicate` when it's one the screen
    can offer to override, so the client never has to string-match an error
    message to know whether "post anyway" makes sense."""
    body = {"error": str(e), "id": header.id}
    if isinstance(e, tc_service.DuplicateChargeError):
        body["duplicate"] = True
        body["existing"] = e.existing
    return JsonResponse(body, status=400)


def _transfer_charge_to_dict(header, detail=False):
    data = {
        "id": header.id, "charge_no": header.charge_no, "charge_date": header.charge_date.isoformat(),
        "dc_no": header.dc_no, "treatment": header.treatment, "status": header.status,
        "total_transport": header.total_transport, "total_loading": header.total_loading,
        "total_unloading": header.total_unloading, "total_other": header.total_other,
        "total_charges": header.total_charges,
        "payment_mode": header.payment_mode, "paid_from": header.paid_from_id,
        "payable_account": header.payable_account_id, "payee_name": header.payee_name,
        "cost_centre": header.cost_centre_id,
        "narration": header.narration, "header_remarks": header.header_remarks,
        "voucher_id": header.voucher_id, "posted_by": str(header.posted_by) if header.posted_by_id else "",
        "created_by": str(header.created_by) if header.created_by_id else "",
    }
    transfers = list(header.stock_transfers.select_related("from_warehouse", "from_farm", "to_farm", "to_batch").all())
    summary = tc_service.transfer_summary(transfers)
    data["from_location"] = str(transfers[0].from_location) if transfers else ""
    data["vehicle_no"] = transfers[0].vehicle_no if transfers else ""
    data["driver_name"] = transfers[0].driver_name if transfers else ""
    data["destination_farms"] = summary["farms"]
    data["farm_count"] = summary["farm_count"]
    data["total_quantity"] = summary["total_quantity"]
    data["total_stock_value"] = summary["total_stock_value"]
    data["charge_types"] = sorted({l.charge_type.name for l in header.lines.select_related("charge_type")})
    data["charge_scopes"] = sorted({l.charge_scope for l in header.lines.all()})
    data["attachments"] = [{
        "id": a.id, "file_name": a.file_name, "file_type": a.file_type,
        "url": a.file.url if a.file else "",
    } for a in header.attachments.all()]

    if detail:
        data["stock_transfer_ids"] = [t.id for t in transfers]
        data["lines"] = []
        for line in header.lines.select_related("charge_type").prefetch_related("allocations__destination_farm"):
            data["lines"].append({
                "id": line.id, "charge_type": line.charge_type_id, "charge_type_name": line.charge_type.name,
                "description": line.description, "charge_scope": line.charge_scope, "basis": line.basis,
                "total_amount": line.total_amount, "allocation_method": line.allocation_method,
                "line_total": line.line_total,
                "allocations": [{
                    "id": a.id, "destination_farm": a.destination_farm_id,
                    "destination_farm_name": str(a.destination_farm),
                    "quantity_basis": a.quantity_basis, "stock_value_basis": a.stock_value_basis,
                    "distance_basis": a.distance_basis, "percentage": a.percentage,
                    "allocated_amount": a.allocated_amount, "remarks": a.remarks,
                } for a in line.allocations.all()],
            })
    return data


@method_decorator(login_required, name="dispatch")
class TransferChargeAPI(View):

    def get(self, request, id=None):
        if id:
            header = get_object_or_404(TransferChargeHeader.objects.select_related(
                "paid_from", "payable_account", "cost_centre", "created_by", "posted_by"), id=id)
            return JsonResponse(_transfer_charge_to_dict(header, detail=True))

        qs = _scope_transfer_charge(request.user, TransferChargeHeader.objects.select_related(
            "paid_from", "payable_account", "cost_centre").prefetch_related("attachments"))
        from_date = (request.GET.get("from_date") or "").strip()
        to_date = (request.GET.get("to_date") or "").strip()
        status = (request.GET.get("status") or "").strip()
        charge_type_id = (request.GET.get("charge_type") or "").strip()
        charge_scope = (request.GET.get("charge_scope") or "").strip()
        farm_id = (request.GET.get("farm") or "").strip()
        dc_no = (request.GET.get("dc_no") or "").strip()
        branch_id = (request.GET.get("branch") or "").strip()
        vehicle = (request.GET.get("vehicle") or "").strip()

        if from_date:
            qs = qs.filter(charge_date__gte=date_from_query(from_date))
        if to_date:
            qs = qs.filter(charge_date__lte=date_from_query(to_date))
        if status:
            qs = qs.filter(status=status)
        if charge_type_id:
            qs = qs.filter(lines__charge_type_id=charge_type_id).distinct()
        if charge_scope:
            qs = qs.filter(lines__charge_scope=charge_scope).distinct()
        if farm_id:
            qs = qs.filter(stock_transfers__to_farm_id=farm_id).distinct()
        if dc_no:
            qs = qs.filter(dc_no__icontains=dc_no)
        if branch_id:
            qs = qs.filter(stock_transfers__to_farm__branch_id=branch_id).distinct()
        if vehicle:
            qs = qs.filter(stock_transfers__vehicle_no__icontains=vehicle).distinct()

        return JsonResponse([_transfer_charge_to_dict(h) for h in qs.order_by("-charge_date", "-id")], safe=False)

    @transaction.atomic
    def post(self, request):
        try:
            data = json.loads(request.body)
        except json.JSONDecodeError:
            return JsonResponse({"error": "Invalid JSON"}, status=400)
        try:
            header = self._save(data, created_by=request.user)
        except tc_service.TransferChargeError as e:
            return JsonResponse({"error": str(e)}, status=400)
        except ValidationError as e:
            return JsonResponse({"error": " ".join(e.messages) if hasattr(e, "messages") else str(e)}, status=400)

        if data.get("action") == "post":
            try:
                tc_service.post(header, user=request.user, allow_duplicate=bool(data.get("allow_duplicate")))
            except tc_service.TransferChargeError as e:
                return _post_error_response(e, header)

        return JsonResponse(_transfer_charge_to_dict(header, detail=True), status=201)

    @transaction.atomic
    def put(self, request, id):
        header = get_object_or_404(TransferChargeHeader, id=id)
        if not header.is_editable:
            return JsonResponse({"error": f"{header.charge_no} cannot be edited in its current status."},
                               status=400)
        try:
            data = json.loads(request.body)
        except json.JSONDecodeError:
            return JsonResponse({"error": "Invalid JSON"}, status=400)
        try:
            header = self._save(data, header=header)
        except tc_service.TransferChargeError as e:
            return JsonResponse({"error": str(e)}, status=400)

        if data.get("action") == "post":
            try:
                tc_service.post(header, user=request.user, allow_duplicate=bool(data.get("allow_duplicate")))
            except tc_service.TransferChargeError as e:
                return _post_error_response(e, header)

        return JsonResponse(_transfer_charge_to_dict(header, detail=True))

    def delete(self, request, id):
        header = get_object_or_404(TransferChargeHeader, id=id)
        if header.status != TransferChargeHeader.STATUS_DRAFT:
            return JsonResponse(
                {"error": "Only a Draft can be deleted — cancel a posted Transfer Charge instead."}, status=400)
        header.delete()
        return JsonResponse({"message": "Transfer charge deleted"})

    @staticmethod
    def _save(data, header=None, created_by=None):
        company = tc_service.company()
        if header is None:
            header = TransferChargeHeader(company=company, created_by=created_by)
        header.charge_date = date_from_query(data.get("charge_date")) if data.get("charge_date") else timezone.localdate()
        header.dc_no = (data.get("dc_no") or "").strip()
        header.treatment = data.get("treatment") or TransferChargeHeader.TREATMENT_EXPENSE
        header.payment_mode = data.get("payment_mode") or TransferChargeHeader.PAYMENT_MODE_PAID_NOW
        header.paid_from_id = data.get("paid_from") or None
        header.payable_account_id = data.get("payable_account") or None
        header.payee_name = (data.get("payee_name") or "").strip()
        header.cost_centre_id = data.get("cost_centre") or None
        header.narration = data.get("narration") or ""
        header.header_remarks = data.get("header_remarks") or ""
        header.status = TransferChargeHeader.STATUS_PENDING_APPROVAL if data.get("submit_for_approval") \
            else (header.status if header.pk else TransferChargeHeader.STATUS_DRAFT)
        header.save()

        transfer_ids = data.get("stock_transfer_ids") or []
        if transfer_ids:
            header.stock_transfers.set(transfer_ids)

        header.lines.all().delete()
        for i, line_data in enumerate(data.get("lines") or []):
            if not line_data.get("charge_type"):
                raise tc_service.TransferChargeError(f"Line {i + 1}: select a Charge Type before saving.")
            line = TransferChargeLine.objects.create(
                header=header, charge_type_id=line_data["charge_type"],
                description=(line_data.get("description") or "").strip(),
                charge_scope=line_data.get("charge_scope") or TransferChargeLine.SCOPE_COMMON,
                basis=line_data.get("basis") or "Fixed",
                total_amount=Decimal(str(line_data.get("total_amount") or 0)),
                allocation_method=line_data.get("allocation_method") or TransferChargeLine.METHOD_EQUAL,
                sort_order=i)
            if line.charge_scope == TransferChargeLine.SCOPE_FARM_WISE:
                for a in line_data.get("allocations") or []:
                    TransferChargeAllocation.objects.create(
                        line=line, destination_farm_id=a["destination_farm"],
                        allocated_amount=Decimal(str(a.get("allocated_amount") or 0)),
                        remarks=a.get("remarks") or "")
            elif line.allocation_method == TransferChargeLine.METHOD_MANUAL:
                for a in line_data.get("allocations") or []:
                    TransferChargeAllocation.objects.create(
                        line=line, destination_farm_id=a["destination_farm"],
                        allocated_amount=Decimal(str(a.get("allocated_amount") or 0)),
                        percentage=Decimal(str(a.get("percentage") or 0)),
                        remarks=a.get("remarks") or "")

        tc_service.recompute_allocations(header)
        return header


@login_required
def transfer_charge_allocate_preview(request):
    """Live allocation preview for a Common line, computed straight from the
    engine so the screen can never show a number the save wouldn't also
    produce. No database write — the farms/amount come from the request."""
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)

    farms = data.get("farms") or []
    for f in farms:
        f["quantity"] = Decimal(str(f.get("quantity") or 0))
        f["stock_value"] = Decimal(str(f.get("stock_value") or 0))
        f["distance"] = Decimal(str(f["distance"])) if f.get("distance") not in (None, "") else None
    total_amount = Decimal(str(data.get("total_amount") or 0))
    method = data.get("allocation_method") or TransferChargeLine.METHOD_EQUAL
    allocator = tc_service.ALLOCATORS.get(method)
    if allocator is None:
        return JsonResponse({"rows": [], "total": total_amount})
    rows = allocator(farms, total_amount)
    return JsonResponse({"rows": rows, "total": total_amount})


@login_required
def transfer_charge_post(request, id):
    from django.http.request import RawPostDataException

    header = get_object_or_404(TransferChargeHeader, id=id)
    try:
        data = json.loads(request.body) if request.body else {}
    except (json.JSONDecodeError, RawPostDataException):
        data = {}
    try:
        tc_service.post(header, user=request.user, allow_duplicate=bool(data.get("allow_duplicate")))
    except tc_service.TransferChargeError as e:
        return _post_error_response(e, header)
    return JsonResponse(_transfer_charge_to_dict(header, detail=True))


@login_required
def transfer_charge_cancel(request, id):
    header = get_object_or_404(TransferChargeHeader, id=id)
    try:
        data = json.loads(request.body or "{}")
    except json.JSONDecodeError:
        data = {}
    try:
        tc_service.cancel(header, user=request.user, reason=data.get("reason") or "")
    except tc_service.TransferChargeError as e:
        return JsonResponse({"error": str(e)}, status=400)
    return JsonResponse(_transfer_charge_to_dict(header, detail=True))


@login_required
def transfer_charge_attachments(request, id):
    header = get_object_or_404(TransferChargeHeader, id=id)
    if request.method == "POST":
        if not header.is_editable:
            return JsonResponse({"error": "Attachments can only be added to a Draft or Pending Approval record."},
                               status=400)
        allowed = {"application/pdf", "image/jpeg", "image/png", "image/jpg"}
        created, refused = [], []
        for f in request.FILES.getlist("files"):
            if f.content_type not in allowed:
                refused.append(f"{f.name}: only PDF, JPG and PNG are accepted.")
                continue
            if f.size > 5 * 1024 * 1024:
                refused.append(f"{f.name}: larger than 5 MB.")
                continue
            att = TransferChargeAttachment.objects.create(header=header, file=f, uploaded_by=request.user)
            created.append({"id": att.id, "file_name": att.file_name, "file_type": att.file_type,
                           "url": att.file.url})
        return JsonResponse({"attachments": created, "refused": refused},
                            status=400 if refused and not created else 201)
    return JsonResponse({"attachments": [{
        "id": a.id, "file_name": a.file_name, "file_type": a.file_type, "url": a.file.url,
    } for a in header.attachments.all()]})


@login_required
def transfer_charge_attachment_delete(request, id, attachment_id):
    header = get_object_or_404(TransferChargeHeader, id=id)
    if not header.is_editable:
        return JsonResponse({"error": "Attachments can only be removed from a Draft or Pending Approval record."},
                           status=400)
    att = get_object_or_404(TransferChargeAttachment, id=attachment_id, header=header)
    att.file.delete(save=False)
    att.delete()
    return JsonResponse({"message": "Attachment removed"})


def transfer_charges_data(user, params):
    """Everything the report page needs — KPIs, the breakdown views, and the
    detailed table — from one filtered queryset so every figure on the page
    reconciles with every other."""
    qs = _scope_transfer_charge(user, TransferChargeHeader.objects.filter(
        status=TransferChargeHeader.STATUS_POSTED).select_related("cost_centre"))

    from_date = (params.get("from_date") or "").strip()
    to_date = (params.get("to_date") or "").strip()
    charge_type_id = (params.get("charge_type") or "").strip()
    charge_scope = (params.get("charge_scope") or "").strip()
    farm_id = (params.get("farm") or "").strip()
    branch_id = (params.get("branch") or "").strip()
    vehicle = (params.get("vehicle") or "").strip()
    dc_no = (params.get("transfer_no") or "").strip()

    if from_date:
        qs = qs.filter(charge_date__gte=date_from_query(from_date))
    if to_date:
        qs = qs.filter(charge_date__lte=date_from_query(to_date))
    if charge_type_id:
        qs = qs.filter(lines__charge_type_id=charge_type_id).distinct()
    if charge_scope:
        qs = qs.filter(lines__charge_scope=charge_scope).distinct()
    if farm_id:
        qs = qs.filter(stock_transfers__to_farm_id=farm_id).distinct()
    if branch_id:
        qs = qs.filter(stock_transfers__to_farm__branch_id=branch_id).distinct()
    if vehicle:
        qs = qs.filter(stock_transfers__vehicle_no__icontains=vehicle).distinct()
    if dc_no:
        qs = qs.filter(dc_no__icontains=dc_no)

    headers = list(qs.order_by("charge_date"))
    zero = Decimal("0")
    kpis = {
        "total_charges": sum((h.total_charges for h in headers), zero),
        "transport": sum((h.total_transport for h in headers), zero),
        "loading": sum((h.total_loading for h in headers), zero),
        "unloading": sum((h.total_unloading for h in headers), zero),
        "other": sum((h.total_other for h in headers), zero),
    }

    monthly = {}
    by_charge_type = {}
    by_farm = {}
    by_vehicle = {}
    by_branch = {}
    detail = []
    for h in headers:
        month_key = h.charge_date.strftime("%Y-%m")
        monthly[month_key] = monthly.get(month_key, zero) + h.total_charges

        transfers = list(h.stock_transfers.select_related("from_warehouse", "from_farm", "to_farm__branch").all())
        vehicle_nos = sorted({t.vehicle_no for t in transfers if t.vehicle_no})
        branch_names = sorted({str(t.to_farm.branch) for t in transfers if t.to_location_type == "farm" and t.to_farm_id})
        farm_names = sorted({str(t.to_farm) for t in transfers if t.to_location_type == "farm" and t.to_farm_id})
        for v in (vehicle_nos or ["(none)"]):
            by_vehicle[v] = by_vehicle.get(v, zero) + h.total_charges
        for b in (branch_names or ["(none)"]):
            by_branch[b] = by_branch.get(b, zero) + h.total_charges
        for f in (farm_names or ["(none)"]):
            by_farm[f] = by_farm.get(f, zero) + h.total_charges

        for line in h.lines.select_related("charge_type").all():
            by_charge_type[line.charge_type.name] = by_charge_type.get(line.charge_type.name, zero) + line.line_total

        detail.append({
            "id": h.id, "date": h.charge_date.isoformat(), "dc_no": h.dc_no,
            "from_location": str(transfers[0].from_location) if transfers else "",
            "to_farms": ", ".join(farm_names), "vehicle_no": ", ".join(vehicle_nos),
            "transport": h.total_transport, "loading": h.total_loading,
            "unloading": h.total_unloading, "other": h.total_other, "total_charges": h.total_charges,
        })

    return {
        "kpis": kpis,
        "monthly_trend": [{"month": k, "amount": v} for k, v in sorted(monthly.items())],
        "by_charge_type": [{"name": k, "amount": v} for k, v in sorted(by_charge_type.items())],
        "by_farm": [{"name": k, "amount": v} for k, v in sorted(by_farm.items())],
        "by_vehicle": [{"name": k, "amount": v} for k, v in sorted(by_vehicle.items())],
        "by_branch": [{"name": k, "amount": v} for k, v in sorted(by_branch.items())],
        "detail": detail,
    }


@login_required
def transfer_charges_report_data(request):
    """The web report's figures; the phone report reads the same function."""
    return JsonResponse(transfer_charges_data(request.user, request.GET))
