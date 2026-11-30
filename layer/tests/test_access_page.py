"""The Access & Workflow page: one group's screen rights, approval rights and farm limits, the other settings
tabs, and permission templates.

The risk it must not run: screen rights are the ERP's own Web-Access rows, where a group with nothing saved
may open everything. So the page must not limit such a group by accident, must not hand it everything back
by clearing its last tick, and must leave every other module's rows and record limits alone.
"""
from django.contrib.auth.models import Group
from django.contrib.messages import get_messages
from django.test import TestCase
from django.urls import reverse

from layer import views_settings as vs
from layer.models import (DAILY_RECORD, DOC_TYPES, PERMISSION_TYPES, STANDARD_DOC, LayerBranchAccess, LayerFarmAccess,
                          LayerPermissionTemplate, LayerPostingSettings, LayerShedAccess, LayerStockSettings,
                          LayerSummarySettings, LayerWorkflowConfig, LayerWorkflowPermission)
from layer.registry import MODULE
from layer.tests.factories import make_world, plain_user, superuser
from user.access import resolve_action, user_can
from user.models import GroupAccessProfile, GroupTabPermission, UserProfile
from user.services import scoping as erp_scoping

PAGE = "layer_workflow_settings"
SAVE = "layer_workflow_settings_save"
DAILY = "layer_daily_record_list"
OTHER = "branch"                                    # a screen of another module


class Base(TestCase):
    def setUp(self):
        self.w = make_world()
        self.admin = superuser("owner")
        self.client.force_login(self.admin)
        self.group = Group.objects.create(name="Shed staff")

    def row(self, group=None, tab=DAILY):
        return GroupTabPermission.objects.filter(group=group or self.group, tab_code=tab).first()

    def save(self, group=None, follow=False, **body):
        data = {"section": "access", "group": (group or self.group).pk, **body}
        return self.client.post(reverse(SAVE), data, follow=follow)

    def said(self, response):
        return " | ".join(str(m) for m in get_messages(response.wsgi_request))

    def page(self, query="?tab=access"):
        return self.client.get(reverse(PAGE) + query)

    def configured(self, name="Supervisors", **rights):
        group = Group.objects.create(name=name)
        GroupTabPermission.objects.create(group=group, tab_code=OTHER, can_view=True, can_edit=True)
        if rights:
            GroupTabPermission.objects.create(group=group, tab_code=DAILY, **rights)
        return group

    def settings_editor(self, groups_right=False):
        """Someone who may edit this page, with or without the right to edit User Access Groups."""
        group = Group.objects.create(name=f"page editors {groups_right}")
        GroupTabPermission.objects.create(group=group, tab_code=PAGE, can_view=True, can_edit=True)
        if groups_right:
            GroupTabPermission.objects.create(group=group, tab_code="user_groups", can_view=True, can_edit=True)
        return plain_user(f"editor{int(groups_right)}", [group])


class CatalogueTests(Base):
    def test_every_layer_screen_is_in_the_matrix_once(self):
        listed = [code for _s, code, _l, _a in vs.layer_tabs()]
        self.assertEqual(listed, [t[0] for s in MODULE["sections"] for t in s["tabs"]])
        self.assertEqual(len(listed), len(set(listed)))

    def test_every_workflow_right_can_be_reached_from_a_screen(self):
        self.assertEqual(set(vs.doc_type_tabs().values()), {code for code, _ in PERMISSION_TYPES})
        self.assertTrue(set(vs.doc_type_tabs()) <= {code for _s, code, _l, _a in vs.layer_tabs()})

    def test_the_new_addresses_need_the_edit_right(self):
        for name in ("layer_permission_template_save", "layer_permission_template_delete", SAVE):
            self.assertEqual(resolve_action(name), (PAGE, "edit"), name)

    def test_ready_made_templates_hold_only_real_ticks_and_never_posted_corrections(self):
        tabs = {code: set(actions) for _s, code, _l, actions in vs.layer_tabs()}
        for template in vs.starter_templates():
            with self.subTest(template=template["name"]):
                for code, actions in template["tabs"].items():
                    self.assertTrue(set(actions) <= tabs[code], code)
                    self.assertNotEqual(code, PAGE)             # none opens this settings page
                for doc, actions in template["workflow"].items():
                    self.assertIn(doc, dict(DOC_TYPES))
                    self.assertFalse({"edit", "delete"} & set(actions), doc)
        view_only = vs.starter_templates()[0]
        self.assertEqual({a for actions in view_only["tabs"].values() for a in actions}, {"view"})


