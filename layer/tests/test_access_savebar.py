"""The Group Permissions tab: Save stays in reach, unsaved ticks are announced and not lost by leaving, and
whole lists of screens can be ticked or cleared. What the script does with them is checked in a browser; here,
that the page offers each only to someone who may use it."""
import re

from django.contrib.auth.models import Group

from layer.tests.factories import plain_user
from layer.tests.test_access_page import DAILY, OTHER, PAGE, Base
from user.models import GroupTabPermission


class SaveBarTests(Base):
    def html(self, group=None):
        reply = self.page(f"?tab=access&group={(group or self.group).pk}")
        self.assertEqual(reply.status_code, 200)
        return reply.content.decode()

    def bar(self, html):
        start = html.index('<div class="ac-bar">')
        return html[start:html.index("</form>", start)]

    @staticmethod
    def every(html):
        """The Tick all and Clear all buttons (the page's script names their class too)."""
        return re.findall(r'<button[^>]*ac-every[^>]*>', html)

    def test_save_and_reset_stand_in_the_bar_inside_the_form_that_saves(self):
        html = self.html(self.configured(can_view=True))
        bar = self.bar(html)
        for wanted in ('id="acState" role="status">No unsaved changes', 'id="acReset">Reset', 'type="submit"',
                       "Save permissions"):
            self.assertIn(wanted, bar)
        self.assertGreater(html.index('<div class="ac-bar">'), html.index('id="acForm"'))
        self.assertEqual(html.count('id="acReset"'), 1)

    def test_leaving_with_unsaved_ticks_is_warned_about(self):
        html = self.html(self.configured(can_view=True))
        self.assertIn('addEventListener("beforeunload"', html)

    def test_tick_all_and_clear_all_are_offered_to_someone_who_may_change_screen_rights(self):
        html = self.html(self.configured(can_view=True))
        self.assertEqual(len(self.every(html)), 2)
        self.assertFalse([b for b in self.every(html) if "disabled" in b])

    def test_they_wait_while_a_group_that_can_open_everything_has_not_been_limited(self):
        html = self.html(self.group)                       # nothing saved for it: it can open every screen
        self.assertEqual(len([b for b in self.every(html) if "disabled" in b]), 2)

    def test_without_the_right_to_edit_user_groups_there_is_no_tick_all(self):
        self.client.force_login(self.settings_editor(groups_right=False))
        html = self.html(self.configured("Weighers", can_view=True))
        self.assertEqual(self.every(html), [])
        self.assertIn('<div class="ac-bar">', html)        # approval rights can still be saved

    def test_someone_who_may_only_look_has_no_save_bar(self):
        viewers = Group.objects.create(name="Lookers")
        GroupTabPermission.objects.create(group=viewers, tab_code=PAGE, can_view=True)
        GroupTabPermission.objects.create(group=viewers, tab_code=OTHER, can_view=True)
        GroupTabPermission.objects.create(group=viewers, tab_code=DAILY, can_view=True)
        self.client.force_login(plain_user("looker", [viewers]))
        html = self.html(self.configured("Counters", can_view=True))
        self.assertNotIn('<div class="ac-bar">', html)
        self.assertEqual(self.every(html), [])
