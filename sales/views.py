#pylint: disable=no-member

from Hitech_BIMS.entry_dates import reject_future_date, date_from_query
from django.shortcuts import render, get_object_or_404, redirect

# Data scoping: party lists are narrowed to the customer / supplier
# groups the signed-in user is scoped to.
from user.services.scoping import (customers_for, scope_any,
                                   scope_or_null, warehouse_choices)
from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.utils.decorators import method_decorator
from django.views import View
from django.views.decorators.http import require_POST
from django.http import Http404, JsonResponse
from django.utils import timezone

import json

from inventory.models import Item, ItemCategory
from account.models import ChartOfAccount
from hatchery_master.models import STATES_AND_TERRITORIES
from picklist.services import validate_value
from sales.models import (Customer, CustomerCreditNote, CustomerDebitNote, CustomerGroup,
                          CustomerShippingAddress, SalesPriceMaster)
from user.services.record_reach import records_in_reach

# Used only by the billing/shipping address modals (state field itself is
# picklist-bound, see picklist.bindable_fields.BINDABLE_FIELDS).
states_and_union_territories = STATES_AND_TERRITORIES

@login_required
def customer(request):
    customers = list(customers_for(
        request.user, Customer.objects.select_related("customer_group").all()))
    balances = _customer_closing_balances(customers)
    for cust in customers:
        cust.balance = balances[cust.id]
    return render(request, "customer.html", {"customers": customers})


def _customer_form_context(customer=None):
    return {
        "customer": customer,
        "next_code": Customer.next_code() if not customer else None,
        "states_and_union_territories": states_and_union_territories,
        "to_pay_to_receive_choices": Customer.ToPayToReceive.choices,
        "customer_groups": CustomerGroup.objects.order_by("description", "code"),
        "today": timezone.localdate().isoformat(),
    }


def _apply_posted_customer_fields(instance, request):
    instance.name = request.POST.get("name", "").strip()
    instance.address = request.POST.get("address", "").strip()
    instance.place = request.POST.get("place", "").strip()
    instance.mobile = request.POST.get("mobile", "").strip()
    instance.mobile_2 = request.POST.get("mobile_2", "").strip()
    instance.customer_group_id = request.POST.get("customer_group") or None
    instance.email = request.POST.get("email", "").strip()
    instance.pan_tin = request.POST.get("pan_tin", "").strip()
    instance.aadhar = request.POST.get("aadhar", "").strip()
    instance.contact_type = request.POST.get("contact_type") or Customer.ContactType.BOTH
    instance.party_category = request.POST.get("party_category") or None
    instance.gstin = request.POST.get("gstin", "").strip()
    instance.state = request.POST.get("state", "").strip()
    instance.opening_balance = request.POST.get("opening_balance") or None
    instance.to_pay_to_receive = request.POST.get("to_pay_to_receive") or None
    instance.as_on_date = request.POST.get("as_on_date") or None
    instance.note = request.POST.get("note", "").strip()
    instance.credit_period = request.POST.get("credit_period") or None
    instance.credit_limit = request.POST.get("credit_limit") or 0
    instance.country = request.POST.get("country", "").strip()
    instance.currency = request.POST.get("currency", "").strip()
    instance.account_no = request.POST.get("account_no", "").strip()
    instance.ifsc_code = request.POST.get("ifsc_code", "").strip()
    instance.bank_details = request.POST.get("bank_details", "").strip()
    instance.terms = request.POST.get("terms", "").strip()
    instance.agreement_start_date = request.POST.get("agreement_start_date") or None
    instance.agreement_months = request.POST.get("agreement_months") or None
    if request.FILES.get("agreement_copy"):
        instance.agreement_copy = request.FILES["agreement_copy"]
    if request.FILES.get("other_documents"):
        instance.other_documents = request.FILES["other_documents"]
    for field in ("state", "contact_type", "party_category"):
        validate_value("sales", "Customer", field, getattr(instance, field))


@login_required(login_url="login")
def create_customer(request):
    """Add a new customer master record."""
    if request.method == "POST":
        instance = Customer()
        try:
            # One unit: the customer and the addresses that came with it. Half
            # a customer, saved because a later row failed, is worse than none
            # — the retry then trips over the mobile number it just took.
            with transaction.atomic():
                _apply_posted_customer_fields(instance, request)
                instance.full_clean()
                instance.save()
                _create_posted_shipping_addresses(instance, request)
            messages.success(request, "Customer added successfully.")
            return redirect("customer")
        except ValidationError as e:
            messages.error(request, " ".join(e.messages) if hasattr(e, "messages") else str(e))
        except IntegrityError:
            # A unique column the form never showed the user. Rare now that
            # the phone mirror steps aside, but two people saving at once can
            # still race it, and a 500 tells whoever hit it nothing at all.
            messages.error(request, "Those details clash with an existing "
                                    "party — check the mobile number.")

    return render(request, "customer_form.html", _customer_form_context())


def _create_posted_shipping_addresses(instance, request):
    try:
        addresses = json.loads(request.POST.get("shipping_addresses_json") or "[]")
    except json.JSONDecodeError:
        addresses = []
    if not addresses and instance.address:
        addresses = [{"label": instance.address[:100], "address": instance.address, "is_default": True}]
    default_assigned = False
    # (customer, label) is unique. These rows are built from a JSON blob the
    # page assembles, never validated as a formset, so a repeated label reached
    # the database as an IntegrityError and took the whole save down with it.
    # Skipped rather than rejected, which is how this loop already treats a row
    # it cannot use: the first address under a label is the one meant, and a
    # save is not worth losing over a duplicated heading.
    seen_labels = set()
    for entry in addresses:
        label = (entry.get("label") or "").strip()
        address_text = (entry.get("address") or "").strip()
        if not label or not address_text or label.casefold() in seen_labels:
            continue
        seen_labels.add(label.casefold())
        is_default = bool(entry.get("is_default")) and not default_assigned
        default_assigned = default_assigned or is_default
        CustomerShippingAddress.objects.create(
            customer=instance, label=label, address=address_text,
            contact_person=(entry.get("contact_person") or "").strip(),
            mobile=(entry.get("mobile") or "").strip(),
            is_default=is_default,
        )

def _sync_default_shipping_address(instance, previous_address):
    """Keep the default shipping address in step with the billing address.

    On create the default shipping address is seeded from billing, so the two
    start out identical. Editing billing therefore has to move it along too —
    but only while it is still a mirror of the old billing text. Once someone
    has given the shipping address its own content, it is left alone.
    """
    new_address = (instance.address or "").strip()
    if not new_address or new_address == (previous_address or "").strip():
        return
    default = instance.shipping_addresses.filter(is_default=True).first()
    if default is None:
        CustomerShippingAddress.objects.create(
            customer=instance, label=new_address[:100], address=new_address, is_default=True)
        return
    if (default.address or "").strip() == (previous_address or "").strip():
        default.label = new_address[:100]
        default.address = new_address
        default.save(update_fields=["label", "address"])


@login_required(login_url="login")
def edit_customer(request, id):
    """Edit an existing customer master record."""
    instance = get_object_or_404(Customer, id=id)

    if request.method == "POST":
        previous_address = instance.address
        try:
            with transaction.atomic():
                _apply_posted_customer_fields(instance, request)
                instance.full_clean()
                instance.save()
                _sync_default_shipping_address(instance, previous_address)
            messages.success(request, "Customer updated successfully.")
            return redirect("customer")
        except ValidationError as e:
            messages.error(request, " ".join(e.messages) if hasattr(e, "messages") else str(e))
        except IntegrityError:
            # A unique column the form never showed the user. Rare now that
            # the phone mirror steps aside, but two people saving at once can
            # still race it, and a 500 tells whoever hit it nothing at all.
            messages.error(request, "Those details clash with an existing "
                                    "party — check the mobile number.")

    return render(request, "customer_form.html", _customer_form_context(instance))


@login_required(login_url="login")
@require_POST
def delete_customer(request, id):
    """Delete a customer master record."""
    instance = get_object_or_404(Customer, id=id)
    instance.delete()
    messages.success(request, "Customer deleted successfully.")
    return redirect("customer")


@login_required
def customer_groups(request):
    return render(request, "customer_groups.html", {
        "coa_accounts": ChartOfAccount.objects.filter(status="Active").order_by("code"),
    })


@login_required
def sales_price(request):
    return render(request, "sales_price_master.html")


@method_decorator(login_required, name="dispatch")
class CustomerShippingAddressAPI(View):
    """Customer Master addresses, also used by transaction forms."""
    def get(self, request, customer_id, id=None):
        customer = Customer.objects.get(id=customer_id)
        addresses = customer.shipping_addresses.all()
        if id:
            addresses = addresses.filter(id=id)
        result = [{
            "id": address.id, "label": address.label, "address": address.address,
            "contact_person": address.contact_person, "mobile": address.mobile,
            "is_default": address.is_default,
        } for address in addresses]
        if id:
            if not result:
                return JsonResponse({"error": "Shipping address not found"}, status=404)
            return JsonResponse(result[0])
        return JsonResponse(result, safe=False)

    def post(self, request, customer_id):
        try:
            data = json.loads(request.body)
            customer = Customer.objects.get(id=customer_id)
            if not data.get("label") or not data.get("address"):
                return JsonResponse({"error": "Address label and address are required"}, status=400)
            if data.get("is_default"):
                customer.shipping_addresses.update(is_default=False)
            address = CustomerShippingAddress.objects.create(
                customer=customer, label=data["label"], address=data["address"],
                contact_person=data.get("contact_person", ""), mobile=data.get("mobile", ""),
                is_default=bool(data.get("is_default")),
            )
            return JsonResponse({"id": address.id, "message": "Shipping address saved"}, status=201)
        except Customer.DoesNotExist:
            return JsonResponse({"error": "Customer not found"}, status=404)
        except Exception as e:
            return JsonResponse({"error": str(e)}, status=400)

    def put(self, request, customer_id, id):
        try:
            data = json.loads(request.body)
            address = CustomerShippingAddress.objects.get(id=id, customer_id=customer_id)
            if data.get("is_default"):
                CustomerShippingAddress.objects.filter(customer_id=customer_id).exclude(id=id).update(is_default=False)
            for field in ("label", "address", "contact_person", "mobile"):
                if field in data:
                    setattr(address, field, data[field])
            address.is_default = bool(data.get("is_default", address.is_default))
            address.full_clean(); address.save()
            return JsonResponse({"message": "Shipping address updated"})
        except CustomerShippingAddress.DoesNotExist:
            return JsonResponse({"error": "Shipping address not found"}, status=404)
        except Exception as e:
            return JsonResponse({"error": str(e)}, status=400)

    def delete(self, request, customer_id, id):
        try:
            CustomerShippingAddress.objects.get(id=id, customer_id=customer_id).delete()
            return JsonResponse({"message": "Shipping address deleted"})
        except CustomerShippingAddress.DoesNotExist:
            return JsonResponse({"error": "Shipping address not found"}, status=404)


@method_decorator(login_required, name="dispatch")
class CustomerGroupAPI(View):

    @staticmethod
    def _serialize(group):
        return {
            "id": group.id,
            "code": group.code,
            "description": group.description,
            "currency": group.currency,
            "control_account": group.control_account_id,
            "control_account_display": str(group.control_account) if group.control_account else "",
            "advance_account": group.advance_account_id,
            "advance_account_display": str(group.advance_account) if group.advance_account else "",
        }

    def get(self, request, id=None):
        """
        Handle GET requests to retrieve either a list of customer groups or a specific customer group.
        """
        if id:
            try:
                customer_group = CustomerGroup.objects.select_related("control_account", "advance_account").get(id=id)
                return JsonResponse(self._serialize(customer_group))
            except CustomerGroup.DoesNotExist:
                raise Http404("Customer group not found")
        else:
            customer_groups = [
                self._serialize(group)
                for group in CustomerGroup.objects.select_related("control_account", "advance_account")
            ]
            return JsonResponse(customer_groups, safe=False)

    def post(self, request):
        """
        Handle POST requests to create a new customer group.
        """
        try:
            data = json.loads(request.body)  # Expect JSON payload
        except json.JSONDecodeError:
            return JsonResponse({"error": "Invalid JSON format"}, status=400)

        required_fields = ["code", "description", "currency", "control_account", "advance_account"]
        for field in required_fields:
            if not data.get(field):
                return JsonResponse({"error": f"{field} field is required"}, status=400)

        CustomerGroup.objects.create(
            code=data["code"],
            description=data["description"],
            currency=data["currency"],
            control_account_id=data["control_account"],
            advance_account_id=data["advance_account"]
        )
        return JsonResponse({"message": "Customer group created successfully"}, status=201)

    def put(self, request, id):
        """
        Handle PUT requests to update an existing customer group.
        """
        try:
            customer_group = CustomerGroup.objects.get(id=id)
        except CustomerGroup.DoesNotExist:
            return JsonResponse({"error": "Customer group not found"}, status=404)

        try:
            data = json.loads(request.body)  # Expect JSON payload
        except json.JSONDecodeError:
            return JsonResponse({"error": "Invalid JSON format"}, status=400)

        for field in ["code", "description", "currency"]:
            setattr(customer_group, field, data.get(field, getattr(customer_group, field)))
        if "control_account" in data:
            customer_group.control_account_id = data["control_account"] or None
        if "advance_account" in data:
            customer_group.advance_account_id = data["advance_account"] or None

        customer_group.save()
        return JsonResponse({"message": "Customer group updated successfully"})

    def delete(self, request, id):
        """
        Handle DELETE requests to delete an existing customer group.
        """
        try:
            customer_group = CustomerGroup.objects.get(id=id)
        except CustomerGroup.DoesNotExist:
            return JsonResponse({"error": "Customer group not found"}, status=404)

        customer_group.delete()
        return JsonResponse({"message": "Customer group deleted successfully"}, status=204)
    

