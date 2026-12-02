"""Compare Groups and Change History: both read-only, both about Layer's rights only."""
from django.contrib.auth.models import Group
from django.urls import reverse

from alerts.models import AuditLog
from layer import views_user_access
from layer.models import (DAILY_RECORD, LayerFarmAccess, LayerUserScreenPermission, LayerUserWorkflowPermission,
                          LayerWorkflowPermission)
from layer.services import group_tools
from layer.tests.factories import plain_user
from layer.tests.test_access_page import DAILY, OTHER, Base
from user.models import GroupAccessProfile, GroupTabPermission


class CompareTests(Base):
    def setUp(self):
        super().setUp()
        self.a = self.configured("Alpha", can_view=True, can_add=True)
        self.b = self.configured("Beta", can_view=True)

    def compare(self, *groups):
        query = "?tab=compare" + "".join(f"&g={g.pk}" for g in groups)
        reply = self.page(query)
        self.assertEqual(reply.status_code, 200)
        return reply

    def test_only_the_differences_are_listed_and_the_rest_counted(self):
        reply = self.compare(self.a, self.b)
        result = reply.context["compare"]
        rows = [r for s in result["sections"] for r in s["rows"]]
        daily = next(r for r in rows if r["label"] == "Daily Record")
        self.assertEqual(daily["values"], ["View, Create", "View"])
        self.assertEqual(len(rows), result["differences"])
        self.assertEqual(result["same"] + result["differences"], result["total"])
        self.assertGreater(result["same"], 0)                                   # the many screens neither has
        self.assertContains(reply, "where the groups agree are not listed")

    def test_approval_rights_and_reach_are_compared_too(self):
        LayerWorkflowPermission.objects.create(group=self.a, doc_type=DAILY_RECORD, can_submit=True, can_post=True)
        farm_access = LayerFarmAccess.objects.create(group=self.b)
        farm_access.farms.set([self.w["farm"]])
        rows = {r["label"]: r["values"] for s in self.compare(self.a, self.b).context["compare"]["sections"]
                for r in s["rows"]}
        self.assertEqual(rows["Daily Record: approval and posted entries"], ["Submit, Post", "None"])
        self.assertEqual(rows["Farm access"], ["All", self.w["farm"].name])

    def test_identical_groups_say_so(self):
        same = self.configured("Gamma", can_view=True, can_add=True)
        reply = self.compare(self.a, same)
        self.assertContains(reply, "exactly the same Layer rights")
        self.assertEqual(reply.context["compare"]["differences"], 0)

    def test_a_group_with_nothing_saved_and_an_administrator_group_are_named_as_having_everything(self):
        open_group = Group.objects.create(name="Open")
        boss = Group.objects.create(name="Bosses")
        GroupAccessProfile.objects.create(group=boss, access_type="admin")
        result = self.compare(open_group, self.b, boss).context["compare"]
        notes = {g["name"]: g["note"] for g in result["groups"]}
        self.assertIn("every screen", notes["Open"])
        self.assertIn("Administrator", notes["Bosses"])
        daily = next(r for s in result["sections"] for r in s["rows"] if r["label"] == "Daily Record")
        by_name = dict(zip([g["name"] for g in result["groups"]], daily["values"]))
        self.assertEqual(by_name, {"Beta": "View", "Bosses": "Everything", "Open": "Everything"})

    def test_it_needs_two_groups_and_stops_at_three(self):
        self.assertIsNone(self.compare(self.a).context["compare"])
        self.assertContains(self.compare(self.a), "Choose two groups")
        more = [self.configured(f"Extra {n}", can_view=True) for n in range(3)]
        self.assertEqual(len(self.compare(self.a, self.b, *more).context["compare"]["groups"]), 3)

    def test_comparing_writes_nothing(self):
        before = (GroupTabPermission.objects.count(), AuditLog.objects.count(), LayerWorkflowPermission.objects.count())
        self.compare(self.a, self.b)
        self.assertEqual((GroupTabPermission.objects.count(), AuditLog.objects.count(),
                          LayerWorkflowPermission.objects.count()), before)

    def test_the_two_tabs_are_in_the_menu_of_tabs(self):
        reply = self.page("?tab=compare")
        self.assertContains(reply, "Compare Groups")
        self.assertContains(reply, "Change History")


