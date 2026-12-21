from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from unittest import TestCase
from unittest.mock import Mock, patch

from core.models import AssemblyScan, SpecificationRow
from integrations.kompas.assembly import KompasAttachments
from integrations.kompas.rename import KompasFileRenamer
from services.operations import ProjectOperations
from validation.engine import reverse_results, validate
from validation.file_check import CheckIssue, FileCheckResult, IssueKind as K
from validation.file_check_repair import FileCheckRepair
from validation.naming import Naming


class RepairTests(TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.source = self.root / "ГКЮШ.ТЕСТ01.00.00.000.a3d"
        self.source.touch()
        self.policy = Naming("ГКЮШ", "ТЕСТ01", 2, True)
        self.part = self.root / "ГКЮШ.ТЕСТ01.00.00.001новая.m3d"
        self.part.touch()
        self.stop = Event()
        self.row = FileCheckResult(self.part, (), (CheckIssue(K.FILE_NAME, "Ошибка"),))

    def run_repair(self):
        return ProjectOperations(Mock()).repair(
            self.source, None, {self.part}, {K.FILE_NAME}, None, None, self.policy, stop_event=self.stop)

    @patch("services.operations.verify_files")
    @patch("services.operations.FileCheckRepair.apply")
    def test_persistent_issue(self, apply, verify):
        verify.return_value = [self.row]
        apply.return_value = self.source, 1, []
        _, count, _, _, rows = self.run_repair()
        self.assertEqual(apply.call_count, 3)
        self.assertEqual(count, 0)
        self.assertEqual(rows[0].status, "error")
        self.assertIn(f"Не получилось исправить ({K.FILE_NAME.value})", rows[0].issues[0])

    @patch("services.operations.verify_files")
    @patch("services.operations.FileCheckRepair.apply")
    def test_retry_ends_when_resolved(self, apply, verify):
        verify.side_effect = [[self.row], [self.row], []]
        apply.return_value = self.source, 1, []
        self.assertEqual(self.run_repair()[1], 1)
        self.assertEqual(apply.call_count, 2)

    @patch("services.operations.verify_files")
    @patch("services.operations.FileCheckRepair.apply")
    def test_stop_before_retry(self, apply, verify):
        verify.return_value = [self.row]
        def finish(*args, **kwargs):
            self.stop.set()
            return self.source, 1, []
        apply.side_effect = finish
        outcome = self.run_repair()
        self.assertEqual(outcome[1], 1)
        self.assertIsNone(outcome[-1])
        apply.assert_called_once()

    @patch("validation.file_check_repair.detach_link")
    def test_stop_between_tasks(self, detach):
        detach.side_effect = lambda *args: self.stop.set()
        row = FileCheckResult(self.part, (), tuple(CheckIssue(K.DETACH, name, True, self.root / name)
                                                   for name in ("1.spw", "2.spw")))
        _, count, _ = FileCheckRepair().apply(self.source, AssemblyScan([], ()), [row], {K.DETACH},
                                              stop_event=self.stop)
        self.assertEqual(count, 1)
        detach.assert_called_once()

    @patch("validation.engine.occurrence_checks", return_value=({}, {}))
    def test_occupied_in_both_directions(self, _):
        target = self.root / "ГКЮШ.ТЕСТ01.00.00.001.m3d"
        target.write_bytes(b"original")
        part = SpecificationRow(target.stem, "Деталь", 1, True, file_path=str(self.part),
                                section="Детали", sheet_formats="БЧ")
        rows = validate(self.source, AssemblyScan([part], (), self.policy.root), self.policy)
        for view in (rows, reverse_results(rows)):
            row = next(r for r in view if r.path == self.part)
            self.assertEqual(row.status, "error")
            self.assertEqual([i.kind for i in row.issues], [K.NAME_CONFLICT])
        with self.assertRaises(FileExistsError):
            KompasFileRenamer().rename(self.source, self.part, target.stem, ())
        self.assertEqual(target.read_bytes(), b"original")
        self.assertTrue(self.part.exists())

    def test_only_direct_specifications(self):
        doc = Mock()
        reader = KompasAttachments(Mock(), Mock(), doc, self.source)
        spec = str(self.source.with_suffix(".spw"))
        drawing = str(self.source.with_suffix(".cdw"))
        reader._document_specifications = Mock(return_value=((spec, spec), False))
        reader._read_drawing_specifications = Mock(return_value=(("other.spw",), True))
        self.assertEqual(reader._complete_links((drawing,), doc, self.root), (drawing, spec))
