import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from xml.etree import ElementTree

from integrations.kompas.properties import KompasModelProperties, ModelProperties
from services.write_scope import ProjectWriteScope


class ModelPropertiesTests(unittest.TestCase):
    def setUp(self):
        self.store = KompasModelProperties()
        self.path = Path("model.m3d")
        self.original = ModelProperties("P1", "Пластина", "Детали", "Текст")
        self.document = Mock(Changed=False, ReadOnly=False, PathName=str(self.path.resolve()))
        self.scope = ProjectWriteScope.from_assembly(self.path)
        self.document.Save.return_value = None
        self.root = SimpleNamespace()
        self.write = Mock()

    def test_apply_writes_only_modified_fields_and_saves(self):
        desired = ModelProperties("P2", "Пластина", "Детали", "")
        with patch.object(self.store, "_read", side_effect=[self.original, desired]), patch.object(
            self.store, "_writer", return_value=self.write
        ):
            self.assertTrue(self.store._apply(self.document, self.root, self.path, self.original, desired, self.scope))

        self.assertEqual([call.args for call in self.write.call_args_list], [(4.0, "P2"), (7.0, "")])
        self.document.Save.assert_called_once_with()

    def test_stale_form_does_not_save(self):
        stale = ModelProperties("OLD", "Пластина", "Детали", "Текст")
        with patch.object(self.store, "_read", return_value=self.original):
            with self.assertRaises(RuntimeError):
                self.store._apply(self.document, self.root, self.path, stale, self.original, self.scope)
        self.document.Save.assert_not_called()

    def test_execution_mismatch_blocks_writing(self):
        manager = Mock(CurrentEmbodimentIndex=0, EmbodimentCount=2)
        manager.GetEmbodimentMarking.return_value = "P1-01"
        with patch.object(self.store._reader, "cast", return_value=manager):
            with self.assertRaisesRegex(ValueError, "другое исполнение"):
                self.store._execution(self.root, 1, "P1-01")
            manager.SetCurrentEmbodiment.assert_not_called()

    def test_legacy_execution_is_resolved_by_designation(self):
        manager = Mock(CurrentEmbodimentIndex=1, EmbodimentCount=2)
        manager.GetEmbodimentMarking.side_effect = ["P1", "P1-01"]
        with patch.object(self.store._reader, "cast", return_value=manager):
            self.assertEqual(self.store._execution(self.root, -1, "P1-01"), 1)

    def test_reverts_modified_fields_if_a_write_fails(self):
        desired = ModelProperties("P2", "Другое имя", "Детали", "Текст")
        self.write.side_effect = [None, RuntimeError("write failed"), None, None]
        with patch.object(self.store, "_read", return_value=self.original), patch.object(
            self.store, "_writer", return_value=self.write
        ):
            with self.assertRaisesRegex(RuntimeError, "write failed"):
                self.store._apply(self.document, self.root, self.path, self.original, desired, self.scope)
        self.assertEqual([call.args for call in self.write.call_args_list],
                         [(4.0, "P2"), (5.0, "Другое имя"), (5.0, "Пластина"), (4.0, "P1")])
        self.document.Save.assert_not_called()

    def test_section_payload_contains_the_standard_section_number(self):
        xml = self.store._section_xml("Прочие изделия", None)
        document = ElementTree.fromstring(xml)
        self.assertEqual(document.tag, "document")
        self.assertEqual(document.find("property[@id='sectionNumb']").get("value"), "30")
