"""The printed Growing Charges settlement on the phone: the website's Print page, behind the Print tick."""
from user.models import GroupTabPermission

from .test_phone_gc_lists import GCListTestCase


class GCSettlementPrintTests(GCListTestCase):
    def url(self, side="A"):
        return f"/api/v1/broiler/gc-settlements/print/{self.settlements[side].id}"

    def test_the_page_is_the_websites_without_its_toolbar(self):
        response = self.phone.get(self.url())
        self.assertEqual(response.status_code, 200, response.content)
        body = response.json()["data"]
        self.assertEqual(body["name"], f"GC-{self.settlements['A'].settlement_code}")
        self.assertIn(self.settlements["A"].settlement_code, body["html"])
        self.assertNotIn("window.print()", body["html"])
        self.assertNotIn("toolbar", body["html"].split("<style")[-1].split("</style>")[-1])
        self.assertIn("kind: 'sheet'", body["html"])

    def test_it_needs_the_print_tick(self):
        GroupTabPermission.objects.filter(group=self.role, tab_code="gc_settlement").update(can_print=False)
        self.assertEqual(self.phone.get(self.url()).status_code, 403)

    def test_only_a_settlement_in_reach_is_printed(self):
        self.limit("farm", "A")
        self.assertEqual(self.phone.get(self.url("A")).status_code, 200)
        self.assertEqual(self.phone.get(self.url("B")).status_code, 404)

    def test_an_unknown_settlement_is_not_found(self):
        self.assertEqual(self.phone.get("/api/v1/broiler/gc-settlements/print/999999").status_code, 404)

    def test_the_permissions_list_says_who_may_print_here(self):
        listed = self.phone.get("/api/v1/auth/permissions").json()["data"]["print_tabs"]
        self.assertIn("gc_settlement", listed)
        GroupTabPermission.objects.filter(group=self.role, tab_code="gc_settlement").update(can_print=False)
        from django.core.cache import cache
        cache.clear()
        self.assertNotIn("gc_settlement", self.phone.get("/api/v1/auth/permissions").json()["data"]["print_tabs"])