@method_decorator(login_required, name="dispatch")
class SalesPriceMasterAPI(View):
    def get(self, request, id=None):
        if id:
            try:
                sales_price = SalesPriceMaster.objects.get(id=id)
                sales_price_data = {
                    "id": sales_price.id,
                    "item_category": sales_price.item_category.id,
                    "item": sales_price.item.id,
                    "price": sales_price.price,
                    "date": sales_price.date,
                }
                return JsonResponse(sales_price_data)
            except SalesPriceMaster.DoesNotExist:
                raise Http404("Sales price not found")
        else:
            sales_prices = list(SalesPriceMaster.objects.values(
                "id", "item_category", "item", "price", "date"
            ))
            return JsonResponse(sales_prices, safe=False)

    def post(self, request):
        try:
            data = json.loads(request.body)
        except json.JSONDecodeError as e:
            return JsonResponse({"error": "Invalid JSON"}, status=400)

        try:
            item_category = ItemCategory.objects.filter(id=data["item_category"]).first()
            item = Item.objects.filter(id=data["item"]).first()

            sales_price = SalesPriceMaster.objects.create(
                item_category=item_category,
                item=item,
                price=data["price"],
                date=data["date"],
            )

            return JsonResponse({"message": "Sales price created", "id": sales_price.id}, status=201)

        except Exception as e:
            return JsonResponse({"error": str(e)}, status=500)

    def put(self, request, id):
        try:
            sales_price = SalesPriceMaster.objects.get(id=id)
        except SalesPriceMaster.DoesNotExist:
            return JsonResponse({"error": "Sales price not found"}, status=404)

        try:
            data = json.loads(request.body)
        except json.JSONDecodeError as e:
            return JsonResponse({"error": "Invalid JSON"}, status=400)

        sales_price.price = data.get("price", sales_price.price)
        sales_price.save()
        return JsonResponse({"message": "Sales price updated"})

    def delete(self, request, id):
        try:
            sales_price = SalesPriceMaster.objects.get(id=id)
        except SalesPriceMaster.DoesNotExist:
            return JsonResponse({"error": "Sales price not found"}, status=404)

        sales_price.delete()
        return JsonResponse({"message": "Sales price deleted"}, status=204)    


# ---------------------------------------------------------------------------
# Sales Invoice (Sales > Transactions)
# ---------------------------------------------------------------------------
from decimal import Decimal, InvalidOperation
from sales.models import SalesInvoice, SalesInvoiceItem
from inventory.models import Warehouse


def _si_num(v):
    try:
        return Decimal(str(v)) if v not in (None, "") else Decimal("0")
    except Exception:
        return Decimal("0")


def _sales_invoice_list_dict(inv):
    return {
        "id": inv.id, "date": inv.date.isoformat(), "invoice_no": inv.invoice_no,
        "transaction_type": inv.transaction_type,
        "customer_name": inv.customer.name if inv.customer_id else "",
        "reference_no": inv.reference_no,
        "total_items": inv.total_items(),
        "amount": str(inv.net_amount),
        "is_active": inv.is_active,
        "attachments": [{"id": a.id, "url": a.file.url,
                        "name": a.file.name.rsplit("/", 1)[-1], "caption": a.caption}
                       for a in inv.attachments.all()],
    }


def _sales_invoice_item_dict(row):
    return {
        "item": row.item_id, "item_code": row.item.item_code,
        "item_name": row.item.description, "batch_no": row.batch_no,
        "hsn_sac": row.hsn_sac, "uom": row.uom,
        "quantity": str(row.quantity), "free_qty": str(row.free_qty), "rate": str(row.rate),
        "discount_percent": str(row.discount_percent),
        "taxable_amount": str(row.taxable_amount),
        "gst_percent": str(row.gst_percent), "gst_amount": str(row.gst_amount),
        "amount": str(row.amount),
    }


def _sales_invoice_form_context(user, inv=None):
    from account.models import TermsConditions, BankCashMaster, CompanyProfile, company_for_warehouse
    items = list(Item.objects.for_entry(
        keep=list(inv.items.values_list("item_id", flat=True)) if inv else [])
                 .order_by("item_code").values(
        "id", "item_code", "description", "hsn_code", "storage_uom", "standard_cost_per_unit"))
    return {
        "invoice": inv,
        "next_no": SalesInvoice._next_no() if not inv else None,
        "customers": customers_for(user, Customer.objects.order_by("name")),
        "branches": warehouse_choices(user, inv),
        "org_centres": __import__("account.models", fromlist=["OrganizationCentre"]).OrganizationCentre.objects.order_by("name"),
        "items_json": json.dumps(items, default=str),
        "transaction_types": SalesInvoice.TRANSACTION_TYPE_CHOICES,
        "today": timezone.localdate().isoformat(),
        "existing_items_json": json.dumps(
            [_sales_invoice_item_dict(r) for r in inv.items.select_related("item")]) if inv else "[]",
        "terms_list": list(TermsConditions.objects.order_by("type").values("id", "type", "party_type", "condition")),
        "banks": list(BankCashMaster.objects.order_by("name").values("id", "code", "name", "micr", "address", "contact_person", "is_cash")),
        # The invoice's own office when editing one; a fresh form has no
        # office picked yet, so it shows the default company until saved.
        "company": company_for_warehouse(inv.branch) if inv else CompanyProfile.get_solo(),
        "states_and_union_territories": states_and_union_territories,
        "terms_json": json.dumps({t.id: t.condition for t in TermsConditions.objects.all()}),
        "banks_json": json.dumps({b["id"]: b for b in BankCashMaster.objects.values("id", "code", "name", "micr", "address", "contact_person")}, default=str),
    }


def _apply_posted_invoice(instance, request):
    d = request.POST
    instance.transaction_type = d.get("transaction_type") or "Sales Invoice"
    instance.date = d.get("date") or timezone.localdate()
    instance.customer_id = d.get("customer") or None
    instance.billing_address = d.get("billing_address") or ""
    instance.shipping_address = d.get("shipping_address") or ""
    instance.gstin = d.get("gstin") or ""
    instance.reference_no = d.get("reference_no") or ""
    instance.reference_date = d.get("reference_date") or None
    instance.transportation = d.get("transportation") or ""
    instance.vehicle_no = d.get("vehicle_no") or ""
    instance.place_of_supply = d.get("place_of_supply") or ""
    instance.eway_bill_no = d.get("eway_bill_no") or ""
    instance.branch_id = d.get("branch") or None
    instance.organization_centre_id = d.get("organization_centre") or None
    instance.sales_person = d.get("sales_person") or ""
    instance.payment_terms = d.get("payment_terms") or ""
    instance.due_date = d.get("due_date") or None
    instance.remarks = d.get("remarks") or ""
    instance.terms_conditions_id = d.get("terms_conditions") or None
    instance.bank_account_id = d.get("bank_account") or None
    instance.print_bank_details = bool(d.get("print_bank_details"))
    instance.other_charges_amount = _si_num(d.get("other_charges_amount"))
    instance.round_off = _si_num(d.get("round_off"))


def _save_invoice_items(instance, request):
    try:
        rows = json.loads(request.POST.get("items_json") or "[]")
    except json.JSONDecodeError:
        rows = []
    _apply_invoice_items(instance, rows)


def _apply_invoice_items(instance, rows):
    """Same item application as _save_invoice_items, but rows-in rather than
    request-in — shared with the change-request replay, which has no request
    to read items_json from."""
    instance.items.all().delete()
    for r in rows:
        if not r.get("item"):
            continue
        qty = _si_num(r.get("quantity"))
        free = _si_num(r.get("free_qty"))
        rate = _si_num(r.get("rate"))
        disc = _si_num(r.get("discount_percent"))
        gross = qty * rate
        taxable = gross - (gross * disc / Decimal("100"))
        gst_pct = _si_num(r.get("gst_percent"))
        gst_amt = taxable * gst_pct / Decimal("100")
        SalesInvoiceItem.objects.create(
            invoice=instance, item_id=r["item"], batch_no=r.get("batch_no") or "",
            hsn_sac=r.get("hsn_sac") or "", uom=r.get("uom") or "",
            quantity=qty, free_qty=free, rate=rate, discount_percent=disc,
            taxable_amount=taxable.quantize(Decimal("0.01")),
            gst_percent=gst_pct, gst_amount=gst_amt.quantize(Decimal("0.01")),
            amount=(taxable + gst_amt).quantize(Decimal("0.01")),
        )
    instance.net_amount = instance.compute_net_amount()
    # "remarks" is included so an auto-generated description picks up the total
    # that only became known once the line items were saved.
    instance.save(update_fields=["net_amount", "remarks"])


@login_required(login_url="login")
def sales_invoice_list(request):
    return render(request, "sales_invoice_list.html")


@login_required(login_url="login")
def sales_invoice_api_list(request):
    from_date = (request.GET.get("from_date") or "").strip()
    to_date = (request.GET.get("to_date") or "").strip()
    qs = scope_any(request.user, SalesInvoice.objects.filter(),
                   sectors="branch_id").select_related("customer").prefetch_related("attachments")
    if from_date:
        qs = qs.filter(date__gte=date_from_query(from_date))
    if to_date:
        qs = qs.filter(date__lte=date_from_query(to_date))
    return JsonResponse([_sales_invoice_list_dict(i) for i in qs.order_by("-date", "-id")], safe=False)


@login_required
def sales_invoice_attachments(request, id):
    """List (GET) / upload (POST) / delete (DELETE ?attachment=<id>) proof
    filed against a Sales Invoice. Image or PDF, several per invoice. Same
    pattern as broiler's bird_sale_receipt_attachments."""
    from user.access import user_can
    from sales.models import SalesInvoiceAttachment

    invoice = get_object_or_404(SalesInvoice, id=id)

    if request.method == "GET":
        return JsonResponse([{
            "id": a.id, "url": a.file.url, "name": a.file.name.rsplit("/", 1)[-1],
            "caption": a.caption,
            "uploaded_by": a.uploaded_by.username if a.uploaded_by_id else "",
            "uploaded_at": timezone.localtime(a.uploaded_at).strftime("%d-%b-%Y %H:%M"),
        } for a in invoice.attachments.select_related("uploaded_by")], safe=False)

    if request.method == "POST":
        if not user_can(request.user, "sales_invoice_list", "add"):
            return JsonResponse({"error": "Not permitted."}, status=403)
        uploads = request.FILES.getlist("files")
        if not uploads:
            return JsonResponse({"error": "Choose at least one file."}, status=400)
        caption = (request.POST.get("caption") or "").strip()
        created = [SalesInvoiceAttachment.objects.create(
            invoice=invoice, file=upload, caption=caption, uploaded_by=request.user)
            for upload in uploads]
        return JsonResponse({"message": "%d file(s) uploaded." % len(created)}, status=201)

    if request.method == "DELETE":
        if not user_can(request.user, "sales_invoice_list", "edit"):
            return JsonResponse({"error": "Not permitted."}, status=403)
        attachment_id = request.GET.get("attachment")
        attachment = get_object_or_404(invoice.attachments, id=attachment_id)
        attachment.file.delete(save=False)
        attachment.delete()
        return JsonResponse({"message": "Attachment deleted."})

    return JsonResponse({"error": "Unsupported method."}, status=405)


@login_required(login_url="login")
def create_sales_invoice(request):
    if request.method == "POST":
        instance = SalesInvoice(created_by=request.user if request.user.is_authenticated else None)
        try:
            _apply_posted_invoice(instance, request)
            if not instance.customer_id:
                raise ValidationError("Select a customer.")
            instance.full_clean(exclude=["invoice_no"])
            with transaction.atomic():
                instance.save()
                _save_invoice_items(instance, request)
                if not instance.items.exists():
                    raise ValidationError("Add at least one item.")
            messages.success(request, "Sales Invoice created successfully.")
            return redirect("sales_invoice_list")
        except ValidationError as e:
            messages.error(request, " ".join(e.messages) if hasattr(e, "messages") else str(e))
    return render(request, "sales_invoice_form.html", _sales_invoice_form_context(request.user, ))


@login_required(login_url="login")
def edit_sales_invoice(request, id, request_mode=False):
    instance = get_object_or_404(SalesInvoice, id=id)
    if request.method == "POST":
        try:
            if request_mode:
                # No edit right on this tab — propose the values rather than
                # saving them.
                from hatchery.models import ChangeRequest

                try:
                    items = json.loads(request.POST.get("items_json") or "[]")
                except json.JSONDecodeError:
                    items = []
                if not items:
                    raise ValidationError("Add at least one item.")
                payload = request.POST.dict()
                payload.pop("csrfmiddlewaretoken", None)
                payload.pop("items_json", None)
                payload.pop("request_note", None)
                payload["items"] = items
                ChangeRequest.objects.create(
                    module="sales_invoice", object_id=instance.id,
                    object_label=instance.invoice_no,
                    action="edit", payload=payload,
                    note=(request.POST.get("request_note") or "").strip(),
                    requested_by=request.user,
                )
                messages.success(request, "Change request submitted for approval.")
                return redirect("sales_invoice_list")
            _apply_posted_invoice(instance, request)
            if not instance.customer_id:
                raise ValidationError("Select a customer.")
            instance.full_clean(exclude=["invoice_no"])
            with transaction.atomic():
                instance.save()
                _save_invoice_items(instance, request)
                if not instance.items.exists():
                    raise ValidationError("Add at least one item.")
            messages.success(request, "Sales Invoice updated successfully.")
            return redirect("sales_invoice_list")
        except ValidationError as e:
            messages.error(request, " ".join(e.messages) if hasattr(e, "messages") else str(e))
    return render(request, "sales_invoice_form.html",
                 dict(_sales_invoice_form_context(request.user, instance), request_mode=request_mode))


@login_required(login_url="login")
@require_POST
def delete_sales_invoice(request, id):
    get_object_or_404(SalesInvoice, id=id).delete()
    messages.success(request, "Sales Invoice deleted successfully.")
    return redirect("sales_invoice_list")


# ---------------------------------------------------------------------------
# Sales > Reports > Customer Ledger (Customer History Report)
# ---------------------------------------------------------------------------
# A customer's running account: sales (Bird Sales + Sales Invoices) raise what
# the customer owes us (Dr), receipts lower it (Cr), carried forward from an
# opening/previous balance. Mirrors purchase.views.supplier_ledger_report but
# from the receivables side. Bird-sale rows carry poultry columns (Birds /
# Avg.Weight); Sales-Invoice rows carry one detail row per item.

def _cl_overdue_days(as_of, due_date):
    """Days a debit is past due as of the report end (0 when not overdue)."""
    if not as_of or not due_date:
        return ""
    diff = (as_of - due_date).days
    return diff if diff > 0 else 0


def _cl_apply_receipts_fifo(groups):
    """Settle each debit against later credits, oldest debit first.

    No receipt in this system names the sale it pays -- ``reference_no`` holds
    a bank reference, not an invoice number -- so what a payment settles has
    to be inferred. Oldest-first is the convention an accounts office follows
    by default, and it is what makes the Over Due column mean "still unpaid"
    rather than merely "this many days old".

    A debit that is fully covered loses its overdue figure altogether: a sale
    that has been paid is not late, however long ago it was raised. One
    partly covered keeps its age and reports what is left against it.

    Rows are walked in the order the ledger already put them in, so a receipt
    only ever settles debits that came before it.
    """
    from decimal import Decimal

    open_debits = []          # [(row, remaining)] oldest first
    for group in groups:
        for row in group.get("rows") or []:
            debit = row.get("debit")
            credit = row.get("credit")

            if debit not in ("", None):
                open_debits.append([row, Decimal(str(debit))])
                row["unpaid"] = Decimal(str(debit))
                row["settled"] = "Unpaid"
                continue

            if credit in ("", None):
                continue
            money = Decimal(str(credit))
            while money > 0 and open_debits:
                target, remaining = open_debits[0]
                take = min(money, remaining)
                remaining -= take
                money -= take
                target["unpaid"] = remaining
                if remaining <= 0:
                    # Settled in full: no longer overdue by any amount.
                    target["overdue"] = ""
                    target["settled"] = "Paid"
                    open_debits.pop(0)
                else:
                    target["settled"] = "Part paid"
                    open_debits[0][1] = remaining
    return groups