class HistoryTests(Base):
    def history(self, query=""):
        reply = self.page("?tab=history" + (f"&q={query}" if query else ""))
        self.assertEqual(reply.status_code, 200)
        return reply.context["history"], reply

    def save_screens(self, **ticks):
        body = {"section": "access", "group": self.group.pk, "screens": "1", "confirm_restrict": "1", **ticks}
        return self.client.post(reverse("layer_workflow_settings_save"), body)

    def test_a_save_through_the_page_is_one_entry_naming_who_and_which_group(self):
        self.save_screens(**{f"tab_{DAILY}_view": "on", f"tab_{DAILY}_add": "on", f"wf_{DAILY_RECORD}_post": "on"})
        entries, reply = self.history()
        mine = [e for e in entries if e["subject"] == "Shed staff"]
        self.assertTrue(mine)
        entry = mine[0]
        self.assertEqual((entry["kind"], entry["who"]), ("group", "owner"))
        text = " | ".join(entry["lines"])
        self.assertIn("Daily Record: added", text)
        self.assertIn("approval and posted entries: added", text)
        self.assertContains(reply, "Shed staff")
        self.assertContains(reply, "by owner")

    def test_a_later_change_and_a_removal_show_what_changed(self):
        self.save_screens(**{f"tab_{DAILY}_view": "on", f"tab_{DAILY}_add": "on"})
        self.save_screens(**{f"tab_{DAILY}_view": "on"})
        self.save_screens()
        lines = [line for e in self.history()[0] if e["subject"] == "Shed staff" for line in e["lines"]]
        self.assertIn("Daily Record: Create yes -> no", lines)
        self.assertTrue(any(line.startswith("Daily Record: removed (had View") for line in lines), lines)

    def test_another_modules_screens_are_not_shown(self):
        GroupTabPermission.objects.create(group=self.group, tab_code=OTHER, can_view=True)
        GroupTabPermission.objects.create(group=self.group, tab_code=DAILY, can_view=True)
        lines = [line for e in self.history()[0] for line in e["lines"]]
        self.assertTrue(any("Daily Record" in line for line in lines))
        self.assertFalse(any("branch" in line.lower() for line in lines), lines)

    def test_farm_lists_are_described(self):
        self.client.post(reverse("layer_workflow_settings_save"), {
            "section": "access", "group": self.group.pk, "org": "1", "units_mode": "all", "sheds_mode": "all",
            "farms_mode": "some", "farms": [self.w["farm"].pk]})
        text = " | ".join(line for e in self.history()[0] for line in e["lines"])
        self.assertIn("Farm access: added 1 farm(s): " + self.w["farm"].name, text)

    def test_the_search_keeps_only_the_group_or_person_named(self):
        GroupTabPermission.objects.create(group=self.group, tab_code=DAILY, can_view=True)
        other = Group.objects.create(name="Night shift")
        GroupTabPermission.objects.create(group=other, tab_code=DAILY, can_view=True)
        self.assertEqual({e["subject"] for e in self.history("night")[0]}, {"Night shift"})
        self.assertEqual(self.history("nobody at all")[0], [])
        self.assertContains(self.page("?tab=history&q=nobody"), "No changes to Layer rights are in the log")

    def test_a_persons_own_rights_are_saved_a_row_at_a_time_so_the_log_hears_of_them(self):
        person = plain_user("worker")
        views_user_access._write_own_screens(person, {f"tab_{DAILY}_view": "on", "tab_layer_egg_rate_list_view": "on"})
        views_user_access._write_own_approvals(person, {f"wf_{DAILY_RECORD}_submit": "on"})
        self.assertEqual(LayerUserScreenPermission.objects.filter(user=person).count(), 2)
        self.assertEqual(LayerUserWorkflowPermission.objects.filter(user=person).count(), 1)
        self.assertEqual(AuditLog.objects.filter(model_name="layer.LayerUserScreenPermission", action="create").count(), 2)
        self.assertEqual(AuditLog.objects.filter(model_name="layer.LayerUserWorkflowPermission", action="create").count(), 1)
        entries = [e for e in self.history()[0] if e["subject"] == person.get_username()]
        self.assertTrue(entries)
        self.assertEqual(entries[0]["kind"], "person")

    def test_the_history_reads_and_writes_nothing_else(self):
        before = AuditLog.objects.count()
        self.history()
        self.assertEqual(AuditLog.objects.count(), before)
        self.assertLessEqual(len(group_tools.history()), group_tools.HISTORY_LIMIT)
