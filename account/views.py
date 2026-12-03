import csv
import io

from django.shortcuts import render, redirect
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse, Http404
from django.views import View
from django.views.decorators.http import require_POST
from django.utils import timezone
from django.utils.decorators import method_decorator
import json
import openpyxl
from django.http import HttpResponse

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.db import IntegrityError
from django.db.models.deletion import ProtectedError

from account.models import BankCashMaster, ChartOfAccount, CompanyProfile, FinancialYear, OrganizationCentre, PaymentMode, TermsConditions
from hatchery_master.models import STATES_AND_TERRITORIES
from inventory.models import Mapping, Sector, Warehouse
from Hitech_BIMS.entry_dates import date_from_query
from user.services.scoping import warehouse_choices

# Create your views here.
@login_required
def coa(request):
    from account.models import AccountGroup, AccountType
    context = {
        'account_types': AccountType.objects.all(),
        'account_groups': AccountGroup.objects.filter(is_active=True),
    }

    return render(request, "coa.html", context)


@login_required
def ledger_report(request):
    return render(request, "ledger_report.html")


@login_required
def profit_loss_report(request):
    return render(request, "profit_loss_report.html")


@login_required
def balance_sheet_report(request):
    return render(request, "balance_sheet_report.html")


@login_required
def vouchers(request):
    from account.models import Voucher, NarrationSettings
    from inventory.models import Warehouse
    return render(request, "journal.html", {
        "voucher_types": Voucher.TYPE_CHOICES,
        "sectors": warehouse_choices(request.user),
        "narration_settings": NarrationSettings.get_solo(),
    })


def _parse_csv_rows(upload):
    text = io.TextIOWrapper(upload.file, encoding="utf-8-sig")
    reader = csv.DictReader(text)
    reader.fieldnames = [(f or "").strip().lower() for f in (reader.fieldnames or [])]
    return list(enumerate(reader, start=2))


def _parse_excel_rows(upload):
    workbook = openpyxl.load_workbook(upload, read_only=True, data_only=True)
    sheet = workbook.active
    rows_iter = sheet.iter_rows(values_only=True)
    headers = [str(h or "").strip().lower() for h in next(rows_iter)]
    rows = []
    for row_num, values in enumerate(rows_iter, start=2):
        if not any(values):
            continue
        rows.append((row_num, dict(zip(headers, values))))
    return rows


@login_required
def fin_year(request):
    return render(request, "fin_year.html")


def _coa_head_label(is_cash):
    """The COA anchor group a Bank/Cash row's auto-created ledger files
    under — 'Bank Accounts' for a bank, 'Cash & Cash Equivalents' for cash.
    Shown read-only on the Bank/Cash Master so the mapping is visible before
    and after saving; falls back gracefully if the company's COA hasn't
    been generated yet."""
    role = 'CASH' if is_cash else 'BANK_ACCOUNTS'
    anchor = ChartOfAccount.objects.filter(system_role=role).first()
    return f"{anchor.code} - {anchor.description}" if anchor else "Not yet generated"


@login_required
def bank_cash(request):
    return render(request, "bank_cash.html", {
        "sectors": Warehouse.objects.all().order_by("name"),
        "bank_coa_head": _coa_head_label(is_cash=False),
        "cash_coa_head": _coa_head_label(is_cash=True),
    })


def _resolve_sectors(raw_ids):
    """(warehouses, error) for a list of office ids. Empty is valid and
    means 'All Offices' — a bank/cash record isn't pinned to one place."""
    ids = raw_ids or []
    warehouses = list(Warehouse.objects.filter(id__in=ids))
    if len(warehouses) != len(set(ids)):
        return None, "Invalid office ID"
    return warehouses, None


def _bank_cash_dict(row):
    from account.services.bank_cash import ledger_for_bank_cash
    offices = list(row.sectors.all())
    all_offices = not offices
    ledger = ledger_for_bank_cash(row)
    return {
        "id": row.id, "code": row.code, "is_cash": row.is_cash, "name": row.name,
        "coa_code": ledger.code if ledger else "",
        "sectors": [o.id for o in offices],
        "sector_names": "All Offices" if all_offices else ", ".join(o.name for o in offices),
        "micr": row.micr, "address": row.address, "email": row.email,
        "phone": row.phone, "fax": row.fax, "contact_person": row.contact_person,
        "coa_head": _coa_head_label(row.is_cash),
    }


@method_decorator(login_required, name="dispatch")
class BankCashMasterAPI(View):
    def get(self, request, id=None):
        if id:
            try:
                return JsonResponse(_bank_cash_dict(BankCashMaster.objects.prefetch_related("sectors").get(id=id)))
            except BankCashMaster.DoesNotExist:
                raise Http404("Record not found")
        rows = BankCashMaster.objects.prefetch_related("sectors").order_by("name")
        return JsonResponse([_bank_cash_dict(r) for r in rows], safe=False)

    def post(self, request):
        try:
            data = json.loads(request.body)
        except json.JSONDecodeError:
            return JsonResponse({"error": "Invalid JSON"}, status=400)

        if not data.get("name"):
            return JsonResponse({"error": "Name is required"}, status=400)

        offices, error = _resolve_sectors(data.get("sectors"))
        if error:
            return JsonResponse({"error": error}, status=400)

        try:
            row = BankCashMaster.objects.create(
                is_cash=bool(data.get("is_cash")), name=data["name"],
                micr=data.get("micr") or None,
                address=data.get("address") or None, email=data.get("email") or None,
                phone=data.get("phone") or None, fax=data.get("fax") or None,
                contact_person=data.get("contact_person") or None,
            )
            row.sectors.set(offices)
            return JsonResponse({"message": "Saved", "id": row.id, "code": row.code}, status=201)
        except (KeyError, ValidationError) as e:
            return JsonResponse({"error": str(e)}, status=400)
        except IntegrityError:
            return JsonResponse({"error": "A record with this code may already exist."}, status=400)

    def put(self, request, id):
        try:
            row = BankCashMaster.objects.get(id=id)
        except BankCashMaster.DoesNotExist:
            raise Http404("Record not found")

        try:
            data = json.loads(request.body)
        except json.JSONDecodeError:
            return JsonResponse({"error": "Invalid JSON"}, status=400)

        offices, error = _resolve_sectors(data.get("sectors"))
        if error:
            return JsonResponse({"error": error}, status=400)

        try:
            row.is_cash = bool(data.get("is_cash", row.is_cash))
            row.name = data.get("name", row.name)
            row.micr = data.get("micr") or None
            row.address = data.get("address") or None
            row.email = data.get("email") or None
            row.phone = data.get("phone") or None
            row.fax = data.get("fax") or None
            row.contact_person = data.get("contact_person") or None
            row.full_clean(exclude=["code"])
            row.save()
            row.sectors.set(offices)
            return JsonResponse({"message": "Updated"})
        except ValidationError as e:
            return JsonResponse({"error": "; ".join(e.messages)}, status=400)
        except IntegrityError:
            return JsonResponse({"error": "A record with this code may already exist."}, status=400)

    def delete(self, request, id):
        try:
            row = BankCashMaster.objects.get(id=id)
        except BankCashMaster.DoesNotExist:
            raise Http404("Record not found")
        row.delete()
        return JsonResponse({"message": "Deleted"})


