import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from core.models import SpecificationRow
from integrations.kompas.assembly import KompasAssemblyReader, KompasComponent
from ui.assembly_tree import AssemblyTree


class TreeTests(unittest.TestCase):
    def test_unresolved_parts_are_tree_only(self):
        from config.settings import AppSettings
        from core.models import AssemblyScan
        from services.specification import DetailsReport

        parts = [SimpleNamespace(Reference=i, FileName="lost.m3d", Name="Вал", Marking="P",
                                 IsLayoutGeometry=False, IsBillet=False, CreateSpcObjects=True,
                                 Excluded=i == 3) for i in range(4)]
        component = KompasComponent(Mock(), Path("."))
        with (
            patch.dict("sys.modules", {"win32com.client": SimpleNamespace(Dispatch=lambda obj: obj)}),
            patch.object(KompasAssemblyReader, "cast", side_effect=lambda obj, iid: obj),
            patch.object(KompasAssemblyReader, "indexed_property", side_effect=parts),
            patch.object(Path, "is_file", return_value=False),
        ):
            missing = component._missing_parts(SimpleNamespace(Count=4), {0}, Path("."))
        self.assertEqual(len(missing), 1)
        self.assertEqual(missing[0].quantity, 2)
        unit = SpecificationRow("A", "Узел", 1, False, missing_children=missing)
        settings = AppSettings()
        settings.remember_tree("A.a3d", AssemblyScan([unit], ()), None)
        scan, _ = settings.restore_tree("A.a3d")
        self.assertEqual(scan.rows[0].missing_children, missing)
        self.assertEqual(DetailsReport(scan.rows).total_quantity, 0)

    def test_missing_assembly_is_a_leaf_and_missing_document_is_visible(self):
        child = SpecificationRow("P", "Вал", 1, True, file_path="P.m3d")
        missing = SpecificationRow("A", "Узел", 2, False, (child,), file_path="A.a3d",
                                   attached_documents=("A.cdw",))
        body = SpecificationRow("B", "Тело", 1, True, is_body=True)
        root = SpecificationRow("R", "Сборка", 1, False, (body, missing), attached_documents=("R.cdw",))
        table = Mock()
        table.insert.side_effect = iter(range(10))
        table.get_children.return_value = ()
        icons = dict.fromkeys(["assembly", "part", "document"])
        with patch("ui.assembly_tree._create_tree_icons", return_value=icons):
            tree = AssemblyTree(table)
            tree.reset(False)
            tree._insert_rows("", [root], 1, lambda path: path.name not in {"A.a3d", "R.cdw"})
        self.assertEqual(tree.documents, {1: "R.cdw"})
        self.assertEqual(tree.rows, {0: root, 2: missing, 3: body})
        self.assertEqual([c.kwargs["tags"] for c in table.insert.call_args_list],
                         [(), ("missing",), ("missing",), ()])
        self.assertEqual(table.insert.call_args_list[2].args[0], 0)

    def test_other_product_keeps_only_own_documents(self):
        part = SpecificationRow("P", "Вал", 3, True)
        unit = SpecificationRow("A", "Привод", 2, False, (part,), section=" Прочие изделия ",
                                file_path="A.a3d", attached_documents=("A.cdw",))
        table = Mock()
        table.insert.side_effect = iter(range(10))
        table.get_children.return_value = ()
        icons = dict.fromkeys(["other_product", "document", "part"])
        with patch("ui.assembly_tree._create_tree_icons", return_value=icons):
            tree = AssemblyTree(table)
            tree.reset(False)
            self.assertEqual(tree._insert_rows("", [unit], 1, lambda path: True), (0, 2))
            self.assertEqual(list(tree.rows.values()), [unit])
            self.assertEqual(list(tree.documents.values()), ["A.cdw"])
            self.assertEqual(tree._insert_rows("", [unit], 1, lambda path: False), (0, 0))

    def test_model_links_hidden_but_missing_components_red(self):
        missing = SpecificationRow("", "Узел", 1, False, file_path="Сборка.a3d")
        parent = SpecificationRow("", "Модель", 1, False, missing_children=(missing,),
                                  attached_documents=("Сборка.a3d", "Вал.M3D", "Модель.cdw"))
        table = Mock()
        table.insert.side_effect = iter(range(8))
        table.get_children.return_value = ()
        with patch("ui.assembly_tree._create_tree_icons", return_value=dict.fromkeys(["assembly", "document"])):
            tree = AssemblyTree(table)
            tree.reset(False)
            tree._insert_rows("", [parent], 1, lambda path: path.suffix == ".cdw")
        self.assertEqual(tree.documents, {1: "Модель.cdw"})
        self.assertEqual(tree.rows[2], missing)
        self.assertEqual(table.insert.call_args.kwargs["tags"], ("missing",))

    def test_sort_by_marking_or_display_name(self):
        rows = tuple(SpecificationRow(code, name, 1, True) for code, name in (
            ("Д10", "А"), ("", "Вал 10"), ("Д2", "Я"), ("  ", "вал 2"), ("Д2", "Б"),
        ))
        parent = SpecificationRow("", "Узел", 1, False, rows, attached_documents=("Д10.cdw", "Д2.cdw"))
        table = Mock()
        table.insert.side_effect = iter(range(8))
        table.get_children.return_value = ()
        with patch("ui.assembly_tree._create_tree_icons", return_value=dict.fromkeys(["assembly", "part", "document"])):
            tree = AssemblyTree(table)
            tree.reset(False)
            tree._insert_rows("", [parent], 1, lambda path: True)
        self.assertEqual(list(tree.documents.values()), ["Д2.cdw", "Д10.cdw"])
        self.assertEqual([r.name for r in tree.rows.values()], ["Узел", "вал 2", "Вал 10", "Б", "Я", "А"])

    def test_nested_order_and_documents(self):
        sections = ["Материалы", "Прочие изделия", "Стандартные изделия", "Детали", "Сборочные единицы"]
        rows = tuple(SpecificationRow("", s, 1, s != sections[-1], section=s) for s in sections)
        parent = SpecificationRow("", "Узел", 2, False, rows, attached_documents=("a.cdw",))
        table = Mock()
        table.insert.side_effect = iter(range(10))
        table.get_children.return_value = ()
        icons = dict.fromkeys(["assembly", "part", "standard_product", "other_product", "material", "document"])
        with patch("ui.assembly_tree._create_tree_icons", return_value=icons):
            tree = AssemblyTree(table)
            tree.reset(False)
            tree._insert_rows("", [parent], 1, lambda path: True)
        self.assertEqual(tree.documents, {1: "a.cdw"})
        self.assertEqual([r.name for r in tree.rows.values()], ["Узел", *reversed(sections)])

    def test_excluded_part_and_body(self):
        root = Mock(FileName="", Reference=10, Detail=False, Parts=SimpleNamespace(Count=2))
        parts = [SimpleNamespace(Excluded=False, IsLayoutGeometry=False, IsBillet=False,
                                 CreateSpcObjects=flag) for flag in (False, True)]
        bodies = [SimpleNamespace(Parent=root, BodyId=i, IsSolid=True, CreateSpcObjects=flag,
                                  Marking="B", Name="Body", Properties="<infObject/>")
                  for i, flag in enumerate((False, True))]
        root._oleobj_.Invoke.return_value = bodies
        client = SimpleNamespace(Dispatch=lambda obj: obj)
        with (
            patch.dict("sys.modules", {"win32com.client": client, "pythoncom": Mock()}),
            patch.object(KompasAssemblyReader, "cast", side_effect=lambda obj, iid: obj),
            patch.object(KompasAssemblyReader, "indexed_property", return_value=parts),
        ):
            part, body = KompasComponent(root, Path(".")).children()
            self.assertIs(part._dispatch, parts[1])
            self.assertIs(body._dispatch, bodies[1])
            self.assertEqual((body.marking, body.name), ("B", "Body"))
