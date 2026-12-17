import unittest
from types import SimpleNamespace
from unittest.mock import Mock
from core.progress import with_progress
from core.structure import iter_occurrences
from integrations.excel.specification import LengthReport

from services.specification import DetailsReport, PurchaseReport, SpecificationBuilder, SpecificationRow


class SpecificationTests(unittest.TestCase):
    def test_purchased_assembly_is_a_single_report_item(self):
        part = SpecificationRow("P", "Вал", 2, True, section="Детали", material="Сталь",
                                length_mm=100, mass_kg=1.5, manufacturing_method="Точение")
        bolt = SpecificationRow("", "Болт", 3, True, section="Стандартные изделия")
        nested = SpecificationRow("A", "Узел", 4, False, (part, bolt))
        purchased = SpecificationRow("B", "Привод", 5, False, (nested,), section=" Прочие изделия ")
        rows = [purchased, part]
        self.assertEqual(len(list(iter_occurrences(rows))), 5)
        detail, = DetailsReport(rows).rows
        self.assertEqual((detail.quantity, detail.mass_kg, detail.manufacturing_method), (2, 1.5, "Точение"))
        purchase, = PurchaseReport(rows).rows
        self.assertEqual((purchase.name, purchase.quantity), ("Привод", 5))
        self.assertEqual(LengthReport(rows).total_length_mm, 200)

    def test_grouped_reports_keep_all_model_paths_and_parent_path_for_bodies(self):
        purchased = [
            SpecificationRow("P1", "Клапан", 1, True, section="Прочие изделия", file_path=path)
            for path in (r"C:\project\one.m3d", r"C:\project\two.m3d")
        ]
        body = SpecificationRow("", "Тело", 1, True, section="Детали", is_body=True)
        subassembly = SpecificationRow("A1", "Узел", 1, False, (body,), file_path=r"C:\project\A1.a3d")

        purchase, = PurchaseReport(purchased).rows
        detail, = DetailsReport([subassembly], r"C:\project\top.a3d").rows

        self.assertEqual(purchase.quantity, 2)
        self.assertEqual(purchase.file_paths, (r"C:\project\one.m3d", r"C:\project\two.m3d"))
        self.assertEqual(detail.file_paths, (r"C:\project\A1.a3d",))

    def test_details_report_counts_nested_parts_and_preserves_properties(self):
        part = SpecificationRow("P1", "Пластина", 4, True, section="Детали",
                                material="Сталь", mass_kg=0.25, note="Грунтовать")
        other_material = SpecificationRow("P1", "Пластина", 1, True, section="Детали",
                                          material="Алюминий", mass_kg=0.1)
        purchase = SpecificationRow("P1", "Пластина", 50, True, section="Прочие изделия")
        body = SpecificationRow("", "Тело", 2, True, section="Детали", is_body=True,
                                material="Сталь", mass_kg=0.05, note="Зачистить")
        assembly = SpecificationRow("A1", "Узел", 3, False, (part, purchase, body), section="Детали")

        report = DetailsReport([assembly, other_material])

        self.assertEqual(
            {(row.marking, row.name, row.material, row.mass_kg, row.note): row.quantity
             for row in report.rows},
            {("P1", "Пластина", "Сталь", 0.25, "Грунтовать"): 12,
             ("P1", "Пластина", "Алюминий", 0.1, ""): 1,
             ("", "Тело", "Сталь", 0.05, "Зачистить"): 6},
        )
        self.assertEqual(report.total_quantity, 19)

    def test_purchase_report_keeps_different_component_notes_separate(self):
        rows = [
            SpecificationRow("A", "Клапан", 2, True, section="Прочие изделия", note="Вариант 1"),
            SpecificationRow("A", "Клапан", 3, True, section="Прочие изделия", note="Вариант 1"),
            SpecificationRow("A", "Клапан", 4, False, section="Прочие изделия", note="Вариант 2"),
        ]

        report = PurchaseReport(rows)

        self.assertEqual({row.note: row.quantity for row in report.rows},
                         {"Вариант 1": 5, "Вариант 2": 4})

    def test_purchase_report_groups_items_across_nested_branches(self):
        valve = SpecificationRow("V1", "Клапан", 4, True, section="Прочие изделия")
        fitting = SpecificationRow("", "Штуцер", 2, True, section="Стандартные изделия")
        ordinary_part = SpecificationRow("V1", "Клапан", 20, True, section="Детали")
        middle = SpecificationRow("M1", "Узел", 2, False, (valve, fitting))
        outer = SpecificationRow("A1", "Сборка", 3, False, (middle, ordinary_part))
        direct = SpecificationRow("V1", "Клапан", 1, True, section="Стандартные изделия")
        purchased_assembly = SpecificationRow("B1", "Насос", 2, False, section="Прочие изделия")

        report = PurchaseReport([outer, direct, purchased_assembly])

        self.assertEqual({(row.marking, row.name): row.quantity for row in report.rows},
                         {("V1", "Клапан"): 25, ("", "Штуцер"): 12, ("B1", "Насос"): 2})
        self.assertEqual(report.total_quantity, 39)

    def test_purchase_report_can_be_empty(self):
        part = SpecificationRow("A", "Деталь", 2, True, section="Детали")
        obsolete_section = SpecificationRow("B", "Изделие", 3, True, section="Покупные изделия")
        report = PurchaseReport([part, obsolete_section])

        self.assertEqual(report.rows, [])
        self.assertEqual(report.total_quantity, 0)

    def test_counts_each_occurrence_in_repeated_subassemblies(self):
        bolt = SimpleNamespace(detail=True, marking="М8", name="Болт", source="bolt.m3d",
                               section="Стандартные изделия", note="", material="", mass_kg=0.0,
                               is_body=False, attached_documents=(), sheet_formats="")
        subassembly = Mock(detail=False, marking="СБ1", source="unit.a3d",
                           section="Сборочные единицы", note="", is_body=False, attached_documents=(),
                           sheet_formats="")
        subassembly.name = "Узел"
        subassembly.children.return_value = [bolt] * 4
        root = Mock()
        root.children.return_value = [subassembly] * 3

        updates = []
        rows = with_progress(lambda: SpecificationBuilder().build(root), updates.append)
        self.assertEqual(updates, [(i, None) for i in range(1, 16)])

        self.assertEqual(len(rows), 1)
        self.assertEqual((rows[0].name, rows[0].quantity, rows[0].detail),
                         ("Узел", 3, False))
        bolt_row, = rows[0].children
        self.assertEqual((bolt_row.marking, bolt_row.name, bolt_row.quantity),
                         ("М8", "Болт", 4))

    def test_keeps_subassemblies_with_different_contents_separate(self):
        bolt = SimpleNamespace(detail=True, marking="М8", name="Болт", source="bolt.m3d",
                               section="Стандартные изделия", note="", material="", mass_kg=0.0,
                               is_body=False, attached_documents=(), sheet_formats="")
        assemblies = [Mock(detail=False, marking="СБ1", source="unit.a3d",
                           section="Сборочные единицы", note="", is_body=False,
                           attached_documents=(), sheet_formats="") for _ in range(2)]
        for quantity, assembly in enumerate(assemblies, start=1):
            assembly.name = "Узел"
            assembly.children.return_value = [bolt] * quantity
        root = Mock()
        root.children.return_value = assemblies

        rows = SpecificationBuilder().build(root)

        self.assertEqual([row.quantity for row in rows], [1, 1])
        self.assertEqual(sorted(row.children[0].quantity for row in rows), [1, 2])

    def test_keeps_unnumbered_parts_from_different_files_separate(self):
        left = SimpleNamespace(detail=True, marking="", name="Пластина", source="left.m3d",
                               section="Детали", note="", material="", mass_kg=0.0, is_body=False,
                               attached_documents=(), sheet_formats="")
        right = SimpleNamespace(detail=True, marking="", name="Пластина", source="right.m3d",
                                section="Детали", note="", material="", mass_kg=0.0, is_body=False,
                                attached_documents=(), sheet_formats="")
        root = Mock()
        root.children.return_value = [left, right]

        rows = SpecificationBuilder().build(root)

        self.assertEqual([row.quantity for row in rows], [1, 1])

    def test_preserves_paths_and_sections_for_equal_markings(self):
        root = Mock()
        root.children.return_value = [
            SimpleNamespace(detail=True, marking="A", name="Пластина", source=path,
                            section=section, note="", material="", mass_kg=0.0, is_body=False,
                            attached_documents=(), sheet_formats="")
            for path, section in [
                (r"C:\project\one.m3d", "Детали"),
                (r"C:\project\two.m3d", "Детали"),
                (r"C:\project\two.m3d", "Покупные изделия"),
            ]
        ]

        rows = SpecificationBuilder().build(root)

        self.assertEqual({(row.file_path, row.section, row.quantity) for row in rows},
                         {(part.source, part.section, 1) for part in root.children.return_value})