@login_required
def payment_mode(request):
    return render(request, "payment_mode.html")


@login_required
def payment_mode_form(request, id=None):
    return render(request, "payment_mode_form.html", {
        "instance_id": id,
        "bank_cash_list": BankCashMaster.objects.order_by("name"),
        "category_choices": PaymentMode.CATEGORY_CHOICES,
        "applicable_choices": PaymentMode.APPLICABLE_CHOICES,
    })


def _payment_mode_dict(row):
    bcs = list(row.bank_cash.all())
    return {
        "id": row.id, "code": row.code, "name": row.name, "category": row.category,
        "bank_cash": [b.id for b in bcs],
        "bank_cash_names": ", ".join(f"{b.code} - {b.name}" for b in bcs),
        "applicable_for": row.applicable_for,
        "is_active": row.is_active, "is_default": row.is_default,
        "display_order": row.display_order,
        "description": row.description, "remarks": row.remarks,
    }


@method_decorator(login_required, name="dispatch")
class PaymentModeAPI(View):
    def get(self, request, id=None):
        if id:
            try:
                return JsonResponse(_payment_mode_dict(
                    PaymentMode.objects.prefetch_related("bank_cash").get(id=id)))
            except PaymentMode.DoesNotExist:
                raise Http404("Record not found")
        rows = PaymentMode.objects.prefetch_related("bank_cash").order_by("display_order", "name")
        return JsonResponse([_payment_mode_dict(r) for r in rows], safe=False)

    def post(self, request):
        try:
            data = json.loads(request.body)
        except json.JSONDecodeError:
            return JsonResponse({"error": "Invalid JSON"}, status=400)
        if not data.get("name"):
            return JsonResponse({"error": "Name is required"}, status=400)
        try:
            row = PaymentMode.objects.create(
                name=data["name"], category=data.get("category") or "Bank",
                applicable_for=data.get("applicable_for") or "Both",
                is_active=bool(data.get("is_active", True)),
                is_default=bool(data.get("is_default", False)),
                display_order=int(data.get("display_order") or 0),
                description=data.get("description") or "",
                remarks=data.get("remarks") or "",
            )
            row.bank_cash.set(data.get("bank_cash") or [])
            if row.is_default:
                PaymentMode.objects.exclude(pk=row.pk).update(is_default=False)
            return JsonResponse({"message": "Saved", "id": row.id, "code": row.code}, status=201)
        except (ValueError, IntegrityError):
            return JsonResponse({"error": "A payment mode with this name already exists."}, status=400)

    def put(self, request, id):
        try:
            row = PaymentMode.objects.get(id=id)
        except PaymentMode.DoesNotExist:
            raise Http404("Record not found")
        try:
            data = json.loads(request.body)
        except json.JSONDecodeError:
            return JsonResponse({"error": "Invalid JSON"}, status=400)
        try:
            row.name = data.get("name", row.name)
            row.category = data.get("category") or row.category
            row.applicable_for = data.get("applicable_for") or row.applicable_for
            row.is_active = bool(data.get("is_active", row.is_active))
            row.is_default = bool(data.get("is_default", row.is_default))
            row.display_order = int(data.get("display_order") or 0)
            row.description = data.get("description") or ""
            row.remarks = data.get("remarks") or ""
            row.full_clean(exclude=["code"])
            row.save()
            row.bank_cash.set(data.get("bank_cash") or [])
            if row.is_default:
                PaymentMode.objects.exclude(pk=row.pk).update(is_default=False)
            return JsonResponse({"message": "Updated"})
        except ValidationError as e:
            return JsonResponse({"error": "; ".join(e.messages)}, status=400)
        except IntegrityError:
            return JsonResponse({"error": "A payment mode with this name already exists."}, status=400)

    def delete(self, request, id):
        try:
            row = PaymentMode.objects.get(id=id)
        except PaymentMode.DoesNotExist:
            raise Http404("Record not found")
        row.delete()
        return JsonResponse({"message": "Deleted"})


# ---------------------------------------------------------------------------
# Cost Center (Account > Master > Cost Center)
# ---------------------------------------------------------------------------

def _default_company():
    return CompanyProfile.get_solo()


@login_required
def organization_centre(request):
    company = _default_company()
    return render(request, "organization_centre.html", {
        "centre_types": Sector.objects.order_by("name"),
        "branch_centre_type_code": OrganizationCentre.CENTRE_TYPE_BRANCH,
        "category_choices": OrganizationCentre.CATEGORY_CHOICES,
        "company_name": company.name if company else "",
    })


def _nearest_branch_name(cc):
    """Walk up from *cc* (including itself) to the nearest ancestor that's
    actually linked to a real Branch — so even a Shed/Unit deep in the tree
    can show which Branch it ultimately belongs to, without every node
    needing its own redundant Branch field to keep in sync."""
    node = cc
    seen = set()
    while node is not None and node.pk not in seen:
        if node.branch_id:
            return node.branch.branch_name
        seen.add(node.pk)
        node = node.parent
    return ""


