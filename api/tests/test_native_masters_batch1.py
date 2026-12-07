"""Bird Category, Feed Phase Master (+ phases) and Salary Component on the phone API.

These three were web pages the phone opened in a browser; they are native screens now, so the API must
keep the web's rules: a new bird category goes last, a feed program's phases may not overlap and only
one may be open-ended (and it must be last), and a salary component a structure uses cannot be deleted.
"""
import datetime

from django.contrib.auth import get_user_model
from django.test import TestCase

from api.permissions import MODEL_TABS
from broiler.models import BirdCategory, FeedPhaseLine, FeedPhaseMaster
from hr.models import Employee, EmployeeSalaryStructure, SalaryComponent
from inventory.models import Item


def unwrap(resp):
    body = resp.json()
    return body.get("data", body) if isinstance(body, dict) else body


class Base(TestCase):
    def setUp(self):
        self.admin = get_user_model().objects.create_superuser("batch1", "b@x.com", "Str0ngPass!")
        self.client.force_login(self.admin)

    def post(self, path, body):
        return self.client.post(f"/api/v1/{path}/", body, content_type="application/json")

    def patch(self, path, pk, body):
        return self.client.patch(f"/api/v1/{path}/{pk}/", body, content_type="application/json")

    def delete(self, path, pk):
        return self.client.delete(f"/api/v1/{path}/{pk}/")


class TabMappingTests(TestCase):
    def test_the_models_answer_to_their_web_tabs(self):
        self.assertEqual(MODEL_TABS["broiler.BirdCategory"], "bird_category")
        self.assertEqual(MODEL_TABS["broiler.FeedPhaseMaster"], "feed_phase_master_list")
        self.assertEqual(MODEL_TABS["broiler.FeedPhaseLine"], "feed_phase_master_list")
        self.assertEqual(MODEL_TABS["hr.SalaryComponent"], "salary_component")


class BirdCategoryTests(Base):
    def test_a_new_category_goes_after_the_last_one(self):
        first = self.post("broiler/bird-categories", {"name": "Test Cat A"})
        second = self.post("broiler/bird-categories", {"name": "Test Cat B"})
        self.assertEqual(first.status_code, 201, first.content)
        self.assertEqual(second.status_code, 201, second.content)
        self.assertEqual(BirdCategory.objects.get(name="Test Cat A").sort_order + 1,
                         BirdCategory.objects.get(name="Test Cat B").sort_order)

    def test_a_blank_name_is_refused(self):
        self.assertEqual(self.post("broiler/bird-categories", {"name": "  "}).status_code, 400)

    def test_it_can_be_made_inactive_and_listed(self):
        row = unwrap(self.post("broiler/bird-categories", {"name": "Cockerel"}))
        self.assertEqual(self.patch("broiler/bird-categories", row["id"], {"is_active": False}).status_code, 200)
        self.assertFalse(BirdCategory.objects.get(pk=row["id"]).is_active)
        listed = unwrap(self.client.get("/api/v1/broiler/bird-categories/"))
        names = [r["name"] for r in (listed["results"] if isinstance(listed, dict) else listed)]
        self.assertIn("Cockerel", names)