class PageTests(Base):
    def test_the_page_shows_the_groups_the_matrix_and_the_access_lists(self):
        plain_user("one", [self.group])
        response = self.page(f"?group={self.group.pk}")
        self.assertContains(response, "Access Control Management")
        self.assertContains(response, "Permissions for: <b>Shed staff</b>", html=False)
        self.assertEqual(response.context["selected"]["users"], 1)
        self.assertEqual(response.context["item_count"], len(vs.layer_tabs()))
        for text in ("Organizational access", "Unit access", "Farm access", "Shed access", "Reason required",
                     "Automatic reversal", "always on", "Permission templates", "Shed A"):
            self.assertContains(response, text)
        self.assertContains(response, f'name="wf_{DAILY_RECORD}_post"')
        self.assertContains(response, f'name="tab_{DAILY}_view"')
        self.assertNotContains(response, 'name="tab_layer_mortality_report_add"')       # a report is not added to

    def test_reason_and_reversal_cannot_be_switched_off(self):
        html = self.page().content.decode()
        for switch in ("acReason", "acReversal"):
            tag = html[html.index(f'id="{switch}"') - 80:html.index(f'id="{switch}"') + 40]
            self.assertIn("checked disabled", tag)
            self.assertNotIn("name=", tag)

    def test_a_group_never_set_up_is_flagged_and_its_screen_ticks_stay_locked(self):
        plain_user("one", [self.group])
        response = self.page(f"?group={self.group.pk}")
        self.assertContains(response, "can open every screen of the ERP")
        self.assertEqual(response.context["would_lose"], 1)
        self.assertContains(response, 'id="acConfirm"')
        self.assertContains(response, '<input type="hidden" name="screens" value="1" class="ac-web-marker" disabled>',
                            html=True)

    def test_a_member_with_another_set_up_group_is_not_counted_as_losing_access(self):
        user = plain_user("two", [self.group, self.configured()])
        self.assertEqual(self.page(f"?group={self.group.pk}").context["would_lose"], 0)
        UserProfile.objects.update_or_create(user=user, defaults={"individual_permissions": True})
        self.assertEqual(self.page(f"?group={self.group.pk}").context["individual"], 1)

    def test_every_tab_opens(self):
        for key, _label, _icon in vs.PAGES:
            self.assertEqual(self.page(f"?tab={key}").status_code, 200, key)
        self.assertEqual(self.page("?tab=nonsense").context["current"], "users")

    def test_the_page_opens_with_no_groups_at_all(self):
        Group.objects.all().delete()
        self.assertContains(self.page(), "No user groups exist yet.")


