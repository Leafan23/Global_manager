import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from integrations.kompas.assembly import (KompasAssemblyReader, KompasAttachments, KompasBody,
                                          KompasComponent, _SourceProperties)
from services.specification import SpecificationBuilder, DetailsReport


class AssemblyAttachmentTests(unittest.TestCase):
    def test_occurrence_note_overrides_source_and_whitespace_falls_back(self):
        attachments = Mock()
        attachments.note_for_source.return_value = "из файла"
        for filename in ("part.m3d", "unit.a3d"):
            dispatch = SimpleNamespace(FileName=filename, Marking="A")
            for value, expected in (("в сборке", "в сборке"), ("  ", "из файла")):
                obj = KompasComponent(dispatch, Path("."), attachments)
                xml = f'<infObject><property id="note" value="{value}"/></infObject>'
                with patch.object(KompasAssemblyReader, "cast", return_value=SimpleNamespace(Properties=xml)):
                    self.assertEqual(obj.note, expected)
        self.assertEqual(attachments.note_for_source.call_count, 2)

    def test_execution_notes_share_file_cache_without_mixing_values(self):
        attachments = KompasAttachments.__new__(KompasAttachments)
        attachments._reader = Mock()
        attachments._path = Path("root.a3d").resolve()
        attachments._source_cache = {}
        data = _SourceProperties(execution_notes=(("A", "первое"), ("A-01", "второе"), ("A-02", "")))
        with patch.dict("sys.modules", {"pywintypes": SimpleNamespace(com_error=RuntimeError)}), patch.object(attachments, "_read_source", return_value=data) as read:
            for index, code, expected in [(1, "A-01", "второе"), (0, "A", "первое"),
                                          (2, "A-02", ""), (-1, "A-01", "второе"), (-1, "", "")]:
                attachments._reader.cast.return_value.CurrentEmbodimentIndex = index
                self.assertEqual(attachments.note_for_source("part.m3d", Mock(), code), expected)
            read.assert_called_once()

    def test_subassembly_keeps_own_documents_and_ignores_occurrence_links(self):
        source = Path("subassembly.a3d").resolve()
        drawing = source.with_suffix(".cdw")
        attachments = KompasAttachments.__new__(KompasAttachments)
        attachments._manager = Mock()
        with patch.object(attachments, "_source_properties", return_value=SimpleNamespace(
            links=(str(source), str(drawing)),
        )):
            self.assertEqual(attachments.for_component(Mock(), str(source)), (str(drawing),))
        attachments._manager.FindProductObjectByGeometry.assert_not_called()


class SpecificationSectionTests(unittest.TestCase):
    def test_body_section_controls_detail_report(self):
        for xml, section in [
            ('<property id="SPCSection"><property id="sectionName" value="Материалы"/></property>', "Материалы"),
            ('<property id="SPCSection" value="Прочие изделия"/>', "Прочие изделия"),
            ('<property id="SPCSection" value=" "/>', "Детали"),
            ("", "Детали"),
        ]:
            data = SimpleNamespace(Properties=f"<infObject>{xml}</infObject>", Name="Профиль",
                                   Marking="001", Material="Сталь", Mass=1, MassUnits=1)
            body = KompasBody(data, Path("."))
            with self.subTest(section=section), patch.object(KompasAssemblyReader, "cast", return_value=data):
                rows = SpecificationBuilder().build(SimpleNamespace(children=lambda: [body]))
                self.assertEqual(rows[0].section, section)
                self.assertEqual(DetailsReport(rows).total_quantity, int(section == "Детали"))

    def test_reads_note_property_for_parts_and_assemblies(self):
        xml = '<infObject><property id="note" value="Проверить при приёмке"/></infObject>'
        for detail in (True, False):
            component = KompasComponent(SimpleNamespace(Detail=detail), Path("."))
            with patch.object(KompasAssemblyReader, "cast", return_value=SimpleNamespace(Properties=xml)):
                self.assertEqual(component.note, "Проверить при приёмке")

    def section_for(self, *, standard: bool, xml: str) -> str:
        component = KompasComponent(SimpleNamespace(Standard=standard, Detail=True), Path("."))
        with patch.object(KompasAssemblyReader, "cast", return_value=SimpleNamespace(Properties=xml)):
            return component.section

    def test_standard_component_without_section(self):
        self.assertEqual(self.section_for(standard=True, xml="<infObject/>"),
                         "Стандартные изделия")

    def test_standard_component_with_generic_detail_section(self):
        xml = """<infObject><property id="SPCSection">
            <property id="sectionName" value="Детали"/>
            </property></infObject>"""
        self.assertEqual(self.section_for(standard=True, xml=xml), "Стандартные изделия")
        self.assertEqual(self.section_for(standard=False, xml=xml), "Детали")

    def test_preserves_other_section_on_a_standard_component(self):
        xml = """<infObject><property id="SPCSection">
            <property id="sectionName" value="Покупные изделия"/>
            </property></infObject>"""
        self.assertEqual(self.section_for(standard=True, xml=xml), "Покупные изделия")