def _organization_centre_dict(cc):
    return {
        "id": cc.id, "code": cc.code, "name": cc.name,
        "centre_type": cc.centre_type_id, "centre_type_name": cc.centre_type.name, "centre_type_code": cc.centre_type.code,
        "category": cc.category,
        "parent": cc.parent_id, "parent_label": f"{cc.parent.name} ({cc.parent.code})" if cc.parent_id else "",
        "level": cc.level,
        "description": cc.description,
        "effective_from": cc.effective_from.isoformat() if cc.effective_from else None,
        "effective_to": cc.effective_to.isoformat() if cc.effective_to else None,
        "is_active": cc.is_active,
        "is_locked": cc.is_locked,
        "allow_manual_selection": cc.allow_manual_selection,
        "allow_children_only": cc.allow_children_only,
        "is_default": cc.is_default,
        "approval_status": cc.approval_status,
        "approval_remarks": cc.approval_remarks,
        "branch": cc.branch_id,
        "branch_name": cc.branch.branch_name if cc.branch_id else "",
        "nearest_branch_name": _nearest_branch_name(cc),
        "company_name": cc.company.name if cc.company_id else "",
        "children_count": cc.children.count(),
        "created_by": cc.created_by.get_username() if cc.created_by_id else "",
        "created_at": timezone.localtime(cc.created_at).strftime("%d-%b-%Y %H:%M"),
        "updated_by": cc.updated_by.get_username() if cc.updated_by_id else "",
        "updated_at": timezone.localtime(cc.updated_at).strftime("%d-%b-%Y %H:%M"),
    }


@method_decorator(login_required, name="dispatch")
class OrganizationCentreAPI(View):
    def get(self, request, id=None):
        if id:
            try:
                return JsonResponse(_organization_centre_dict(
                    OrganizationCentre.objects.select_related("parent", "branch", "centre_type", "created_by", "updated_by").get(id=id)
                ))
            except OrganizationCentre.DoesNotExist:
                raise Http404("Organization centre not found")
        rows = OrganizationCentre.objects.select_related("parent", "branch", "centre_type", "created_by", "updated_by").order_by("code")
        return JsonResponse([_organization_centre_dict(r) for r in rows], safe=False)

    def post(self, request):
        try:
            data = json.loads(request.body)
        except json.JSONDecodeError:
            return JsonResponse({"error": "Invalid JSON"}, status=400)

        if not data.get("name"):
            return JsonResponse({"error": "Name is required"}, status=400)
        centre_type = Sector.objects.filter(id=data.get("centre_type")).first()
        if not centre_type:
            return JsonResponse({"error": "Invalid centre type"}, status=400)
        if centre_type.code == OrganizationCentre.CENTRE_TYPE_BRANCH:
            return JsonResponse(
                {"error": "Branch centres are created automatically from Broiler > Master > Branch — add the Branch there instead."},
                status=400,
            )
        category = data.get("category") or OrganizationCentre.CATEGORY_BOTH
        if category not in dict(OrganizationCentre.CATEGORY_CHOICES):
            return JsonResponse({"error": "Invalid category"}, status=400)
        parent_id = data.get("parent") or None
        if parent_id and OrganizationCentre.objects.filter(id=parent_id, is_locked=True).exists():
            return JsonResponse({"error": "The selected parent centre is locked."}, status=400)

        try:
            cc = OrganizationCentre(
                company=_default_company(), name=data["name"], centre_type=centre_type,
                category=category,
                parent_id=parent_id,
                description=data.get("description", ""),
                effective_from=data.get("effective_from") or None,
                effective_to=data.get("effective_to") or None,
                is_active=bool(data.get("is_active", True)),
                allow_manual_selection=bool(data.get("allow_manual_selection", True)),
                allow_children_only=bool(data.get("allow_children_only", False)),
                is_default=bool(data.get("is_default", False)),
                created_by=request.user, updated_by=request.user,
            )
            cc.full_clean(exclude=["code"])
            cc.save()
            return JsonResponse({"message": "Saved", "id": cc.id, "code": cc.code}, status=201)
        except (KeyError, ValidationError) as e:
            message = "; ".join(e.messages) if hasattr(e, "messages") else str(e)
            return JsonResponse({"error": message}, status=400)
        except IntegrityError:
            return JsonResponse({"error": "An organization centre with this code may already exist."}, status=400)

    def put(self, request, id):
        try:
            cc = OrganizationCentre.objects.select_related("centre_type").get(id=id)
        except OrganizationCentre.DoesNotExist:
            raise Http404("Organization centre not found")
        if cc.is_locked:
            return JsonResponse({"error": "This organization centre is locked."}, status=400)

        try:
            data = json.loads(request.body)
        except json.JSONDecodeError:
            return JsonResponse({"error": "Invalid JSON"}, status=400)

        centre_type = Sector.objects.filter(id=data.get("centre_type", cc.centre_type_id)).first()
        if not centre_type:
            return JsonResponse({"error": "Invalid centre type"}, status=400)
        if not cc.branch_id and centre_type.code == OrganizationCentre.CENTRE_TYPE_BRANCH:
            return JsonResponse(
                {"error": "Branch centres are created automatically from Broiler > Master > Branch — this one isn't linked to a Branch."},
                status=400,
            )
        category = data.get("category", cc.category)
        if category not in dict(OrganizationCentre.CATEGORY_CHOICES):
            return JsonResponse({"error": "Invalid category"}, status=400)
        parent_id = data.get("parent") or None
        if parent_id and int(parent_id) == cc.id:
            return JsonResponse({"error": "An organization centre cannot be its own parent"}, status=400)
        if parent_id and OrganizationCentre.objects.filter(id=parent_id, is_locked=True).exists():
            return JsonResponse({"error": "The selected parent centre is locked."}, status=400)

        try:
            cc.name = data.get("name", cc.name)
            cc.centre_type = centre_type
            cc.category = category
            cc.parent_id = parent_id
            cc.description = data.get("description", cc.description)
            cc.effective_from = data.get("effective_from") or None
            cc.effective_to = data.get("effective_to") or None
            cc.is_active = bool(data.get("is_active", cc.is_active))
            cc.allow_manual_selection = bool(data.get("allow_manual_selection", cc.allow_manual_selection))
            cc.allow_children_only = bool(data.get("allow_children_only", cc.allow_children_only))
            cc.is_default = bool(data.get("is_default", cc.is_default))
            cc.updated_by = request.user
            cc.full_clean(exclude=["code"])
            cc.save()
            return JsonResponse({"message": "Updated"})
        except ValidationError as e:
            return JsonResponse({"error": "; ".join(e.messages)}, status=400)
        except IntegrityError:
            return JsonResponse({"error": "An organization centre with this code may already exist."}, status=400)

    def delete(self, request, id):
        try:
            cc = OrganizationCentre.objects.get(id=id)
        except OrganizationCentre.DoesNotExist:
            raise Http404("Organization centre not found")
        if cc.is_locked:
            return JsonResponse({"error": "This organization centre is locked."}, status=400)
        try:
            cc.delete()
        except ProtectedError as e:
            related = sorted({str(obj._meta.verbose_name) for obj in list(e.protected_objects)[:50]})
            names = ", ".join(related) if related else "other records"
            return JsonResponse(
                {"error": f"Cannot delete: this organization centre is used in {names}."}, status=400
            )
        return JsonResponse({"message": "Deleted"})


