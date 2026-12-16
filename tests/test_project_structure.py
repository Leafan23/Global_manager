import unittest
from collections import Counter
from dataclasses import replace
from pathlib import Path, PureWindowsPath

from config.settings import AppSettings
from core.models import AssemblyScan, SpecificationRow
from core.structure import ProjectIndex
from validation.file_check import FileCheck
from services.project_manager import ProjectManager
from services.specification import DetailsReport


ROOT = PureWindowsPath(r"C:\project\root.a3d")
PART = SpecificationRow("P", "Plate", 3, True, section="Детали", file_path=r"C:\project\P.m3d")


class ProjectStructureTests(unittest.TestCase):
    def test_nested_quantities_and_windows_path_identity(self):
        first = SpecificationRow("A", "A", 2, False, (PART,), file_path="A.a3d")
        other = replace(PART, file_path="../p.M3D", quantity=4)
        second = SpecificationRow("B", "B", 5, False, (other,), file_path="sub/B.a3d")
        scan = AssemblyScan([first, second], ())
        index = ProjectIndex.build(ROOT, scan)
        group = index.by_model[PureWindowsPath(PART.file_path)]
        self.assertEqual({i.parent.row.name: i.quantity for i in group}, {"A": 6, "B": 20})
        self.assertEqual(DetailsReport(scan.rows).total_quantity, 26)
        self.assertEqual(len(index.by_model), 4)

    def test_shared_drawing_and_distinct_models_with_same_filename(self):
        shared = str(ROOT.with_suffix(".cdw"))
        first = replace(PART, attached_documents=(shared,))
        second = replace(first, file_path="other/P.m3d")
        index = ProjectIndex.build(ROOT, AssemblyScan([first, second], (shared,)))
        self.assertEqual(index.document_owners[PureWindowsPath(shared)],
                         {ROOT, PureWindowsPath(PART.file_path), ROOT.parent / "other/P.m3d"})

    def test_check_once_per_path_per_run_without_losing_conflicts(self):
        calls = Counter()

        def exists(path):
            calls[path] += 1
            return True

        part = replace(PART, attached_documents=("P.cdw",))
        scan = AssemblyScan([part, replace(part, marking="Q")], (), "root")
        index = ProjectIndex.build(ROOT, scan)
        for count in (1, 2):
            results = FileCheck().run(str(ROOT), scan, exists=exists, index=index)
            self.assertEqual(len(results), 3)
            self.assertEqual({r.designations for r in results if r.path != ROOT}, {("P", "Q")})
            self.assertEqual(set(calls.values()), {count})

    def test_reset_and_excel_rows_without_files(self):
        manager = ProjectManager(AppSettings())
        manager.path = Path("root.a3d")
        manager.set_scan(AssemblyScan([PART], ()))
        self.assertEqual(len(manager.index.by_model), 2)
        manager.set_scan(None)
        self.assertIsNone(manager.index)
        manager.path = Path("list.xlsx")
        manager.set_scan(AssemblyScan([replace(PART, file_path="", is_body=True)], ()))
        self.assertFalse(manager.index.by_model)
        self.assertEqual(manager.index.occurrences[0].quantity, 3)
