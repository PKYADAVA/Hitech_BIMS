"""Layer's door into the ledger.

Layer sales, returns and receipts post to the chart of accounts only when the
posting switch (``LayerPostingSettings``) is on and the document is dated on or
after its cutoff. The entries are the plain ones:

    Egg or spent-hen sale     Dr <customer ledger>        Cr <income>, Cr <tax>, Cr <freight>
    Egg sale return           Dr <returns account>        Cr Accounts Receivable
    Customer receipt          Dr <cash / bank account>    Cr <customer ledger>
    Flock expense             Dr <category's expense>     Cr <expense credit account>

With the separate cost switch (``post_costs``, its own cutoff), cost is expensed as it is used:

    Chick receipt             Dr <chick cost>             Cr <chosen account, else the supplier's ledger>
    Feed consumption          Dr <feed cost>              Cr <feed stock>
    Vaccination / medicine    Dr <medicine cost>          Cr <medicine stock>

Flock closure posts nothing: no cost is held anywhere for it to move.

All of these are automatic (``system_generated``) entries: they are in the ledgers and are not listed in the
Journal.

The receivable side is the customer's own ledger under Accounts Receivable (made
automatically when the customer is saved), so the chart's per-customer balances include
Layer sales. The income and returns accounts are chosen once in Layer settings, because
the chart's Sales and Sales Returns nodes are groups that cannot be posted to.

A posted document is corrected by reversing it (cancelling its voucher) and posting
a fresh one, never by editing a voucher - ``Layer`` workflow ``amend`` and ``cancel``
both go through ``reverse`` here. Reversal is not gated on the switch: a document
posted while it was on must still unpost if the switch is later turned off.
"""
from decimal import Decimal

from django.contrib.contenttypes.models import ContentType
from django.core.exceptions import ValidationError

from account.models import ChartOfAccount, CompanyProfile, Voucher
from account.services import journal
from layer.models import LayerPostingSettings


class PostingError(ValidationError):
    """A Layer document could not be posted to the ledger."""


def enabled(on_date):
    return LayerPostingSettings.get_solo().posts_on(on_date)


def _chosen(field, label):
    """The income / returns account an administrator chose in the posting settings."""
    account = getattr(LayerPostingSettings.get_solo(), field)
    if account is None:
        raise PostingError(f"No {label} account is chosen in Layer settings (Ledger posting), so this cannot "
                           "be posted. Choose one, or turn ledger posting off.")
    return account


def customer_ledger(customer, company=None):
    """The customer's own ledger under Accounts Receivable, made when the customer was saved."""
    company = company or CompanyProfile.get_solo()
    receivable = ChartOfAccount.objects.filter(company=company, system_role="ACCOUNTS_RECEIVABLE").first()
    if receivable is None:
        raise PostingError("Accounts Receivable is missing from the chart of accounts, so this cannot be posted.")
    ledger = ChartOfAccount.objects.filter(
        company=company, parent=receivable, source_content_type=ContentType.objects.get_for_model(type(customer)),
        source_object_id=customer.pk).first()
    if ledger is None:
        raise PostingError(f"{customer.name} has no ledger under Accounts Receivable. Open and save the "
                           "customer once so the ledger is created, then post again.")
    return ledger


def supplier_ledger(supplier, company=None):
    """The supplier's own ledger under Accounts Payable, made when the supplier was saved."""
    company = company or CompanyProfile.get_solo()
    payable = ChartOfAccount.objects.filter(company=company, system_role="ACCOUNTS_PAYABLE").first()
    ledger = None if payable is None else ChartOfAccount.objects.filter(
        company=company, parent=payable, source_content_type=ContentType.objects.get_for_model(type(supplier)),
        source_object_id=supplier.pk).first()
    if ledger is None:
        raise PostingError(f"{supplier.name} has no ledger under Accounts Payable. Open and save the supplier "
                           "once so the ledger is created, or choose the account chicks are credited to in "
                           "Layer settings (Ledger posting).")
    return ledger


def _cost_setting(field, label):
    account = getattr(LayerPostingSettings.get_solo(), field)
    if account is None:
        raise PostingError(f"No {label} account is chosen in Layer settings (Ledger posting), so this cannot "
                           "be posted. Choose one, or turn cost posting off.")
    return account


def _post_cost(doc, user, amount, debit, credit, what, who):
    if debit.pk == credit.pk:
        raise PostingError(f"The cost account and the account credited for {what} are the same "
                           f"({debit.code}), so the entry would cancel itself. Change one in Layer settings.")
    rows = [{"account": debit.id, "debit": amount, "credit": 0, "narration": f"{what.capitalize()} - {who}"},
            {"account": credit.id, "debit": 0, "credit": amount, "narration": who}]
    voucher = journal.create_voucher(
        CompanyProfile.get_solo(), doc.date, rows, user=user, voucher_type="Journal", manual=False,
        system_generated=True, reference=str(doc), narration=doc.narration or f"{what.capitalize()} - {who}",
        post=True)
    return _link(voucher, doc)


def post_chick_cost(doc, user):
    """A chick receipt's amount: Dr chick cost, Cr the chosen account or the supplier's ledger."""
    cfg = LayerPostingSettings.get_solo()
    amount = Decimal(str(doc.amount or 0))
    if amount <= 0 or not cfg.posts_costs_on(doc.date):
        return None
    debit = _cost_setting("chick_cost_account", "chick cost")
    credit = cfg.chick_credit_account or supplier_ledger(doc.supplier)
    return _post_cost(doc, user, amount, debit, credit, "chicks", f"{doc.flock.name} - {doc}")


