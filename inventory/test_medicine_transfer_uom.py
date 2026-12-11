from inventory.models import MedicineTransfer, MedicineTransferItem, UnitOfMeasurement
from inventory.test_chicks_placement_filter import TransferFixture


class MedicineTransferUnitTests(TransferFixture):
    """The register shows what unit each transfer's quantity is in."""

    URL = "/medicine_transfer_api/"

    def setUp(self):
        super().setUp()
        self.kg = UnitOfMeasurement.objects.create(name="Kilogram", symbol="Kg")
        self.nos = UnitOfMeasurement.objects.create(name="Numbers", symbol="Nos")
        self.vaccine = self.item("Newcastle Vaccine", "Vaccines")
        self.powder = self.item("Vitamin Powder", "Supplements")
        self.plain = self.item("Unspecified Tonic", "Tonics")
        for item, uom in ((self.vaccine, self.nos), (self.powder, self.kg)):
            item.storage_uom = uom
            item.save()

    def transfer_of(self, *items):
        header = MedicineTransfer.objects.create(
            date=self.today, from_location_type="warehouse", from_warehouse=self.warehouse,
            to_location_type="farm", to_farm=self.farm)
        for item in items:
            MedicineTransferItem.objects.create(transfer=header, item=item, quantity=5)
        return header

    def uom_of(self, header):
        rows = {row["id"]: row for row in self.client.get(self.URL).json()}
        return rows[header.id]["uom"]

    def test_a_one_item_transfer_shows_its_unit(self):
        self.assertEqual(self.uom_of(self.transfer_of(self.powder)), "Kg")

    def test_a_mixed_transfer_lists_each_unit_once(self):
        header = self.transfer_of(self.vaccine, self.powder, self.vaccine)
        self.assertEqual(self.uom_of(header), "Nos, Kg")

    def test_an_item_without_a_unit_leaves_it_blank(self):
        self.assertEqual(self.uom_of(self.transfer_of(self.plain)), "")

    def test_the_detail_still_carries_each_line_unit(self):
        header = self.transfer_of(self.powder)
        detail = self.client.get("%s%d/" % (self.URL, header.id)).json()
        self.assertEqual([line["unit"] for line in detail["items"]], ["Kg"])

    def test_the_form_and_register_have_the_column(self):
        form = self.client.get("/medicine-transfer/add/").content.decode()
        self.assertIn('<th class="c-fit m-short">UOM</th>', form)
        self.assertIn('class="form-control bg-light uom"', form)
        register = self.client.get("/medicine-transfer/").content.decode()
        self.assertIn("<th>UOM</th>", register)
