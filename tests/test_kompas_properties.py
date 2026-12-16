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
