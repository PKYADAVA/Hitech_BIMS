"""Who may change who may do what.

A person's own permissions, another account, its groups, and the groups themselves decide everyone's access.
Changing them needs a right that was actually given (a role nothing has been saved for opens every other screen,
but must not hand out access), and only an administrator may change their own.
"""
import secrets

from django.contrib.auth.models import Group, User
from django.core.cache import cache
from django.test import TestCase
from django.urls import reverse

from user.access import user_can
from user.models import GroupAccessProfile, GroupTabPermission, UserProfile, UserTabPermission


def made_up_password():
    return secrets.token_urlsafe(16)


class Base(TestCase):
    def setUp(self):
        cache.clear()
        self.limited_role = self.role("Shed staff", broiler_batch=["view"])
        self.powerful_role = self.role("Store keepers", items=["view", "add", "edit", "delete"])
        self.other_role = self.role("Visitors", items=["view"])
        self.limited = self.person("limited", self.limited_role)
        self.victim = self.person("victim", self.other_role)

    def role(self, name, **tabs):
        group = Group.objects.create(name=name)
        for tab, actions in tabs.items():
            GroupTabPermission.objects.create(group=group, tab_code=tab, **{f"can_{a}": True for a in actions})
        return group

    def person(self, name, *groups, **extra):
        user = User.objects.create_user(name, f"{name}@example.com", made_up_password(), **extra)
        user.groups.add(*groups)
        return user

    def as_user(self, user):
        self.client.force_login(user)
        cache.clear()

    def delegate(self, name="delegate", **tabs):
        """Someone who is not an administrator and has been given these rights."""
        user = self.person(name, self.role(f"{name} role", **tabs))
        self.as_user(user)
        return user

    def permissions_url(self, user):
        return reverse("create_user_permissions", args=[user.pk])

    def grant_self(self, subject):
        return self.client.post(self.permissions_url(subject),
                                {"individual_permissions": "on", "perm_items_view": "on", "perm_items_delete": "on"})

    def update(self, subject, **fields):
        body = {"username": subject.username, **fields}
        return self.client.post(reverse("update_user", args=[subject.pk]), body)

    def groups_of(self, user):
        return set(user.groups.values_list("name", flat=True))


class PermissionsPageTests(Base):
    def assertNothingGiven(self, user):
        self.assertFalse(UserTabPermission.objects.filter(user=user).exists())
        self.assertFalse(UserProfile.objects.filter(user=user, individual_permissions=True).exists())

    def test_a_limited_user_can_neither_open_it_nor_give_themselves_rights(self):
        self.as_user(self.limited)
        self.assertEqual(self.client.get(self.permissions_url(self.limited)).status_code, 403)
        self.assertEqual(self.grant_self(self.limited).status_code, 403)
        self.assertEqual(self.grant_self(self.victim).status_code, 403)
        self.assertNothingGiven(self.limited)
        self.assertNothingGiven(self.victim)
        self.assertFalse(user_can(User.objects.get(pk=self.limited.pk), "items", "delete"))

    def test_nor_can_someone_whose_roles_have_nothing_saved(self):
        """Such a person opens every other screen. That must not let them hand out access."""
        for user in (self.person("no_group"), self.person("blank_role", Group.objects.create(name="Blank"))):
            with self.subTest(user=user.username):
                self.as_user(user)
                self.assertEqual(self.client.get(self.permissions_url(user)).status_code, 403)
                self.assertEqual(self.grant_self(self.victim).status_code, 403)
        self.assertNothingGiven(self.victim)

    def test_someone_allowed_to_edit_user_groups_sets_another_persons_but_not_their_own(self):
        me = self.delegate(user_groups=["view", "edit"])
        self.assertEqual(self.client.get(self.permissions_url(self.victim)).status_code, 200)
        self.assertEqual(self.grant_self(self.victim).status_code, 302)
        self.assertTrue(UserProfile.objects.get(user=self.victim).individual_permissions)
        self.assertEqual(self.grant_self(me).status_code, 403)
        self.assertNothingGiven(me)

    def test_view_of_user_groups_alone_is_not_enough(self):
        self.delegate(user_groups=["view"])
        self.assertEqual(self.client.get(self.permissions_url(self.victim)).status_code, 403)

    def test_only_a_superuser_sets_a_superusers_or_an_admins(self):
        boss = User.objects.create_superuser("boss", "boss@example.com", made_up_password())
        admin_role = self.role("Admins")
        GroupAccessProfile.objects.create(group=admin_role, access_type="admin")
        admin = self.person("admin", admin_role)
        self.delegate(user_groups=["view", "edit"])
        for subject in (boss, admin):
            self.assertEqual(self.grant_self(subject).status_code, 403, subject.username)
            self.assertNothingGiven(subject)
        self.as_user(boss)
        self.assertEqual(self.grant_self(admin).status_code, 302)


