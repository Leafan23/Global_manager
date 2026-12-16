from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from validation.file_check import CheckIssue, FileCheckResult, IssueKind
from validation.file_check_repair import FileCheckRepair
from integrations.kompas.assembly import AssemblyScan


class FileCheckRepairTests(TestCase):
    def test_only_selected_issue_kind_is_applied(self):
        with TemporaryDirectory() as folder:
            assembly = Path(folder) / "assembly.a3d"
            drawing = Path(folder) / "drawing.cdw"
            assembly.touch()
            drawing.touch()
            scan = AssemblyScan([], (str(drawing),), "A1")
            issues = (
                CheckIssue(IssueKind.FILE_NAME, "Неверное имя"),
                CheckIssue(IssueKind.STAMP_MARKING, "Пустое обозначение"),
            )
            result = FileCheckResult(drawing, ("A1",), issues)
            renamed = drawing.with_stem("A1")
            with (
                patch("validation.file_check_repair.KompasFileRenamer") as renamer,
                patch("validation.file_check_repair.DrawingFiller") as filler,
            ):
                renamer.return_value.rename.return_value = (renamed, 1, ())
                _, applied, notes = FileCheckRepair().apply(assembly, scan, [result], {IssueKind.FILE_NAME})
            self.assertEqual((applied, notes), (1, []))
            renamer.return_value.rename.assert_called_once()
            filler.assert_not_called()