class ScreenRightTests(Base):
    def test_saving_ticks_writes_layer_rows_and_leaves_other_modules_alone(self):
        group = self.configured()
        before = list(GroupTabPermission.objects.filter(group=group, tab_code=OTHER).values())
        self.save(group, screens="1", **{f"tab_{DAILY}_add": "on", "tab_layer_dashboard_view": "on"})
        row = self.row(group)
        self.assertEqual((row.can_view, row.can_add, row.can_edit, row.can_delete, row.can_print),
                         (True, True, False, False, False))                  # any right includes View
        self.assertTrue(self.row(group, "layer_dashboard").can_view)
        self.assertEqual(list(GroupTabPermission.objects.filter(group=group, tab_code=OTHER).values()), before)

    def test_unticking_a_screen_removes_it_and_kept_rows_keep_columns_this_page_does_not_show(self):
        group = self.configured(can_view=True, can_add=True, can_favorite=True)
        self.save(group, screens="1", **{f"tab_{DAILY}_view": "on", f"tab_{DAILY}_print": "on"})
        row = self.row(group)
        self.assertEqual((row.can_add, row.can_print, row.can_favorite), (False, True, True))
        self.save(group, screens="1")
        self.assertIsNone(self.row(group))

    def test_a_group_never_set_up_is_not_limited_without_the_confirmation(self):
        user = plain_user("one", [self.group])
        response = self.save(follow=True, screens="1", **{f"tab_{DAILY}_view": "on",
                                                          f"wf_{DAILY_RECORD}_submit": "on"})
        self.assertFalse(GroupTabPermission.objects.filter(group=self.group).exists())
        self.assertTrue(user_can(user, OTHER, "delete"))
        self.assertIn("confirm that you want to limit it", self.said(response))
        self.assertTrue(LayerWorkflowPermission.objects.get(group=self.group, doc_type=DAILY_RECORD).can_submit)

    def test_with_the_confirmation_the_group_is_limited_to_what_was_ticked(self):
        user = plain_user("one", [self.group])
        self.save(screens="1", confirm_restrict="on", **{f"tab_{DAILY}_view": "on"})
        self.assertTrue(user_can(user, DAILY, "view"))
        self.assertFalse(user_can(user, DAILY, "add"))
        self.assertFalse(user_can(user, OTHER, "view"))

    def test_clearing_the_last_tick_never_hands_back_full_access(self):
        user = plain_user("one", [self.group])
        GroupTabPermission.objects.create(group=self.group, tab_code=DAILY, can_view=True)
        self.save(screens="1")                                      # everything unticked
        for tab in (DAILY, OTHER, PAGE, "layer_dashboard"):
            self.assertFalse(user_can(user, tab, "view"), tab)

    def test_keeping_it_limited_does_not_change_which_records_other_modules_show(self):
        """The safeguard must not be an access profile: one of those narrows or widens record limits."""
        restricted = Group.objects.create(name="one branch")
        GroupAccessProfile.objects.create(group=restricted, all_branches=False)
        GroupTabPermission.objects.create(group=self.group, tab_code=DAILY, can_view=True)
        alone, both = plain_user("alone", [self.group]), plain_user("both", [self.group, restricted])
        before = (erp_scoping.allowed_ids(alone, "branches"), erp_scoping.allowed_ids(both, "branches"))
        self.save(screens="1")
        self.assertEqual((erp_scoping.allowed_ids(alone, "branches"), erp_scoping.allowed_ids(both, "branches")),
                         before)
        self.assertFalse(GroupAccessProfile.objects.filter(group=self.group).exists())

    def test_without_the_screen_columns_in_the_form_screen_rights_are_untouched(self):
        group = self.configured(can_view=True, can_add=True)
        self.save(group)
        self.assertTrue(self.row(group).can_add)

    def test_changing_screen_rights_also_needs_the_right_to_edit_user_groups(self):
        group = self.configured(can_view=True)
        self.client.force_login(self.settings_editor(groups_right=False))
        response = self.save(group, follow=True, screens="1",
                             **{f"tab_{DAILY}_delete": "on", f"wf_{DAILY_RECORD}_post": "on"})
        self.assertFalse(self.row(group).can_delete)
        self.assertIn("also needs the right to edit User Access Groups", self.said(response))
        self.assertTrue(LayerWorkflowPermission.objects.get(group=group, doc_type=DAILY_RECORD).can_post)
        self.assertFalse(self.page(f"?group={group.pk}").context["screens_editable"])
        self.client.force_login(self.settings_editor(groups_right=True))
        self.save(group, screens="1", **{f"tab_{DAILY}_delete": "on"})
        self.assertTrue(self.row(group).can_delete)

    def test_an_administrator_group_is_left_as_it_is(self):
        GroupAccessProfile.objects.create(group=self.group, access_type="admin")
        self.assertFalse(self.page(f"?group={self.group.pk}").context["editable"])
        self.save(screens="1", **{f"tab_{DAILY}_view": "on", f"wf_{DAILY_RECORD}_post": "on"})
        self.assertFalse(GroupTabPermission.objects.filter(group=self.group).exists())
        self.assertFalse(LayerWorkflowPermission.objects.filter(group=self.group).exists())

    def test_someone_who_may_only_view_the_page_cannot_save(self):
        viewers = Group.objects.create(name="page viewers")
        GroupTabPermission.objects.create(group=viewers, tab_code=PAGE, can_view=True)
        self.client.force_login(plain_user("viewer", [viewers]))
        self.save(**{f"wf_{DAILY_RECORD}_post": "on"})
        self.assertFalse(LayerWorkflowPermission.objects.filter(group=self.group).exists())


