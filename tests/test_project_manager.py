import unittest
from pathlib import Path
from unittest.mock import patch

from config.settings import AppSettings
from core.models import AssemblyScan, SpecificationRow
from services.project_manager import ProjectManager


class ProjectManagerTests(unittest.TestCase):
    def setUp(self):
        self.settings = AppSettings()
        self.project = ProjectManager(self.settings)

    def test_external_readers(self):
        for suffix, reader, method in (
            (".XLSX", "ExcelSpecification", "read"),
            (".SLDASM", "SolidWorksAssemblyReader", "scan_with_documents"),
        ):
            path = Path("project" + suffix)
            with self.subTest(path=path), patch("services.project_manager." + reader) as factory:
                read = getattr(factory.return_value, method)
                self.assertIs(self.project.read(path), read.return_value)
                read.assert_called_once_with(path)

    def test_kompas_preserves_scan_and_manual_methods(self):
        path = Path("root.a3d")
        self.settings.templates["manufacturing"] = {"rules": [["steel", "sheet", "laser"]]}
        part = SpecificationRow("001", "part", 3, True, material="steel", first_operation="sheet")
        root = SpecificationRow("000", "assembly", 2, False, children=(part,),
                                manufacturing_method="manual", material="steel", first_operation="sheet")
        scan = AssemblyScan([root], ("root.cdw",), "000", ("warning",), frozenset({"root.cdw"}))
        with patch("services.project_manager.KompasAssemblyReader.scan_with_documents",
                   return_value=scan) as read:
            result = self.project.read(path, refresh_sources=True, embodiment=2)
            read.assert_called_once_with(path, refresh_sources=True, embodiment=2)
        self.assertEqual(result.rows[0].manufacturing_method, "manual")
        self.assertEqual(result.rows[0].children[0].manufacturing_method, "laser")
        self.assertEqual(part.manufacturing_method, "")
        self.assertEqual(result.attached_documents, scan.attached_documents)
        self.assertEqual(result.drawings_with_specification, scan.drawings_with_specification)
        self.assertEqual(result.warnings, scan.warnings)

    def test_reset_clears_detected_codes(self):
        scan = AssemblyScan([], (), "COMP.PROJ.00.00.000")
        self.project.set_scan(scan)
        self.assertIs(self.project.scan, scan)
        self.assertEqual(self.project.detected_codes, ("COMP", "PROJ"))
        self.project.set_scan(None)
        self.assertIsNone(self.project.scan)
        self.assertIsNone(self.project.detected_codes)
