from decimal import Decimal
from unittest import TestCase
from unittest.mock import Mock
from xml.etree import ElementTree

from core.models import SpecificationRow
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
        self.assertEqual((row.quantity, row.unit), (2.5, "мл"))
        row = _row(props, "K", "нет данных", ())
        self.assertIsNone(MaterialsReport([row]).rows[0].quantity)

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