@login_required(login_url="login")
def customer_ledger_report(request):
    from decimal import Decimal
    from collections import OrderedDict
    from datetime import date as _date, timedelta
    from django.utils.dateparse import parse_date
    from account.models import CompanyProfile
    from broiler.models import BirdSale, BirdSaleReceipt
    from hatchery.models import ChickSale, ChickSaleReceipt
    from sales.models import SalesReceipt

    q2 = Decimal("0.01")
    customer_id = (request.GET.get("customer") or "").strip()
    from_date = (request.GET.get("from_date") or "").strip()
    to_date = (request.GET.get("to_date") or "").strip()
    export = (request.GET.get("export") or "").strip().lower()
    fd = date_from_query(from_date)
    td = date_from_query(to_date)
    as_of = td or _date.today()

    customer = (customers_for(request.user).filter(id=customer_id).first()
                if customer_id.isdigit() else None)
    groups = []
    totals = {"debit": Decimal("0"), "credit": Decimal("0")}
    prev_balance = Decimal("0")
    running = Decimal("0")
    sale_count = receipt_count = 0
    sales_total = receipts_total = Decimal("0")

    if customer:
        # Opening balance — a receivable (customer owes us) is Dr.
        opening = _si_num(customer.opening_balance)
        if str(customer.to_pay_to_receive or "").lower().startswith("pay"):
            opening = -opening  # we owe the customer (advance) → Cr

        credit_period = int(customer.credit_period or 0)

        bird_sales = list(BirdSale.objects.filter(sale_type="customer", customer=customer)
                          .select_related("farm").order_by("date", "id"))
        invoices = list(SalesInvoice.objects.filter(customer=customer, is_active=True)
                        .select_related("branch").prefetch_related("items__item").order_by("date", "id"))
        receipts = list(BirdSaleReceipt.objects.filter(sale_type="customer", customer=customer)
                        .select_related("receipt_account").order_by("date", "id"))
        chick_sales = list(ChickSale.objects.filter(customer=customer)
                           .select_related("warehouse").prefetch_related("items__item").order_by("date", "id"))
        chick_receipts = list(ChickSaleReceipt.objects.filter(customer=customer)
                              .select_related("receipt_account").order_by("date", "id"))
        sales_receipts = list(SalesReceipt.objects.filter(customer=customer)
                              .select_related("receipt_account").order_by("date", "id"))
        # A debit note raises what the customer owes, a credit note reduces it.
        debit_notes = list(CustomerDebitNote.objects.filter(customer=customer)
                           .select_related("account", "sector").order_by("date", "id"))
        credit_notes = list(CustomerCreditNote.objects.filter(customer=customer)
                            .select_related("account", "sector").order_by("date", "id"))
        # Layer (egg-layer farming) sales, returns and receipts, as one flat list.
        from layer.services import customer_feed
        layer_events = customer_feed.events(customer=customer)

        # previous balance = opening + sales - receipts strictly before window
        prev_balance = opening
        for bs in bird_sales:
            if fd and bs.date and bs.date < fd:
                prev_balance += _si_num(bs.amount)
        for inv in invoices:
            if fd and inv.date and inv.date < fd:
                prev_balance += _si_num(inv.net_amount)
        for cs in chick_sales:
            if fd and cs.date and cs.date < fd:
                prev_balance += _si_num(cs.final_amount)
        for rc in receipts:
            if fd and rc.date and rc.date < fd:
                prev_balance -= _si_num(rc.amount)
        for crc in chick_receipts:
            if fd and crc.date and crc.date < fd:
                prev_balance -= _si_num(crc.amount)
        for sr in sales_receipts:
            if fd and sr.date and sr.date < fd:
                prev_balance -= _si_num(sr.amount)
        for dn in debit_notes:
            if fd and dn.date and dn.date < fd:
                prev_balance += _si_num(dn.amount)
        for cn in credit_notes:
            if fd and cn.date and cn.date < fd:
                prev_balance -= _si_num(cn.amount)
        for ev in layer_events:
            if fd and ev.date < fd:
                prev_balance += customer_feed.signed(ev)

        # in-window events, ordered by (date, kind)
        events = []
        for bs in bird_sales:
            if bs.date and ((fd and bs.date < fd) or (td and bs.date > td)):
                continue
            events.append((bs.date, 0, "BS", bs))
        for inv in invoices:
            if inv.date and ((fd and inv.date < fd) or (td and inv.date > td)):
                continue
            events.append((inv.date, 1, "INV", inv))
        for cs in chick_sales:
            if cs.date and ((fd and cs.date < fd) or (td and cs.date > td)):
                continue
            events.append((cs.date, 1, "CS", cs))
        for rc in receipts:
            if rc.date and ((fd and rc.date < fd) or (td and rc.date > td)):
                continue
            events.append((rc.date, 2, "RC", rc))
        for crc in chick_receipts:
            if crc.date and ((fd and crc.date < fd) or (td and crc.date > td)):
                continue
            events.append((crc.date, 2, "CRC", crc))
        for sr in sales_receipts:
            if sr.date and ((fd and sr.date < fd) or (td and sr.date > td)):
                continue
            events.append((sr.date, 2, "SR", sr))
        # Notes sort with the sales (order 1): they adjust a sale, so they read
        # naturally next to it rather than after the day's receipts.
        for dn in debit_notes:
            if dn.date and ((fd and dn.date < fd) or (td and dn.date > td)):
                continue
            events.append((dn.date, 1, "CDN", dn))
        for cn in credit_notes:
            if cn.date and ((fd and cn.date < fd) or (td and cn.date > td)):
                continue
            events.append((cn.date, 1, "CCN", cn))
        for ev in layer_events:
            if (fd and ev.date < fd) or (td and ev.date > td):
                continue
            events.append((ev.date, 1 if ev.kind == "debit" else 2, "LAY", ev))
        # Date first, then the type rank, then the record's own id. Without
        # that last key two rows of the same type on the same day fall back to
        # whatever order the database returned them in, and the FIFO pass
        # below could settle a different one on each run -- the same statement
        # showing a different sale as paid. The id is arbitrary but fixed,
        # which is all this needs.
        events.sort(key=lambda e: (e[0] or parse_date("1900-01-01"), e[1],
                                   getattr(e[3], "id", 0)))

        month_groups = OrderedDict()

        def _grp(d):
            key = d.strftime("%B %Y") if d else "Undated"
            if key not in month_groups:
                month_groups[key] = {"label": key, "rows": [], "debit": Decimal("0"),
                                     "credit": Decimal("0"), "closing": Decimal("0"), "count": 0}
            return month_groups[key]

        running = prev_balance
        for d, _o, kind, obj in events:
            grp = _grp(d)
            grp["count"] += 1
            if kind == "BS":
                sale_count += 1
                amt = _si_num(obj.amount)
                running += amt
                grp["debit"] += amt
                totals["debit"] += amt
                sales_total += amt
                grp["rows"].append({
                    "date": d, "trnum": obj.sale_no, "doc_no": obj.doc_no or "",
                    "type": "Bird Sale", "type_slug": "bird-sale",
                    "item": "Broiler Birds",
                    "birds": obj.birds or "", "quantity": _si_num(obj.net_weight),
                    "avg_weight": _si_num(obj.avg_weight), "free": "", "rate": _si_num(obj.rate),
                    "amount": amt.quantize(q2), "debit": amt.quantize(q2), "credit": "",
                    "balance": abs(running).quantize(q2), "cr_dr": "Dr" if running >= 0 else "Cr",
                    "sector": obj.farm.farm_name if obj.farm_id else "",
                    "vehicle": obj.vehicle or "", "remarks": obj.remarks or "",
                    "overdue": _cl_overdue_days(as_of, d + timedelta(days=credit_period)) if d else "",
                })
            elif kind == "INV":
                sale_count += 1
                amt = _si_num(obj.net_amount)
                running += amt
                grp["debit"] += amt
                totals["debit"] += amt
                sales_total += amt
                due = obj.due_date or (d + timedelta(days=credit_period) if d else None)
                overdue = _cl_overdue_days(as_of, due)
                items = list(obj.items.all()) or [None]
                for i, it in enumerate(items):
                    first = i == 0
                    grp["rows"].append({
                        "date": d if first else None,
                        "trnum": obj.invoice_no if first else "",
                        "doc_no": (obj.reference_no or "") if first else "",
                        "type": "Sales Invoice" if first else "",
                        "type_slug": "sales-invoice" if first else "",
                        "item": it.item.description if it and it.item_id else "",
                        "birds": "", "quantity": _si_num(it.quantity) if it else "",
                        "avg_weight": "", "free": _si_num(it.free_qty) if it else "",
                        "rate": _si_num(it.rate) if it else "",
                        "amount": _si_num(it.amount) if it else "",
                        "debit": amt.quantize(q2) if first else "", "credit": "",
                        "balance": abs(running).quantize(q2) if first else "",
                        "cr_dr": ("Dr" if running >= 0 else "Cr") if first else "",
                        "sector": obj.branch.name if obj.branch_id else "",
                        "vehicle": (obj.vehicle_no or "") if first else "",
                        "remarks": (obj.remarks or "") if first else "",
                        "overdue": overdue if first else "",
                    })
            elif kind == "CS":  # hatchery chick sale — debit
                sale_count += 1
                amt = _si_num(obj.final_amount)
                running += amt
                grp["debit"] += amt
                totals["debit"] += amt
                sales_total += amt
                overdue = _cl_overdue_days(as_of, d + timedelta(days=credit_period)) if d else ""
                items = list(obj.items.all()) or [None]
                for i, it in enumerate(items):
                    first = i == 0
                    grp["rows"].append({
                        "date": d if first else None,
                        "trnum": obj.bill_no if first else "",
                        "doc_no": "",
                        "type": "Chick Sale" if first else "",
                        "type_slug": "chick-sale" if first else "",
                        "item": it.item.description if it and it.item_id else "Chicks",
                        "birds": "", "quantity": _si_num(it.net_qty) if it else "",
                        "avg_weight": "", "free": _si_num(it.free_qty) if it else "",
                        "rate": _si_num(it.sale_rate) if it else "",
                        "amount": _si_num(it.amount) if it else "",
                        "debit": amt.quantize(q2) if first else "", "credit": "",
                        "balance": abs(running).quantize(q2) if first else "",
                        "cr_dr": ("Dr" if running >= 0 else "Cr") if first else "",
                        "sector": obj.warehouse.name if obj.warehouse_id else "",
                        "vehicle": (obj.vehicle or "") if first else "",
                        "remarks": (obj.remarks or "") if first else "",
                        "overdue": overdue if first else "",
                    })
            elif kind in ("CDN", "CCN"):
                # Customer debit/credit note. Counted in neither the sale nor
                # the receipt tally - it adjusts a sale rather than being one.
                amt = _si_num(obj.amount)
                is_debit = kind == "CDN"
                if is_debit:
                    running += amt
                    grp["debit"] += amt
                    totals["debit"] += amt
                else:
                    running -= amt
                    grp["credit"] += amt
                    totals["credit"] += amt
                grp["rows"].append({
                    "date": d, "trnum": obj.note_no, "doc_no": obj.against_bill or "",
                    "type": "Debit Note" if is_debit else "Credit Note",
                    "type_slug": "note",
                    "item": obj.account.description if obj.account_id else "",
                    "birds": "", "quantity": "", "avg_weight": "", "free": "", "rate": "",
                    "amount": amt.quantize(q2),
                    "debit": amt.quantize(q2) if is_debit else "",
                    "credit": "" if is_debit else amt.quantize(q2),
                    "balance": abs(running).quantize(q2),
                    "cr_dr": "Dr" if running >= 0 else "Cr",
                    # Sector = the office/branch, matching the column's meaning
                    # elsewhere in the ledger and on the Journal screen.
                    "sector": obj.sector.name if obj.sector_id else "",
                    "vehicle": "", "remarks": obj.remarks or "", "overdue": "",
                })
            elif kind == "LAY":
                # Layer: an egg or spent-hen sale raises the balance; a return or a receipt lowers it.
                amt = _si_num(obj.amount)
                is_debit = obj.kind == "debit"
                running += amt if is_debit else -amt
                grp["debit" if is_debit else "credit"] += amt
                totals["debit" if is_debit else "credit"] += amt
                if obj.doc_type == "Layer Receipt":
                    receipt_count += 1
                    receipts_total += amt
                elif is_debit:
                    sale_count += 1
                    sales_total += amt
                grp["rows"].append({
                    "date": d, "trnum": obj.number, "doc_no": "", "type": obj.doc_type,
                    "type_slug": "sales-invoice" if is_debit else ("note" if "Return" in obj.doc_type else "receipt"),
                    "item": obj.label, "birds": obj.birds or "", "quantity": "", "avg_weight": "", "free": "",
                    "rate": "", "amount": amt.quantize(q2),
                    "debit": amt.quantize(q2) if is_debit else "", "credit": "" if is_debit else amt.quantize(q2),
                    "balance": abs(running).quantize(q2), "cr_dr": "Dr" if running >= 0 else "Cr",
                    "sector": "Layer", "vehicle": "", "remarks": obj.remarks or "",
                    "overdue": _cl_overdue_days(as_of, d + timedelta(days=credit_period)) if is_debit and d else "",
                })
            else:  # RC / CRC / SR — receipt (bird / chick / sales)
                receipt_count += 1
                amt = _si_num(obj.amount)
                running -= amt
                grp["credit"] += amt
                totals["credit"] += amt
                receipts_total += amt
                acct = obj.receipt_account.description if obj.receipt_account_id else ""
                type_label = {"CRC": "Chick Receipt", "SR": "Sales Receipt"}.get(kind, "Bird Receipt")
                grp["rows"].append({
                    "date": d, "trnum": obj.receipt_no, "doc_no": obj.reference_no or "",
                    "type": type_label, "type_slug": "receipt",
                    "item": obj.mode or "",
                    "birds": "", "quantity": "", "avg_weight": "", "free": "", "rate": "", "amount": "",
                    "debit": "", "credit": amt.quantize(q2),
                    "balance": abs(running).quantize(q2), "cr_dr": "Dr" if running >= 0 else "Cr",
                    # Sector shows the cash/bank account the receipt was received into.
                    "sector": acct, "vehicle": "", "remarks": obj.remarks or "", "overdue": "",
                })
            grp["closing"] = running

        for g in month_groups.values():
            groups.append({
                "label": g["label"], "count": g["count"],
                "debit": g["debit"].quantize(q2), "credit": g["credit"].quantize(q2),
                "closing": abs(g["closing"]).quantize(q2),
                "cr_dr": "Dr" if g["closing"] >= 0 else "Cr",
                "rows": g["rows"],
            })

        # Receipts settle the oldest debits first, so Over Due reports what is
        # still unpaid rather than how old every sale happens to be.
        _cl_apply_receipts_fifo(groups)

    kpi = {
        "opening": abs(prev_balance).quantize(q2), "opening_cr_dr": "Dr" if prev_balance >= 0 else "Cr",
        "sales": sales_total.quantize(q2), "sale_count": sale_count,
        "receipts": receipts_total.quantize(q2), "receipt_count": receipt_count,
        "closing": abs(running).quantize(q2), "closing_cr_dr": "Dr" if running >= 0 else "Cr",
    }
    company = CompanyProfile.get_solo()
    ctx = {
        "customers": customers_for(request.user, Customer.objects.order_by("name")),
        "customer": customer, "customer_id": customer_id,
        "from_date": from_date, "to_date": to_date,
        "groups": groups,
        "totals": {"debit": totals["debit"].quantize(q2), "credit": totals["credit"].quantize(q2)},
        "prev_balance": abs(prev_balance).quantize(q2), "prev_cr_dr": "Dr" if prev_balance >= 0 else "Cr",
        "closing": abs(running).quantize(q2), "closing_cr_dr": "Dr" if running >= 0 else "Cr",
        "kpi": kpi, "company": company,
    }
    if export == "excel" and customer:
        return _customer_ledger_excel(company, customer, from_date, to_date, ctx["prev_balance"],
                                      ctx["prev_cr_dr"], groups, ctx["totals"], ctx["closing"], ctx["closing_cr_dr"])
    if export == "pdf" and customer:
        # A real file to download, so the statement can be forwarded through
        # whatever the user already has open -- their own WhatsApp, Gmail,
        # Telegram. The Export PDF button still prints; this is the file.
        from django.http import HttpResponse

        pdf = _customer_ledger_pdf_bytes(company, customer, from_date, to_date,
                                         ctx["prev_balance"], ctx["prev_cr_dr"], groups,
                                         ctx["totals"], ctx["closing"], ctx["closing_cr_dr"])
        resp = HttpResponse(pdf, content_type="application/pdf")
        disposition = "inline" if request.GET.get("inline") else "attachment"
        resp["Content-Disposition"] = (
            f'{disposition}; filename="{_ledger_filename(customer, "pdf")}"')
        return resp
    if export == "share" and customer:
        # The same figures the page is about to render, handed to the share
        # code rather than recomputed there. Filters stay on the querystring
        # for both GET and POST, so a send always matches the statement the
        # user was looking at.
        return _customer_ledger_share(request, company, customer, from_date, to_date, ctx)
    return render(request, "customer_ledger_report.html", ctx)


