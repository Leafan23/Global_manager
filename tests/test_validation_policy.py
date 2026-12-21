from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from config.settings import AppSettings
from core.models import AssemblyScan, SpecificationRow
from validation.engine import validate, K
from validation.naming import Naming
from validation.file_check_repair import FileCheckRepair


class ValidationPolicyTests(TestCase):
    @patch("services.operations.verify_files")
    @patch("services.operations.FileCheckRepair")
    def test_select_only_drawing_rename(self, repair, verify):
        from unittest.mock import Mock
        from services.operations import ProjectOperations
        from ui.file_check_window import repair_options
        from validation.file_check import CheckIssue, FileCheckResult

        rows = [FileCheckResult(self.root / name, (), (CheckIssue(K.FILE_NAME, "test"),))
                for name in ("X.CDW", "X.m3d", "X.spw", "X.a3d")]
        actions = {key: label for key, label, active in repair_options(rows) if active}
        self.assertEqual(len(actions), 4)
        self.assertEqual(actions[K.FILE_NAME, ".cdw"], "Переименовать файл чертежа")
        verify.return_value = rows
        repair.return_value.apply.return_value = self.source, 0, []
        ProjectOperations(Mock()).repair(self.source, None, {r.path for r in rows}, {K.FILE_NAME},
                                         None, None, self.policy, rename_types={".cdw"})
        self.assertEqual(repair.return_value.apply.call_args.args[2], rows[:1])

    def setUp(self):
        # These policy fixtures contain empty files, not KOMPAS documents.
        self.enterContext(patch("validation.engine.occurrence_checks", return_value=({}, {})))
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve()
        self.policy = Naming("А", "", 2, True)
        self.source = self.file(self.policy.root + ".a3d")

    def file(self, name):
        path = self.root / name
        path.touch()
        return path

    def part(self, name, marking, **kwargs):
        return SpecificationRow(marking, "Корпус", 1, True, file_path=str(self.file(name)),
                                section="Детали", sheet_formats="БЧ", **kwargs)

    def check(self, *rows, policy=None, docs=()):
        scan = AssemblyScan(list(rows), docs, self.policy.root, name="Блок")
        return {r.path.name: r for r in validate(self.source, scan, policy or self.policy)}

    def test_orders_and_empty_properties(self):
        self.assertEqual([Naming(layout=i).stem("А СБ", "Вал") for i in range(4)],
                         ["А СБ", "Вал", "А СБ - Вал", "Вал - А СБ"])
        self.assertEqual(Naming(layout=3).stem("А", ""), "А")
        self.assertEqual(Naming(layout=2).stem("", "Вал"), "Вал")

    def test_settings_follow_project(self):
        settings = AppSettings()
        policy = Naming("X", "Y", 7, True, 3, "_")
        policy.save(settings, self.source)
        target = self.root / "new.a3d"
        settings.move_designation_codes(self.source, target)
        self.assertEqual(Naming.load(settings, target, None), policy)
        self.assertEqual(Naming.load(settings, self.source, AssemblyScan([], (), self.policy.root)), self.policy)

    def test_arbitrary_depth(self):
        policy = Naming("А", "Б", 6, True)
        parent = policy.root
        for _ in range(7):
            parent = next(policy.children(parent, True))
        self.assertEqual(parent, "А.Б." + "01." * 6 + "100")
        self.assertFalse(list(policy.children(parent, True)))
        self.assertTrue(next(policy.children(parent, False)).endswith("101"))

    def test_free_mode_keeps_filename_check(self):
        item = self.part("X.m3d", "")
        result = self.check(item, policy=Naming(layout=3))["X.m3d"]
        self.assertEqual(result.status, "warning")
        self.assertEqual([i.target for i in result.issues], ["Корпус"])
        self.file("Корпус.m3d")
        self.assertEqual(self.check(item, policy=Naming(layout=3))["X.m3d"].status, "error")

    def test_two_planned_renames_collide(self):
        results = self.check(self.part("X.m3d", "1"), self.part("Y.m3d", "2"), policy=Naming(layout=1))
        self.assertEqual([results[n].status for n in ("X.m3d", "Y.m3d")], ["error", "error"])

    def test_multiple_parents(self):
        part = self.part("А.02.00.001.m3d", "А.02.00.001")
        rows = [SpecificationRow(f"А.0{i}.00.000", "", 1, False, (part,),
                                 file_path=str(self.file(f"{i}.a3d"))) for i in (1, 2)]
        self.assertEqual(self.check(*rows)["А.02.00.001.m3d"].status, "pass")

    def test_keep_or_allocate(self):
        item = self.part("Б.00.00.005.m3d", "Б.00.00.005")
        self.assertEqual(self.check(item)["Б.00.00.005.m3d"].issues[0].target, "А.00.00.005")
        occupied = self.part("Y.m3d", "А.00.00.005")
        self.assertEqual(self.check(item, occupied)["Б.00.00.005.m3d"].issues[0].target, "А.00.00.001")

    @patch("validation.engine.document_info", return_value=("А СБ", "Блок", (), ()))
    @patch("validation.file_check_repair.KompasFileRenamer")
    def test_document_rename_uses_own_properties(self, renamer, info):
        doc = self.file("old.cdw")
        result = self.check(policy=Naming(layout=3), docs=(str(doc),))[doc.name]
        renamer.return_value.rename.return_value = (doc, 1, ())
        FileCheckRepair().apply(self.source, AssemblyScan([], (str(doc),)), [result], {K.FILE_NAME})
        self.assertEqual(renamer.return_value.rename.call_args.args[2], "Блок - А СБ")

    def test_missing_link_requires_one_candidate(self):
        old = self.root / "missing" / "А.00.00.005.m3d"
        scan = AssemblyScan([], (), self.policy.root, missing_children=(
            SpecificationRow("", "", 1, True, file_path=str(old)),))
        def location():
            return next(i for r in validate(self.source, scan, self.policy)
                        for i in r.issues if i.kind == K.LOCATION)
        self.assertFalse(location().automatic)
        new = self.file("А.00.00.005.m3d")
        self.assertEqual(location().target, (old, new))
        (self.root / "other").mkdir()
        self.file("other/А.00.00.005.m3d")
        self.assertFalse(location().automatic)

    def test_attachment_models_ignored_but_tree_components_checked(self):
        old = self.file("OLD.00.00.000.A3D")
        missing = self.root / "OLD.00.00.001.M3D"
        part = self.part("А.00.00.002.m3d", "А.00.00.002", attached_documents=(str(missing),))
        results = self.check(part, docs=(str(old), str(missing)))
        self.assertEqual(set(results), {self.source.name, "А.00.00.002.m3d"})
        self.assertFalse(any(i.kind == K.LOCATION for r in results.values() for i in r.issues))
        scan = AssemblyScan([], (str(missing),), self.policy.root, missing_children=(
            SpecificationRow("", "", 1, True, file_path=str(missing)),))
        issues = [i for r in validate(self.source, scan, self.policy) for i in r.issues]
        self.assertEqual(sum(i.kind == K.LOCATION for i in issues), 1)

    @patch("validation.engine.document_info", return_value=("", "", (), ()))
    def test_old_project_link_uses_local_project_only(self, info):
        policy = Naming("ГКЮШ", "ТСТ02", hierarchical=True)
        old = self.root / "missing" / "ГКЮШ.ТСТ01.01.00.000 СБ.cdw"
        (self.root / "docs").mkdir()
        self.file(old.name)
        self.file("ГКЮШ.ТСТ02.01.00.000.cdw")
        self.file("ГКЮШ.ТСТ02.01.00.000 СБ.spw")
        target = self.file("docs/ГКЮШ.ТСТ02.01.00.000 СБ.cdw")
        def find():
            return next(i for i in self.check(policy=policy, docs=(str(old),))[self.source.name].issues
                        if i.kind == K.LOCATION)
        self.assertEqual(find().target[:2], (old, target))
        self.file(target.name)
        self.assertFalse(find().automatic)

    def test_external_part_from_previous_project(self):
        with TemporaryDirectory() as external:
            old = Path(external).resolve() / "ТСТ01.00.00.001.m3d"
            old.touch()
            local = self.file("ТСТ02.00.00.001.m3d")
            part = SpecificationRow(old.stem, "Вал", 1, True, file_path=str(old), section="Детали")
            result = self.check(part, policy=Naming("ТСТ02"))[self.source.name]
            issue = next(i for i in result.issues if i.kind == K.LOCATION)
            self.assertEqual(issue.target[:2], (old, local))
            self.assertTrue(issue.automatic)

    @patch("validation.file_check_repair.KompasModelProperties")
    def test_blank_parent_before_child(self, store):
        from unittest.mock import Mock
        from dataclasses import replace
        from integrations.kompas.properties import ModelProperties
        from services.operations import ProjectOperations

        part = self.part("X.m3d", "")
        blank = AssemblyScan([part], ())
        parent = replace(blank, marking=self.policy.root)
        done = replace(parent, rows=[replace(part, marking="А.00.00.001")])
        project = Mock()
        project.read.side_effect = [blank, parent, done]
        store.return_value.read.return_value = ModelProperties("", "", "", "")
        result = ProjectOperations(project).repair(
            self.source, None, {self.source, Path(part.file_path)}, {K.MODEL_MARKING}, None, None, self.policy)
        self.assertEqual(result[1:3], (2, []))
        self.assertEqual([call.args[2].marking for call in store.return_value.save.call_args_list],
                         [self.policy.root, "А.00.00.001"])

    def test_free_combined_template_ignores_display_placeholder(self):
        item = self.part("X.m3d", "ABC", property_name="")
        result = self.check(item, policy=Naming(layout=2))["X.m3d"]
        self.assertEqual(result.issues[0].target, "ABC")

    def test_mixed_severity_preserves_automatic_action(self):
        result = self.check(policy=Naming(layout=1))[self.source.name]
        self.assertEqual(result.status, "error")
        self.assertEqual([i.kind for i in result.issues if i.automatic], [K.FILE_NAME])

    @patch("validation.engine.document_info")
    def test_find_unattached_drawing_with_document_code(self, info):
        doc = self.file(self.policy.root + " СБ.cdw")
        info.return_value = (self.policy.root + " СБ", "Блок", (), ())
        result = self.check()[self.source.name]
        issue = next(i for i in result.issues if i.kind == K.DRAWING_MISSING)
        self.assertEqual(issue.target.candidates, (doc,))

    def test_purchased_subtree_and_execution_excluded(self):
        part = self.part("P.m3d", "X")
        sub = SpecificationRow("S", "Узел", 1, False, (part,), file_path=str(self.file("S.a3d")))
        purchase = SpecificationRow("B", "Насос", 1, False, (sub,), section="Прочие изделия")
        variant = self.part("V.m3d", "X-01", execution=1)
        self.assertEqual(set(self.check(purchase, variant)), {self.source.name})
        self.assertIn("P.m3d", self.check(purchase, part))

    def test_nonzero_root_and_parent_only(self):
        scan = AssemblyScan([self.part("X.m3d", "А.03.02.001")], (), "А.03.02.000")
        results = validate(self.source, scan, self.policy)
        self.assertFalse(any(i.kind == K.LEVEL for r in results for i in r.issues))

    def test_reverse_both_and_ambiguous(self):
        from validation.engine import reverse_results
        item = self.part("P - Вал.m3d", "X")
        results = self.check(item, policy=Naming(layout=2))
        row, = reverse_results([results["P - Вал.m3d"]])
        self.assertEqual(row.issues[0].target[1], ("P", "Вал"))
        self.assertIsNone(Naming(layout=2).from_filename("X - Y - Z", "", ""))

    @patch("validation.engine.document_info")
    def test_foreign_drawing_rebuild_then_rename_in_both_directions(self, info):
        from validation.engine import reverse_results
        doc = self.file("Б.00.00.000 СБ.cdw")
        info.return_value = (doc.stem, "Узел", (), (), self.source)
        row = self.check(docs=(str(doc),))[doc.name]
        self.assertEqual([i.kind for i in row.issues], [K.DRAWING_PROJECT])
        self.assertTrue(row.issues[0].automatic)
        info.return_value = ("А.00.00.000 СБ", "Узел", (), (), self.source)
        row = self.check(docs=(str(doc),))[doc.name]
        for result in (row, reverse_results([row])[0]):
            issue, = result.issues
            self.assertEqual(issue.kind, K.FILE_NAME)
            self.assertEqual(issue.target, "А.00.00.000 СБ")

    @patch("validation.engine.document_info")
    def test_drawing_needs_current_parent(self, info):
        doc = self.file("Б.00.00.000 СБ.cdw")
        info.return_value = (doc.stem, "Узел", (), (), self.source)
        scan = AssemblyScan([], (str(doc),), "Б.00.00.000")
        row = next(r for r in validate(self.source, scan, self.policy) if r.path == doc)
        issue, = row.issues
        self.assertEqual(issue.kind, K.DRAWING_PROJECT)
        self.assertFalse(issue.automatic)
        self.assertIn(self.source.name, issue)

    @patch("validation.engine.document_info")
    def test_specification_preserves_numeric_part_and_document_code(self, info):
        doc = self.file("ГКЮШ.ТСТ01.02.03.00.100 СП.spw")
        info.return_value = (doc.stem, "Узел", (), (), None)
        policy = Naming("ГКЮШ", "ТСТ02", hierarchical=True)
        row = self.check(policy=policy, docs=(str(doc),))[doc.name]
        issue, = row.issues
        self.assertEqual(issue.kind, K.SPEC_PROJECT)
        self.assertTrue(issue.automatic)
        self.assertEqual(issue.target, (doc.stem, "ГКЮШ.ТСТ02.02.03.00.100 СП"))
        free = self.check(policy=Naming("ГКЮШ", "ТСТ02"), docs=(str(doc),))[doc.name]
        self.assertFalse(free.issues)

    @patch("validation.engine.document_info")
    def test_wrong_view_defers_drawing_name_until_recheck(self, info):
        from validation.file_check import CheckIssue
        from validation.engine import reverse_results
        doc = self.file(self.policy.root + ".cdw")
        wrong = CheckIssue(K.VIEW_SOURCE, "Другой источник", True, self.root / "old.a3d")
        info.return_value = ("OLD", "Блок", (wrong,), ())
        row = self.check(docs=(str(doc),))[doc.name]
        for result in (row, reverse_results([row])[0]):
            self.assertEqual([i.kind for i in result.issues], [K.VIEW_SOURCE])
        info.return_value = (self.policy.root, "Блок", (), ())
        self.assertFalse(self.check(docs=(str(doc),))[doc.name].issues)
        info.return_value = ("OLD", "Блок", (), ())
        self.assertEqual(self.check(docs=(str(doc),))[doc.name].issues[0].kind, K.FILE_NAME)

    @patch("services.operations.verify_files")
    @patch("services.operations.FileCheckRepair")
    def test_bulk_repair_does_not_overwrite_refreshed_drawing(self, repair, verify):
        from unittest.mock import Mock
        from services.operations import ProjectOperations
        from validation.file_check import CheckIssue, FileCheckResult
        doc = self.file("test.cdw")
        other = self.file("other.m3d")
        def result(path, kind):
            return FileCheckResult(path, (), (CheckIssue(kind, "test", True),))
        verify.side_effect = [[result(doc, K.VIEW_SOURCE), result(other, K.FROM_FILE)],
                              [result(doc, K.FROM_FILE), result(other, K.FROM_FILE)],
                              [result(doc, K.FROM_FILE)]]
        apply = repair.return_value.apply
        apply.return_value = self.source, 1, []
        ProjectOperations(Mock()).repair(self.source, None, {doc, other}, {K.VIEW_SOURCE, K.FROM_FILE},
                                         None, None, self.policy)
        self.assertEqual([[r.path for r in call.args[2]] for call in apply.call_args_list], [[doc], [other]])

    @patch("validation.engine.document_info")
    def test_detach_only_after_required_documents_found(self, info):
        doc, spec = self.file("root.cdw"), self.file("root.spw")
        extra = self.root / "other.spw"
        info.return_value = ("A", "B", (), ((extra, 0), (spec, 1), (self.source, 2)))
        incomplete = self.check(docs=(str(doc),))
        self.assertFalse(any(i.kind == K.DETACH for i in incomplete[doc.name].issues))
        complete = self.check(docs=(str(doc), str(spec)))
        self.assertEqual([i.target for i in complete[doc.name].issues if i.kind == K.DETACH], [extra])

    @patch("validation.file_check_repair.KompasModelProperties")
    def test_reverse_updates_both_model_fields(self, store):
        from validation.engine import reverse_results
        from integrations.kompas.properties import ModelProperties
        part = self.part("P - Вал.m3d", "X")
        result = self.check(part, policy=Naming(layout=2))["P - Вал.m3d"]
        store.return_value.read_selected.return_value = (ModelProperties("X", "Корпус", "Детали", ""), 0)
        _, count, notes = FileCheckRepair().apply(self.source, AssemblyScan([part], ()),
                                                  reverse_results([result]), {K.FROM_FILE})
        self.assertEqual((count, notes), (1, []))
        saved = store.return_value.save.call_args.args[2]
        self.assertEqual((saved.marking, saved.name), ("P", "Вал"))

    def test_filename_before_numbering(self):
        item = self.part("А.00.00.001.m3d", "Б.01.01.002")
        result = self.check(item)["А.00.00.001.m3d"]
        self.assertEqual([i.kind for i in result.issues], [K.FILE_NAME])
        self.assertIn("Имя файла не соответствует обозначению", result.issues[0].reverse)

    def test_project_marking_wins_over_foreign_model_filename(self):
        from validation.engine import reverse_results
        for ext, number in ((".m3d", "02.00.001"), (".a3d", "02.00.000")):
            old = "ТСТ01." + number + ext
            marking = "ТСТ02." + number
            row = SpecificationRow(marking, "Фланец", 1, ext == ".m3d",
                                   file_path=str(self.file(old)), sheet_formats="БЧ")
            result = self.check(row, policy=Naming("ТСТ02", hierarchical=True))[old]
            for view in (result, reverse_results([result])[0]):
                rename = next(i for i in view.issues if i.kind == K.FILE_NAME)
                self.assertEqual(rename.target, marking)
                self.assertTrue(rename.automatic)
                self.assertFalse(any(i.kind == K.FROM_FILE for i in view.issues))

    def test_project_priority_respects_layout_and_free_mode(self):
        from validation.engine import reverse_results
        name = "Корпус - ГКЮШ.ТСТ01.00.00.001.m3d"
        part = self.part(name, "ГКЮШ.ТСТ02.00.00.001")
        for hierarchical, expected in ((True, K.FILE_NAME), (False, K.FROM_FILE)):
            policy = Naming("ГКЮШ", "ТСТ02", hierarchical=hierarchical, layout=3)
            row = self.check(part, policy=policy)[name]
            self.assertEqual(reverse_results([row])[0].issues[0].kind, expected)

    def test_parent_filename_in_message(self):
        name = "А.01.00.002.m3d"
        issue = self.check(self.part(name, "А.01.00.002"))[name].issues[0]
        self.assertEqual(issue.kind, K.LEVEL)
        self.assertIn(self.source.name, issue)

    @patch("validation.engine.document_info")
    def test_foreign_candidates_never_opened(self, info):
        policy = Naming("ГКЮШ", "ТЕСТ01", 2, True)
        for prefix in ("ГКЮШ.ТЕСТ02", "ГКЮШ.ТЕСТ010"):
            self.file(prefix + ".00.00.000.spw")
        self.file("ГКЮШ.ТЕСТ01.00.00.000.spw")
        info.return_value = (policy.root, "", (), ())
        results = validate(self.source, AssemblyScan([], (), policy.root), policy)
        issue = next(i for r in results for i in r.issues if i.kind == K.SPECIFICATION_MISSING)
        self.assertEqual(issue.target.candidates, (self.root / (policy.root + ".spw"),))
        info.assert_not_called()

    @patch("validation.engine.document_info")
    def test_drawing_with_old_project_marking_uses_filename(self, info):
        old = self.root / "Б.00.00.001.cdw"
        new = self.file("А.00.00.001.cdw")
        part = SpecificationRow(old.stem, "Фланец", 1, True, section="Детали",
                                file_path=str(new.with_suffix(".m3d")))
        new.with_suffix(".m3d").touch()
        info.return_value = (old.stem, "Фланец", (), ())
        issues = self.check(part)["А.00.00.001.m3d"].issues
        missing = next(i for i in issues if i.kind == K.DRAWING_MISSING)
        self.assertEqual(missing.target.candidates, (new,))
        self.assertTrue(missing.automatic)
        from dataclasses import replace
        linked = replace(part, attached_documents=(str(old),))
        issues = self.check(linked)["А.00.00.001.m3d"].issues
        self.assertFalse(any(i.kind == K.FILE_NAME for i in issues))
        restored = replace(part, attached_documents=(str(new),))
        refreshed = self.check(restored)["А.00.00.001.m3d"]
        self.assertEqual([i.kind for i in refreshed.issues], [K.FILE_NAME])
        self.assertEqual(refreshed.issues[0].reverse.kind, K.FROM_FILE)
        self.assertFalse(any(i.kind == K.DRAWING_MISSING for i in issues))
        location = next(i for i in issues if i.kind == K.LOCATION)
        self.assertEqual(location.target[:2], (old, new))
        self.assertTrue(location.automatic)
        (self.root / "other").mkdir()
        self.file("other/" + new.name)
        issues = self.check(linked)["А.00.00.001.m3d"].issues
        self.assertFalse(any(i.automatic for i in issues if i.kind in {K.LOCATION, K.DRAWING_MISSING}))

    @patch("validation.engine.document_info")
    def test_existing_broken_specification_link_has_one_repair(self, info):
        old = self.root / "Б.00.00.000.spw"
        new = self.file(self.policy.root + ".spw")
        info.return_value = ("Б.00.00.000", "", (), ())
        issues = self.check(docs=(str(old),))[self.source.name].issues
        self.assertFalse(any(i.kind == K.SPECIFICATION_MISSING for i in issues))
        location = next(i for i in issues if i.kind == K.LOCATION)
        self.assertEqual(location.target[:2], (old, new))
        self.assertTrue(location.automatic)
