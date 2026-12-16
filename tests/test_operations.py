from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import Mock, patch

from core.models import AssemblyScan, SpecificationRow
from core.structure import ProjectIndex
from services.write_scope import ProjectWriteScope
from services.operations import ProjectOperations, batch_sources, export_name, run_files


class OperationTests(TestCase):
    def setUp(self):
        temp = TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name).resolve() / "project"
        self.folder.mkdir()
        self.scope = ProjectWriteScope(self.folder)
        self.ops = ProjectOperations(Mock())

    def test_branch_and_whole_project(self):
        root, part, drawing, spec, external = [
            self.folder / name for name in ("R.a3d", "P.m3d", "P.cdw", "R.spw", "../X.cdw")
        ]
        for path in (root, part, drawing, spec, external):
            path.touch()
        row = SpecificationRow("P", "P", 5, True, file_path=str(part),
                               attached_documents=(str(drawing), str(external)))
        branch = SpecificationRow("A", "A", 3, False, (row,))
        scan = AssemblyScan([branch, row], (str(spec),))
        index = ProjectIndex.build(root, scan)
        self.assertEqual(batch_sources(scan, index, branch, "pdf", self.scope), [drawing])
        self.assertEqual(batch_sources(scan, index, None, "stamp", self.scope), [drawing, spec])
        self.assertEqual(batch_sources(scan, index, None, "dxf", self.scope), [part])

    def test_continue_after_error(self):
        action = Mock(side_effect=[ValueError("broken"), None])
        done, errors = run_files(["a", "a", "b"], action)
        self.assertEqual(done, ["b"])
        self.assertEqual(errors, ["a: broken"])

    def test_export_protects_existing_and_external_files(self):
        existing = self.folder / "P.pdf"
        existing.touch()
        self.ops.export = Mock()
        for template in ({}, {"pdf": "../outside"}):
            done, errors = self.ops.export_many([self.folder / "P.cdw"], self.folder, "pdf", template, self.scope)
            self.assertFalse(done)
            self.assertEqual(len(errors), 1)
        self.ops.export.assert_not_called()
        self.assertEqual(export_name(Path("P.spw"), "pdf", {}), "P СП.pdf")

    @patch("services.operations.DrawingFiller")
    def test_fill_only_internal_once(self, filler):
        path = self.folder / "P.cdw"
        done, errors = self.ops.fill([path, path, self.folder.parent / "X.cdw"], {}, False, self.scope)
        self.assertEqual(done, [path])
        self.assertEqual(len(errors), 1)
        filler.return_value.fill.assert_called_once_with(path, {}, False, scope=self.scope)

    @patch("services.operations.verify_files", return_value=[])
    @patch("services.operations.FileCheckRepair")
    def test_repair_reloads_renamed_assembly_after_rebuild_failure(self, repair, verify):
        old, new = self.folder / "old.a3d", self.folder / "new.a3d"
        repair.return_value.apply.return_value = new, 1, []
        scan = AssemblyScan([], ())
        self.ops.project.read.side_effect = [scan, RuntimeError("rebuild"), scan]
        target, count, notes, updated, _ = self.ops.repair(old, None, [], [], None, None)
        self.assertEqual((target, count, updated), (new, 1, scan))
        self.assertIn("rebuild", notes[0])
        verify.assert_called_with(new, scan)