class UpdateUserTests(Base):
    def test_a_limited_user_cannot_change_anothers_password_or_their_own_group(self):
        self.as_user(self.limited)
        chosen = made_up_password()
        reply = self.update(self.victim, password=chosen, confirm_password=chosen, group=self.other_role.pk)
        self.assertEqual(reply.status_code, 403)
        self.assertFalse(User.objects.get(pk=self.victim.pk).check_password(chosen))
        self.assertEqual(self.update(self.limited, group=self.powerful_role.pk).status_code, 403)
        self.assertEqual(self.groups_of(self.limited), {"Shed staff"})

    def test_someone_whose_roles_have_nothing_saved_cannot_either(self):
        loose = self.person("no_group")
        self.as_user(loose)
        self.assertEqual(self.update(self.victim, group=self.powerful_role.pk).status_code, 403)
        self.assertEqual(self.groups_of(self.victim), {"Visitors"})

    def test_someone_allowed_to_edit_users_updates_others(self):
        self.delegate(create_user=["view", "edit"])
        chosen = made_up_password()
        reply = self.update(self.victim, password=chosen, confirm_password=chosen, group=self.powerful_role.pk)
        self.assertEqual(reply.status_code, 200, reply.content)
        self.assertTrue(User.objects.get(pk=self.victim.pk).check_password(chosen))
        self.assertEqual(self.groups_of(self.victim), {"Store keepers"})

    def test_but_cannot_move_themselves_to_another_group(self):
        me = self.delegate(create_user=["view", "edit"])
        mine = me.groups.get()
        for group in (self.powerful_role.pk, ""):
            reply = self.update(me, group=group)
            self.assertEqual(reply.status_code, 403)
            self.assertIn("your own access", reply.json()["error"])
        self.assertEqual(self.groups_of(me), {mine.name})
        self.assertEqual(self.update(me, group=mine.pk).status_code, 200)      # the same group: other fields may change

    def test_an_administrator_may_change_their_own(self):
        boss = User.objects.create_superuser("boss", "boss@example.com", made_up_password())
        self.as_user(boss)
        self.assertEqual(self.update(boss, group=self.powerful_role.pk, is_superuser="on").status_code, 200)
        self.assertEqual(self.groups_of(boss), {"Store keepers"})


class AssignGroupsTests(Base):
    def assign(self, subject, *groups):
        return self.client.post(reverse("assign_groups"), {"user": subject.pk, "groups[]": [g.pk for g in groups]})

    def test_nobody_but_an_administrator_changes_their_own_groups(self):
        me = self.delegate(assign_groups=["view", "add", "edit"])
        mine = me.groups.get()
        self.assertEqual(self.assign(me, mine, self.powerful_role).status_code, 403)
        self.assertEqual(self.groups_of(me), {mine.name})
        self.assertEqual(self.assign(self.victim, self.powerful_role).status_code, 200)
        self.assertEqual(self.groups_of(self.victim), {"Store keepers"})

    def test_reading_someones_groups_needs_one_of_the_user_screens(self):
        url = reverse("get_assigned_groups") + f"?user_id={self.victim.pk}"
        self.as_user(self.limited)
        self.assertEqual(self.client.get(url).status_code, 403)
        self.delegate(assign_groups=["view"])
        self.assertEqual(self.client.get(url).status_code, 200)


class GroupEditorTests(Base):
    def edit(self, **fields):
        return self.client.post(reverse("user_groups"), {"perm_items_view": "on", "perm_items_delete": "on", **fields})

    def rights(self, group):
        return set(GroupTabPermission.objects.filter(group=group).values_list("tab_code", flat=True))

    def test_nobody_but_an_administrator_edits_a_group_they_belong_to(self):
        me = self.delegate(user_groups=["view", "add", "edit"])
        mine = me.groups.get()
        for fields in ({"group": mine.pk, "name": mine.name}, {"name": mine.name}):       # by id, and by name alone
            with self.subTest(fields=sorted(fields)):
                self.edit(**fields)
                self.assertEqual(self.rights(mine), {"user_groups"})
        self.edit(group=self.other_role.pk, name=self.other_role.name)
        self.assertTrue(GroupTabPermission.objects.get(group=self.other_role, tab_code="items").can_delete)

    def test_an_admin_role_cannot_be_edited_by_its_name_alone(self):
        admin_role = self.role("Admins", broiler_batch=["view"])
        GroupAccessProfile.objects.create(group=admin_role, access_type="admin")
        self.delegate(user_groups=["view", "add", "edit"])
        self.edit(name="Admins")
        self.assertEqual(self.rights(admin_role), {"broiler_batch"})
        self.assertEqual(GroupAccessProfile.objects.get(group=admin_role).access_type, "admin")


class DeleteGroupTests(Base):
    def delete(self, group):
        return self.client.post(reverse("delete_group"), {"group_id": group.pk})

    def test_a_limited_user_cannot_delete_a_group(self):
        for user in (self.limited, self.person("no_group")):
            with self.subTest(user=user.username):
                self.as_user(user)
                self.assertEqual(self.delete(self.other_role).status_code, 403)
        self.assertTrue(Group.objects.filter(pk=self.other_role.pk).exists())

    def test_someone_allowed_to_delete_groups_deletes_another_but_not_their_own(self):
        """Losing a role can open everything, where it was the only role with anything saved."""
        me = self.delegate(user_groups=["view", "delete"])
        mine = me.groups.get()
        self.assertEqual(self.delete(mine).status_code, 403)
        self.assertTrue(Group.objects.filter(pk=mine.pk).exists())
        self.assertEqual(self.delete(self.other_role).status_code, 200)
        self.assertFalse(Group.objects.filter(pk=self.other_role.pk).exists())
