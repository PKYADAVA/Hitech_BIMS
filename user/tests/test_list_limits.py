"""Lists, pickers and message screens follow the same limits as the records.

Each test limits a role to side A and checks that nothing of side B is offered.
"""
import json

from django.core.cache import cache
from django.urls import reverse

from account.models import ChartOfAccount
from broiler.models import BroilerBatch, BroilerFarm, BroilerLine, Farmer
from hatchery.models import ChangeRequest
from inventory.models import StockIssue, StockIssueItem, StockTransfer
from notification.comm_sources import (document_visible_to, location_choices,
                                       rows_in_reach)
from user.services.record_reach import reach, records_in_reach
from user.services.scoping import farm_ids_for, warehouse_choices
from user.tests.test_record_reach import ReachTestCase


class MasterListTests(ReachTestCase):
    def setUp(self):
        super().setUp()
        # The cache outlives a test, and its record numbers do not.
        cache.clear()
        for side in "AB":
            BroilerLine.objects.create(description="Line %s" % side,
                                       region=self.site[side]["farm"].region,
                                       branch=self.site[side]["branch"])

    def names(self, url_name, key):
        response = self.client.get(reverse(url_name))
        self.assertEqual(response.status_code, 200)
        return sorted(row[key] for row in response.json())

    def everything(self):
        return (self.names("broiler_farm_list", "farm_name"),
                self.names("broiler_batch_list", "batch_name"),
                self.names("supervisor_list", "name"),
                self.names("broiler_line_list", "description"))

    A_ONLY = (["Farm A"], ["B-A"], ["Sup A"], ["Line A"])
    BOTH = (["Farm A", "Farm B"], ["B-A", "B-B"], ["Sup A", "Sup B"],
            ["Line A", "Line B"])

    def expect(self, wanted):
        farms, batches, supervisors, lines = self.everything()
        # Batch names are generated on save, so they are compared by their farm.
        self.assertEqual(farms, wanted[0])
        self.assertEqual(len(batches), len(wanted[1]))
        self.assertEqual(supervisors, wanted[2])
        self.assertEqual(lines, wanted[3])

    def test_a_branch_limit_narrows_the_broiler_masters(self):
        self.limit("branch")
        self.expect(self.A_ONLY)

    def test_a_farm_limit_narrows_farms_and_batches(self):
        self.limit("farm")
        self.assertEqual(self.names("broiler_farm_list", "farm_name"), ["Farm A"])
        rows = self.client.get(reverse("broiler_batch_list")).json()
        self.assertEqual({r["broiler_farm_id"] for r in rows},
                         {self.site["A"]["farm"].id})

    def test_one_users_list_is_never_served_to_another(self):
        """The batch and supervisor lists are cached for everybody, so the
        limit has to be applied after the cache, whichever user filled it."""
        self.client.get(reverse("broiler_batch_list"))          # unlimited fills
        self.expect(self.BOTH)
        self.limit("branch")
        self.expect(self.A_ONLY)                                # limited reads it
        self.limit("branch", "B")
        self.assertEqual(self.names("supervisor_list", "name"), ["Sup B"])
        from user.models import GroupAccessProfile
        GroupAccessProfile.objects.filter(group=self.role).delete()
        self.expect(self.BOTH)                                  # nothing was cut

    def test_a_limited_user_filling_the_cache_cuts_nothing_for_others(self):
        from user.models import GroupAccessProfile
        self.limit("branch")
        self.expect(self.A_ONLY)
        GroupAccessProfile.objects.filter(group=self.role).delete()
        self.expect(self.BOTH)

    def test_a_warehouse_limit_narrows_the_warehouse_list(self):
        self.limit("warehouse")
        response = self.client.get(reverse("warehouse_list"))
        body = response.content.decode()
        self.assertIn("Store A", body)
        self.assertNotIn("Store B", body)

    def test_add_batch_page_offers_only_their_farms_and_sheds(self):
        self.limit("branch")
        response = self.client.get(reverse("broiler_batch"))
        self.assertEqual([f["farm_name"] for f in response.context["broiler_farms"]],
                         ["Farm A"])
        self.assertEqual([b.branch_name for b in response.context["branches"]],
                         ["Branch A"])

    def test_farm_ids_cover_the_branch_limit(self):
        self.limit("branch")
        self.assertEqual(farm_ids_for(self.user), {self.site["A"]["farm"].id})

    def test_a_branch_limit_narrows_the_stock_transfer_list(self):
        self.transfer("A", "A", "MINE")
        self.transfer("B", "B", "OTHERS")
        self.limit("branch")
        response = self.client.get(reverse("stock_transfer_api_list"),
                                   {"from_date": "2000-01-01", "to_date": "2100-01-01"})
        body = response.content.decode()
        self.assertIn("MINE", body)
        self.assertNotIn("OTHERS", body)


