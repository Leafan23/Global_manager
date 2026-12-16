from io import BytesIO
from unittest import TestCase

from openpyxl import Workbook, load_workbook

from core.models import SpecificationRow
from integrations.excel.purchase import build_purchase
from services.specification import PurchaseReport


class PurchaseExportTests(TestCase):
    def test_mixed_sections_and_assembly_quantities(self):
        part = SpecificationRow("", "Реле", 3, True, section="Прочие изделия")
        standard = SpecificationRow("", "Реле", 1, True, section="Стандартные изделия")
        report = PurchaseReport([SpecificationRow("А", "Узел", 2, False, (part,)), standard])
        self.assertEqual(report.total_quantity, 7)
        self.assertEqual(report.gost["", "Реле", ""], {("А", False): 6})

    def test_plain_table(self):
        book = Workbook()
        build_purchase(book, [(f"Реле {n}", "", "=ABC", {("A", False): 2}) for n in range(52)])
        stream = BytesIO()
        book.save(stream)
        sheet, = load_workbook(stream)
        self.assertEqual(sheet.max_row, 53)
        self.assertEqual(sheet.max_column, 11)
        self.assertFalse(sheet.merged_cells.ranges)
        self.assertEqual(sheet["B53"].value, "Реле 51")
        self.assertEqual(sheet["K2"].data_type, "s")
        self.assertEqual(sheet["J2"].value, "=SUM(G2:I2)")
        self.assertFalse(sheet["B2"].has_style)

    def test_split_quantity(self):
        book = Workbook()
        build_purchase(book, [("Реле", "", "", {("А", False): 2, ("Б", True): 1})])
        sheet = book.active
        self.assertEqual(sheet["G2"].value, 2)
        self.assertEqual(sheet["H3"].value, 1)
        self.assertEqual(sheet["J3"].value, "=SUM(G3:I3)")