def _ledger_summary_text(company, customer, from_date, to_date, ctx):
    """The statement in a sentence or two, for a WhatsApp message.

    WhatsApp carries this rather than the workbook: the service this project
    talks to sends text and templates only, with no document send, so a
    message promising an attachment would arrive without one. It says what the
    customer owes and over what period, and leaves the file to email.
    """
    from datetime import date as _date

    kpi = ctx["kpi"]

    # Real dates, not placeholders. An unfiltered ledger runs from the first
    # transaction on record to today, and "start to date" told the customer
    # nothing about which period they are being asked to settle.
    def _fmt(value):
        parsed = date_from_query(value)
        return parsed.strftime("%d-%m-%Y") if parsed else None

    first = None
    for group in ctx.get("groups") or []:
        for row in group.get("rows") or []:
            if row.get("date"):
                first = row["date"]
                break
        if first:
            break

    start = _fmt(from_date) or (first.strftime("%d-%m-%Y") if first else None)
    end = _fmt(to_date) or _date.today().strftime("%d-%m-%Y")
    period = f"{start} to {end}" if start else f"up to {end}"
    owed = "owe us" if ctx["closing_cr_dr"] == "Dr" else "are in credit with us by"
    return (
        f"{company.name if company else ''}\n"
        f"Statement of account — {customer.name}\n"
        f"Period: {period}\n\n"
        f"Opening: Rs {kpi['opening']} {kpi['opening_cr_dr']}\n"
        f"Sales: Rs {kpi['sales']} ({kpi['sale_count']})\n"
        f"Receipts: Rs {kpi['receipts']} ({kpi['receipt_count']})\n"
        f"Closing: Rs {ctx['closing']} {ctx['closing_cr_dr']}\n\n"
        f"As on {end} you {owed} Rs {ctx['closing']}."
    ).strip()


def _customer_ledger_share(request, company, customer, from_date, to_date, ctx):
    """Send this ledger to the customer by email, WhatsApp, or both.

    GET returns what the dialog needs to prefill itself; POST sends. Kept
    behind the report's own view so it cannot be reached for a customer the
    user is not scoped to see -- ``customer`` here has already been filtered
    through ``customers_for``.
    """
    from django.http import JsonResponse

    summary = _ledger_summary_text(company, customer, from_date, to_date, ctx)
    if request.method != "POST":
        return JsonResponse({
            "customer": customer.name,
            "email": customer.email or "",
            "mobile": customer.mobile or "",
            "summary": summary,
            "filename": _ledger_filename(customer),
        })

    channels = set((request.POST.get("channels") or "").split(","))
    fmt = (request.POST.get("format") or "pdf").strip().lower()
    if fmt not in ("pdf", "xlsx"):
        fmt = "pdf"
    email_to = (request.POST.get("email") or "").strip()
    mobile_to = (request.POST.get("mobile") or "").strip()
    message = (request.POST.get("message") or "").strip() or summary
    sent, failed = [], []

    if "email" in channels:
        if not email_to:
            failed.append("Email: no address given.")
        else:
            try:
                from django.conf import settings
                from django.core.mail import EmailMessage

                mail = EmailMessage(
                    subject=f"Statement of account — {customer.name}",
                    body=message,
                    from_email=(getattr(settings, "DEFAULT_FROM_EMAIL", None)
                                or settings.EMAIL_HOST_USER),
                    to=[email_to],
                )
                args = (company, customer, from_date, to_date, ctx["prev_balance"],
                        ctx["prev_cr_dr"], ctx["groups"], ctx["totals"],
                        ctx["closing"], ctx["closing_cr_dr"])
                if fmt == "xlsx":
                    # The workbook the Export Excel button produces, byte for byte.
                    payload = _ledger_excel_bytes(*args)
                    mime = ("application/vnd.openxmlformats-officedocument"
                            ".spreadsheetml.sheet")
                else:
                    payload = _customer_ledger_pdf_bytes(*args)
                    mime = "application/pdf"
                mail.attach(_ledger_filename(customer, fmt), payload, mime)
                mail.send(fail_silently=False)
                sent.append(f"Email to {email_to}")
            except Exception as exc:                      # noqa: BLE001
                # Reported, not swallowed: a statement the office believes was
                # sent and never was is worse than an error on screen.
                failed.append(f"Email: {exc}")

    if "whatsapp" in channels:
        if not mobile_to:
            failed.append("WhatsApp: no mobile number given.")
        else:
            try:
                from notification.services.whatsapp_service import get_whatsapp_service

                result = get_whatsapp_service().send_text(mobile_to, message)
                if result.success:
                    sent.append(f"WhatsApp to {mobile_to}")
                else:
                    failed.append(f"WhatsApp: {result.error or 'send failed'}")
            except Exception as exc:                      # noqa: BLE001
                failed.append(f"WhatsApp: {exc}")

    if not channels - {""}:
        return JsonResponse({"error": "Choose at least one of email or WhatsApp."},
                            status=400)
    return JsonResponse({"sent": sent, "failed": failed,
                         "ok": bool(sent) and not failed}, status=200 if sent else 502)


def _customer_balance_row(cust, fd, td, ref_date):
    """One Customer Balance row: opening (signed receivable before the window),
    period Quantity/Weight/Amount (Bird Sales + Chick Sales + Sales Invoices)
    and Receipt (Bird Sale Receipts), the between-days movement, the closing
    split into Debit (customer owes) / Credit (advance), credit-limit
    position, and days since the last receipt.

    Quantity is birds and chicks sold added together — a customer's period
    activity is one or the other in practice, not usefully split across two
    columns."""
    from decimal import Decimal
    from broiler.models import BirdSale, BirdSaleReceipt
    from hatchery.models import ChickSale, ChickSaleReceipt
    from sales.models import SalesReceipt

    q2 = Decimal("0.01")
    signed = _si_num(cust.opening_balance)
    if str(cust.to_pay_to_receive or "").lower().startswith("pay"):
        signed = -signed  # we owe the customer (advance) → Cr

    bird_sales = list(BirdSale.objects.filter(sale_type="customer", customer=cust))
    invoices = list(SalesInvoice.objects.filter(customer=cust, is_active=True))
    receipts = list(BirdSaleReceipt.objects.filter(sale_type="customer", customer=cust))
    chick_sales = list(ChickSale.objects.filter(customer=cust).prefetch_related("items"))
    chick_receipts = list(ChickSaleReceipt.objects.filter(customer=cust))
    sales_receipts = list(SalesReceipt.objects.filter(customer=cust))
    debit_notes = list(CustomerDebitNote.objects.filter(customer=cust))
    credit_notes = list(CustomerCreditNote.objects.filter(customer=cust))
    from layer.services import customer_feed
    layer_events = customer_feed.events(customer=cust)

    def before(d):
        return d and fd and d < fd

    def within(d):
        return d and (not fd or d >= fd) and (not td or d <= td)

    opening = signed
    amount = Decimal("0")   # receivable-raising in period (sales)
    receipt = Decimal("0")  # receivable-lowering in period (receipts)
    quantity = Decimal("0")  # birds + chicks sold in period — one column, since
                              # a customer's period activity is one or the other
                              # in practice, not usefully split across two.
    weight = Decimal("0")
    for bs in bird_sales:
        v = _si_num(bs.amount)
        opening += v if before(bs.date) else 0
        if within(bs.date):
            amount += v
            quantity += int(bs.birds or 0)
            weight += _si_num(bs.net_weight)
    for inv in invoices:
        v = _si_num(inv.net_amount)
        opening += v if before(inv.date) else 0
        amount += v if within(inv.date) else 0
    for cs in chick_sales:
        v = _si_num(cs.final_amount)
        opening += v if before(cs.date) else 0
        if within(cs.date):
            amount += v
            quantity += _si_num(cs.total_net_qty())
    for rc in receipts:
        v = _si_num(rc.amount)
        opening -= v if before(rc.date) else 0
        receipt += v if within(rc.date) else 0
    for crc in chick_receipts:
        v = _si_num(crc.amount)
        opening -= v if before(crc.date) else 0
        receipt += v if within(crc.date) else 0
    for sr in sales_receipts:
        v = _si_num(sr.amount)
        opening -= v if before(sr.date) else 0
        receipt += v if within(sr.date) else 0
    # A debit note behaves like a sale (raises the receivable), a credit note
    # like a receipt (reduces it), so they join those two period buckets.
    for dn in debit_notes:
        v = _si_num(dn.amount)
        opening += v if before(dn.date) else 0
        amount += v if within(dn.date) else 0
    for cn in credit_notes:
        v = _si_num(cn.amount)
        opening -= v if before(cn.date) else 0
        receipt += v if within(cn.date) else 0
    # Layer sales behave like sales; Layer returns and receipts like receipts.
    for ev in layer_events:
        v = _si_num(ev.amount)
        if ev.kind == "debit":
            opening += v if before(ev.date) else 0
            if within(ev.date):
                amount += v
                quantity += int(ev.birds or 0)
        else:
            opening -= v if before(ev.date) else 0
            receipt += v if within(ev.date) else 0

    bw = amount - receipt
    closing = opening + bw

    credit_limit = _si_num(cust.credit_limit)
    limit_exceeded = closing - credit_limit
    available = credit_limit - closing

    rcpt_dates = [rc.date for rc in receipts if rc.date and (not td or rc.date <= td)] \
        + [crc.date for crc in chick_receipts if crc.date and (not td or crc.date <= td)] \
        + [sr.date for sr in sales_receipts if sr.date and (not td or sr.date <= td)] \
        + [ev.date for ev in layer_events if ev.doc_type == "Layer Receipt" and (not td or ev.date <= td)]
    if rcpt_dates:
        gap = (ref_date - max(rcpt_dates)).days
    else:
        txn_dates = ([bs.date for bs in bird_sales if bs.date] + [inv.date for inv in invoices if inv.date]
                     + [cs.date for cs in chick_sales if cs.date]
                     + [ev.date for ev in layer_events if ev.kind == "debit"])
        base = min(txn_dates) if txn_dates else cust.as_on_date
        gap = (ref_date - base).days if base else 0

    return {
        "id": cust.id, "code": cust.code or "", "name": cust.name,
        "group": (cust.customer_group.description or cust.customer_group.code
                  if cust.customer_group_id else "") or "Sundry Debtors",
        "opening": opening.quantize(q2),
        "quantity": quantity.quantize(q2), "weight": weight.quantize(q2),
        "amount": amount.quantize(q2), "receipt": receipt.quantize(q2), "bw": bw.quantize(q2),
        "debit": closing.quantize(q2) if closing >= 0 else Decimal("0.00"),
        "credit": (-closing).quantize(q2) if closing < 0 else Decimal("0.00"),
        "credit_limit": credit_limit.quantize(q2),
        "limit_exceeded": limit_exceeded.quantize(q2) if limit_exceeded > 0 else Decimal("0.00"),
        "available": available.quantize(q2) if available > 0 else Decimal("0.00"),
        "gap": max(gap, 0),
        "has_activity": bool(opening or amount or receipt or closing),
    }


def _customer_closing_balances(customers):
    """Today's closing Debit/Credit for every customer in `customers`, in a
    fixed number of queries instead of `_customer_balance_row`'s per-customer
    loop (~8 queries each). Used by the Customer List, which always wants the
    full to-date balance (no date window, no quantity/weight/gap) — the
    Customer Balance report still goes through `_customer_balance_row`
    because it supports a from/to window those aggregates don't compute.

    Returns {customer_id: {"debit": Decimal, "credit": Decimal}}."""
    from decimal import Decimal
    from django.db.models import Sum
    from broiler.models import BirdSale, BirdSaleReceipt
    from hatchery.models import ChickSale, ChickSaleReceipt
    from sales.models import SalesReceipt

    q2 = Decimal("0.01")
    ids = [c.id for c in customers]
    closing = {
        c.id: (-_si_num(c.opening_balance) if str(c.to_pay_to_receive or "").lower().startswith("pay")
               else _si_num(c.opening_balance))
        for c in customers
    }

    def add(qs, field, customer_field="customer_id", sign=1):
        rows = qs.filter(**{f"{customer_field}__in": ids}).values(customer_field) \
                 .annotate(total=Sum(field))
        for r in rows:
            cid = r[customer_field]
            if cid in closing:
                closing[cid] += sign * _si_num(r["total"])

    add(BirdSale.objects.filter(sale_type="customer"), "amount")
    add(SalesInvoice.objects.filter(is_active=True), "net_amount")
    add(ChickSale.objects.all(), "final_amount")
    add(CustomerDebitNote.objects.all(), "amount")
    add(BirdSaleReceipt.objects.filter(sale_type="customer"), "amount", sign=-1)
    add(ChickSaleReceipt.objects.all(), "amount", sign=-1)
    add(SalesReceipt.objects.all(), "amount", sign=-1)
    add(CustomerCreditNote.objects.all(), "amount", sign=-1)
    from layer.services import customer_feed
    for ev in customer_feed.events(customer_ids=ids):
        if ev.customer_id in closing:
            closing[ev.customer_id] += customer_feed.signed(ev)

    return {
        cid: {
            "debit": bal.quantize(q2) if bal >= 0 else Decimal("0.00"),
            "credit": (-bal).quantize(q2) if bal < 0 else Decimal("0.00"),
        }
        for cid, bal in closing.items()
    }