class WorkflowAndListTests(Base):
    def test_approval_rights_are_saved_and_cleared_for_that_group_only(self):
        other = Group.objects.create(name="others")
        LayerWorkflowPermission.objects.create(group=other, doc_type=DAILY_RECORD, can_post=True)
        self.save(**{f"wf_{DAILY_RECORD}_submit": "on", f"wf_{DAILY_RECORD}_edit": "on",
                     f"wf_{STANDARD_DOC}_delete": "on", f"wf_{STANDARD_DOC}_post": "on"})
        row = LayerWorkflowPermission.objects.get(group=self.group, doc_type=DAILY_RECORD)
        self.assertEqual((row.can_submit, row.can_edit, row.can_post), (True, True, False))
        standard = LayerWorkflowPermission.objects.get(group=self.group, doc_type=STANDARD_DOC)
        self.assertEqual((standard.can_delete, standard.can_post), (True, False))    # only the two it has
        self.save()
        self.assertFalse(LayerWorkflowPermission.objects.filter(group=self.group).exists())
        self.assertTrue(LayerWorkflowPermission.objects.get(group=other, doc_type=DAILY_RECORD).can_post)

    def test_unit_farm_and_shed_lists_are_saved_cleared_and_summed_up(self):
        farm, shed = self.w["farm"], self.w["shed_a"]
        self.save(org="1", units_mode="all", farms_mode="some", farms=[farm.pk], sheds_mode="some", sheds=[shed.pk])
        self.assertFalse(LayerBranchAccess.objects.filter(group=self.group).exists())
        self.assertEqual(list(self.group.layer_farm_access.farms.all()), [farm])
        self.assertEqual(list(self.group.layer_shed_access.sheds.all()), [shed])
        reach = self.page(f"?group={self.group.pk}").context["organisation"]["reach"]
        self.assertEqual((reach["farms"], reach["sheds"]), (1, 1))
        self.assertTrue([g for g in self.page().context["groups"] if g["group"] == self.group][0]["limited"])
        self.save(org="1", units_mode="all", farms_mode="all", sheds_mode="all")
        self.assertFalse(LayerFarmAccess.objects.filter(group=self.group).exists())
        self.assertFalse(LayerShedAccess.objects.filter(group=self.group).exists())
        self.assertIsNone(self.page(f"?group={self.group.pk}").context["organisation"]["reach"])

    def test_a_list_that_reaches_nothing_is_called_out(self):
        self.save(org="1", units_mode="all", farms_mode="some", sheds_mode="all")
        self.assertEqual(list(self.group.layer_farm_access.farms.all()), [])
        self.assertContains(self.page(f"?group={self.group.pk}"), "reach <b>no farm</b>", html=False)

    def test_a_form_without_the_access_panel_leaves_the_lists_alone(self):
        LayerFarmAccess.objects.create(group=self.group).farms.add(self.w["farm"])
        self.save()
        self.assertTrue(LayerFarmAccess.objects.filter(group=self.group).exists())

    def test_someone_whose_own_access_is_limited_cannot_change_the_lists(self):
        editor = self.settings_editor()
        held = editor.groups.get()
        LayerFarmAccess.objects.create(group=held).farms.add(self.w["farm"])
        LayerFarmAccess.objects.create(group=self.group).farms.add(self.w["farm"])
        self.client.force_login(editor)
        response = self.save(follow=True, org="1", units_mode="all", farms_mode="all", sheds_mode="all")
        self.assertTrue(LayerFarmAccess.objects.filter(group=self.group).exists())
        self.assertIn("your own Layer access is limited", self.said(response))
        self.assertFalse(self.page().context["org_editable"])


