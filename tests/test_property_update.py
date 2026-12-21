from dataclasses import replace
from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock

from config.settings import AppSettings
from core.models import AssemblyScan, SpecificationRow
from integrations.kompas.properties import ModelProperties
from services.project_manager import ProjectManager


class PropertyUpdateTests(TestCase):
    def setUp(self):
        self.settings = AppSettings()
        self.project = ProjectManager(self.settings)
        self.project.path = Path("root.a3d").resolve()
        self.project.read = Mock(side_effect=AssertionError("unexpected scan"))
        self.path = self.project.path.with_name("part.m3d")
        self.part = SpecificationRow("P", "Вал", 2, True, file_path=str(self.path),
                                     section="Детали", execution=0)
        self.other = replace(self.part, execution=1)
        branch = SpecificationRow("A", "Узел", 3, False, (replace(self.part, note="В сборке"), self.other))
        self.scan = AssemblyScan([self.part, branch], (), "R", name="Сборка")
        self.project.set_scan(self.scan)

    def test_update_only_selected_execution_and_preserve_local_note(self):
        original = ModelProperties("P", "Вал", "Детали", "")
        updated, _ = self.project.updated_properties(
            self.path, self.part, 0, original, replace(original, name="Ось"))
        first, branch = updated.rows
        self.assertEqual((first.name, first.property_name, first.quantity), ("Ось", "Ось", 2))
        self.assertEqual((branch.children[0].name, branch.children[0].note), ("Ось", "В сборке"))
        self.assertIs(branch.children[1], self.other)
        self.assertEqual(self.part.name, "Вал")
        self.project.set_scan(updated)
        self.assertEqual(len(self.project.index.by_model[self.path]), 3)

    def test_root_fields_survive_cache_restore(self):
        original = ModelProperties("R", "Сборка", "Сборочные единицы", "")
        updated, _ = self.project.updated_properties(
            self.project.path, None, 1, original, replace(original, marking="R1", note="Проверено"))
        self.settings.remember_tree(self.project.path, updated, 1)
        restored, _ = self.settings.restore_tree(self.project.path)
        self.assertEqual((restored.marking, restored.note, restored.execution), ("R1", "Проверено", 1))
        self.assertEqual(restored.rows[1].children[1].execution, 1)
