"""Approval Steps, Stock and Egg Accounts and Ledger Posting say plainly what is set, what is needed and who can
act. These are words about the settings, never rules: nothing here changes what is saved or posted."""
from django.contrib.auth.models import Group

from layer.models import (DAILY_RECORD, LayerPostingSettings, LayerStockSettings, LayerWorkflowConfig,
                          LayerWorkflowPermission)
from layer.services import setup_check
from layer.tests.test_access_page import Base
from user.models import GroupAccessProfile


class StepsTests(Base):
    def steps(self):
        reply = self.page("?tab=steps")
        self.assertEqual(reply.status_code, 200)
        return reply

    def row(self, reply, code=DAILY_RECORD):
        return next(c for c in reply.context["configs"] if c["code"] == code)

    def test_the_steps_are_a_table_with_headings(self):
        reply = self.steps()
        for heading in ("Document", "Verification", "Approval", "Different person", "Who takes the steps"):
            self.assertContains(reply, f">{heading}</th>")

    def test_each_step_names_the_groups_that_can_take_it(self):
        LayerWorkflowConfig.objects.update_or_create(doc_type=DAILY_RECORD,
                                                     defaults={"require_verify": True, "require_approve": True})
        other = Group.objects.create(name="Supervisors")
        LayerWorkflowPermission.objects.create(group=self.group, doc_type=DAILY_RECORD, can_verify=True)
        LayerWorkflowPermission.objects.create(group=other, doc_type=DAILY_RECORD, can_verify=True, can_approve=True)
        takers = self.row(self.steps())["takers"]
        self.assertEqual(takers["verify"], ["Shed staff", "Supervisors"])
        self.assertEqual(takers["approve"], ["Supervisors"])
        self.assertContains(self.steps(), "Supervisors")

    def test_a_required_step_nobody_can_take_is_flagged(self):
        LayerWorkflowConfig.objects.update_or_create(doc_type=DAILY_RECORD, defaults={"require_approve": True})
        self.assertContains(self.steps(), "no group yet")

    def test_a_document_with_no_required_step_says_so(self):
        LayerWorkflowConfig.objects.update_or_create(doc_type=DAILY_RECORD,
                                                     defaults={"require_verify": False, "require_approve": False})
        self.assertContains(self.steps(), "No check needed before posting")

    def test_administrator_groups_are_not_listed_group_by_group(self):
        boss = Group.objects.create(name="Bosses")
        GroupAccessProfile.objects.create(group=boss, access_type="admin")
        LayerWorkflowPermission.objects.create(group=boss, doc_type=DAILY_RECORD, can_verify=True)
        self.assertEqual(self.row(self.steps())["takers"]["verify"], [])


class StockAccountTests(Base):
    def accounts(self):
        reply = self.page("?tab=accounts")
        self.assertEqual(reply.status_code, 200)
        return reply

    def test_nothing_chosen_lists_what_is_still_needed(self):
        LayerStockSettings.objects.all().delete()
        reply = self.accounts()
        self.assertFalse(reply.context["setup"]["ready"])
        self.assertEqual(len(reply.context["setup"]["missing"]), 4)
        self.assertContains(reply, "Still to set before feed, health and egg entries can be posted")
        self.assertEqual(reply.context["marks"]["feed_account"]["tone"], "danger")

    def test_the_packing_account_is_only_sometimes_needed(self):
        marks = setup_check.stock_marks(LayerStockSettings.get_solo())
        self.assertEqual(marks["packing_account"]["tone"], "secondary")
        self.assertIn("only when packing uses material", marks["packing_account"]["text"])

    def test_a_chosen_account_is_marked_set_and_the_strip_turns_green_when_all_four_are(self):
        class Chosen:
            feed_account_id = medicine_account_id = ungraded_egg_item_id = egg_account_id = 1
            packing_account_id = None

        marks = setup_check.stock_marks(Chosen)
        self.assertTrue(all(marks[k]["tone"] == "success" for k in
                            ("feed_account", "medicine_account", "ungraded_egg_item", "egg_account")))
        self.assertEqual(setup_check.stock_summary(marks), {"missing": [], "ready": True})

    def test_marking_saves_nothing(self):
        LayerStockSettings.get_solo()                      # the one row exists from the first look
        before = (LayerStockSettings.objects.count(), LayerStockSettings.get_solo().updated_at)
        self.accounts()
        self.assertEqual((LayerStockSettings.objects.count(), LayerStockSettings.get_solo().updated_at), before)


class PostingTests(Base):
    def posting(self):
        reply = self.page("?tab=posting")
        self.assertEqual(reply.status_code, 200)
        return reply

    def test_both_switches_off_by_default_are_shown_as_off(self):
        LayerPostingSettings.objects.all().delete()
        reply = self.posting()
        self.assertContains(reply, "Sales and receipts posting: OFF")
        self.assertContains(reply, "Chick, feed and medicine cost posting: OFF")
        self.assertContains(reply, "Nothing is posted to the ledger")
        self.assertNotContains(reply, "Posting: ON")

    def test_a_missing_account_is_not_a_fault_while_the_switch_is_off(self):
        marks = self.posting().context["marks"]
        self.assertIsNone(marks["egg_sales_account"])                       # no mark at all: the OFF banner says it
        self.assertIsNone(marks["feed_cost_account"])
        self.assertEqual(marks["tax_account"]["tone"], "secondary")         # sometimes needed, whichever the switch

    def test_with_sales_posting_on_the_missing_accounts_are_called_needed(self):
        cfg = LayerPostingSettings.get_solo()
        cfg.enabled = True
        cfg.save()
        reply = self.posting()
        self.assertContains(reply, "Sales and receipts posting: ON")
        self.assertContains(reply, "Chick, feed and medicine cost posting: OFF")
        marks = reply.context["marks"]
        self.assertEqual(marks["egg_sales_account"]["tone"], "danger")
        self.assertEqual(marks["tax_account"]["tone"], "secondary")          # only some sales charge tax
        self.assertIsNone(marks["feed_cost_account"])                        # cost posting is its own switch
        self.assertEqual(len(reply.context["state"]["sales"]["missing"]), 4)
        self.assertEqual(reply.context["state"]["costs"]["missing"], [])

    def test_with_cost_posting_on_the_cost_accounts_are_needed_but_the_chick_credit_may_stay_blank(self):
        cfg = LayerPostingSettings.get_solo()
        cfg.post_costs = True
        cfg.save()
        marks = self.posting().context["marks"]
        self.assertEqual(marks["chick_cost_account"]["tone"], "danger")
        self.assertEqual(marks["medicine_stock_account"]["tone"], "danger")
        self.assertEqual(marks["chick_credit_account"]["tone"], "secondary")
        self.assertIn("supplier's own ledger", marks["chick_credit_account"]["text"])

    def test_the_accountant_warning_is_kept(self):
        self.assertContains(self.posting(), "Ask your")
        self.assertContains(self.posting(), "accountant before turning this on")

    def test_viewing_changes_neither_switch(self):
        self.posting()
        cfg = LayerPostingSettings.get_solo()
        self.assertEqual((cfg.enabled, cfg.post_costs), (False, False))