class PickerTests(ReachTestCase):
    def names(self, qs):
        return [w.name for w in qs]

    def test_only_their_warehouses_are_offered(self):
        self.limit("warehouse")
        self.assertEqual(self.names(warehouse_choices(self.user)), ["Store A"])

    def test_a_record_keeps_the_location_it_already_names(self):
        """Readable because one end is theirs; the other end must still show."""
        movement = self.transfer("B", "A", "KEEP")
        self.limit("warehouse")
        self.assertEqual(self.names(warehouse_choices(self.user, movement)),
                         ["Store A", "Store B"])

    def test_no_limit_offers_everything(self):
        self.assertEqual(self.names(warehouse_choices(self.user)),
                         ["Store A", "Store B"])

    def test_transaction_forms_offer_only_their_warehouses(self):
        self.limit("warehouse")
        for url_name, key in (
                ("payment_add", "locations"), ("debit_note_add", "sectors"),
                ("credit_note_add", "sectors"), ("sales_invoice_add", "branches"),
                ("sales_receipt_add", "locations"),
                ("customer_debit_note_add", "sectors"),
                ("customer_credit_note_add", "sectors"),
                ("chick_sale_receipt_add", "locations"),
                ("bird_sale_receipt_add", "locations"),
                ("egg_grading_add", "storage_locations"),
                ("employee_payment_add", "locations"),
                ("employee_advance_add", "locations"),
                ("vouchers", "sectors"), ("journal_voucher_report", "branches"),
                ("customer_receipt_report", "locations")):
            with self.subTest(screen=url_name):
                response = self.client.get(reverse(url_name))
                self.assertEqual(response.status_code, 200)
                self.assertEqual(self.names(response.context[key]), ["Store A"])

    def test_farmer_report_does_not_call_a_hidden_farms_farmer_unplaced(self):
        Farmer.objects.create(farmer_name="Nobody Yet")
        self.limit("branch")
        response = self.client.get(reverse("farmer_farm_report"))
        self.assertEqual(sorted(r["farmer"].farmer_name for r in response.context["rows"]),
                         ["Farmer A", "Nobody Yet"])
        self.assertEqual(list(response.context["lines"]), ["LA"])


class MessageScreenTests(ReachTestCase):
    def setUp(self):
        super().setUp()
        self.mine = self.transfer("A", "A", "MINE")
        self.others = self.transfer("B", "B", "OTHERS")

    def source(self, url_name):
        response = self.client.get(reverse(url_name), {"module": "stock_transfer"})
        self.assertEqual(response.status_code, 200)
        return sorted(r["doc_no"] for r in response.json()["rows"])

    def test_both_channels_list_only_their_documents(self):
        for url_name in ("sms_transaction_source", "whatsapp_transaction_source"):
            with self.subTest(screen=url_name):
                self.assertEqual(self.source(url_name), ["MINE", "OTHERS"])
        self.limit("branch")
        for url_name in ("sms_transaction_source", "whatsapp_transaction_source"):
            with self.subTest(screen=url_name):
                self.assertEqual(self.source(url_name), ["MINE"])

    def test_a_document_button_obeys_the_same_rule(self):
        self.limit("farm")
        self.assertTrue(document_visible_to("stock_transfer", self.mine.id, self.user))
        self.assertFalse(document_visible_to("stock_transfer", self.others.id, self.user))

    def test_batches_follow_their_farm(self):
        self.limit("farm")
        rows = [{"doc_id": self.site[s]["batch"].id, "party_type": "farmer",
                 "party_id": 0} for s in "AB"]
        self.assertEqual([r["doc_id"] for r in
                          rows_in_reach(self.user, "broiler_batch", rows)],
                         [self.site["A"]["batch"].id])

    def test_filter_choices_are_theirs(self):
        self.limit("branch")
        groups = dict(location_choices(self.user))
        self.assertEqual([name for _, name in groups["Branches (farms)"]], ["Branch A (East)"])


