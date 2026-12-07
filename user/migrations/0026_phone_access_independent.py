"""Mobile Access stops being a second switch on top of Web Access and decides the phone on its own.

Until now what a group could do from the phone was the Web Access matrix AND the Mobile Access ticks.
From here a group that has been set up on the Mobile Access page is decided by those ticks alone, so
nothing may change for anybody on the day this goes live.  Each group that has web permissions or
Mobile Access rows is therefore written out as exactly what it could do from the phone until now:
every phone screen's View/Add/Edit/Delete/Upload and every module switch, each one the web answer
AND the saved Mobile Access answer.  A group with neither is left alone (it follows the web, as before).
"""
from django.db import migrations


def freeze(apps, schema_editor):
    from user.access import NAV_GROUPS, row_grants
    from user.services import mobile_access as ma

    Group = apps.get_model("auth", "Group")
    TabPerm = apps.get_model("user", "GroupTabPermission")
    Profile = apps.get_model("user", "GroupAccessProfile")
    Modules = apps.get_model("user", "GroupMobileAccess")
    Screens = apps.get_model("user", "GroupMobileTabPermission")

    try:
        governed = set(ma.governed_tabs())
        view_only = set(ma.view_only_tabs())
    except Exception:                                    # the Layer manifest could not be read
        governed, view_only = set(ma.GOVERNED_TABS), set(ma.REPORT_TABS.values())

    for group in Group.objects.all():
        rows = list(TabPerm.objects.filter(group=group))
        profile = Profile.objects.filter(group=group).first()
        saved_modules = {m.module_key: m for m in Modules.objects.filter(group=group)}
        saved_screens = {s.tab_code: s for s in Screens.objects.filter(group=group)}
        web_set = bool(rows) or profile is not None
        if not web_set and not saved_modules and not saved_screens:
            continue
        if profile is not None and profile.access_type == "admin":
            continue                                     # full access bypasses every gate anyway

        # What the web gives the group, screen by screen (everything, for a group the web leaves open).
        by_tab = {row.tab_code: row for row in rows}

        def web_gives(tab, action):
            if not web_set:
                return True
            row = by_tab.get(tab)
            if row is None:
                return False
            if action == "view":
                return any(getattr(row, "can_%s" % a, False) is True for a in
                           ("view", "add", "edit", "delete", "print", "upload", "whatsapp", "sms",
                            "save", "update", "favorite"))
            if action == "add":
                return bool(row.can_add) and row.can_save is not False
            if action == "edit":
                return bool(row.can_edit) and row.can_update is not False
            if action == "delete":
                return bool(row.can_delete)
            return bool(row_grants(row, "upload", rows))

        def phone_gives(tab, action):
            saved = saved_screens.get(tab)
            if saved is None:
                return True
            value = getattr(saved, "can_%s" % action)
            if action == "upload" and value is None:
                return bool(saved.can_add or saved.can_edit)
            return bool(value)

        screens = []
        for tab in sorted(governed):
            actions = {}
            for action in ma.MOBILE_ACTIONS:
                if action != "view" and tab in view_only:
                    actions[action] = False
                elif action == "upload" and tab not in ma.PHONE_UPLOAD_TABS:
                    actions[action] = None
                else:
                    actions[action] = web_gives(tab, action) and phone_gives(tab, action)
            screens.append(Screens(group=group, tab_code=tab,
                                   **{"can_%s" % a: v for a, v in actions.items()}))

        modules = []
        for index, (key, _title, nav, _icon, _colour) in enumerate(ma.MOBILE_MODULES):
            codes = NAV_GROUPS.get(nav, set())
            by_web = (not web_set) or any(web_gives(code, "view") for code in codes)
            saved = saved_modules.get(key)
            by_phone = saved.enabled if saved is not None else True
            modules.append(Modules(group=group, module_key=key,
                                   enabled=by_web and by_phone,
                                   position=saved.position if saved is not None else index))

        Modules.objects.filter(group=group).delete()
        Screens.objects.filter(group=group).delete()
        Modules.objects.bulk_create(modules)
        Screens.objects.bulk_create(screens)


class Migration(migrations.Migration):

    dependencies = [
        ("user", "0025_menu_hidden"),
        ("auth", "0012_alter_user_first_name_max_length"),
    ]

    operations = [
        migrations.RunPython(freeze, migrations.RunPython.noop),
    ]
