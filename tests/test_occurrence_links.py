from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from core.models import AssemblyScan, SpecificationRow
from validation.engine import K, validate
from validation.naming import Naming
from validation.file_check_repair import verify_files


class OccurrenceLinkTests(TestCase):
    def setUp(self):
        root = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.owner = root / "ABC.00.00.000.a3d"
        self.child = root / "ABC.00.00.001.m3d"
        self.owner.touch()
        self.child.touch()
        part = SpecificationRow(self.child.stem, "Вал", 2, True, file_path=str(self.child),
                                section="Детали", sheet_formats="БЧ")
        self.scan = AssemblyScan([part], (), self.owner.stem)

    def check(self, marking, linked):
        states = {
            self.owner: (self.owner.stem, [(self.child, self.child.stem, flag) for flag in (True, linked)]),
            self.child: (marking, []),
        }
        with patch("validation.engine.model_state", side_effect=lambda path, _: states[path]) as read:
            results = validate(self.owner, self.scan, Naming("ABC", hierarchical=True))
            self.assertEqual(read.call_count, 2)
        row = next(r for r in results if r.path == self.child)
        return {i.kind: i for i in row.issues}

    def test_disabled_even_when_equal(self):
        issues = self.check(self.child.stem, False)
        self.assertEqual(set(issues), {K.OCCURRENCE_LINK})
        self.assertEqual(issues[K.OCCURRENCE_LINK].target, self.owner)
        self.assertTrue(issues[K.OCCURRENCE_LINK].automatic)

    def test_stale_and_filename_independent(self):
        issues = self.check("ABC.01.00.001", True)
        self.assertEqual(set(issues), {K.OCCURRENCE_STALE, K.FILE_NAME})
        self.assertEqual(issues[K.FILE_NAME].target, "ABC.01.00.001")
        self.assertEqual(self.scan.rows[0].marking, self.child.stem)

    def test_linked_matching(self):
        self.assertFalse(self.check(self.child.stem, True))

    @patch("validation.engine.rebuild_occurrences", return_value=True)
    def test_check_saves_each_parent_once_bottom_up(self, rebuild):
        sub = self.owner.with_name("ABC.01.00.000.a3d")
        sub.touch()
        second = sub.with_name("ABC.01.00.002.m3d")
        second.touch()
        rows = (self.scan.rows[0], SpecificationRow(second.stem, "Ось", 1, True, file_path=str(second)))
        scan = AssemblyScan([SpecificationRow(sub.stem, "Узел", 1, False, rows, file_path=str(sub))],
                            (), self.owner.stem)
        states = {
            self.owner: (self.owner.stem, [(sub, "old", True)]),
            sub: (sub.stem, [(self.child, "old", True)] * 2 + [(second, "old", True)]),
            self.child: (self.child.stem, []), second: (second.stem, []),
        }
        saved = set()
        with patch("validation.engine.model_state", side_effect=lambda path, _: states[path]):
            results = verify_files(self.owner, scan, policy=Naming(), rebuilt=saved)
        self.assertEqual([call.args[0] for call in rebuild.call_args_list], [sub, self.owner])
        self.assertEqual(rebuild.call_args_list[0].args[1], {self.child: self.child.stem, second: second.stem})
        self.assertEqual(saved, {sub, self.owner})
        self.assertFalse(any(i.kind == K.OCCURRENCE_STALE for r in results for i in r.issues))

    @patch("validation.engine.rebuild_occurrences", side_effect=RuntimeError("Ошибка КОМПАСа"))
    def test_unsuccessful_rebuild_is_manual(self, rebuild):
        states = {self.owner: (self.owner.stem, [(self.child, "old", True)]),
                  self.child: (self.child.stem, [])}
        with patch("validation.engine.model_state", side_effect=lambda path, _: states[path]):
            results = verify_files(self.owner, self.scan, policy=Naming())
        issue, = [i for r in results for i in r.issues if i.kind == K.OCCURRENCE_STALE]
        self.assertFalse(issue.automatic)
        self.assertIn("Ошибка КОМПАСа", issue)

    @patch("validation.engine.rebuild_occurrences")
    def test_no_write_for_external_or_unlinked_components(self, rebuild):
        external = Path(self.enterContext(TemporaryDirectory())).resolve() / "outside.m3d"
        external.touch()
        self.scan.rows.append(SpecificationRow("outside", "Ось", 1, True, file_path=str(external)))
        states = {self.owner: (self.owner.stem, [(self.child, "old", False), (external, "old", True)]),
                  self.child: (self.child.stem, []), external: ("outside", [])}
        with patch("validation.engine.model_state", side_effect=lambda path, _: states[path]):
            results = verify_files(self.owner, self.scan, policy=Naming())
        rebuild.assert_not_called()
        self.assertTrue(any(i.kind == K.OCCURRENCE_LINK for r in results for i in r.issues))
