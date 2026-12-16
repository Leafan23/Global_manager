import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from integrations.kompas.assembly import AssemblyScan
from services.inventory import (
    DocumentSuggestion, InventoryResult, attach_suggested_document, check_inventory,
    recycle_unused_file, scan_project_inventory,
)
from services.specification import SpecificationRow


class ProjectInventoryTests(unittest.TestCase):
    def test_explicit_scope_suggestions_and_completeness_gate(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary) / "project"
            root.mkdir()
            assembly = root / "assembly.a3d"
            detail = root / "piece.m3d"
            drawing = root / "part.cdw"
            unused = root / "old.m3d"
            external = root.parent / "library.m3d"
            for path in (assembly, detail, drawing, unused, external):
                path.touch()
            scan = AssemblyScan([
                SpecificationRow("PART", "Piece", 1, True, file_path=str(detail), section="Детали"),
                SpecificationRow("LIB", "Library", 1, True, file_path=str(external), section="Стандартные изделия"),
            ], ())
            report = check_inventory(root, assembly, scan)
            self.assertEqual(report.external_references, (external,))
            self.assertEqual(report.unused_candidates, ())
            suggestion = next(item for item in report.document_suggestions if item.model_path == detail)
            self.assertEqual(suggestion.candidates, (drawing,))
            complete = check_inventory(root, assembly, scan, references_complete=True)
            self.assertEqual(complete.unused_candidates, (unused,))

    def test_folder_reader_protects_references_from_other_documents_and_requires_success(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            assembly = root / "main.a3d"
            model = root / "model.m3d"
            drawing = root / "drawing.cdw"
            for path in (assembly, model, drawing):
                path.touch()
            scan = AssemblyScan([], ())
            with patch("services.inventory._read_project_links", return_value={model}) as read:
                complete = scan_project_inventory(root, assembly, scan)
                self.assertEqual(set(read.call_args.args[0]), {assembly, model, drawing})
            self.assertEqual(complete.unused_candidates, (drawing,))
            with patch("services.inventory._read_project_links", side_effect=RuntimeError("read failed")):
                incomplete = scan_project_inventory(root, assembly, scan)
            self.assertEqual(incomplete.unused_candidates, ())
            self.assertTrue(incomplete.warnings)

    def test_recycle_checks_report_again_and_only_queues_an_eligible_file(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            assembly = root / "main.a3d"
            target = root / "unused.m3d"
            target.touch()
            scan = AssemblyScan([], ())
            report = InventoryResult((), (), (), ())
            with patch("services.inventory.scan_project_inventory", return_value=report):
                with patch("services.inventory._recycle_file") as recycle:
                    with self.assertRaises(RuntimeError):
                        recycle_unused_file(root, assembly, scan, target)
                    recycle.assert_not_called()
            report = InventoryResult((), (target,), (), ())
            with patch("services.inventory.scan_project_inventory", return_value=report):
                with patch("services.inventory._recycle_file") as recycle:
                    recycle_unused_file(root, assembly, scan, target)
                    recycle.assert_called_once_with(target)

    def test_attachment_requires_explicit_suggestion_candidate(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            model = root / "detail.m3d"
            offered = root / "detail.cdw"
            other = root / "other.cdw"
            for path in (model, offered, other):
                path.touch()
            suggestion = DocumentSuggestion(model, ".cdw", (offered,), ("detail.cdw",))
            with patch("services.inventory._attach_model_document") as attach:
                with self.assertRaises(ValueError):
                    attach_suggested_document(root, suggestion, other)
                attach.assert_not_called()
                attach_suggested_document(root, suggestion, offered)
                self.assertEqual(attach.call_args.args, (model, offered))
                self.assertEqual(attach.call_args.kwargs["scope"].root, root.resolve())


if __name__ == "__main__":
    unittest.main()
