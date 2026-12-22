from contextlib import nullcontext
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from core.models import AssemblyScan, SpecificationRow
from services import documents
from services.project_manager import ProjectManager
from services.specification import DetailsReport


class LiveUpdates(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve() / "Проект.a3d"
        self.path = self.root.with_suffix(".m3d")
        self.part = SpecificationRow("001", "Вал", 2, True, section="Детали",
                                     file_path=str(self.path), mass_kg=1.5)

    def test_mass_of_first_occurrence_times_nested_quantity(self):
        other = replace(self.part, mass_kg=2)
        self.assertEqual(self.part, other)
        assembly = SpecificationRow("000", "Узел", 3, False, (self.part, other))
        report = DetailsReport([assembly, replace(other, note="Запас", mass_kg=None)])
        self.assertEqual(len(report.rows), 2)
        self.assertEqual(report.total_mass, 18)
        self.assertEqual(report.missing_mass, 1)

    def test_update_all_occurrences_of_one_execution(self):
        project = ProjectManager(Mock())
        project.path = self.root
        other = replace(self.part, execution=1)
        assembly = SpecificationRow("000", "Узел", 3, False, (replace(self.part), other))
        project.set_scan(AssemblyScan([self.part, assembly], ()))
        project.apply_snapshots({(self.path, -1, None): dict(material="Сталь", unsaved=True)})
        first, parent = project.scan.rows
        self.assertEqual(first.material, "Сталь")
        self.assertTrue(parent.children[0].unsaved)
        self.assertIs(parent.children[1], other)

    def test_direct_documents_only(self):
        part = replace(self.part, attached_documents=("Вал.cdw", "Узел.a3d", "деталь.m3d"))
        other = SpecificationRow("", "Привод", 1, False, (replace(part, attached_documents=("Скрытый.cdw",)),),
                                 section="Прочие изделия", file_path=str(self.root.parent / "Привод.a3d"))
        scan = AssemblyScan([part, other], ("Вал.cdw", "Проект.spw"))
        self.assertEqual(documents.attached_paths(self.root, scan),
                         [self.root.parent / "Вал.cdw", self.root.with_suffix(".spw")])

    def test_multiple_sheets(self):
        sheets = [SimpleNamespace(Format=SimpleNamespace(Format=i, FormatMultiplicity=1)) for i in [4, 2, 4]]
        doc = SimpleNamespace(LayoutSheets=SimpleNamespace(Count=len(sheets)))
        with patch.object(documents.api, "managed_document", return_value=nullcontext((doc, True))), \
             patch.object(documents.api, "indexed_property", side_effect=lambda s, k, i: sheets[i]), \
             patch("win32com.client.Dispatch", side_effect=lambda x: x), \
             patch.object(documents.KompasAssemblyReader, "cast", return_value=SimpleNamespace(Properties="<root/>")):
            row, _ = documents.read_document(Mock(), self.root.with_suffix(".cdw"))
        self.assertEqual(row.counts, {"А4": 2, "А2": 1})

    def test_cache_and_force_refresh(self):
        path = self.root.with_suffix(".cdw")
        path.touch()
        with patch.object(documents.api, "connected_application", side_effect=lambda: nullcontext(Mock())), \
             patch.object(documents, "read_document", return_value=(documents.Document(path), True)) as reader:
            _, cache = documents.read_documents([path], {})
            documents.read_documents([path], cache)
            reader.assert_called_once()
            documents.read_documents([path], cache, force=True)
            self.assertEqual(reader.call_count, 2)

