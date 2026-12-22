from decimal import Decimal
from dataclasses import replace
from pathlib import PureWindowsPath
from unittest import TestCase
from unittest.mock import Mock
from xml.etree import ElementTree

from core.models import AssemblyScan, SpecificationRow
from config.settings import AppSettings
from services.project_manager import ProjectManager
from validation.engine import check_material_units
from validation.file_check import FileCheckResult, IssueKind
from integrations.excel.specification import ExcelSpecification
from integrations.kompas.product_extras import _row
from services.materials import MaterialsReport
from ui.assembly_tree import AssemblyTree


def material(value, unit="м", name="Канат"):
    return SpecificationRow("", name, value, True, section="Материалы", unit=unit)


class MaterialTests(TestCase):
    def test_rope_across_assemblies(self):
        first = SpecificationRow("1", "Узел", 1, False, (material(5),))
        second = SpecificationRow("2", "Узел", 1, False, (material(2),))
        purchased = SpecificationRow("", "Привод", 1, False, (first,), section="Прочие изделия")
        row, = MaterialsReport([first, second, purchased]).rows
        self.assertEqual((row.quantity, row.unit), (7, "м"))

    def test_nested_quantities_and_dimensions(self):
        group = SpecificationRow("", "Узел", 3, False, (material(0.1),))
        rows = MaterialsReport([group, material(20, "см"), material(5, "г"),
                                material(1, "кг"), material(250, "мл"), material(1, "л"),
                                material(2, "")]).rows
        self.assertEqual({r.unit: r.quantity for r in rows},
                         {"м": Decimal("0.5"), "кг": Decimal("1.005"), "л": Decimal("1.25"), "": 2})

    def test_xml_and_link_value(self):
        props = ElementTree.fromstring('<root><property id="SPCSection" value="Материалы"/>'
                                       '<property id="name" value="Клей"/>'
                                       '<property id="quantity" value="5" unit="мл"/></root>')
        row = _row(props, "K", "2,5", ())
        self.assertEqual((row.quantity, row.unit), (2.5, ""))
        ElementTree.SubElement(props, "property", id="note", value="л с запасом")
        row = _row(props, "K", "2,5 мл", ())
        self.assertEqual((row.quantity, row.unit, row.note), (2.5, "л", "л с запасом"))
        row = _row(props, "K", "нет данных", ())
        self.assertIsNone(MaterialsReport([row]).rows[0].quantity)

    def test_unknown_units_stay_separate(self):
        project = ProjectManager(AppSettings())
        rows = [SpecificationRow("", "Узел", count, False, (replace(material(2), note=note),))
                for count, note in [(1, ""), (3, "С запасом"), (4, "метры")]]
        scan, _ = project.with_units(AssemblyScan(rows, ()))
        self.assertEqual([(r.quantity, r.unit) for r in MaterialsReport(scan.rows).rows],
                         [(2, ""), (6, ""), (8, "")])

    def test_custom_units_and_restore(self):
        project = ProjectManager(AppSettings(options={"material_units": ["бухт"]}))
        rows = [replace(material(2), note="Бухт с запасом"), replace(material(5), note="м")]
        scan, _ = project.with_units(AssemblyScan(rows, ()))
        self.assertEqual([r.unit for r in scan.rows], ["бухт", ""])
        project._settings.options.clear()
        scan, _ = project.with_units(scan)
        self.assertEqual([r.unit for r in scan.rows], ["", "м"])

    def test_check_owner_and_manual_error(self):
        root = PureWindowsPath("C:/П/Головная.a3d")
        owner = root.with_name("Узел.a3d")
        spec, drawing = owner.with_suffix(".spw"), owner.with_suffix(".cdw")
        items = (material(1), replace(material(3), note="С запасом"),
                 replace(material(1), note="м текст"), replace(material(1), note="бухт"))
        group = SpecificationRow("", "Узел", 2, False, items, file_path=owner.name,
                                 attached_documents=(spec.name, drawing.name))
        scan = AssemblyScan([group, replace(group, section="Прочие изделия", file_path="Другой.a3d")],
                            (), drawings_with_specification=frozenset([str(drawing)]),
                            material_units=("м", "бухт"))
        for paths, target in [([root, owner, spec, drawing], spec), ([root, owner, drawing], drawing),
                              ([root, owner], owner)]:
            results = check_material_units(root, scan, [FileCheckResult(p, (), ()) for p in paths])
            failed, = [r for r in results if r.issues]
            self.assertEqual((failed.path, failed.status), (target, "error"))
            first, second = failed.issues
            self.assertEqual(first.kind, IssueKind.MATERIAL_UNIT)
            self.assertFalse(first.automatic)
            self.assertIn("Не указана", first)
            self.assertIn("С запасом", second)

    def test_excel_supports_both_forms(self):
        scan = ExcelSpecification().read_rows([
            ("Позиция", "Раздел", "Наименование", "К-ВО", "Ед. изм."),
            ("1", "Материалы", "Клей", "2,5 мл", ""),
            ("2", "Материалы", "Клей", 5, "мл"),
        ])
        row, = MaterialsReport(scan.rows).rows
        self.assertEqual((row.quantity, row.unit), (Decimal("7.5"), "мл"))

    def test_tree_shows_unit_without_counting_pieces(self):
        tree = AssemblyTree.__new__(AssemblyTree)
        tree._table, tree.rows, tree.excel = Mock(), {}, False
        tree._tree_icons = {"material": ""}
        self.assertEqual(tree._insert_rows("", [material(0.1)], 3, None), (0, 0))
        self.assertEqual(tree._table.insert.call_args.kwargs["values"][4], "0,3 м")