def customer_balance_timelines(customer_ids):
    """Per-customer event timeline for an as-of-any-date closing balance,
    in a fixed 8 queries regardless of how many customers or dates a caller
    needs — built for list pages that show one customer's balance as of
    each row's own date (many different cutoffs over a handful of
    customers), where calling `_customer_balance_row` per row would be a
    query storm.

    Returns {customer_id: (opening_signed, [(date, signed_delta), ...])}
    with the event list sorted by date. A caller gets the closing balance
    as of a given date by summing opening_signed plus every delta whose
    date is <= that date (bisect.insort keeps insertion cheap; callers
    typically want several dates per customer, so they should accumulate
    with a running pointer rather than re-summing per lookup)."""
    from decimal import Decimal
    from broiler.models import BirdSale, BirdSaleReceipt
    from hatchery.models import ChickSale, ChickSaleReceipt
    from sales.models import SalesReceipt, Customer

    ids = list(customer_ids)
    customers = {c.id: c for c in Customer.objects.filter(id__in=ids)}
    timelines = {cid: [] for cid in ids}
    opening = {}
    for cid in ids:
        c = customers.get(cid)
        if c is None:
            opening[cid] = Decimal("0")
            continue
        signed = _si_num(c.opening_balance)
        if str(c.to_pay_to_receive or "").lower().startswith("pay"):
            signed = -signed
        opening[cid] = signed

    def add(qs, field, sign, date_field="date"):
        for cid, d, v in qs.filter(customer_id__in=ids).values_list(
                "customer_id", date_field, field):
            if cid in timelines and d is not None:
                timelines[cid].append((d, sign * _si_num(v)))

    add(BirdSale.objects.filter(sale_type="customer"), "amount", 1)
    add(SalesInvoice.objects.filter(is_active=True), "net_amount", 1)
    add(ChickSale.objects.all(), "final_amount", 1)
    add(CustomerDebitNote.objects.all(), "amount", 1)
    add(BirdSaleReceipt.objects.filter(sale_type="customer"), "amount", -1)
    add(ChickSaleReceipt.objects.all(), "amount", -1)
    add(SalesReceipt.objects.all(), "amount", -1)
    add(CustomerCreditNote.objects.all(), "amount", -1)
    from layer.services import customer_feed
    for ev in customer_feed.events(customer_ids=ids):
        if ev.customer_id in timelines:
            timelines[ev.customer_id].append((ev.date, customer_feed.signed(ev)))

    for cid in timelines:
        timelines[cid].sort(key=lambda t: t[0])

    return {cid: (opening[cid], timelines[cid]) for cid in ids}


def customer_balance_as_of(timeline, as_of_date):
    """One closing Debit/Credit dict as of `as_of_date`, from a timeline
    returned by `customer_balance_timelines`. O(events) per call — fine for
    a page's worth of rows; a caller summing many dates for the same
    customer should walk the sorted events once instead of calling this
    per row."""
    from decimal import Decimal
    q2 = Decimal("0.01")
    opening_signed, events = timeline
    bal = opening_signed + sum(v for d, v in events if d <= as_of_date)
    return {
        "debit": bal.quantize(q2) if bal >= 0 else Decimal("0.00"),
        "credit": (-bal).quantize(q2) if bal < 0 else Decimal("0.00"),
    }


@login_required(login_url="login")
def customer_list_report(request):
    """Sales > Reports > Customer List — the customer master as a report.

    Who we sell to and whether their record is complete. Customer Balance
    answers what they owe; this one answers who they are.
    """
    from sales.models import CustomerGroup
    from user.services.party_list import party_list_report

    groups = [(str(g.id), g.description or g.code)
              for g in CustomerGroup.objects.order_by("description", "code")]

    return party_list_report(
        request, kind="customer", model=Customer,
        queryset=customers_for(request.user,
                               Customer.objects.select_related("customer_group")
                               .order_by("name")),
        group_label="Customer Group", group_choices=groups,
        group_field="customer_group_id",
        title="Customer List")


@login_required(login_url="login")
def customer_balance_report(request):
    """Sales > Reports > Customer Balance — every customer's receivable position:
    opening, this period's Birds/Weight/Amount/Receipt movement, closing Debit
    (customer owes) / Credit (advance), credit-limit position and last-receipt gap."""
    from decimal import Decimal
    from django.utils.dateparse import parse_date
    from account.models import CompanyProfile

    q2 = Decimal("0.01")
    group = (request.GET.get("customer_group") or "").strip()
    from_date = (request.GET.get("from_date") or "").strip()
    to_date = (request.GET.get("to_date") or "").strip()
    fd = date_from_query(from_date)
    td = date_from_query(to_date)
    ref_date = td or timezone.localdate()

    customers = customers_for(
        request.user, Customer.objects.select_related("customer_group").order_by("name"))
    if group.isdigit():
        customers = customers.filter(customer_group_id=group)

    rows = [_customer_balance_row(c, fd, td, ref_date) for c in customers]

    tkeys = ["opening", "amount", "receipt", "bw", "debit", "credit",
             "credit_limit", "limit_exceeded", "available"]
    totals = {k: sum((r[k] for r in rows), Decimal("0")).quantize(q2) for k in tkeys}
    totals["quantity"] = sum((r["quantity"] for r in rows), Decimal("0")).quantize(q2)
    totals["weight"] = sum((r["weight"] for r in rows), Decimal("0")).quantize(q2)

    groups = [{"id": g.id, "name": g.description or g.code or f"Group {g.id}"}
              for g in CustomerGroup.objects.order_by("description")]

    return render(request, "customer_balance_report.html", {
        "rows": rows, "totals": totals,
        "customer_groups": groups, "group": group,
        "from_date": from_date, "to_date": to_date,
        "company": CompanyProfile.get_solo(),
    })


def _receipt_report_row(obj, source_label, party, mode_field="mode",
                        account_field="receipt_account", added_by_field="created_by",
                        added_time_field="created_at", attach_url=""):
    """One row of the Customer Receipt Report, normalised out of whichever of
    the three receipt models it came from — SalesReceipt, BirdSaleReceipt and
    ChickSaleReceipt carry the same handful of fields under two different
    naming conventions (created_by/created_at vs entry_by/entry_time)."""
    added_by = getattr(obj, added_by_field)
    # The proof filed against the receipt, so the report can show it rather
    # than only say a number. All three models name the relation
    # "attachments" and the view prefetches it, so this costs no query per
    # row. `url` is read here rather than in the template because the files
    # live on private storage, where .url signs a link.
    attachments = [{
        "id": a.id, "url": a.file.url,
        "name": a.file.name.rsplit("/", 1)[-1],
        "caption": a.caption,
    } for a in obj.attachments.all()]
    return {
        "attachments": attachments,
        "attachment_count": len(attachments),
        # Which endpoint serves this row's files: the report unifies three
        # modules and each keeps its own.
        "attach_url": attach_url,
        "date": obj.date, "receipt_no": obj.receipt_no, "dc_no": obj.reference_no,
        "customer": party, "party_name": party.name,
        "mode": getattr(obj, mode_field),
        "account": getattr(obj, account_field),
        "amount": obj.amount,
        "location": obj.location.name if obj.location_id else "",
        "source": source_label,
        "remarks": obj.remarks,
        "added_by": added_by.get_full_name() or added_by.username if added_by else "",
        "added_by_id": added_by.id if added_by else None,
        "added_time": getattr(obj, added_time_field),
    }


def customer_receipt_data(user, params):
    """Sales > Reports > Customer Receipt Report — every payment collected
    against a customer, unified across the three modules that raise one
    (Sales Receipt, Bird Sale Receipt, Chick Sale Receipt), since a customer's
    money coming in does not care which module happened to record it.

    Farmer-side Bird Sale Receipts are deliberately left out: this report's
    "Balance" column is that customer's outstanding position as of the
    receipt's date, read the same way Customer Balance does it, and there is
    no equivalent balance figure for a Farmer to show there instead.

    DC No. is each model's own free-text "reference_no" field. Invoice No.
    still is not shown — none of the three receipt models ties a receipt to
    one specific invoice (they are all account-level payments, "reduces the
    outstanding balance", not the settlement of a particular document).
    """
    from account.services.bank_cash import active_payment_modes
    from datetime import timedelta
    from decimal import Decimal
    from django.contrib.auth import get_user_model
    from django.utils.dateparse import parse_date
    from account.services.bank_cash import bank_cash_accounts
    from broiler.models import BirdSaleReceipt
    from hatchery.models import ChickSaleReceipt

    User = get_user_model()
    q2 = Decimal("0.01")

    from_date = (params.get("from_date") or "").strip()
    to_date = (params.get("to_date") or "").strip()
    group = (params.get("customer_group") or "").strip()
    customer_id = (params.get("customer") or "").strip()
    mode = (params.get("mode") or "").strip()
    account_id = (params.get("account") or "").strip()
    location_id = (params.get("location") or "").strip()
    added_by_id = (params.get("added_by") or "").strip()
    source = (params.get("source") or "").strip()

    # A fresh visit opens on the last 7 days rather than on every receipt ever
    # taken (days=6, because today is one of the seven).
    #
    # Clear has to stay able to mean "all of it". It links to the bare URL, so
    # a cleared filter and a fresh visit look identical on the querystring —
    # the Purchase Register's version of this default has the same shape and
    # re-applies itself on Clear, which leaves no way to ask for the full
    # history. Clear here carries all=1 to say the range was emptied
    # deliberately.
    if not from_date and not to_date and params.get("all") != "1":
        today = timezone.localdate()
        from_date = (today - timedelta(days=6)).isoformat()
        to_date = today.isoformat()

    fd = date_from_query(from_date)
    td = date_from_query(to_date)

    customers = customers_for(user, Customer.objects.select_related("customer_group"))
    if group.isdigit():
        customers = customers.filter(customer_group_id=group)
    if customer_id.isdigit():
        customers = customers.filter(id=customer_id)
    allowed_customers = {c.id: c for c in customers}

    def scoped(qs, date_field="date"):
        qs = records_in_reach(user, qs)
        qs = qs.filter(customer_id__in=allowed_customers.keys())
        if fd:
            qs = qs.filter(**{f"{date_field}__gte": fd})
        if td:
            qs = qs.filter(**{f"{date_field}__lte": td})
        if mode:
            qs = qs.filter(mode=mode)
        if account_id.isdigit():
            qs = qs.filter(receipt_account_id=account_id)
        if location_id.isdigit():
            qs = qs.filter(location_id=location_id)
        return qs

    rows = []
    if not source or source == "sales":
        qs = scoped(SalesReceipt.objects.select_related("customer", "location", "receipt_account", "created_by")
                    .prefetch_related("attachments"))
        if added_by_id.isdigit():
            qs = qs.filter(created_by_id=added_by_id)
        rows += [_receipt_report_row(r, "Sales Receipt", allowed_customers[r.customer_id],
                                     attach_url=f"/sales-receipt/{r.id}/attachments/")
                for r in qs]
    if not source or source == "bird_sale":
        qs = scoped(BirdSaleReceipt.objects.filter(sale_type="customer")
                    .select_related("customer", "location", "receipt_account", "entry_by")
                    .prefetch_related("attachments"))
        if added_by_id.isdigit():
            qs = qs.filter(entry_by_id=added_by_id)
        rows += [_receipt_report_row(r, "Bird Sale Receipt", allowed_customers[r.customer_id],
                                     added_by_field="entry_by", added_time_field="entry_time",
                                     attach_url=f"/bird-sale-receipt/{r.id}/attachments/")
                for r in qs]
    if not source or source == "chick_sale":
        qs = scoped(ChickSaleReceipt.objects.select_related("customer", "location", "receipt_account", "entry_by")
                    .prefetch_related("attachments"))
        if added_by_id.isdigit():
            qs = qs.filter(entry_by_id=added_by_id)
        rows += [_receipt_report_row(r, "Chick Sale Receipt", allowed_customers[r.customer_id],
                                     added_by_field="entry_by", added_time_field="entry_time",
                                     attach_url=f"/chick-sale-receipt/{r.id}/attachments/")
                for r in qs]

    # "Balance" is the customer's outstanding position as of this receipt's
    # date, read the same way Customer Balance does — cached per (customer,
    # date) since several receipts on the same day for the same customer
    # would otherwise re-walk that customer's whole transaction history once
    # per row.
    balance_cache = {}
    for row in rows:
        key = (row["customer"].id, row["date"])
        if key not in balance_cache:
            b = _customer_balance_row(row["customer"], None, row["date"], row["date"])
            balance_cache[key] = (b["debit"], "Dr") if b["debit"] else (b["credit"], "Cr")
        row["balance"], row["balance_cr_dr"] = balance_cache[key]

    rows.sort(key=lambda r: (r["date"], r["receipt_no"]), reverse=True)

    total_count = len(rows)
    total_amount = sum((r["amount"] for r in rows), Decimal("0")).quantize(q2)
    cash_amount = sum((r["amount"] for r in rows if r["mode"] == "Cash"), Decimal("0")).quantize(q2)
    bank_amount = (total_amount - cash_amount).quantize(q2)
    avg_amount = (total_amount / total_count).quantize(q2) if total_count else Decimal("0.00")

    groups = [{"id": g.id, "name": g.description or g.code or f"Group {g.id}"}
              for g in CustomerGroup.objects.order_by("description")]
    added_by_ids = set(SalesReceipt.objects.values_list("created_by_id", flat=True)) \
        | set(BirdSaleReceipt.objects.filter(sale_type="customer").values_list("entry_by_id", flat=True)) \
        | set(ChickSaleReceipt.objects.values_list("entry_by_id", flat=True))
    added_by_ids.discard(None)

    return {
        "rows": rows,
        "total_count": total_count, "total_amount": total_amount,
        "cash_amount": cash_amount, "bank_amount": bank_amount, "avg_amount": avg_amount,
        "customer_groups": groups, "group": group,
        "customers": customers_for(user, Customer.objects.order_by("name")),
        "customer": customer_id,
        # The filter offers what a receipt can actually have been saved
        # with, which is the Payment Mode master — the five hardcoded
        # names left a receipt taken on a mode the office added
        # ("Paytm Business Wallet") impossible to filter for.
        "modes": [(m, m) for m in active_payment_modes("receipt")],
        "mode": mode,
        "accounts": bank_cash_accounts(), "account": account_id,
        "locations": warehouse_choices(user), "location": location_id,
        "added_by_users": User.objects.filter(id__in=added_by_ids).order_by("username"),
        "added_by": added_by_id,
        "source": source,
        "from_date": from_date, "to_date": to_date,
    }


