import unittest
from pathlib import PureWindowsPath

from validation.file_check import FileCheck, IssueKind
from integrations.kompas.assembly import AssemblyScan
from services.specification import SpecificationRow


class FileCheckTests(unittest.TestCase):
    def test_broken_drawing_link_is_reported_on_assembly_and_does_not_count_as_document(self):
        assembly = PureWindowsPath(r"C:\Project\A1.a3d")
        drawing = assembly.with_suffix(".cdw")
        scan = AssemblyScan([], (str(drawing),), "A1", drawings_with_specification=frozenset({str(drawing)}))
        result, = FileCheck().run(str(assembly), scan, exists=lambda path: path == assembly)
        self.assertEqual(result.path, assembly)
        self.assertEqual({issue.kind for issue in result.issues},
                         {IssueKind.BROKEN_LINK, IssueKind.DRAWING_MISSING, IssueKind.SPECIFICATION_MISSING})

    def test_details_without_a_drawing_are_allowed_with_bch_format(self):
        body = SpecificationRow("P1", "Деталь", 1, True, file_path=r"C:\Project\P1.m3d",
                                section="Детали", sheet_formats=" бч ")
        wrong_name = SpecificationRow("P2", "Деталь", 1, True, file_path=r"C:\Project\Other.m3d",
                                      section="Детали", sheet_formats="БЧ")
        assembly = SpecificationRow("S1", "Узел", 1, False, file_path=r"C:\Project\S1.a3d",
                                    section="Сборочные единицы", sheet_formats="БЧ")
        scan = AssemblyScan([body, wrong_name, assembly], (), "A1")

        results = FileCheck().run(r"C:\Project\A1.a3d", scan)
        files = {result.path.name: result for result in results}

        self.assertEqual(files["P1.m3d"].issues, ())
        self.assertEqual(len(files["Other.m3d"].issues), 1)
        self.assertIn("P2.m3d", files["Other.m3d"].issues[0])
        self.assertEqual(len(files["S1.a3d"].issues), 2)

    def test_checks_root_nested_files_and_attachments_once(self):
        drawing = r"C:\Project\Wrong.cdw"
        detail = SpecificationRow(
            "P01", "Пластина", 4, True, file_path=r"C:\Project\p01.m3d", section="Детали",
            attached_documents=(drawing, drawing.lower()),
        )
        subassembly = SpecificationRow(
            "S01", "Узел", 1, False, (detail,), file_path=r"C:\Project\S01.a3d",
        )
        scan = AssemblyScan(
            [subassembly], (r"C:\Project\A01.cdw",), marking="A01",
        )

        results = FileCheck().run(r"C:\Project\A01.a3d", scan)
        by_name = {result.path.name.casefold(): result for result in results}

        self.assertEqual(len(results), 5)
        self.assertEqual(set(by_name), {"a01.a3d", "a01.cdw", "s01.a3d", "p01.m3d", "wrong.cdw"})
        self.assertEqual(by_name["p01.m3d"].issues, ())
        self.assertIn("P01.cdw", by_name["wrong.cdw"].issues[0])

    def test_explains_missing_marking_and_conflicting_attachment_expectations(self):
        drawing = r"C:\Project\P1.cdw"
        part = SpecificationRow("P1", "Деталь", 1, True, attached_documents=(drawing,))
        scan = AssemblyScan([part], (drawing,), marking="A1")

        results = FileCheck().run(r"C:\Project\A1.a3d", scan)
        attachment = next(result for result in results if result.path == PureWindowsPath(drawing))
        self.assertIn("A1.cdw", attachment.issues[0])
        self.assertEqual(attachment.designations, ("A1", "P1"))

        unmarked, = FileCheck().run(r"C:\Project\Assembly.a3d", AssemblyScan([], ()))
        self.assertTrue(unmarked.issues)
        self.assertIn("не заполнено", unmarked.issues[0].casefold())

    def test_requires_drawings_for_details_and_both_documents_for_assemblies(self):
        complete = SpecificationRow(
            "S1", "Узел", 1, False, file_path=r"C:\Project\S1.a3d",
            attached_documents=(r"C:\Project\S1.CDW", r"C:\Project\S1.SPW"),
        )
        assembly_without_drawing = SpecificationRow(
            "S2", "Узел", 1, False, file_path=r"C:\Project\S2.a3d",
            attached_documents=(r"C:\Project\S2.spw",),
        )
        detail = SpecificationRow(
            "P1", "Пластина", 2, True, file_path=r"C:\Project\P1.m3d", section="Детали",
        )
        purchased = SpecificationRow(
            "B1", "Болт", 3, True, file_path=r"C:\Project\B1.m3d", section="Стандартные изделия",
        )
        scan = AssemblyScan(
            [complete, assembly_without_drawing, detail, purchased],
            (r"C:\Project\A1.cdw",), marking="A1",
        )

        results = FileCheck().run(r"C:\Project\A1.a3d", scan)
        files = {result.path.name: result for result in results}

        self.assertIn("спецификация", files["A1.a3d"].issues[0])
        self.assertIn("чертёж", files["S2.a3d"].issues[0])
        self.assertIn("чертёж", files["P1.m3d"].issues[0])
        self.assertEqual(files["S1.a3d"].issues, ())
        self.assertNotIn("B1.m3d", files)
        self.assertEqual(files["S1.CDW"].file_type, "Чертёж")
        self.assertEqual(files["S1.SPW"].file_type, "Спецификация")

    def test_returns_both_missing_documents_and_name_issue(self):
        result, = FileCheck().run(r"C:\Project\Unexpected.a3d", AssemblyScan([], (), "A1"))

        self.assertEqual(len(result.issues), 3)
        self.assertEqual(result.file_type, "Сборка")

    def test_specification_on_attached_drawing_satisfies_only_its_assembly(self):
        drawing = r"C:\Project\A1.cdw"
        other = SpecificationRow(
            "S2", "Подсборка", 1, False, file_path=r"C:\Project\S2.a3d",
            attached_documents=(r"C:\Project\S2.cdw",),
        )
        scan = AssemblyScan(
            [other], (drawing,), "A1",
            drawings_with_specification=frozenset({r"c:\project\a1.CDW"}),
        )
        files = {item.path.name: item for item in FileCheck().run(r"C:\Project\A1.a3d", scan)}

        self.assertEqual(files["A1.a3d"].issues, ())
        self.assertIn("спецификация", files["S2.a3d"].issues[0])
        self.assertEqual(set(files), {"A1.a3d", "A1.cdw", "S2.a3d", "S2.cdw"})

    def test_excludes_both_sections_but_keeps_shared_files_and_eligible_children(self):
        drawing = r"C:\Project\P1.cdw"
        detail = SpecificationRow(
            "P1", "Пластина", 1, True, file_path=r"C:\Project\P1.m3d", section="Детали",
            attached_documents=(drawing,),
        )
        purchased = SpecificationRow(
            "B1", "Насос", 1, False, (detail,), file_path=r"C:\Project\B1.a3d",
            section="Прочие изделия", attached_documents=(drawing, r"C:\Project\B1.spw"),
        )
        standard = SpecificationRow(
            "B2", "Болт", 1, True, file_path=r"C:\Project\B2.m3d",
            section="Стандартные изделия", attached_documents=(r"C:\Project\B2.cdw",),
        )

        results = FileCheck().run(r"C:\Project\A1.a3d", AssemblyScan([purchased, standard], (), "A1"))
        files = {result.path.name: result for result in results}

        self.assertEqual(set(files), {"A1.a3d", "P1.m3d", "P1.cdw"})
        self.assertEqual(files["P1.cdw"].issues, ())