@login_required
def organization_centre_duplicate(request, id):
    """Clone one centre — same parent/centre_type/category, a fresh
    auto-generated code, unlocked, approval reset to Draft."""
    if request.method != "POST":
        return JsonResponse({"error": "POST required."}, status=405)
    try:
        source = OrganizationCentre.objects.select_related("centre_type").get(id=id)
    except OrganizationCentre.DoesNotExist:
        return JsonResponse({"error": "Organization centre not found."}, status=404)
    try:
        clone = OrganizationCentre(
            company=source.company, parent_id=source.parent_id,
            name=f"{source.name} (Copy)", centre_type=source.centre_type,
            category=source.category, description=source.description,
            effective_from=source.effective_from, effective_to=source.effective_to,
            is_active=source.is_active,
            allow_manual_selection=source.allow_manual_selection,
            allow_children_only=source.allow_children_only,
            created_by=request.user, updated_by=request.user,
        )
        clone.full_clean(exclude=["code"])
        clone.save()
        return JsonResponse({"message": "Duplicated", "id": clone.id, "code": clone.code}, status=201)
    except ValidationError as e:
        return JsonResponse({"error": "; ".join(e.messages)}, status=400)
    except IntegrityError:
        return JsonResponse({"error": "An organization centre with this code may already exist."}, status=400)


@login_required
def cost_center_toggle_lock(request, id):
    if request.method != "POST":
        return JsonResponse({"error": "Invalid request method."}, status=400)
    try:
        cc = OrganizationCentre.objects.get(id=id)
    except OrganizationCentre.DoesNotExist:
        return JsonResponse({"error": "Organization centre not found."}, status=404)
    cc.is_locked = not cc.is_locked
    cc.save(update_fields=["is_locked"])
    return JsonResponse({"message": "Organization centre updated", "is_locked": cc.is_locked})


@login_required
def cost_center_approve(request, id):
    """Set approval status (Approved/Rejected/Pending) with optional
    remarks. Gated behind the same 'edit' permission as the rest of the
    master — a distinct Approve permission would need extending the whole
    Web-Access permission matrix, out of scope for this page alone."""
    if request.method != "POST":
        return JsonResponse({"error": "Invalid request method."}, status=400)
    try:
        cc = OrganizationCentre.objects.get(id=id)
    except OrganizationCentre.DoesNotExist:
        return JsonResponse({"error": "Organization centre not found."}, status=404)
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)
    status = data.get("approval_status")
    if status not in dict(OrganizationCentre.APPROVAL_CHOICES):
        return JsonResponse({"error": "Invalid approval status"}, status=400)
    cc.approval_status = status
    cc.approval_remarks = data.get("approval_remarks", cc.approval_remarks)
    cc.updated_by = request.user
    cc.save(update_fields=["approval_status", "approval_remarks", "updated_by", "updated_at"])
    return JsonResponse({"message": "Approval status updated"})


def _cost_center_tree_node(cc, children_by_parent):
    return {
        "id": cc.id, "code": cc.code, "name": cc.name, "level": cc.level,
        "centre_type_name": cc.centre_type.name, "centre_type_code": cc.centre_type.code, "category": cc.category,
        "is_active": cc.is_active, "is_locked": cc.is_locked,
        "approval_status": cc.approval_status,
        "children": [
            _cost_center_tree_node(child, children_by_parent)
            for child in children_by_parent.get(cc.id, [])
        ],
    }


@login_required
def cost_center_tree(request):
    """Full hierarchy as nested JSON, for the tree panel."""
    rows = list(OrganizationCentre.objects.select_related("centre_type").order_by("code"))
    children_by_parent = {}
    for cc in rows:
        children_by_parent.setdefault(cc.parent_id, []).append(cc)
    roots = children_by_parent.get(None, [])
    return JsonResponse({"tree": [_cost_center_tree_node(cc, children_by_parent) for cc in roots]})


@login_required
def cost_center_children(request, id):
    """Direct children of one organization centre (id=0 for top-level roots)."""
    parent_id = id or None
    rows = OrganizationCentre.objects.select_related("centre_type").filter(parent_id=parent_id).order_by("code")
    return JsonResponse([{
        "id": r.id, "code": r.code, "name": r.name, "level": r.level,
        "centre_type_name": r.centre_type.name, "is_active": r.is_active,
    } for r in rows], safe=False)


@login_required
def cost_center_parent(request, id):
    try:
        cc = OrganizationCentre.objects.select_related("parent__centre_type").get(id=id)
    except OrganizationCentre.DoesNotExist:
        return JsonResponse({"error": "Organization centre not found."}, status=404)
    if not cc.parent_id:
        return JsonResponse({})
    return JsonResponse(_organization_centre_dict(OrganizationCentre.objects.select_related("centre_type", "branch", "created_by", "updated_by").get(id=cc.parent_id)))


