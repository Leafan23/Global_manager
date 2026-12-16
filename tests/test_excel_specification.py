import unittest
from pathlib import Path

from integrations.excel.specification import ExcelSpecification, LengthReport


class ExcelSpecificationTests(unittest.TestCase):
    HEADERS = ("ПОЗИЦИЯ", "Имя файла", "К-ВО", "MATERIAL", "ДЛИНА", "Цена", "Цена за метр")

    def test_builds_tree_and_counts_lengths_at_all_levels(self):
        scan = ExcelSpecification().read_rows([
            self.HEADERS,
            ("1", "Узел", 2),
            ("1.1", "Профиль", 3),
            ("1.1.1", "", 4, "Профиль 40\n×40", 500, 300),
            ("2", "", 1, "Профиль 40 ×40", 100, None, 120),
        ])
        self.assertEqual(len(scan.rows), 2)
        self.assertEqual(scan.rows[0].children[0].children[0].quantity, 4)
        row, = LengthReport(scan.rows).rows
        self.assertEqual((row.quantity, row.length_mm), (25, 12100))
        self.assertIsNone(row.price_per_metre)
        self.assertIsNone(row.cost)

    def test_rejects_missing_parent(self):
        with self.assertRaisesRegex(ValueError, "1.2"):
            ExcelSpecification().read_rows([self.HEADERS, ("1.2", "Деталь", 1)])

    def test_imports_models_and_linked_documents_relative_to_the_workbook(self):
        directory = Path("folder")
        sources = ExcelSpecification()
        documents = sources._read_documents(
            [("Позиция", "Путь к файлу"), ("1", "part.cdw"), ("1", "part.cdw")], directory
        )
        scan = sources.read_rows(
            [("Позиция", "К-ВО", "Путь к файлу"), ("1", 1, "part.m3d")],
            directory=directory, documents=documents,
        )
        self.assertEqual(scan.rows[0].file_path, str(directory / "part.m3d"))
        self.assertEqual(scan.rows[0].attached_documents, (str(directory / "part.cdw"),))