@login_required(login_url="login")
def customer_receipt_report(request):
    """The web page of :func:`customer_receipt_data`; the phone reads the same."""
    from account.models import CompanyProfile

    return render(request, "customer_receipt_report.html", {
        **customer_receipt_data(request.user, request.GET),
        "company": CompanyProfile.get_solo(),
    })


def _customer_ledger_excel(company, customer, from_date, to_date, prev_balance, prev_cr_dr,
                           groups, totals, closing, closing_cr_dr):
    """Stream the Customer Ledger as an .xlsx workbook (openpyxl)."""
    import openpyxl
    from openpyxl.styles import Font, PatternFill, Alignment
    from django.http import HttpResponse

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Customer Ledger"
    head_fill = PatternFill("solid", fgColor="1B3A6B")
    head_font = Font(bold=True, color="FFFFFF")
    bold = Font(bold=True)
    headers = ["Date", "Transaction No.", "Doc No.", "Type", "Item", "Birds", "Quantity",
               "Avg.Weight", "Free", "Rate", "Amount", "Debit", "Credit", "Balance",
               "Source / Location",
               "Vehicle", "Remarks", "Over Due By Days"]

    ws.append([company.name if company else ""])
    ws.append([f"Customer History Report — {customer.name}"])
    ws.append([f"Period: {from_date or '—'} to {to_date or '—'}"])
    ws.append([])
    ws.append(headers)
    for c in ws[ws.max_row]:
        c.fill = head_fill
        c.font = head_font
        c.alignment = Alignment(horizontal="center")

    prev = ["", "", "", "", "", "", "", "", "", "", "", "", "", f"{prev_balance} {prev_cr_dr}",
            "Previous Balance", "", "", ""]
    ws.append(prev)
    for g in groups:
        ws.append([g["label"], f"{g['count']} transaction(s)", "", "", "", "", "", "", "", "", "",
                   float(g["debit"]), float(g["credit"]), f"{g['closing']} {g['cr_dr']}", "", "", "", ""])
        for c in ws[ws.max_row]:
            c.font = bold
        for r in g["rows"]:
            ws.append([
                r["date"].strftime("%d-%m-%Y") if r["date"] else "", r["trnum"], r["doc_no"],
                r["type"], r["item"], r["birds"], r["quantity"], r["avg_weight"], r["free"], r["rate"],
                r["amount"], r["debit"], r["credit"],
                f"{r['balance']} {r['cr_dr']}" if r["balance"] != "" else "",
                r["sector"], r["vehicle"], r["remarks"], r["overdue"],
            ])
    ws.append(["Grand Total", "", "", "", "", "", "", "", "", "", "", float(totals["debit"]),
               float(totals["credit"]), f"{closing} {closing_cr_dr}", "", "", "", ""])
    for c in ws[ws.max_row]:
        c.font = bold

    widths = [11, 18, 14, 14, 22, 8, 11, 10, 9, 9, 14, 14, 14, 16, 18, 14, 20, 10]
    for i, w in enumerate(widths, start=1):
        ws.column_dimensions[openpyxl.utils.get_column_letter(i)].width = w

    resp = HttpResponse(content_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet")
    resp["Content-Disposition"] = f'attachment; filename="{_ledger_filename(customer)}"'
    wb.save(resp)
    return resp


def _ledger_filename(customer, fmt="xlsx"):
    return f"customer_ledger_{customer.code or customer.id}.{fmt}"


def _customer_ledger_pdf_bytes(company, customer, from_date, to_date, prev_balance,
                               prev_cr_dr, groups, totals, closing, closing_cr_dr):
    """The Customer Ledger as a PDF, in bytes.

    Landscape, and a narrower set of columns than the workbook: the Excel
    export can afford eighteen because a spreadsheet scrolls, while a page
    cannot, and a statement squeezed to illegibility serves nobody. The
    columns kept are the ones a customer checks a balance against.
    """
    import io

    from reportlab.lib import colors
    from reportlab.lib.pagesizes import A4, landscape
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import mm
    from reportlab.platypus import (SimpleDocTemplate, Table, TableStyle,
                                    Paragraph, Spacer)

    from purchase.templatetags.purchase_extras import indian_currency

    # The same grouping the screen uses, so 1309768.30 reads 13,09,768.30
    # rather than leaving the customer to count digits.
    #
    # "Rs." rather than the rupee sign: the glyph needs a TrueType font, and
    # the ones that carry it on this Windows machine are not on the Linux box
    # this deploys to. A statement that renders a blank box where the currency
    # should be is worse than one that spells it.
    def inr(value, sign=False):
        if value in (None, ""):
            return ""
        text = indian_currency(value)
        return f"Rs. {text}" if sign else text

    buf = io.BytesIO()
    doc = SimpleDocTemplate(buf, pagesize=landscape(A4),
                            leftMargin=10 * mm, rightMargin=10 * mm,
                            topMargin=10 * mm, bottomMargin=10 * mm,
                            title=f"Statement of account - {customer.name}")
    styles = getSampleStyleSheet()
    title = ParagraphStyle("t", parent=styles["Title"], fontSize=14, spaceAfter=2)
    sub = ParagraphStyle("s", parent=styles["Normal"], fontSize=9,
                         alignment=1, textColor=colors.HexColor("#555555"))
    cell = ParagraphStyle("c", parent=styles["Normal"], fontSize=6, leading=7.2)
    head = ParagraphStyle("h", parent=cell, textColor=colors.white, alignment=1)
    right = ParagraphStyle("r", parent=cell, alignment=2)
    # A size down, for the columns holding a single unbreakable token.
    tight = ParagraphStyle("t2", parent=cell, fontSize=5.2, leading=6.2)

    # A three-panel band, the shape an accounts office already reads on a
    # Tally statement: who is sending it on the left, whose ledger it is in
    # the middle, and the period with its balances boxed on the right.
    co_name = ParagraphStyle("cn", parent=styles["Normal"], fontSize=10,
                             leading=12, fontName="Helvetica-Bold")
    co_meta = ParagraphStyle("cm", parent=styles["Normal"], fontSize=6.5,
                             leading=8, textColor=colors.HexColor("#444444"))
    led_lbl = ParagraphStyle("ll", parent=styles["Normal"], fontSize=8.5,
                             leading=11, fontName="Helvetica-Bold")
    led_sub = ParagraphStyle("ls", parent=styles["Normal"], fontSize=6.5,
                             leading=8, textColor=colors.HexColor("#444444"))
    per_sty = ParagraphStyle("ps", parent=styles["Normal"], fontSize=7.5,
                             leading=9, alignment=2, fontName="Helvetica-Bold")
    kv_l = ParagraphStyle("kl", parent=styles["Normal"], fontSize=6.5, leading=8)
    kv_r = ParagraphStyle("kr", parent=kv_l, alignment=2)

    left_bits = [Paragraph(company.name if company else "", co_name)]
    for line in (getattr(company, "address", "") or "").splitlines():
        if line.strip():
            left_bits.append(Paragraph(line.strip(), co_meta))
    state = (getattr(company, "state", "") or "").strip()
    gstin = (getattr(company, "gstin", "") or "").strip()
    if state:
        left_bits.append(Paragraph(f"State Name : {state}", co_meta))
    if gstin:
        left_bits.append(Paragraph(f"GSTIN : {gstin}", co_meta))

    middle = [Paragraph(f"Ledger :&nbsp;&nbsp;{customer.name}", led_lbl),
              Paragraph("Customer Ledger Account", led_sub)]
    place = (getattr(customer, "place", "") or "").strip()
    if place:
        middle.append(Paragraph(place, led_sub))

    # The balances, as the reference lays them out: label, colon, figure.
    def kv(label, value, strong=False):
        tag = ("<b>%s</b>" % label) if strong else label
        val = ("<b>%s</b>" % value) if strong else value
        return [Paragraph(tag, kv_l), Paragraph(":", kv_l), Paragraph(val, kv_r)]

    kv_rows = [
        kv("Opening Balance", f"{inr(prev_balance, sign=True)} {prev_cr_dr}"),
        kv("Total Debit", inr(totals["debit"], sign=True)),
        kv("Total Credit", inr(totals["credit"], sign=True)),
        kv("Closing Balance", f"{inr(closing, sign=True)} {closing_cr_dr}", strong=True),
    ]
    kv_table = Table(kv_rows, colWidths=[27 * mm, 3 * mm, 32 * mm])
    kv_table.setStyle(TableStyle([
        ("TOPPADDING", (0, 0), (-1, -1), 1),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 1),
        ("LEFTPADDING", (0, 0), (-1, -1), 3),
        ("RIGHTPADDING", (0, 0), (-1, -1), 3),
        ("LINEBELOW", (0, 0), (-1, 2), 0.25, colors.HexColor("#D5DCE4")),
        # The closing figure is what the reader came for, so it is the one
        # row given a fill of its own.
        ("BACKGROUND", (0, 3), (-1, 3), colors.HexColor("#DFF3E3")),
        ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#9FB3C8")),
    ]))

    # "1-Apr-26 to 5-Jun-26", as the reference statement writes it. The dates
    # arrive as the querystring left them, so they are parsed rather than
    # printed raw; an unset end means the statement runs to today.
    def _short(value, fallback=None):
        parsed = date_from_query(value)
        if not parsed:
            return fallback
        return f"{parsed.day}-{parsed.strftime('%b-%y')}"

    first_date = None
    for group in groups:
        for row_ in group.get("rows") or []:
            if row_.get("date"):
                first_date = row_["date"]
                break
        if first_date:
            break

    from datetime import date as _today_date

    span_from = _short(from_date) or (
        f"{first_date.day}-{first_date.strftime('%b-%y')}" if first_date else None)
    _now = _today_date.today()
    span_to = _short(to_date) or f"{_now.day}-{_now.strftime('%b-%y')}"
    period = f"{span_from} to {span_to}" if span_from else f"up to {span_to}"

    right_cell = [Paragraph(period, per_sty), Spacer(1, 1.5 * mm), kv_table]

    band = Table([[left_bits, middle, right_cell]],
                 colWidths=[92 * mm, 83 * mm, 102 * mm])
    band.setStyle(TableStyle([
        ("VALIGN", (0, 0), (-1, -1), "TOP"),
        ("BOX", (0, 0), (-1, -1), 0.5, colors.HexColor("#9FB3C8")),
        ("LINEAFTER", (0, 0), (1, 0), 0.5, colors.HexColor("#9FB3C8")),
        ("LEFTPADDING", (0, 0), (-1, -1), 5),
        ("RIGHTPADDING", (0, 0), (-1, -1), 5),
        ("TOPPADDING", (0, 0), (-1, -1), 4),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 4),
    ]))
    story = [band, Spacer(1, 4 * mm)]

    # The report's own eighteen columns, in its own order. Narrower than the
    # screen can afford, so the text columns wrap in Paragraphs rather than
    # being dropped -- the statement a customer is sent should be the
    # statement the office is looking at.
    # Two columns are left off deliberately, and both stay on the screen and
    # in the workbook.
    #
    # Remarks is the one free-text column, often a sentence long, and on a
    # page it forced every row to the height of its longest note.
    #
    # Source / Location carries whatever place or account a row belongs to --
    # which on a receipt is the cash or bank account the money landed in.
    # That is an internal chart-of-accounts name: it means nothing to the
    # customer reading their statement, and it says which account their
    # cheque was banked into.
    headers = ["Date", "Transaction No.", "Doc No.", "Type", "Item", "Birds",
               "Quantity", "Avg.Wt", "Free", "Rate", "Amount", "Debit",
               "Credit", "Balance", "Vehicle",
               "Status", "Unpaid", "Over Due"]
    ncols = len(headers)
    data = [[Paragraph(f"<b>{h}</b>", head) for h in headers]]
    # Rows that are a heading or a total, styled apart from the transactions,
    # and spanned the way the report spans them.
    spans, emphatic = [], []

    def num(value):
        """A plain figure: counts and weights, which carry no grouping."""
        return "" if value == "" or value is None else str(value)

    def amt(value):
        """A money column, grouped the way the screen groups it."""
        return inr(value)

    # Previous Balance: the report runs it across the first thirteen columns.
    row = [""] * ncols
    row[0] = Paragraph("<b>Previous Balance</b>", right)
    row[13] = Paragraph(f"<b>{amt(prev_balance)} {prev_cr_dr}</b>", right)
    data.append(row)
    spans.append(("SPAN", (0, len(data) - 1), (12, len(data) - 1)))
    emphatic.append(len(data) - 1)

    for g in groups:
        row = [""] * ncols
        row[0] = Paragraph(
            f"<b>{g['label']}</b> ({g['count']} transaction"
            f"{'' if g['count'] == 1 else 's'})", cell)
        row[11] = Paragraph(f"<b>{amt(g['debit'])}</b>", right)
        row[12] = Paragraph(f"<b>{amt(g['credit'])}</b>", right)
        row[13] = Paragraph(f"<b>{amt(g['closing'])} {g['cr_dr']}</b>", right)
        data.append(row)
        spans.append(("SPAN", (0, len(data) - 1), (10, len(data) - 1)))
        emphatic.append(len(data) - 1)

        for r in g["rows"]:
            data.append([
                r["date"].strftime("%d-%m-%Y") if r["date"] else "",
                Paragraph(str(r["trnum"] or ""), cell),
                Paragraph(str(r["doc_no"] or ""), cell),
                Paragraph(str(r["type"] or ""), cell),
                Paragraph(str(r["item"] or ""), cell),
                num(r["birds"]), num(r["quantity"]), num(r["avg_weight"]),
                num(r["free"]), amt(r["rate"]), amt(r["amount"]),
                amt(r["debit"]), amt(r["credit"]),
                f"{amt(r['balance'])} {r['cr_dr']}" if r["balance"] != "" else "",
                # A registration split across lines ("UP53KT909" / "0") reads
                # as two numbers. Shrunk to fit instead of broken.
                Paragraph(str(r["vehicle"] or ""), tight),
                Paragraph(str(r.get("settled") or ""), cell),
                amt(r["unpaid"]) if r.get("unpaid") and r["unpaid"] > 0 else "",
                num(r["overdue"]),
            ])

    row = [""] * ncols
    row[0] = Paragraph("<b>Grand Total</b>", right)
    row[11] = Paragraph(f"<b>{amt(totals['debit'])}</b>", right)
    row[12] = Paragraph(f"<b>{amt(totals['credit'])}</b>", right)
    row[13] = Paragraph(f"<b>{amt(closing)} {closing_cr_dr}</b>", right)
    data.append(row)
    spans.append(("SPAN", (0, len(data) - 1), (10, len(data) - 1)))
    emphatic.append(len(data) - 1)

    # Totals exactly 277mm: A4 landscape (297) less the 10mm margins either
    # side. Overshoot it and reportlab runs the table off the page edge.
    widths = [16, 24, 16, 15, 22, 10, 14, 12, 10, 12, 18, 18, 18, 20, 15,
              13, 16, 8]
    table = Table(data, colWidths=[w * mm for w in widths], repeatRows=1)
    style = [
        ("BACKGROUND", (0, 0), (-1, 0), colors.HexColor("#1B3A6B")),
        ("FONTSIZE", (0, 0), (-1, -1), 6),
        ("ALIGN", (5, 1), (13, -1), "RIGHT"),
        # Status (15) is text and stays left; Unpaid and Over Due are figures.
        ("ALIGN", (16, 1), (17, -1), "RIGHT"),
        ("VALIGN", (0, 0), (-1, -1), "MIDDLE"),
        ("GRID", (0, 0), (-1, -1), 0.25, colors.HexColor("#CCCCCC")),
        ("TOPPADDING", (0, 0), (-1, -1), 1.5),
        ("BOTTOMPADDING", (0, 0), (-1, -1), 1.5),
        ("LEFTPADDING", (0, 0), (-1, -1), 2),
        ("RIGHTPADDING", (0, 0), (-1, -1), 2),
    ]
    style.extend(spans)
    # Alternate shading on the transaction rows only, so the eye can hold a
    # line across eighteen columns. Heading and total rows get their own
    # fill afterwards, which must win.
    emphatic_set = set(emphatic)
    for i in range(1, len(data)):
        if i not in emphatic_set and i % 2 == 0:
            style.append(("BACKGROUND", (0, i), (-1, i), colors.HexColor("#F7F9FC")))
    for i in emphatic:
        style.append(("BACKGROUND", (0, i), (-1, i), colors.HexColor("#EAF0F8")))
    table.setStyle(TableStyle(style))

    story.append(table)

    # Page x of y, and whose statement it is, on every page: past one page
    # these are handled as loose sheets, and a page carrying nothing to say
    # where it belongs in the set is the one that goes astray.
    #
    # The total is only known once the document is laid out, so the page
    # count is written on a second pass. reportlab consumes the flowables it
    # builds, which is why the count is taken from a canvas callback rather
    # than from building the story twice.
    page_total = {"n": 0}

    def _stamp(canvas, doc_):
        page_total["n"] = max(page_total["n"], doc_.page)
        canvas.saveState()
        canvas.setFont("Helvetica", 6.5)
        canvas.setFillColor(colors.HexColor("#666666"))
        canvas.drawString(10 * mm, 6 * mm, f"{customer.name} — {period}")
        canvas.drawRightString(287 * mm, 6 * mm, f"Page {doc_.page}")
        canvas.restoreState()

    doc.bottomMargin = 12 * mm
    doc.build(story, onFirstPage=_stamp, onLaterPages=_stamp)
    return buf.getvalue()