class FeedPhaseTests(Base):
    def setUp(self):
        super().setUp()
        self.master = FeedPhaseMaster.objects.create(program="Starter-Finisher")
        # Only the feed item's identity matters here; its own fields are not what is under test.
        self.item = self.make_item("Pre-Starter")

    @staticmethod
    def make_item(description):
        from account.models import ChartOfAccount
        from inventory.models import ItemCategory

        category = ItemCategory.objects.create(code=f"C-{description[:4]}", name=f"Cat {description}")
        account = ChartOfAccount.objects.create(code=f"A-{description[:4]}", description=f"Acct {description}")
        return Item.objects.create(
            description=description, category=category, valuation_method="Average",
            standard_cost_per_unit=0, usage="Purchase", source="Purchased", type="Stock",
            item_account=account)

    def line(self, from_age, to_age, **extra):
        return self.post("broiler/feed-phase-lines", {
            "master": self.master.id, "feed_item": self.item.id, "from_age": from_age, "to_age": to_age, **extra})

    def test_dates_must_run_forwards(self):
        resp = self.post("broiler/feed-phase-masters", {
            "program": "Backwards", "effective_from": "2026-12-31", "effective_to": "2026-01-01"})
        self.assertEqual(resp.status_code, 400)
        self.assertIn("effective_to", resp.json()["error"]["fields"])

    def test_phases_are_numbered_after_the_ones_already_there(self):
        self.assertEqual(self.line(0, 7).status_code, 201)
        self.assertEqual(self.line(8, 14).status_code, 201)
        self.assertEqual(list(self.master.lines.order_by("from_age").values_list("seq_no", flat=True)), [1, 2])

    def test_overlapping_ages_are_refused(self):
        self.line(0, 7)
        resp = self.line(5, 10)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("overlap", str(resp.json()).lower())
        self.assertEqual(self.master.lines.count(), 1)

    def test_a_phase_must_end_after_it_starts(self):
        self.assertEqual(self.line(10, 5).status_code, 400)

    def test_zero_or_blank_to_age_means_and_above(self):
        self.assertEqual(self.line(0, 0).status_code, 201)
        self.assertIsNone(FeedPhaseLine.objects.get(master=self.master).to_age)

    def test_only_one_open_ended_phase_and_it_must_be_last(self):
        self.line(0, 7)
        self.assertEqual(self.line(15, None).status_code, 201)
        self.assertEqual(self.line(30, None).status_code, 400)       # a second "& above"
        self.assertEqual(self.line(8, 14).status_code, 201)          # fits before the open one
        self.assertEqual(self.line(20, 25).status_code, 400)         # would sit after the open one

    def test_editing_a_phase_is_checked_against_the_others_not_itself(self):
        self.line(0, 7)
        second = unwrap(self.line(8, 14))
        self.assertEqual(self.patch("broiler/feed-phase-lines", second["id"], {"to_age": 20}).status_code, 200)
        self.assertEqual(self.patch("broiler/feed-phase-lines", second["id"], {"from_age": 3}).status_code, 400)

    def test_a_phase_needs_a_feed_item(self):
        resp = self.post("broiler/feed-phase-lines", {"master": self.master.id, "from_age": 0, "to_age": 7})
        self.assertEqual(resp.status_code, 400)

    def test_phases_are_listed_for_their_program_only(self):
        other = FeedPhaseMaster.objects.create(program="Other")
        self.line(0, 7)
        self.post("broiler/feed-phase-lines", {"master": other.id, "feed_item": self.item.id, "from_age": 0, "to_age": 9})
        listed = unwrap(self.client.get(f"/api/v1/broiler/feed-phase-lines/?master={self.master.id}"))
        rows = listed["results"] if isinstance(listed, dict) else listed
        self.assertEqual([r["to_age"] for r in rows], [7])


class SalaryComponentTests(Base):
    def test_the_code_is_generated(self):
        resp = self.post("hr/salary-components", {"name": "Basic", "component_type": "Earning", "calculation": "Fixed"})
        self.assertEqual(resp.status_code, 201, resp.content)
        self.assertTrue(SalaryComponent.objects.get(name="Basic").code)

    def test_a_name_cannot_be_used_twice(self):
        self.post("hr/salary-components", {"name": "HRA", "component_type": "Earning", "calculation": "Fixed"})
        again = self.post("hr/salary-components", {"name": "HRA", "component_type": "Earning", "calculation": "Fixed"})
        self.assertEqual(again.status_code, 400)

    def test_an_unused_component_deletes(self):
        row = unwrap(self.post("hr/salary-components", {"name": "Bonus", "component_type": "Earning", "calculation": "Fixed"}))
        self.assertIn(self.delete("hr/salary-components", row["id"]).status_code, (200, 204))
        self.assertFalse(SalaryComponent.objects.filter(pk=row["id"]).exists())

    def test_one_a_salary_structure_uses_is_refused_in_words(self):
        comp = SalaryComponent.objects.create(name="Conveyance")
        emp = Employee.objects.create(full_name="Suresh Kumar", salary=45000)
        EmployeeSalaryStructure.objects.create(employee=emp, component=comp, amount=100,
                                               effective_from=datetime.date(2026, 4, 1))
        resp = self.delete("hr/salary-components", comp.id)
        self.assertEqual(resp.status_code, 400, resp.content)
        self.assertIn("deactivate it instead", str(resp.json()))
        self.assertTrue(SalaryComponent.objects.filter(pk=comp.pk).exists())
