from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from openpyxl import Workbook

from core.models import SpecificationRow
from integrations.excel.purchase import build_purchase
from integrations.kompas.properties import KompasModelProperties, ModelProperties
from services.specification import PurchaseReport


class SupplyTests(TestCase):
    def setUp(self):
        self.store = KompasModelProperties()
        self.store._reader.cast = Mock()
        self.base = ModelProperties("P", "Реле", "Прочие изделия", "")
        self.store._read = Mock(return_value=self.base)
        self.doc = Mock(ReadOnly=False, Changed=False)
        self.scope = Mock()
        self.props = [SimpleNamespace(Name=" Код   ПРОДУКЦИИ ", value="")]

        def manager(_, method, document, *args):
            if method == "GetProperties":
                return list(self.props)
            if method == "AddProperty":
                prop = SimpleNamespace(value="", Update=lambda: True)
                prop._oleobj_ = prop
                self.props.append(prop)
                return prop
            if method == "RemoveProperty":
                self.props.remove(args[0])
                return True
            self.fail(method)

        def write(_, prop, value):
            prop.value = value
            return True

        self.store._manager_call = manager
        self.store._get_method = lambda _, prop: prop.value if prop else ""
        self.store._set_method = write

    def apply(self, before, after):
        client = SimpleNamespace(Dispatch=lambda obj: obj)
        with patch.dict("sys.modules", {"pythoncom": Mock(), "win32com.client": client}):
            return self.store._apply(self.doc, Mock(), Path("P.m3d"), before, after, self.scope, edit_supply=True)

    def test_create_once_reuse_by_name_and_clear(self):
        desired = replace(self.base, product_code="00123", supply_document="ТУ 25", supplier="Завод")
        self.assertTrue(self.apply(self.base, desired))
        self.assertEqual(len(self.props), 3)
        self.assertEqual([p.value for p in self.props], ["00123", "ТУ 25", "Завод"])
        self.assertFalse(self.apply(desired, desired))
        self.scope.save_document.assert_called_once()
        self.assertTrue(self.apply(desired, self.base))
        self.assertEqual([p.value for p in self.props], ["", "", ""])

    def test_missing_fields_created_even_if_empty(self):
        self.assertTrue(self.apply(self.base, self.base))
        self.assertEqual([p.Name for p in self.props[1:]], ["Обозначение документа на поставку", "Поставщик"])

    def test_save_failure_undoes_new_and_existing_fields(self):
        self.scope.save_document.return_value = False
        with self.assertRaises(RuntimeError):
            self.apply(self.base, replace(self.base, product_code="0123", supplier="Завод"))
        self.assertEqual(len(self.props), 1)
        self.assertEqual(self.props[0].value, "")

    def test_other_sections_do_not_create_fields(self):
        self.base = replace(self.base, section="Детали")
        self.store._read.return_value = self.base
        self.assertFalse(self.apply(self.base, self.base))
        self.assertEqual(len(self.props), 1)

    def test_group_and_export(self):
        a = SpecificationRow("", "Реле", 2, True, section="Прочие изделия",
                             product_code="00123", supply_document="ТУ 25", supplier="А")
        report = PurchaseReport([a, a, replace(a, supplier="Б")])
        self.assertEqual([(r.supplier, r.quantity) for r in report.rows], [("А", 4), ("Б", 2)])
        book = Workbook()
        build_purchase(book, [(r.name, r.marking, r.note, report.gost[r.key], r.product_code,
                               r.supply_document, r.supplier) for r in report.rows])
        self.assertEqual([c.value for c in book.active[2][2:5]], ["00123", "ТУ 25", "А"])
        self.assertEqual(book.active["C2"].data_type, "s")
