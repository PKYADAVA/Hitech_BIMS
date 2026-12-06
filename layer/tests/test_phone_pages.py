"""The phone's block pages (dashboard, flock), entry location, offline replays and phone permissions."""
import json
import re
from datetime import date

from django.contrib.auth.models import Group
from django.contrib.contenttypes.models import ContentType
from django.core.cache import cache
from django.test import TestCase
from django.urls import URLPattern, reverse

from layer import api as layer_api
from layer import phone_pages, views
from layer.models import (LayerBirdLedger, LayerDailyRecord, LayerEntryLocation, LayerExpenseCategory, LayerFarm,
                          LayerFarmAccess, LayerShedAccess, WorkflowDocument)
from layer.registry import LOCATION_DOCS, MODULE
from layer.tests.factories import phone_login, plain_user, sales_world
from user.models import GroupMobileAccess, GroupTabPermission

BASE = "/api/v1/layer"
HERE = {"entry_latitude": 26.4500, "entry_longitude": 82.5300, "entry_accuracy": 12.4,
        "entry_located_at": "2026-03-12T04:05:06Z"}


class PhoneBase(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.w = sales_world()
        cls.admin = cls.w["admin"]
        cls.flock, cls.shed, cls.farm = cls.w["flock"], cls.w["shed_a"], cls.w["farm"]

    def setUp(self):
        cache.clear()
        self.client.force_login(self.admin)

    def data(self, response, status=200):
        self.assertEqual(response.status_code, status, response.content[:600])
        return response.json()["data"]

    def get(self, path):
        return self.client.get(f"{BASE}/{path}")

    def send(self, path, body, **headers):
        return self.client.post(f"{BASE}/{path}", json.dumps(body), content_type="application/json", **headers)

    def record_body(self, **over):
        return {"date": "2026-03-12", "flock": self.flock.pk, "shed": self.shed.pk, "mortality": 3, "culls": 1, **over}

    def clerk(self, name="clerk", **tabs):
        """A user whose web matrix is exactly ``tabs``: {tab: "view add edit"}."""
        group = Group.objects.create(name=f"{name} group")
        for tab, rights in tabs.items():
            GroupTabPermission.objects.create(group=group, tab_code=tab,
                                              **{f"can_{r}": True for r in rights.split()})
        user = plain_user(name, [group])
        phone_login(self.client, user)
        cache.clear()
        return user, group

    def blocks(self, page, kind="", title=""):
        return [b for b in page["blocks"]
                if (not kind or b["type"] == kind) and (not title or b.get("title", "").startswith(title))]

    def targets(self, page):
        out = []
        for block in page["blocks"]:
            for item in block.get("rows", []) + block.get("items", []):
                if isinstance(item, dict) and item.get("go"):
                    out.append(item["go"])
        return out

    def figure(self, page, label):
        for block in self.blocks(page, "figures"):
            for item in block["items"]:
                if item["label"] == label:
                    return item["value"]
        self.fail(f"no figure {label!r}")


class ManifestTests(PhoneBase):
    def test_the_manifest_offers_the_dashboard_and_the_flock_page(self):
        manifest = self.data(self.get("manifest"))
        self.assertEqual(manifest["dashboard"], {"title": "Dashboard", "path": "layer/pages/dashboard"})
        self.assertEqual(manifest["block_types"], list(phone_pages.BLOCK_TYPES))
        flock = [i for s in manifest["sections"] for i in s["items"] if i["key"] == "flock"][0]
        self.assertEqual(flock["record_page"], "layer/pages/flock/{id}")

    def test_field_documents_ask_for_a_location_and_office_ones_do_not(self):
        self.assertTrue(set(LOCATION_DOCS) <= set(views.DOCS))
        docs = {i["key"]: i for s in self.data(self.get("manifest"))["sections"] for i in s["items"]
                if i["kind"] == "doc"}
        self.assertTrue(docs["daily_record"]["location"])
        for office in ("flock_expense", "customer_receipt", "sales_order", "egg_sale_return"):
            self.assertFalse(docs[office]["location"], office)

    def test_a_farms_coordinates_can_be_filled_from_the_phones_position(self):
        farm = [i for s in self.data(self.get("manifest"))["sections"] for i in s["items"] if i["key"] == "farm"][0]
        hints = {f["name"]: f.get("gps") for f in farm["fields"] if f.get("gps")}
        self.assertEqual(hints, {"latitude": "latitude", "longitude": "longitude"})

    def test_without_the_dashboard_right_there_is_no_dashboard(self):
        self.clerk(layer_daily_record_list="view")
        self.assertIsNone(self.data(self.get("manifest"))["dashboard"])
        self.assertEqual(self.get("pages/dashboard").status_code, 403)


class DashboardPageTests(PhoneBase):
    def test_it_shows_the_web_dashboards_figures(self):
        web = self.client.get(reverse("layer_dashboard")).context
        page = self.data(self.get("pages/dashboard"))
        self.assertEqual(self.figure(page, "Live birds"), f"{web['live_birds']:,}")
        self.assertEqual(self.figure(page, "Active flocks"), str(web["active_flocks"]))
        self.assertEqual(self.figure(page, "Graded eggs in stock"),
                         f"{int(web['laying_cards']['Graded eggs in stock']):,}")        # 3,100 eggs, not 3100.00
        flocks = self.blocks(page, "list", "Active flocks")[0]["rows"]
        self.assertEqual([r["title"] for r in flocks], [self.flock.name])
        self.assertEqual(flocks[0]["go"], phone_pages.flock_target(self.flock))

    def test_only_blocks_the_app_knows_are_sent(self):
        for path in ("pages/dashboard", f"pages/flock/{self.flock.pk}"):
            for block in self.data(self.get(path))["blocks"]:
                self.assertIn(block["type"], phone_pages.BLOCK_TYPES, path)

    def test_a_flock_is_only_a_tap_for_someone_who_may_open_flocks(self):
        self.clerk(layer_dashboard="view")
        page = self.data(self.get("pages/dashboard"))
        self.assertEqual(self.targets(page), [])


class FlockPageTests(PhoneBase):
    def page(self, flock=None, status=200):
        response = self.get(f"pages/flock/{(flock or self.flock).pk}")
        return self.data(response, status) if status == 200 else response

    def test_it_shows_the_web_flock_pages_figures(self):
        web = self.client.get(reverse("layer_flock_detail", args=[self.flock.pk])).context
        page = self.page()
        self.assertEqual(page["title"], self.flock.name)
        self.assertEqual(self.figure(page, "Live birds"), f"{web['live']:,}")
        self.assertEqual(self.figure(page, "Birds housed"), f"{web['housed']:,}")
        where = self.blocks(page, "list", "Where the birds are")[0]["rows"]
        self.assertEqual([(r["title"], r["badge"]) for r in where],
                         [(a["shed"].name, f"{a['birds']:,}") for a in web["allocations"]])
        self.assertTrue(self.blocks(page, "list", "Recent bird movements")[0]["rows"])

    def test_entries_offered_follow_the_add_rights_and_start_on_this_flock(self):
        self.clerk(layer_flock_list="view", layer_daily_record_list="view add", layer_egg_collection_list="view")
        actions = self.blocks(self.page(), "actions")[0]["items"]
        self.assertEqual([a["label"] for a in actions], ["Daily record"])
        self.assertEqual(actions[0]["go"], {"screen": "form", "kind": "doc", "key": "daily_record",
                                            "initial": {"flock": self.flock.pk}})

    def test_edit_is_offered_only_with_the_flock_edit_right(self):
        self.clerk(layer_flock_list="view")
        self.assertEqual(self.blocks(self.page(), "actions"), [])
        self.clerk("editor", layer_flock_list="view edit")
        self.assertEqual([a["label"] for a in self.blocks(self.page(), "actions")[0]["items"]], ["Edit flock"])

    def test_records_open_only_for_those_who_may_see_them(self):
        self.clerk(layer_flock_list="view")
        self.assertEqual(self.targets(self.page()), [])
        self.clerk("seer", layer_flock_list="view", layer_placement_list="view")
        self.assertEqual({t["key"] for t in self.targets(self.page()) if t["screen"] == "detail"}, {"placement"})

    def test_without_the_flock_right_or_outside_the_farm_limit_it_is_closed(self):
        self.clerk(layer_daily_record_list="view")
        self.assertEqual(self.page(status=403).status_code, 403)
        _user, group = self.clerk("held", layer_flock_list="view")
        elsewhere = LayerFarm.objects.create(name="Elsewhere Farm", branch=self.w["branch"])
        LayerFarmAccess.objects.create(group=group).farms.add(elsewhere)
        self.assertEqual(self.page(status=404).status_code, 404)

    def test_a_shed_limit_shows_that_shed_only_and_says_so(self):
        _user, group = self.clerk(layer_flock_list="view")
        LayerShedAccess.objects.create(group=group).sheds.add(self.w["shed_b"])
        LayerBirdLedger.objects.create(date=date(2026, 3, 1), flock=self.flock, shed=self.w["shed_b"],
                                       movement_type="opening", quantity=10, source_object_id=self.flock.pk,
                                       source_content_type=ContentType.objects.get_for_model(self.flock))
        page = self.page()
        self.assertEqual([r["title"] for r in self.blocks(page, "list", "Where the birds are")[0]["rows"]],
                         [self.w["shed_b"].name])
        self.assertIn("limited to some sheds", self.blocks(page, "note")[-1]["text"])


class LocationTests(PhoneBase):
    def create(self, key="daily_record", **over):
        return self.data(self.send(f"docs/{key}/", self.record_body(**over)), 201)

    def test_a_new_entry_keeps_where_it_was_made(self):
        body = self.create(**HERE)
        row = LayerEntryLocation.objects.get()
        self.assertEqual((row.object_id, row.latitude, row.longitude, row.accuracy_m, row.captured_by),
                         (body["id"], 26.45, 82.53, 12.4, self.admin))
        self.assertEqual(row.captured_at.isoformat(), "2026-03-12T04:05:06+00:00")
        shown = dict(body["rows"])["Entry location"]
        self.assertIn("26.45000, 82.53000 (within 12 m)", shown)
        self.assertEqual(body["location"]["map_url"], "https://www.google.com/maps?q=26.450000,82.530000")
        page = self.client.get(reverse("layer_daily_record_detail", args=[body["id"]]))
        self.assertContains(page, "Entered at")
        self.assertContains(page, body["location"]["map_url"])

    def test_the_distance_to_the_farm_is_worked_out_when_the_farm_has_a_position(self):
        LayerFarm.objects.filter(pk=self.farm.pk).update(latitude=26.4600, longitude=82.5300)
        self.assertIn(f"1.1 km from {self.farm.name}", self.create(**HERE)["location"]["text"])

    def test_a_missing_or_nonsense_position_never_stops_the_entry(self):
        bad = ({}, {"entry_latitude": "north", "entry_longitude": 1}, {"entry_latitude": 95, "entry_longitude": 1},
               {"entry_latitude": 0, "entry_longitude": 0}, {"entry_latitude": "nan", "entry_longitude": "nan"},
               {"entry_latitude": 26.4})
        for n, extra in enumerate(bad):
            with self.subTest(extra=extra):
                body = self.create(date=f"2026-03-{13 + n}", **extra)
                self.assertIsNone(body["location"])
        self.assertFalse(LayerEntryLocation.objects.exists())

    def test_a_bad_accuracy_or_time_keeps_the_position_without_it(self):
        self.create(**{**HERE, "entry_accuracy": "poor", "entry_located_at": "2026-13-45T99:99:99Z"})
        row = LayerEntryLocation.objects.get()
        self.assertEqual((row.accuracy_m, row.captured_at), (None, None))

    def test_an_office_document_is_not_stamped(self):
        category = LayerExpenseCategory.objects.create(name="Litter")
        self.data(self.send("docs/flock_expense/", {"date": "2026-03-12", "flock": self.flock.pk,
                                                    "category": category.pk, "amount": "10", **HERE}), 201)
        self.assertFalse(LayerEntryLocation.objects.exists())

    def test_a_later_change_does_not_move_it_and_deleting_the_entry_removes_it(self):
        body = self.create(**HERE)
        moved = self.record_body(mortality=4, entry_latitude=10, entry_longitude=10)
        response = self.client.put(f"{BASE}/docs/daily_record/{body['id']}/", json.dumps(moved),
                                   content_type="application/json")
        self.assertEqual(response.status_code, 200, response.content[:400])
        self.assertEqual(LayerEntryLocation.objects.get().latitude, 26.45)
        self.assertEqual(self.client.delete(f"{BASE}/docs/daily_record/{body['id']}/").status_code, 200)
        self.assertFalse(LayerEntryLocation.objects.exists())


class OfflineReplayTests(PhoneBase):
    """What the phone's offline queue relies on."""

    def test_an_entry_sent_twice_with_one_key_is_filed_once(self):
        key = {"HTTP_IDEMPOTENCY_KEY": "phone-7-entry-1", "HTTP_X_OFFLINE_NO": "OFF-20260312-000001"}
        before = LayerDailyRecord.objects.count()
        first = self.send("docs/daily_record/", self.record_body(then="post", **HERE), **key)
        again = self.send("docs/daily_record/", self.record_body(then="post", **HERE), **key)
        self.assertEqual((first.status_code, again.status_code), (201, 201))
        self.assertEqual(first.json()["data"]["id"], again.json()["data"]["id"])
        self.assertEqual(LayerDailyRecord.objects.count(), before + 1)
        self.assertEqual(LayerEntryLocation.objects.count(), 1)

    def test_an_entry_that_cannot_post_comes_back_saved_as_a_draft_with_the_reason(self):
        """The app keeps such a warning in its Sync Center; this is the answer it reads."""
        body = self.data(self.send("docs/daily_record/", self.record_body(mortality=999999, then="post")), 201)
        self.assertEqual(body["status"], WorkflowDocument.DRAFT)
        self.assertTrue(body["warnings"])
        self.assertTrue(all(isinstance(w, str) and w for w in body["warnings"]))

    def test_an_entry_the_server_refuses_is_a_plain_400_with_the_field_named(self):
        """A shed taken out of the person's access while the entry waited on the phone."""
        user, group = self.clerk(layer_daily_record_list="view add")
        LayerShedAccess.objects.create(group=group).sheds.add(self.w["shed_b"])
        response = self.send("docs/daily_record/", self.record_body())
        self.assertEqual(response.status_code, 400)
        self.assertIn("shed", json.dumps(response.json()))
        self.assertFalse(LayerDailyRecord.objects.filter(created_by=user).exists())


class PhonePermissionTests(PhoneBase):
    def every_address(self):
        """Each phone address Layer serves, with something real filled in."""
        record = LayerDailyRecord.objects.create(date=date(2026, 3, 12), flock=self.flock, shed=self.shed)
        fill = {"layer-doc": ["daily_record", record.pk], "layer-doc-action": ["daily_record", record.pk],
                "layer-doc-context": ["daily_record"],
                "layer-docs": ["daily_record"], "layer-options": ["docs", "daily_record", "shed"],
                "layer-attachments": ["docs", "daily_record", record.pk], "layer-master": ["farm"],
                "layer-master-detail": ["farm", self.farm.pk], "layer-master-action": ["standard", 1],
                "layer-report": ["layer_mortality_report"], "layer-page-flock": [self.flock.pk]}
        out = []
        for pattern in layer_api.layer_urls():
            self.assertIsInstance(pattern, URLPattern)
            route = str(pattern.pattern)
            if pattern.name == "layer-lookup":
                out += [(pattern.name, f"/api/v1/{route.replace('<str:name>', n)}")
                        for n in ("farms", "flocks", "customers", "breeds", "statuses")]
                continue
            # several-at-once has a documents form and a masters form, with separate rights
            for given in ([["docs", "daily_record"], ["masters", "shed"]] if pattern.name == "layer-batch"
                          else [fill.get(pattern.name, [])]):
                values = iter(given)
                url = re.sub(r"<[^>]+>", lambda _m: str(next(values)), route)  # a new address needs a line above
                out.append((pattern.name, f"/api/v1/{url}"))
        return out

    def test_with_layer_switched_off_on_the_phone_every_address_is_shut(self):
        _user, group = self.clerk()
        for section in MODULE["sections"]:                         # every web right there is
            for tab, *_ in section["tabs"]:
                GroupTabPermission.objects.create(group=group, tab_code=tab, can_view=True, can_add=True,
                                                  can_edit=True, can_delete=True)
        GroupMobileAccess.objects.create(group=group, module_key="broiler", enabled=True, position=0)
        cache.clear()
        open_to_all = {"layer-manifest", "layer-summary"}          # they answer, with nothing in them
        for name, url in self.every_address():
            for method in ("get", "post", "put", "delete"):
                with self.subTest(url=url, method=method):
                    response = getattr(self.client, method)(url, data="{}", content_type="application/json") \
                        if method != "get" else self.client.get(url)
                    if name in open_to_all and method == "get":
                        self.assertEqual(response.status_code, 200)
                    elif name == "layer-master-action":
                        self.assertIn(response.status_code, (400, 403, 405))
                    else:
                        self.assertIn(response.status_code, (403, 405), response.content[:300])
        manifest = self.data(self.get("manifest"))
        self.assertEqual((manifest["sections"], manifest["dashboard"], manifest["primary"], manifest["shortcut"]),
                         ([], None, None, None))
        self.assertEqual(self.data(self.get("summary")), [])

    def test_report_choices_need_a_report_and_customer_names_need_the_sales_report(self):
        self.clerk(layer_daily_record_list="view")
        for name in ("farms", "flocks", "customers", "breeds", "statuses"):
            self.assertEqual(self.get(f"lookups/{name}/").status_code, 403, name)
        self.clerk("reader", layer_mortality_report="view")
        self.assertEqual(self.get("lookups/farms/").status_code, 200)
        self.assertEqual(self.get("lookups/customers/").status_code, 403)
        self.clerk("seller", layer_sales_report="view")
        self.assertEqual(self.get("lookups/customers/").status_code, 200)

    def test_view_only_on_the_phone_changes_nothing(self):
        record = LayerDailyRecord.objects.create(date=date(2026, 3, 12), flock=self.flock, shed=self.shed)
        self.clerk(layer_daily_record_list="view", layer_farm_list="view")
        refused = [
            self.send("docs/daily_record/", self.record_body(date="2026-03-14")),
            self.client.put(f"{BASE}/docs/daily_record/{record.pk}/", "{}", content_type="application/json"),
            self.client.delete(f"{BASE}/docs/daily_record/{record.pk}/"),
            self.send(f"docs/daily_record/{record.pk}/action", {"action": "submit"}),
            self.client.post(f"{BASE}/docs/daily_record/{record.pk}/attachments", {}),
            self.client.delete(f"{BASE}/docs/daily_record/{record.pk}/attachments?attachment=1"),
            self.send("masters/farm/", {"name": "New"}),
            self.client.put(f"{BASE}/masters/farm/{self.farm.pk}/", "{}", content_type="application/json"),
            self.client.delete(f"{BASE}/masters/farm/{self.farm.pk}/"),
        ]
        self.assertEqual([r.status_code for r in refused], [403] * len(refused))
        record.refresh_from_db()
        self.assertEqual(record.status, "draft")
        self.assertTrue(LayerFarm.objects.filter(pk=self.farm.pk).exists())