def _ledger_excel_bytes(*args, **kwargs):
    """The same workbook ``_customer_ledger_excel`` streams, as bytes.

    Sharing attaches the identical file the Export Excel button produces --
    built once here rather than a second time in the mail code, so the two can
    never drift into disagreeing about what a statement says.
    """
    return _customer_ledger_excel(*args, **kwargs).content


# ---------------------------------------------------------------------------
# Sales Receipt (Sales > Transactions) — customer payments against sales,
# mirroring the broiler Bird Receipt / hatchery Chick Receipt (customer-only).
# ---------------------------------------------------------------------------
from sales.models import SalesReceipt


def _sales_receipt_to_dict(row):
    return {
        "id": row.id, "receipt_no": row.receipt_no, "date": row.date.isoformat(),
        "location": row.location_id, "location_name": row.location.name if row.location_id else "",
        "customer": row.customer_id, "customer_name": row.customer.name if row.customer_id else "",
        "mode": row.mode,
        "receipt_account": row.receipt_account_id,
        "receipt_account_name": (f"{row.receipt_account.code} - {row.receipt_account.description}"
                                 if row.receipt_account_id else ""),
        "amount": str(row.amount), "reference_no": row.reference_no, "remarks": row.remarks,
        "attachments": [{"id": a.id, "url": a.file.url,
                        "name": a.file.name.rsplit("/", 1)[-1], "caption": a.caption}
                       for a in row.attachments.all()],
    }


def _apply_sales_receipt(instance, data):
    if data.get("date"):
        instance.date = reject_future_date(timezone.datetime.fromisoformat(data["date"]).date())
    instance.location_id = data.get("location") or None
    instance.customer_id = data.get("customer") or None
    instance.mode = data.get("mode") or "Cash"
    instance.receipt_account_id = data.get("receipt_account") or None
    instance.amount = _si_num(data.get("amount"))
    instance.reference_no = data.get("reference_no") or ""
    instance.remarks = data.get("remarks") or ""


@login_required(login_url="login")
def sales_receipt_list(request):
    return render(request, "sales_receipt_list.html")


@login_required(login_url="login")
def sales_receipt_form(request, id=None, request_mode=False):
    from account.services.bank_cash import bank_cash_accounts, active_payment_modes, payment_mode_map
    import json as _json
    return render(request, "sales_receipt_form.html", {
        "instance": SalesReceipt.objects.filter(id=id).first() if id else None,
        "locations": warehouse_choices(
            request.user, SalesReceipt.objects.filter(id=id).first() if id else None),
        "customers": customers_for(request.user, Customer.objects.order_by("name")),
        "accounts": bank_cash_accounts(),   # receipt into a Bank/Cash master account
        "payment_modes": active_payment_modes("receipt"),
        "payment_mode_map_json": _json.dumps(payment_mode_map("receipt")),
        "today": timezone.localdate().isoformat(),
        "request_mode": request_mode,
    })


@method_decorator(login_required, name="dispatch")
class SalesReceiptAPI(View):
    def get(self, request, id=None):
        try:
            if id:
                row = SalesReceipt.objects.select_related("customer", "location", "receipt_account").get(id=id)
                return JsonResponse(_sales_receipt_to_dict(row))
            qs = scope_any(request.user, SalesReceipt.objects.filter(),
                           sectors="location_id").select_related(
                "customer", "location", "receipt_account").prefetch_related("attachments")
            from_date = (request.GET.get("from_date") or "").strip()
            to_date = (request.GET.get("to_date") or "").strip()
            if from_date:
                qs = qs.filter(date__gte=date_from_query(from_date))
            if to_date:
                qs = qs.filter(date__lte=date_from_query(to_date))
            return JsonResponse([_sales_receipt_to_dict(r) for r in qs.order_by("-date", "-id")], safe=False)
        except SalesReceipt.DoesNotExist:
            raise Http404("Receipt not found")
        except Exception as e:
            return JsonResponse({"error": str(e)}, status=400)

    def post(self, request):
        try:
            data = json.loads(request.body or "{}")
            rows = data.get("rows") or []
            created = []
            with transaction.atomic():
                for row in rows:
                    if not row.get("customer"):
                        continue
                    instance = SalesReceipt(created_by=request.user if request.user.is_authenticated else None)
                    _apply_sales_receipt(instance, row)
                    instance.full_clean(exclude=["receipt_no"])
                    instance.save()
                    created.append(instance.id)
            if not created:
                return JsonResponse({"error": "Add at least one receipt row with a Customer selected"}, status=400)
            return JsonResponse({"message": "Receipt(s) created", "ids": created}, status=201)
        except Exception as e:
            return JsonResponse({"error": str(e)}, status=400)

    def put(self, request, id):
        try:
            instance = SalesReceipt.objects.get(id=id)
            data = json.loads(request.body or "{}")
            _apply_sales_receipt(instance, data)
            instance.full_clean(exclude=["receipt_no"])
            instance.save()
            return JsonResponse({"message": "Receipt updated"})
        except SalesReceipt.DoesNotExist:
            raise Http404("Receipt not found")
        except Exception as e:
            return JsonResponse({"error": str(e)}, status=400)

    def delete(self, request, id):
        try:
            SalesReceipt.objects.get(id=id).delete()
            return JsonResponse({"message": "Receipt deleted"})
        except SalesReceipt.DoesNotExist:
            raise Http404("Receipt not found")
        except Exception as e:
            return JsonResponse({"error": str(e)}, status=400)

    def _save(self, data, receipt_id=None):
        instance = get_object_or_404(SalesReceipt, id=receipt_id) if receipt_id else SalesReceipt()
        _apply_sales_receipt(instance, data)
        instance.full_clean(exclude=["receipt_no"])
        instance.save()
        return instance


@login_required
def sales_receipt_attachments(request, id):
    """List (GET) / upload (POST) / delete (DELETE ?attachment=<id>) proof
    filed against a Sales Receipt — a bank slip, UPI screenshot or signed
    counterfoil. Image or PDF, several per receipt. Same pattern as
    broiler's bird_sale_receipt_attachments."""
    from user.access import user_can
    from sales.models import SalesReceiptAttachment

    receipt = get_object_or_404(SalesReceipt, id=id)

    if request.method == "GET":
        return JsonResponse([{
            "id": a.id, "url": a.file.url, "name": a.file.name.rsplit("/", 1)[-1],
            "caption": a.caption,
            "uploaded_by": a.uploaded_by.username if a.uploaded_by_id else "",
            "uploaded_at": timezone.localtime(a.uploaded_at).strftime("%d-%b-%Y %H:%M"),
        } for a in receipt.attachments.select_related("uploaded_by")], safe=False)

    if request.method == "POST":
        if not user_can(request.user, "sales_receipt_list", "add"):
            return JsonResponse({"error": "Not permitted."}, status=403)
        uploads = request.FILES.getlist("files")
        if not uploads:
            return JsonResponse({"error": "Choose at least one file."}, status=400)
        caption = (request.POST.get("caption") or "").strip()
        created = [SalesReceiptAttachment.objects.create(
            receipt=receipt, file=upload, caption=caption, uploaded_by=request.user)
            for upload in uploads]
        return JsonResponse({"message": "%d file(s) uploaded." % len(created)}, status=201)

    if request.method == "DELETE":
        if not user_can(request.user, "sales_receipt_list", "edit"):
            return JsonResponse({"error": "Not permitted."}, status=403)
        attachment_id = request.GET.get("attachment")
        attachment = get_object_or_404(receipt.attachments, id=attachment_id)
        attachment.file.delete(save=False)
        attachment.delete()
        return JsonResponse({"message": "Attachment deleted."})

    return JsonResponse({"error": "Unsupported method."}, status=405)


def _customer_current_balance(customer_id, exclude_sales_receipt_id=None,
                              exclude_bird_receipt_id=None, exclude_chick_receipt_id=None):
    """A customer's total outstanding balance across every module — the same
    figure the Customer Ledger shows as its closing (opening + all Bird/Chick/
    Invoice sales − all Bird/Chick/Sales receipts). Positive = customer owes us.
    The per-module exclude_* ids drop the receipt currently being edited so its
    own amount isn't double-counted in the balance shown on its edit form."""
    from broiler.models import BirdSale, BirdSaleReceipt
    from hatchery.models import ChickSale, ChickSaleReceipt
    from django.db.models import Sum

    cust = Customer.objects.filter(id=customer_id).first() if customer_id else None
    if not cust:
        return Decimal("0")
    bal = _si_num(cust.opening_balance)
    if str(cust.to_pay_to_receive or "").lower().startswith("pay"):
        bal = -bal
    def _sum(qs, field):
        return _si_num(qs.aggregate(t=Sum(field))["t"])
    bal += _sum(BirdSale.objects.filter(sale_type="customer", customer=cust), "amount")
    bal += _sum(SalesInvoice.objects.filter(customer=cust, is_active=True), "net_amount")
    bal += _sum(ChickSale.objects.filter(customer=cust), "final_amount")

    bird_rc = BirdSaleReceipt.objects.filter(sale_type="customer", customer=cust)
    if exclude_bird_receipt_id:
        bird_rc = bird_rc.exclude(id=exclude_bird_receipt_id)
    bal -= _sum(bird_rc, "amount")
    chick_rc = ChickSaleReceipt.objects.filter(customer=cust)
    if exclude_chick_receipt_id:
        chick_rc = chick_rc.exclude(id=exclude_chick_receipt_id)
    bal -= _sum(chick_rc, "amount")
    sr = SalesReceipt.objects.filter(customer=cust)
    if exclude_sales_receipt_id:
        sr = sr.exclude(id=exclude_sales_receipt_id)
    bal -= _sum(sr, "amount")
    from layer.services import customer_feed
    bal += customer_feed.net_balance(cust)
    return bal


@login_required(login_url="login")
def sales_receipt_balance_lookup(request):
    """Customer's full outstanding balance (across all modules), matching the
    Customer Ledger closing — not just the sales-invoice portion."""
    balance = _customer_current_balance(request.GET.get("customer"),
                                        exclude_sales_receipt_id=request.GET.get("exclude_id"))
    return JsonResponse({"balance": str(balance)})

@login_required
def customer_ledger_balance(request):
    """Outstanding ledger balance of one customer, for forms that raise a
    document against them (Bird Sale, Delivery Challan).

    Reuses the Customer Balance report's own row builder rather than adding a
    second calculation, so the figure shown while raising a document cannot
    drift from the report the same customer is judged by.
    """
    customer_id = (request.GET.get("customer") or "").strip()
    customer = (Customer.objects.select_related("customer_group")
                .filter(id=customer_id).first()) if customer_id.isdigit() else None
    if not customer:
        return JsonResponse({"balance": "", "label": "", "available": ""})

    # No window: opening plus every movement to date is the current balance.
    row = _customer_balance_row(customer, None, None, timezone.localdate())
    if row["debit"] > 0:
        label = "%s Dr" % row["debit"]          # customer owes us
    elif row["credit"] > 0:
        label = "%s Cr" % row["credit"]         # customer is in advance
    else:
        label = "0.00"
    return JsonResponse({
        "balance": str(row["debit"] - row["credit"]),
        "label": label,
        "credit_limit": str(row["credit_limit"]),
        "available": str(row["available"]),
        "limit_exceeded": str(row["limit_exceeded"]),
    })


# ---------------------------------------------------- customer credit/debit notes
#
# Deliberately parallel to purchase's supplier Debit/Credit Notes: same fields,
# same helper shape, same auto-number series style. A Debit Note raises the
# receivable, a Credit Note reduces it; both feed the Customer Ledger and
# Customer Balance.