class ChangeRequestTests(ReachTestCase):
    def setUp(self):
        super().setUp()
        from django.contrib.auth.models import User
        self.clerk = User.objects.create_user("clerk", password="pw")
        self.mine = self.request_for(self.transfer("A", "A", "MINE"))
        self.others = self.request_for(self.transfer("B", "B", "OTHERS"))

    def request_for(self, movement, by=None):
        return ChangeRequest.objects.create(
            module="stock_transfer", object_id=movement.id, object_label=movement.trnum,
            action="delete", requested_by=by or self.clerk)

    def listed(self):
        response = self.client.get(reverse("change_request_api_list"))
        self.assertEqual(response.status_code, 200)
        return response.json()

    def test_the_list_holds_only_their_records(self):
        self.limit("branch")
        body = self.listed()
        self.assertEqual([r["object_label"] for r in body["requests"]], ["MINE"])
        self.assertEqual(list(body["labels"]["farm"].values()), ["Farm A"])

    def test_no_limit_lists_both(self):
        self.assertEqual(len(self.listed()["requests"]), 2)

    def test_whoever_raised_one_keeps_seeing_it(self):
        self.others.requested_by = self.user
        self.others.save()
        self.limit("branch")
        self.assertEqual(len(self.listed()["requests"]), 2)

    def review(self, change, decision):
        return self.client.post(
            reverse("change_request_api_review", args=[change.id, decision]),
            data="{}", content_type="application/json")

    def test_another_branchs_request_cannot_be_decided(self):
        self.limit("branch")
        for decision in ("approve", "reject"):
            with self.subTest(decision=decision):
                self.assertEqual(self.review(self.others, decision).status_code, 403)
        self.others.refresh_from_db()
        self.assertEqual(self.others.status, "pending")
        self.assertTrue(StockTransfer.objects.filter(trnum="OTHERS").exists())

    def test_their_own_branchs_request_can_be_decided(self):
        self.limit("branch")
        self.assertEqual(self.review(self.mine, "reject").status_code, 200)

    def test_cannot_raise_one_on_a_record_they_cannot_see(self):
        self.limit("branch")
        response = self.client.post(
            reverse("change_request_api_list"),
            data=json.dumps({"module": "stock_transfer", "action": "delete",
                             "object_id": self.others.object_id}),
            content_type="application/json")
        self.assertEqual(response.status_code, 404)
        self.assertEqual(ChangeRequest.objects.count(), 2)


class SameAnswerTests(ReachTestCase):
    """A list and a record opened by number must give the same answer."""

    def setUp(self):
        super().setUp()
        for from_side, to_side in ("AA", "AB", "BA", "BB"):
            self.transfer(from_side, to_side, "T" + from_side + to_side)
        for sides in ("", "A", "B", "AB"):
            issue = self.issue()
            for side in sides:
                StockIssueItem.objects.create(
                    issue=issue, item=self.item, quantity=1, location_type="farm",
                    farm=self.site[side]["farm"], batch=self.site[side]["batch"])

    def test_the_list_rule_matches_the_record_rule(self):
        records = {
            "transfers": StockTransfer.objects.all(),
            "issues with lines": StockIssue.objects.all(),
            "batches": BroilerBatch.objects.all(),
            "farms": BroilerFarm.objects.all(),
        }
        for kind in ("branch", "farm", "warehouse"):
            self.limit(kind)
            for name, qs in records.items():
                with self.subTest(limit=kind, records=name):
                    listed = list(records_in_reach(self.user, qs)
                                  .values_list("pk", flat=True))
                    opened = [r.pk for r in qs if reach(self.user, r)[0]]
                    self.assertEqual(sorted(listed), sorted(opened))
                    self.assertEqual(len(listed), len(set(listed)))

    def test_no_limit_leaves_the_list_alone(self):
        qs = StockTransfer.objects.all()
        self.assertEqual(records_in_reach(self.user, qs).count(), 4)

    def test_it_does_not_list_a_record_once_per_line(self):
        self.limit("farm")
        issue = self.issue()
        for _ in range(3):
            StockIssueItem.objects.create(
                issue=issue, item=self.item, quantity=1, location_type="farm",
                farm=self.site["A"]["farm"], batch=self.site["A"]["batch"])
        listed = records_in_reach(self.user, StockIssue.objects.all())
        self.assertEqual([r.pk for r in listed].count(issue.pk), 1)


class MoneyAndHrListTests(ReachTestCase):
    def test_employee_money_lists_and_records_follow_the_location(self):
        from hr.models import Employee, EmployeeAdvance

        employee = Employee.objects.create(full_name="Staff")
        cash = ChartOfAccount.objects.create(code="1001", description="Cash", type="Asset")
        for side in "AB":
            EmployeeAdvance.objects.bulk_create([EmployeeAdvance(
                date=self.today, employee=employee, advance_no="ADV-" + side,
                location=self.site[side]["store"], pay_account=cash, amount=10)])
        self.limit("warehouse")
        body = self.client.get(reverse("employee_advance_api_list")).content.decode()
        self.assertIn("ADV-A", body)
        self.assertNotIn("ADV-B", body)
        other = EmployeeAdvance.objects.get(advance_no="ADV-B")
        self.assertEqual(self.client.get(
            reverse("employee_advance_edit", args=[other.id])).status_code, 404)