@login_required
def cost_center_export_excel(request):
    workbook = openpyxl.Workbook()
    sheet = workbook.active
    sheet.title = "Organization Centres"
    headers = ["Code", "Name", "Centre Type", "Category", "Level", "Parent", "Branch", "Status", "Locked", "Approval Status", "Effective From", "Effective To"]
    sheet.append(headers)
    for cc in OrganizationCentre.objects.select_related("centre_type", "parent", "branch").order_by("code"):
        sheet.append([
            cc.code, cc.name, cc.centre_type.name, cc.get_category_display(), cc.level,
            cc.parent.code if cc.parent_id else "",
            cc.branch.branch_name if cc.branch_id else "",
            "Active" if cc.is_active else "Inactive",
            "Yes" if cc.is_locked else "No",
            cc.approval_status,
            cc.effective_from.isoformat() if cc.effective_from else "",
            cc.effective_to.isoformat() if cc.effective_to else "",
        ])
    for column_cells in sheet.columns:
        lengths = [len(str(cell.value)) for cell in column_cells if cell.value is not None]
        sheet.column_dimensions[column_cells[0].column_letter].width = max(10, (max(lengths) if lengths else 0) + 2)

    response = HttpResponse(content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response["Content-Disposition"] = 'attachment; filename="organization_centres.xlsx"'
    workbook.save(response)
    return response


# ---------------------------------------------------------------------------
# Organization Centre Mapping (Account > Master > Organization Centre Mapping)
# ---------------------------------------------------------------------------
# Separate from the Organization Centre master on purpose: that page only
# names/codes a centre; this page is the one place that says which Office(s)
# route their postings to it. Entirely manual — no auto-creation, no
# auto-sync — built on the same generic Mapping table Inventory > Office
# Mapping uses, under its own type so it doesn't show up on that screen.

@login_required
def cost_center_mapping(request):
    return render(request, "organization_centre_mapping.html")


@login_required
def cost_center_mapping_data(request):
    mapped = dict(
        Mapping.objects.filter(type=Mapping.TYPE_OFFICE_COST_CENTER, to_id__isnull=False)
        .values_list("from_id", "to_id")
    )
    cost_center_names = dict(OrganizationCentre.objects.values_list("id", "name"))
    offices = [
        {
            "id": office.id, "name": office.name,
            "cost_center_id": mapped.get(office.id),
            "cost_center_name": cost_center_names.get(mapped.get(office.id), ""),
        }
        for office in Warehouse.objects.order_by("name")
    ]
    cost_centers = list(OrganizationCentre.objects.order_by("code").values("id", "code", "name"))
    return JsonResponse({"offices": offices, "cost_centers": cost_centers})


@login_required
def cost_center_mapping_save(request):
    if request.method != "POST":
        return JsonResponse({"error": "POST required."}, status=405)
    try:
        data = json.loads(request.body)
    except json.JSONDecodeError:
        return JsonResponse({"error": "Invalid JSON"}, status=400)

    office_id = data.get("office")
    cost_center_id = data.get("cost_center") or None
    if not office_id:
        return JsonResponse({"error": "Office is required"}, status=400)
    if not Warehouse.objects.filter(id=office_id).exists():
        return JsonResponse({"error": "Office not found"}, status=404)
    if cost_center_id and not OrganizationCentre.objects.filter(id=cost_center_id).exists():
        return JsonResponse({"error": "Organization centre not found"}, status=404)

    if cost_center_id is None:
        Mapping.objects.filter(type=Mapping.TYPE_OFFICE_COST_CENTER, from_id=office_id).delete()
    else:
        Mapping.objects.update_or_create(
            type=Mapping.TYPE_OFFICE_COST_CENTER, from_id=office_id,
            defaults={"to_id": cost_center_id},
        )
    return JsonResponse({"message": "Mapping saved"})


@login_required
def cost_center_report(request):
    return render(request, "cost_center_report.html")


@login_required
def branch_summary_report(request):
    return render(request, "branch_summary_report.html")


@method_decorator(login_required, name="dispatch")
class FinancialYearAPI(View):
    def get(self, request, id=None):
        """
        Get details of a single financial year by ID or list all financial years.
        """
        if id:
            try:
                fin_year = FinancialYear.objects.get(id=id)
                return JsonResponse(
                    {
                        "id": fin_year.id,
                        "start_date": fin_year.start_date,
                        "end_date": fin_year.end_date,
                        "is_active": fin_year.is_active,
                        "state": fin_year.state,
                    }
                )
            except FinancialYear.DoesNotExist:
                raise Http404("Financial Year not found")
        else:
            fin_years = list(
                FinancialYear.objects.values(
                    "id", "start_date", "end_date", "is_active", "state"
                )
            )
            return JsonResponse(fin_years, safe=False)

    def post(self, request):
        """
        Create a new financial year.
        """
        try:
            data = json.loads(request.body)
        except json.JSONDecodeError:
            return JsonResponse({"error": "Invalid JSON"}, status=400)

        try:
            fin_year = FinancialYear.objects.create(
                start_date=data["start_date"],
                end_date=data["end_date"],
                is_active=data.get("is_active", False),
            )
            return JsonResponse(
                {
                    "message": "Financial year created",
                    "id": fin_year.id,
                    "start_date": fin_year.start_date,
                    "end_date": fin_year.end_date,
                    "is_active": fin_year.is_active,
                },
                status=201,
            )
        except Exception as e:
            return JsonResponse({"error": str(e)}, status=400)

    def put(self, request, id):
        """
        Update an existing financial year.
        """
        try:
            fin_year = FinancialYear.objects.get(id=id)
        except FinancialYear.DoesNotExist:
            raise Http404("Financial Year not found")

        try:
            data = json.loads(request.body)
            fin_year.start_date = data["start_date"]
            fin_year.end_date = data["end_date"]
            fin_year.is_active = data["is_active"]
            if data.get("state") in dict(FinancialYear.STATE_CHOICES):
                fin_year.state = data["state"]
            fin_year.save()
            return JsonResponse(
                {
                    "message": "Financial year updated",
                    "id": fin_year.id,
                    "start_date": fin_year.start_date,
                    "end_date": fin_year.end_date,
                    "is_active": fin_year.is_active,
                    "state": fin_year.state,
                }
            )
        except Exception as e:
            return JsonResponse({"error": str(e)}, status=400)

    def delete(self, request, id):
        """
        Delete a financial year by ID.
        """
        try:
            fin_year = FinancialYear.objects.get(id=id)
        except FinancialYear.DoesNotExist:
            raise Http404("Financial Year not found")

        fin_year.delete()
        return JsonResponse({"message": "Financial year deleted"})


@method_decorator(login_required, name="dispatch")
class ChartOfAccountsAPI(View):
    def get(self, request, id=None):
        """
        Get details of a single chart of account by ID or list all chart of accounts.
        """
        if id:
            try:
                coa = ChartOfAccount.objects.get(id=id)
                return JsonResponse(
                    {
                        "id": coa.id,
                        "code": coa.code,
                        "description": coa.description,
                        "type": coa.type,
                        "control_type": coa.control_type,
                        "status": coa.status,
                        "schedule": coa.schedule_id,
                        "schedule__name": coa.schedule.name,
                        "created_at": timezone.localtime(coa.created_at).strftime("%d-%b-%Y %H:%M"),
                    }
                )
            except ChartOfAccount.DoesNotExist:
                raise Http404("Chart of Account not found")
        else:
            coas = ChartOfAccount.objects.values(
                "id", "code", "description", "type","control_type", "status", "schedule_id", "schedule__name","created_at"
            )
            formatted_coas = [
                {
                    **coa,
                    "created_at": timezone.localtime(coa["created_at"]).strftime("%d-%b-%Y %H:%M"),
                }
                for coa in coas
            ]
            return JsonResponse(formatted_coas, safe=False)

    def post(self, request):
        """
        Create a new chart of account.
        """
        try:
            data = json.loads(request.body)
        except json.JSONDecodeError:
            return JsonResponse({"error": "Invalid JSON"}, status=400)

        try:
            coa = ChartOfAccount.objects.create(
                code=data["code"],
                description=data["description"],
                type=data["type"],
                control_type=data["control_type"],
                status=data["status"],
                schedule_id=data["schedule"],
            )
            return JsonResponse(
                {
                    "message": "Chart of Account created",
                    "id": coa.id,
                    "code": coa.code,
                    "description": coa.description,
                    "type": coa.type,
                    "control_type": coa.control_type,
                    "status": coa.status,
                    "schedule": coa.schedule_id,
                },
                status=201,
            )
        except Exception as e:
            return JsonResponse({"error": str(e)}, status=400)

    def put(self, request, id):
        """
        Update an existing chart of account.
        """
        try:
            coa = ChartOfAccount.objects.get(id=id)
        except ChartOfAccount.DoesNotExist:
            raise Http404("Chart of Account not found")
        
        try:
            data = json.loads(request.body)
            coa.code = data["code"]
            coa.description = data["description"]
            coa.type = data["type"]
            coa.status = data["status"]
            coa.schedule_id = data["schedule"]
            coa.save()
            return JsonResponse(
                {
                    "message": "Chart of Account updated",
                    "id": coa.id,
                    "code": coa.code,
                    "description": coa.description,
                    "type": coa.type,
                    "status": coa.status,
                    "schedule": coa.schedule_id,
                }
            )
        except Exception as e:
            return JsonResponse({"error": str(e)}, status=400)
        
    def delete(self, request, id):

        try:
            coa = ChartOfAccount.objects.get(id=id)
        except ChartOfAccount.DoesNotExist:
            raise Http404("Chart of Account not found")
        
        coa.delete()
        return JsonResponse({"message": "Chart of Account deleted"})


@login_required
def company_profile(request):
    return render(request, "company_profile.html", {
        "states_and_union_territories": STATES_AND_TERRITORIES,
    })


@login_required
def company_profile_form(request, id=None):
    profile = CompanyProfile.objects.filter(id=id).first() if id else None
    if id and not profile:
        messages.error(request, "Company profile not found.")
        return redirect("company_profile")
    return render(request, "company_profile_form.html", {
        "profile": profile,
        "states_and_union_territories": STATES_AND_TERRITORIES,
    })


def _company_profile_to_dict(profile):
    return {
        "id": profile.id, "name": profile.name, "address": profile.address,
        "state": profile.state, "mobile": profile.mobile, "email": profile.email,
        "gstin": profile.gstin, "pan": profile.pan, "is_default": profile.is_default,
        "bank_name": profile.bank_name, "bank_account_no": profile.bank_account_no,
        "ifsc_code": profile.ifsc_code, "bank_branch": profile.bank_branch,
        "logo_url": profile.logo.url if profile.logo else "",
        "warehouse_count": profile.warehouses.count(),
    }


@method_decorator(login_required, name="dispatch")
class CompanyProfileAPI(View):
    """Letterhead/bank-detail records an office can print its documents
    under. One install can now hold several (a group running more than one
    legal entity); ``is_default`` marks the one that any office without its
    own company falls back to, so there is never a state with none."""

    FIELDS = ["name", "address", "state", "mobile", "email", "gstin", "pan",
              "bank_name", "bank_account_no", "ifsc_code", "bank_branch"]

    def get(self, request, id=None):
        if id:
            profile = CompanyProfile.objects.filter(id=id).first()
            if not profile:
                return JsonResponse({"error": "Company profile not found."}, status=404)
            return JsonResponse(_company_profile_to_dict(profile))
        profiles = CompanyProfile.objects.order_by("-is_default", "name")
        return JsonResponse([_company_profile_to_dict(p) for p in profiles], safe=False)

    def post(self, request):
        try:
            data = json.loads(request.body or "{}")
            profile = CompanyProfile()
            for field in self.FIELDS:
                setattr(profile, field, (data.get(field) or "").strip())
            profile.is_default = bool(data.get("is_default"))
            profile.full_clean()
            profile.save()
            return JsonResponse(_company_profile_to_dict(profile), status=201)
        except ValidationError as e:
            return JsonResponse({"error": " ".join(e.messages) if hasattr(e, "messages") else str(e)}, status=400)
        except Exception as e:
            return JsonResponse({"error": str(e)}, status=400)

    def put(self, request, id):
        profile = CompanyProfile.objects.filter(id=id).first()
        if not profile:
            return JsonResponse({"error": "Company profile not found."}, status=404)
        try:
            data = json.loads(request.body or "{}")
            for field in self.FIELDS:
                if field in data:
                    setattr(profile, field, (data.get(field) or "").strip())
            if "is_default" in data:
                profile.is_default = bool(data.get("is_default"))
            profile.full_clean()
            profile.save()
            return JsonResponse(_company_profile_to_dict(profile))
        except ValidationError as e:
            return JsonResponse({"error": " ".join(e.messages) if hasattr(e, "messages") else str(e)}, status=400)
        except Exception as e:
            return JsonResponse({"error": str(e)}, status=400)

    def delete(self, request, id):
        profile = CompanyProfile.objects.filter(id=id).first()
        if not profile:
            return JsonResponse({"error": "Company profile not found."}, status=404)
        if profile.warehouses.exists():
            return JsonResponse(
                {"error": "This company is assigned to one or more offices. Reassign them first."},
                status=400)
        if CompanyProfile.objects.count() <= 1:
            return JsonResponse({"error": "At least one company profile must remain."}, status=400)
        was_default = profile.is_default
        profile.delete()
        if was_default:
            fallback = CompanyProfile.objects.order_by("pk").first()
            if fallback:
                fallback.is_default = True
                fallback.save(update_fields=["is_default"])
        return JsonResponse({"message": "Company profile deleted"})


@login_required
@require_POST
def company_profile_logo(request, id):
    """Separate from the text-field PUT above: a logo is a file upload
    (multipart), and the rest of the form is plain JSON — mixing the two on
    one endpoint would mean every save round-trips the image whether or not
    it changed."""
    profile = CompanyProfile.objects.filter(id=id).first()
    if not profile:
        return JsonResponse({"error": "Company profile not found."}, status=404)
    logo = request.FILES.get("logo")
    if not logo:
        return JsonResponse({"error": "Choose an image to upload."}, status=400)
    profile.logo = logo
    try:
        profile.full_clean()
        profile.save()
    except ValidationError as e:
        return JsonResponse({"error": " ".join(e.messages) if hasattr(e, "messages") else str(e)}, status=400)
    return JsonResponse({"logo_url": profile.logo.url})


@login_required()
def terms(request):
    return render(request, "t&c.html", {"party_types": TermsConditions.PartyType.choices})


@method_decorator(login_required, name="dispatch")
class TermsConditionsAPI(View):

    def get(self, request, id=None):
        if id:
            try:
                terms_conditions = TermsConditions.objects.get(id=id)
                return JsonResponse(
                    {
                        "id": terms_conditions.id,
                        "type": terms_conditions.type,
                        "party_type": terms_conditions.party_type,
                        "condition": terms_conditions.condition,
                    }
                )
            except TermsConditions.DoesNotExist:
                raise Http404("TermsConditions not found")
        else:
            terms_conditions = list(
                TermsConditions.objects.values("id", "type", "party_type", "condition")
            )
            return JsonResponse(terms_conditions, safe=False)

    def post(self, request):
        try:
            data = json.loads(request.body)  # Expect JSON payload
        except json.JSONDecodeError:
            return JsonResponse({"error": "Invalid JSON"}, status=400)

        TermsConditions.objects.create(
            type=data.get("type"),
            party_type=data.get("party_type") or TermsConditions.PartyType.CUSTOMER,
            condition=data.get("condition"),
        )
        return JsonResponse({"message": "TermsConditions created"}, status=201)

    def put(self, request, id):
        try:
            terms_conditions = TermsConditions.objects.get(id=id)
        except TermsConditions.DoesNotExist:
            raise Http404("TermsConditions not found")

        try:
            data = json.loads(request.body)  # Expect JSON payload
        except json.JSONDecodeError:
            return JsonResponse({"error": "Invalid JSON"}, status=400)

        terms_conditions.type = data.get("type", terms_conditions.type)
        terms_conditions.party_type = data.get("party_type", terms_conditions.party_type)
        terms_conditions.condition = data.get("condition", terms_conditions.condition)
        terms_conditions.save()

        return JsonResponse({"message": "TermsConditions updated"})

    def delete(self, request, id):
        try:
            terms_conditions = TermsConditions.objects.get(id=id)
        except TermsConditions.DoesNotExist:
            raise Http404("TermsConditions not found")

        terms_conditions.delete()
        return JsonResponse({"message": "TermsConditions deleted"})


# ------------------------------------------------------------ journal voucher report

JV_REPORT_COLUMNS = [
    ("Date", "date"), ("JV No.", "voucher_no"), ("Journal Type", "voucher_type"),
    ("Branch", "branch"), ("Profit / Cost Centre", "centre"),
    ("From Account", "from_account"),
    ("To Account", "to_account"), ("Reference", "reference"),
    ("Total Debit", "debit"), ("Total Credit", "credit"),
    ("Narration", "narration"), ("Status", "status"),
    ("Created By", "created_by"), ("Created Time", "created_time"),
]


@login_required(login_url="login")
def journal_voucher_report(request):
    """Account > Reports > Journal Voucher Report — every entry made in the
    Journal in a date range with its journal type, branch, cost centres,
    narration and totals, each expandable to its own ledger lines.

    Entries other modules post for themselves are not listed here; they are in
    the ledgers, so these totals are the Journal's own and are not meant to
    match the trial balance.

    Money totals count Posted vouchers only: a Draft is not in the books yet and
    a Cancelled one has been taken out. Both are still listed, and the KPI strip
    reports them separately rather than hiding them.
    """
    from decimal import Decimal
    from django.utils.dateparse import parse_date
    from django.contrib.auth import get_user_model
    from account.models import Voucher, VoucherLine

    def g(key):
        return (request.GET.get(key) or "").strip()

    from_date, to_date = g("from_date"), g("to_date")

    # A register of vouchers is nearly always asked about the last few days,
    # and a page that opens on everything since inception makes you filter
    # before you can read. Only on a bare visit: once any filter is in the
    # query string the user has said what they want, and clearing the dates
    # deliberately still gives the whole history.
    if not request.GET:
        import datetime

        today = datetime.date.today()
        from_date = (today - datetime.timedelta(days=6)).strftime("%Y-%m-%d")
        to_date = today.strftime("%Y-%m-%d")
    branch, cost_centre = g("branch"), g("cost_centre")
    voucher_no, ledger = g("voucher_no"), g("ledger")
    journal_type, status = g("journal_type"), g("status")
    created_by, narration = g("created_by"), g("narration")
    export = g("export").lower()

    # Voucher.sector is the Warehouse (Office / Branch) the entry belongs to,
    # so the report narrows with the user's sectors. Vouchers with no sector
    # are kept — an unfiled entry is not evidence the user should be denied it,
    # and dropping it would change the debit/credit totals rather than restrict
    # what is visible.
    from user.services.scoping import scope_any

    from account.services import journal

    qs = scope_any(request.user,
                   journal.journal_entries(Voucher.objects.all()), sectors="sector_id"
                   ).select_related("sector", "created_by")                     .prefetch_related("lines__account", "lines__cost_center")                     .order_by("-date", "-id")

    fd = date_from_query(from_date)
    td = date_from_query(to_date)
    if fd:
        qs = qs.filter(date__gte=fd)
    if td:
        qs = qs.filter(date__lte=td)
    if branch:
        qs = qs.filter(sector_id=branch)
    if voucher_no:
        qs = qs.filter(voucher_no__icontains=voucher_no)
    if journal_type:
        qs = qs.filter(voucher_type=journal_type)
    if status:
        qs = qs.filter(status=status)
    if created_by:
        qs = qs.filter(created_by_id=created_by)
    if narration:
        qs = qs.filter(narration__icontains=narration)
    # Line-level filters match a voucher when any of its lines match.
    if cost_centre:
        qs = qs.filter(lines__cost_center_id=cost_centre).distinct()
    if ledger:
        qs = qs.filter(lines__account_id=ledger).distinct()

    rows = []
    totals = {"debit": Decimal("0"), "credit": Decimal("0")}
    counts = {"posted": 0, "draft": 0, "cancelled": 0, "entries": 0, "unbalanced": 0}
    for v in qs:
        lines = list(v.lines.all())

        # One column for the centre, whichever kind applies: a centre is a cost
        # centre, a profit centre, or both, and the voucher simply carries the
        # one it was booked against.
        centres = ", ".join(dict.fromkeys(
            ln.cost_center.name for ln in lines if ln.cost_center_id))

        # Money moves from the credited account to the debited one, so From is
        # the credit side and To is the debit side.
        def accounts_on(side):
            return ", ".join(dict.fromkeys(
                ln.account.description for ln in lines
                if ln.account_id and (ln.credit if side == "credit" else ln.debit)))

        debit = Decimal(str(v.total_debit or 0))
        credit = Decimal(str(v.total_credit or 0))
        counts["entries"] += len(lines)
        counts[v.status.lower()] = counts.get(v.status.lower(), 0) + 1
        # A posted voucher whose sides disagree is a data-integrity problem, not
        # a rounding quirk — surface it rather than letting it sit in a total.
        unbalanced = v.status == "Posted" and debit != credit
        if unbalanced:
            counts["unbalanced"] += 1
        if v.status == "Posted":
            totals["debit"] += debit
            totals["credit"] += credit
        rows.append({
            "id": v.id,
            "date": v.date,
            "voucher_no": v.voucher_no or "—",
            "voucher_type": v.voucher_type,
            "branch": v.sector.name if v.sector_id else "",
            "centre": centres,
            "from_account": accounts_on("credit"),
            "to_account": accounts_on("debit"),
            "narration": v.narration or "",
            "reference": v.reference or "",
            "debit": debit, "credit": credit,
            "status": v.status,
            "unbalanced": unbalanced,
            "created_by": ((v.created_by.get_full_name() or v.created_by.username)
                           if v.created_by_id else ""),
            "created_time": v.created_at,
            "lines": [{
                "no": ln.line_no,
                "ledger": ln.account.description if ln.account_id else "",
                "code": ln.account.code if ln.account_id else "",
                "debit": ln.debit, "credit": ln.credit,
                "cost_centre": ln.cost_center.name if ln.cost_center_id else "",
                "narration": ln.narration or "",
            } for ln in lines],
        })

    criteria = "From: %s   To: %s   %d voucher(s)" % (
        from_date or "Beginning", to_date or "Date", len(rows))

    context = {
        "rows": rows, "totals": totals, "counts": counts, "criteria": criteria,
        "columns": JV_REPORT_COLUMNS,
        "from_date": from_date, "to_date": to_date, "branch": branch,
        "cost_centre": cost_centre, "voucher_no": voucher_no, "ledger": ledger,
        "journal_type": journal_type, "status": status,
        "created_by": created_by, "narration": narration,
        "branches": warehouse_choices(request.user),
        "cost_centres": OrganizationCentre.objects.order_by("name"),
        "ledgers": ChartOfAccount.objects.filter(is_postable=True).order_by("code"),
        "journal_types": Voucher.TYPE_CHOICES,
        "statuses": Voucher.STATUS_CHOICES,
        "users": get_user_model().objects.filter(
            id__in=journal.journal_entries(Voucher.objects.exclude(created_by=None))
            .values_list("created_by_id", flat=True)).order_by("username"),
        "company": CompanyProfile.get_solo(),
    }
    if export == "excel":
        return _journal_voucher_excel(context)
    return render(request, "journal_voucher_report.html", context)


def _journal_voucher_excel(ctx):
    """Stream the Journal Voucher Report as an .xlsx workbook, each voucher
    followed by its own ledger lines so the export stands on its own."""
    from openpyxl.styles import Alignment, Font, PatternFill
    from openpyxl.utils import get_column_letter

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Journal Vouchers"
    bold = Font(bold=True)

    ws.append([ctx["company"].name if ctx["company"] else ""])
    ws["A1"].font = Font(bold=True, size=14)
    ws.append(["Journal Voucher Report"])
    ws["A2"].font = bold
    ws.append([ctx["criteria"]])
    ws.append([])

    head_row = ws.max_row + 1
    ws.append([label for label, _key in ctx["columns"]])
    fill = PatternFill("solid", fgColor="1B3A6B")
    for cell in ws[head_row]:
        cell.font = Font(bold=True, color="FFFFFF")
        cell.fill = fill
        cell.alignment = Alignment(horizontal="center", wrap_text=True)

    for row in ctx["rows"]:
        ws.append([
            row["date"].strftime("%d-%m-%Y") if row["date"] else "",
            row["voucher_no"], row["voucher_type"], row["branch"],
            row["centre"],
            row["from_account"], row["to_account"], row["reference"],
            row["debit"], row["credit"], row["narration"], row["status"],
            row["created_by"],
            timezone.localtime(row["created_time"]).strftime("%d-%m-%Y %H:%M")
            if row["created_time"] else "",
        ])
        for line in row["lines"]:
            detail = ws.max_row + 1
            ws.append(["", "   %s" % line["no"], line["code"], line["ledger"],
                       line["cost_centre"], "", "", "",
                       line["debit"], line["credit"], line["narration"], "", "", ""])
            for cell in ws[detail]:
                cell.font = Font(italic=True, color="555555")

    total = ws.max_row + 1
    ws.append(["", "", "", "", "", "", "", "Grand Total (Posted)",
               ctx["totals"]["debit"], ctx["totals"]["credit"], "", "", "", ""])
    for cell in ws[total]:
        cell.font = bold

    for idx, (label, _key) in enumerate(ctx["columns"], start=1):
        ws.column_dimensions[get_column_letter(idx)].width = max(14, len(label) + 4)

    response = HttpResponse(
        content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    response["Content-Disposition"] = 'attachment; filename="journal_voucher_report.xlsx"'
    wb.save(response)
    return response