def _customer_note_list_dict(n):
    return {
        "id": n.id, "date": n.date.isoformat(), "note_no": n.note_no,
        "customer_name": n.customer.name if n.customer_id else "",
        "against_bill": n.against_bill,
        "account_name": n.account.description if n.account_id else "",
        "sector_name": n.sector.name if n.sector_id else "",
        "amount": str(n.amount), "remarks": n.remarks,
        "attachments": [{"id": a.id, "url": a.file.url,
                        "name": a.file.name.rsplit("/", 1)[-1], "caption": a.caption}
                       for a in n.attachments.all()],
    }


def _customer_note_row_dict(n):
    """One row for the entry grid, so editing reopens exactly what was saved."""
    return {
        "id": n.id, "date": n.date.isoformat() if n.date else "",
        "note_no": n.note_no, "customer": n.customer_id or "",
        "against_bill": n.against_bill or "", "account": n.account_id or "",
        "amount": str(n.amount or 0), "sector": n.sector_id or "",
        "remarks": n.remarks or "",
    }


def _customer_note_form_context(user, model, instance=None, request_mode=False):
    from account.models import ChartOfAccount
    from inventory.models import Warehouse
    return {
        "note": instance,
        "next_no": model._next_no() if not instance else None,
        "note_kind": ("Customer Debit Note" if model is CustomerDebitNote
                      else "Customer Credit Note"),
        "customers": customers_for(user, Customer.objects.order_by("name")),
        "accounts": ChartOfAccount.objects.order_by("code"),
        "sectors": warehouse_choices(user, instance),
        "today": timezone.localdate().isoformat(),
        "existing_rows_json": json.dumps(
            [_customer_note_row_dict(instance)] if instance else []),
        "request_mode": request_mode,
    }


def _apply_customer_note_row(instance, row):
    """Copy one posted grid row onto a note, validating as we go."""
    instance.date = row.get("date") or timezone.localdate()
    instance.customer_id = row.get("customer") or None
    instance.against_bill = (row.get("against_bill") or "").strip()
    instance.account_id = row.get("account") or None
    instance.sector_id = row.get("sector") or None
    instance.remarks = (row.get("remarks") or "").strip()
    try:
        instance.amount = Decimal(str(row.get("amount") or 0))
    except (InvalidOperation, TypeError, ValueError):
        raise ValidationError("Enter a valid amount.")
    if not instance.customer_id:
        raise ValidationError("Select a customer on every row.")
    if instance.amount <= 0:
        raise ValidationError("Enter an amount greater than zero on every row.")


def _save_customer_notes(request, model, kind, template, redirect_name, instance=None, request_mode=False):
    """Grid entry: one note per row, all saved together or not at all.

    The Add screen takes as many rows as wanted; the Edit screen reopens the one
    note being edited as a single row.
    """
    if request.method == "POST":
        try:
            rows = json.loads(request.POST.get("rows_json") or "[]")
        except json.JSONDecodeError:
            rows = []
        rows = [r for r in rows if any(str(v).strip() for v in r.values())]
        try:
            if not rows:
                raise ValidationError("Add at least one row.")
            if request_mode:
                if not instance:
                    raise ValidationError(
                        "Adding a new record needs the add right — only a "
                        "change to an existing one can be requested.")
                from hatchery.models import ChangeRequest

                module = ("customer_debit_note" if model is CustomerDebitNote
                          else "customer_credit_note")
                ChangeRequest.objects.create(
                    module=module, object_id=instance.id, object_label=instance.note_no,
                    action="edit", payload=rows[0],
                    note=(request.POST.get("request_note") or "").strip(),
                    requested_by=request.user,
                )
                messages.success(request, "Change request submitted for approval.")
                return redirect(redirect_name)
            with transaction.atomic():
                saved = 0
                for row in rows:
                    note = (get_object_or_404(model, id=row["id"])
                            if row.get("id") else model())
                    _apply_customer_note_row(note, row)
                    note.full_clean(exclude=["note_no"])
                    note.save()
                    saved += 1
            messages.success(
                request,
                "%s %s successfully." % (
                    kind if saved == 1 else "%d %ss" % (saved, kind),
                    "updated" if instance else "added"))
            return redirect(redirect_name)
        except ValidationError as e:
            messages.error(request, " ".join(e.messages) if hasattr(e, "messages") else str(e))
    return render(request, template,
                 _customer_note_form_context(request.user, model, instance, request_mode=request_mode))


def _customer_note_api(request, model):
    from_date = (request.GET.get("from_date") or "").strip()
    to_date = (request.GET.get("to_date") or "").strip()
    customer_id = (request.GET.get("customer") or "").strip()
    qs = scope_or_null(request.user,
                       model.objects.select_related("customer", "account", "sector")
                            .prefetch_related("attachments"),
                       "customer_groups", "customer__customer_group_id")
    qs = records_in_reach(request.user, qs)
    if from_date:
        qs = qs.filter(date__gte=date_from_query(from_date))
    if to_date:
        qs = qs.filter(date__lte=date_from_query(to_date))
    if customer_id.isdigit():
        qs = qs.filter(customer_id=customer_id)
    return JsonResponse([_customer_note_list_dict(n) for n in qs.order_by("-date", "-id")],
                        safe=False)


# --- Customer Debit Note ---
@login_required(login_url="login")
def customer_debit_note_list(request):
    return render(request, "customer_debit_note_list.html")


@login_required(login_url="login")
def create_customer_debit_note(request):
    return _save_customer_notes(request, CustomerDebitNote,
                                "Customer Debit Note", "customer_debit_note_form.html",
                                "customer_debit_note_list")


@login_required(login_url="login")
def edit_customer_debit_note(request, id, request_mode=False):
    return _save_customer_notes(request, CustomerDebitNote,
                                "Customer Debit Note", "customer_debit_note_form.html", "customer_debit_note_list",
                                instance=get_object_or_404(CustomerDebitNote, id=id), request_mode=request_mode)


@login_required(login_url="login")
@require_POST
def delete_customer_debit_note(request, id):
    get_object_or_404(CustomerDebitNote, id=id).delete()
    messages.success(request, "Customer Debit Note deleted successfully.")
    return redirect("customer_debit_note_list")


@login_required
def customer_debit_note_api_list(request):
    return _customer_note_api(request, CustomerDebitNote)


@login_required
def customer_debit_note_attachments(request, id):
    """List (GET) / upload (POST) / delete (DELETE ?attachment=<id>) proof
    filed against a Customer Debit Note. Image or PDF, several per note.
    Same pattern as broiler's bird_sale_receipt_attachments."""
    from user.access import user_can
    from sales.models import CustomerDebitNoteAttachment

    note = get_object_or_404(CustomerDebitNote, id=id)

    if request.method == "GET":
        return JsonResponse([{
            "id": a.id, "url": a.file.url, "name": a.file.name.rsplit("/", 1)[-1],
            "caption": a.caption,
            "uploaded_by": a.uploaded_by.username if a.uploaded_by_id else "",
            "uploaded_at": timezone.localtime(a.uploaded_at).strftime("%d-%b-%Y %H:%M"),
        } for a in note.attachments.select_related("uploaded_by")], safe=False)

    if request.method == "POST":
        if not user_can(request.user, "customer_debit_note_list", "add"):
            return JsonResponse({"error": "Not permitted."}, status=403)
        uploads = request.FILES.getlist("files")
        if not uploads:
            return JsonResponse({"error": "Choose at least one file."}, status=400)
        caption = (request.POST.get("caption") or "").strip()
        created = [CustomerDebitNoteAttachment.objects.create(
            note=note, file=upload, caption=caption, uploaded_by=request.user)
            for upload in uploads]
        return JsonResponse({"message": "%d file(s) uploaded." % len(created)}, status=201)

    if request.method == "DELETE":
        if not user_can(request.user, "customer_debit_note_list", "edit"):
            return JsonResponse({"error": "Not permitted."}, status=403)
        attachment_id = request.GET.get("attachment")
        attachment = get_object_or_404(note.attachments, id=attachment_id)
        attachment.file.delete(save=False)
        attachment.delete()
        return JsonResponse({"message": "Attachment deleted."})

    return JsonResponse({"error": "Unsupported method."}, status=405)


# --- Customer Credit Note ---
@login_required(login_url="login")
def customer_credit_note_list(request):
    return render(request, "customer_credit_note_list.html")


@login_required(login_url="login")
def create_customer_credit_note(request):
    return _save_customer_notes(request, CustomerCreditNote,
                                "Customer Credit Note", "customer_credit_note_form.html",
                                "customer_credit_note_list")


@login_required(login_url="login")
def edit_customer_credit_note(request, id, request_mode=False):
    return _save_customer_notes(request, CustomerCreditNote,
                                "Customer Credit Note", "customer_credit_note_form.html", "customer_credit_note_list",
                                instance=get_object_or_404(CustomerCreditNote, id=id), request_mode=request_mode)


@login_required(login_url="login")
@require_POST
def delete_customer_credit_note(request, id):
    get_object_or_404(CustomerCreditNote, id=id).delete()
    messages.success(request, "Customer Credit Note deleted successfully.")
    return redirect("customer_credit_note_list")


@login_required
def customer_credit_note_api_list(request):
    return _customer_note_api(request, CustomerCreditNote)


@login_required
def customer_credit_note_attachments(request, id):
    """List (GET) / upload (POST) / delete (DELETE ?attachment=<id>) proof
    filed against a Customer Credit Note. Image or PDF, several per note.
    Same pattern as broiler's bird_sale_receipt_attachments."""
    from user.access import user_can
    from sales.models import CustomerCreditNoteAttachment

    note = get_object_or_404(CustomerCreditNote, id=id)

    if request.method == "GET":
        return JsonResponse([{
            "id": a.id, "url": a.file.url, "name": a.file.name.rsplit("/", 1)[-1],
            "caption": a.caption,
            "uploaded_by": a.uploaded_by.username if a.uploaded_by_id else "",
            "uploaded_at": timezone.localtime(a.uploaded_at).strftime("%d-%b-%Y %H:%M"),
        } for a in note.attachments.select_related("uploaded_by")], safe=False)

    if request.method == "POST":
        if not user_can(request.user, "customer_credit_note_list", "add"):
            return JsonResponse({"error": "Not permitted."}, status=403)
        uploads = request.FILES.getlist("files")
        if not uploads:
            return JsonResponse({"error": "Choose at least one file."}, status=400)
        caption = (request.POST.get("caption") or "").strip()
        created = [CustomerCreditNoteAttachment.objects.create(
            note=note, file=upload, caption=caption, uploaded_by=request.user)
            for upload in uploads]
        return JsonResponse({"message": "%d file(s) uploaded." % len(created)}, status=201)

    if request.method == "DELETE":
        if not user_can(request.user, "customer_credit_note_list", "edit"):
            return JsonResponse({"error": "Not permitted."}, status=403)
        attachment_id = request.GET.get("attachment")
        attachment = get_object_or_404(note.attachments, id=attachment_id)
        attachment.file.delete(save=False)
        attachment.delete()
        return JsonResponse({"message": "Attachment deleted."})

    return JsonResponse({"error": "Unsupported method."}, status=405)


# --------------------------------------------------------------------------
# Change requests: this app's own entries into the ERP-wide registry (see
# hatchery/change_requests.py).
# --------------------------------------------------------------------------
from hatchery.change_requests import CHANGE_REQUEST_HANDLERS as _CR_HANDLERS  # noqa: E402

def _save_customer_debit_note(data, oid):
    note = get_object_or_404(CustomerDebitNote, id=oid) if oid else CustomerDebitNote()
    _apply_customer_note_row(note, data)
    note.full_clean(exclude=["note_no"])
    note.save()
    return note


def _save_customer_credit_note(data, oid):
    note = get_object_or_404(CustomerCreditNote, id=oid) if oid else CustomerCreditNote()
    _apply_customer_note_row(note, data)
    note.full_clean(exclude=["note_no"])
    note.save()
    return note


def _save_sales_invoice(data, oid):
    """What an approved Sales Invoice change request replays — same field
    application as edit_sales_invoice()'s own save, dict-in rather than
    request-in."""
    instance = get_object_or_404(SalesInvoice, id=oid) if oid else SalesInvoice()
    instance.transaction_type = data.get("transaction_type") or "Sales Invoice"
    instance.date = data.get("date") or timezone.localdate()
    instance.customer_id = data.get("customer") or None
    instance.billing_address = data.get("billing_address") or ""
    instance.shipping_address = data.get("shipping_address") or ""
    instance.gstin = data.get("gstin") or ""
    instance.reference_no = data.get("reference_no") or ""
    instance.reference_date = data.get("reference_date") or None
    instance.transportation = data.get("transportation") or ""
    instance.vehicle_no = data.get("vehicle_no") or ""
    instance.place_of_supply = data.get("place_of_supply") or ""
    instance.eway_bill_no = data.get("eway_bill_no") or ""
    instance.branch_id = data.get("branch") or None
    instance.organization_centre_id = data.get("organization_centre") or None
    instance.sales_person = data.get("sales_person") or ""
    instance.payment_terms = data.get("payment_terms") or ""
    instance.due_date = data.get("due_date") or None
    instance.remarks = data.get("remarks") or ""
    instance.terms_conditions_id = data.get("terms_conditions") or None
    instance.bank_account_id = data.get("bank_account") or None
    instance.print_bank_details = bool(data.get("print_bank_details"))
    instance.other_charges_amount = _si_num(data.get("other_charges_amount"))
    instance.round_off = _si_num(data.get("round_off"))
    if not instance.customer_id:
        raise ValidationError("Select a customer.")
    instance.full_clean(exclude=["invoice_no"])
    instance.save()
    _apply_invoice_items(instance, data.get("items") or [])
    if not instance.items.exists():
        raise ValidationError("Add at least one item.")
    return instance


_CR_HANDLERS.update({
    "sales_receipt": {
        "api": "/sales_receipt_api/",
        "label": "Sales Receipt", "tab": "sales_receipt_list", "model": SalesReceipt,
        "save": lambda data, oid: SalesReceiptAPI()._save(data, oid),
        "number": lambda obj: obj.receipt_no,
    },
    "sales_invoice": {
        "api": "",
        "label": "Sales Invoice", "tab": "sales_invoice_list", "model": SalesInvoice,
        "save": _save_sales_invoice,
        "number": lambda obj: obj.invoice_no,
    },
    # No per-id detail endpoint exists for these (only the list feed) — the
    # review screen falls back to showing the proposed values on their own.
    "customer_debit_note": {
        "api": "",
        "label": "Customer Debit Note", "tab": "customer_debit_note_list", "model": CustomerDebitNote,
        "save": _save_customer_debit_note,
        "number": lambda obj: obj.note_no,
    },
    "customer_credit_note": {
        "api": "",
        "label": "Customer Credit Note", "tab": "customer_credit_note_list", "model": CustomerCreditNote,
        "save": _save_customer_credit_note,
        "number": lambda obj: obj.note_no,
    },
})