def post_stock_cost(doc, user):
    """Feed or medicine used: the value the document issued from stock, Dr cost, Cr stock."""
    if not LayerPostingSettings.get_solo().posts_costs_on(doc.date):
        return None
    from layer.services.costing import net_stock_amount

    amount = Decimal(net_stock_amount(doc) or 0).quantize(Decimal("0.01"))
    if amount <= 0:
        return None
    kind, words = (("medicine", "vaccine and medicine") if doc.ACCOUNT_FIELD == "medicine_account"
                   else ("feed", "feed"))
    debit = _cost_setting(f"{kind}_cost_account", f"{words} cost")
    credit = _cost_setting(f"{kind}_stock_account", f"{words} stock")
    return _post_cost(doc, user, amount, debit, credit, words, f"{doc.flock.name} - {doc}")


def vouchers_for(doc):
    ct = ContentType.objects.get_for_model(type(doc))
    return Voucher.objects.filter(source_content_type=ct, source_object_id=doc.pk)


def _link(voucher, doc):
    voucher.source_content_type = ContentType.objects.get_for_model(type(doc))
    voucher.source_object_id = doc.pk
    voucher.save(update_fields=["source_content_type", "source_object_id"])
    return voucher


def reverse(doc, user=None, reason="Source document changed"):
    """Cancel every live voucher this document posted. Safe when it posted none.
    A voucher in a locked year cannot be cancelled and that raises."""
    cancelled = 0
    for voucher in vouchers_for(doc).filter(status="Posted"):
        journal.cancel_voucher(voucher, user=user, reason=reason)
        cancelled += 1
    return cancelled


def post_sale(doc, customer, user, what, role, net, tax=0, freight=0, returning=False):
    """Raise (or, for a return, reduce) what the customer owes.

    ``net`` is the income before tax, ``tax`` the output tax charged on it and ``freight``
    freight billed on top; the customer's ledger takes the three together. Tax and
    freight each go to their own account, chosen in the posting settings, and are refused
    (with nothing posted) when there is some but no account is chosen. Returns the voucher,
    or None when posting is off, the date is before the cutoff, or the total is nil.
    """
    net, tax, freight = (Decimal(str(x or 0)) for x in (net, tax, freight))
    total = net + tax + freight
    if total <= 0 or not enabled(doc.date):
        return None
    company = CompanyProfile.get_solo()
    receivable = customer_ledger(customer, company)
    income = _chosen(role, {"egg_sales_account": "egg sales", "bird_sales_account": "spent-hen sales",
                            "returns_account": "egg returns"}[role])
    number = str(doc)
    who = f"{customer.name} - {number}"
    parts = []                                                  # (account, amount, narration)
    if net:
        parts.append((income, net, f"{what} - {who}"))
    if tax:
        parts.append((_chosen("tax_account", "output tax (GST)"), tax, f"Tax on {what} - {who}"))
    if freight:
        parts.append((_chosen("freight_account", "freight income"), freight, f"Freight - {who}"))
    if returning:
        rows = [{"account": a.id, "debit": amt, "credit": 0, "narration": n} for a, amt, n in parts]
        rows.append({"account": receivable.id, "debit": 0, "credit": total, "narration": who})
    else:
        rows = [{"account": receivable.id, "debit": total, "credit": 0, "narration": who}]
        rows += [{"account": a.id, "debit": 0, "credit": amt, "narration": n} for a, amt, n in parts]
    voucher = journal.create_voucher(
        company, doc.date, rows, user=user, voucher_type="Journal", manual=False, system_generated=True,
        reference=number, narration=doc.narration or f"{what} - {who}", post=True)
    return _link(voucher, doc)


def post_receipt(doc, user):
    """Money in from a customer: Dr the cash or bank account, Cr Accounts Receivable."""
    amount = Decimal(str(doc.amount or 0))
    if amount <= 0 or not enabled(doc.date):
        return None
    company = CompanyProfile.get_solo()
    receivable = customer_ledger(doc.customer, company)
    who = f"{doc.customer.name} - {doc}"
    rows = [{"account": doc.account_id, "debit": amount, "credit": 0, "narration": doc.reference or who},
            {"account": receivable.id, "debit": 0, "credit": amount, "narration": who}]
    voucher = journal.create_voucher(
        company, doc.date, rows, user=user, voucher_type="Receipt", manual=False, system_generated=True,
        reference=str(doc), narration=doc.narration or who, post=True)
    return _link(voucher, doc)


def post_expense(doc, user):
    """A flock expense: Dr the category's expense account, Cr the credit account chosen in
    settings (the cash, bank or payable it is owed from). Skipped while posting is off or
    the date is before the cutoff; refused, with nothing posted, when an account is missing."""
    amount = Decimal(str(doc.amount or 0))
    if amount <= 0 or not enabled(doc.date):
        return None
    expense = doc.category.ledger_account
    if expense is None:
        raise PostingError(f"The expense category {doc.category.name} has no expense account, so this cannot be "
                           "posted. Choose one under Layer > Master > Expense Category, or turn ledger posting off.")
    credit = _chosen("expense_credit_account", "flock expense credit (cash, bank or payable)")
    company = CompanyProfile.get_solo()
    who = f"{doc.flock.name} - {doc}"
    rows = [{"account": expense.id, "debit": amount, "credit": 0, "narration": f"{doc.category.name} - {who}"},
            {"account": credit.id, "debit": 0, "credit": amount, "narration": doc.payee or who}]
    voucher = journal.create_voucher(
        company, doc.date, rows, user=user, voucher_type="Journal", manual=False, system_generated=True,
        reference=str(doc), narration=doc.narration or f"{doc.category.name} - {who}", post=True)
    return _link(voucher, doc)