class OtherTabTests(Base):
    def test_saving_one_tab_leaves_the_others_as_they_were(self):
        posting = LayerPostingSettings.get_solo()
        posting.enabled = True
        posting.save()
        summary = LayerSummarySettings.get_solo()
        summary.enabled, summary.recipients = True, "98765 43210"
        summary.save()
        stock = LayerStockSettings.get_solo()
        stock.max_defect_pct = 7
        stock.save()
        LayerWorkflowPermission.objects.create(group=self.group, doc_type=DAILY_RECORD, can_post=True)

        self.client.post(reverse(SAVE), {"section": "steps", f"verify_{DAILY_RECORD}": "on"})
        self.assertTrue(LayerWorkflowConfig.for_doc(DAILY_RECORD).require_verify)
        self.assertTrue(LayerPostingSettings.get_solo().enabled)
        self.assertEqual(LayerSummarySettings.get_solo().recipients, "98765 43210")
        self.assertEqual(LayerStockSettings.get_solo().max_defect_pct, 7)
        self.assertTrue(LayerWorkflowPermission.objects.filter(group=self.group).exists())
        self.save()
        self.assertTrue(LayerWorkflowConfig.for_doc(DAILY_RECORD).require_verify)

    def test_a_request_that_names_no_tab_changes_nothing(self):
        """A page left open from before the tabs existed posts everything with no tab name."""
        LayerWorkflowConfig.objects.update_or_create(doc_type=DAILY_RECORD, defaults={"require_verify": True})
        LayerFarmAccess.objects.create(group=self.group)
        response = self.client.post(reverse(SAVE), {}, follow=True)
        self.assertIn("Nothing was saved", self.said(response))
        self.assertTrue(LayerWorkflowConfig.for_doc(DAILY_RECORD).require_verify)
        self.assertTrue(LayerFarmAccess.objects.filter(group=self.group).exists())


class TemplateTests(Base):
    def add(self, name="Egg room", items=None, **extra):
        items = [f"tab:{DAILY}:view", f"tab:{DAILY}:add", f"wf:{DAILY_RECORD}:submit"] if items is None else items
        return self.client.post(reverse("layer_permission_template_save"),
                                {"group": self.group.pk, "name": name, "items": items, **extra}, follow=True)

    def test_a_template_keeps_the_ticks_and_grants_nothing_by_itself(self):
        self.add(description="Packs eggs")
        template = LayerPermissionTemplate.objects.get()
        self.assertEqual((template.tabs, template.workflow), ({DAILY: ["view", "add"]}, {DAILY_RECORD: ["submit"]}))
        self.assertFalse(GroupTabPermission.objects.exists())
        self.assertFalse(LayerWorkflowPermission.objects.exists())
        response = self.page(f"?group={self.group.pk}")
        self.assertContains(response, "Egg room")
        self.assertIn(f"saved-{template.pk}", response.context["template_data"])

    def test_invented_ticks_are_dropped(self):
        self.add(items=[f"tab:{DAILY}:view", f"tab:{OTHER}:delete", "tab:layer_mortality_report:delete",
                        f"wf:{STANDARD_DOC}:post", "nonsense", "x:y:z"])
        template = LayerPermissionTemplate.objects.get()
        self.assertEqual((template.tabs, template.workflow), ({DAILY: ["view"]}, {}))

    def test_a_template_needs_a_new_name_and_at_least_one_tick(self):
        self.add(name="   ")
        self.add(items=[])
        self.add(name="view ONLY")                                  # the name of a ready-made one
        self.assertFalse(LayerPermissionTemplate.objects.exists())
        self.add()
        response = self.add(name="egg ROOM")
        self.assertIn("already exists", self.said(response))
        self.assertEqual(LayerPermissionTemplate.objects.count(), 1)

    def test_deleting_a_template_leaves_group_rights_alone(self):
        self.add()
        LayerWorkflowPermission.objects.create(group=self.group, doc_type=DAILY_RECORD, can_submit=True)
        pk = LayerPermissionTemplate.objects.get().pk
        self.client.post(reverse("layer_permission_template_delete", args=[pk]), {"group": self.group.pk})
        self.assertFalse(LayerPermissionTemplate.objects.exists())
        self.assertTrue(LayerWorkflowPermission.objects.filter(group=self.group).exists())

    def test_someone_who_may_only_view_the_page_cannot_make_or_delete_templates(self):
        self.add()
        pk = LayerPermissionTemplate.objects.get().pk
        viewers = Group.objects.create(name="page viewers")
        GroupTabPermission.objects.create(group=viewers, tab_code=PAGE, can_view=True)
        self.client.force_login(plain_user("viewer", [viewers]))
        self.add(name="Mine")
        self.client.post(reverse("layer_permission_template_delete", args=[pk]))
        self.assertEqual(list(LayerPermissionTemplate.objects.values_list("pk", flat=True)), [pk])
