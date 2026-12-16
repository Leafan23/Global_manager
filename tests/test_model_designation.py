from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from integrations.kompas.assembly import AssemblyScan
from integrations.kompas.properties import ModelProperties
from services.designation import ModelDesignationAssigner, available_designations, infer_designation_codes
from services.specification import SpecificationRow


class ModelDesignationTests(TestCase):
    def test_detects_codes_and_explicitly_numeric_assembly(self):
        component = SpecificationRow("P.Q.00.00.001", "", 1, True)
        self.assertEqual(infer_designation_codes(AssemblyScan([component], (), "00.00.000")), ("", ""))
        self.assertEqual(infer_designation_codes(AssemblyScan([component], ())), ("P", "Q"))
        self.assertEqual(infer_designation_codes(AssemblyScan([], (), "P.Q.01.02.03.000")), ("P", "Q"))
        for marking in ("NEW_TEST.000", "NEW_TEST.01.000", "NEW_TEST.01.02.03.000"):
            self.assertEqual(infer_designation_codes(AssemblyScan([], (), marking)), ("", "NEW_TEST"))
        self.assertEqual(infer_designation_codes(AssemblyScan([], (), "01.000")), ("", ""))

    def test_regular_assembly_levels_and_details(self):
        examples = (
            ("00.00.000", True, "01.00.000"),
            ("01.00.000", True, "01.01.000"),
            ("01.01.000", True, "01.01.100"),
            ("01.01.100", False, "01.01.101"),
            ("ГКЮШ.ДНК01.02.00.000", False, "ГКЮШ.ДНК01.02.00.001"),
            ("NEW_TEST.02.00.000", False, "NEW_TEST.02.00.001"),
            ("NEW_TEST.000", True, "NEW_TEST.01.000"),
            ("NEW_TEST.000", False, "NEW_TEST.001"),
            ("NEW_TEST.01.000", False, "NEW_TEST.01.001"),
        )
        for parent, assembly, expected in examples:
            with self.subTest(parent=parent, assembly=assembly):
                self.assertEqual(next(available_designations(parent, is_assembly=assembly)), expected)
        with self.assertRaisesRegex(ValueError, "расширенная схема"):
            available_designations("01.01.100", is_assembly=True)
        with self.assertRaisesRegex(ValueError, "короткой схемы"):
            available_designations("NEW_TEST.01.000", is_assembly=True)

    def test_assigns_parents_first_skips_reserved_number_and_keeps_unselected_model(self):
        with TemporaryDirectory() as folder:
            directory = Path(folder).resolve()
            root = directory / "root.a3d"
            sub = directory / "sub.a3d"
            part = directory / "part.m3d"
            other = directory / "other.m3d"
            reserved = SpecificationRow("P.Q.01.00.000", "", 1, False, file_path=str(directory / "reserved.a3d"))
            empty_child = SpecificationRow("", "", 1, True, file_path=str(part))
            empty_sub = SpecificationRow("", "", 1, False, (empty_child,), file_path=str(sub))
            unselected = SpecificationRow("", "", 1, True, file_path=str(other))
            scan = AssemblyScan([empty_sub, reserved, unselected], ())
            with patch("services.designation.KompasModelProperties") as factory:
                store = factory.return_value
                store.read.return_value = ModelProperties("", "", "", "")
                store.save.return_value = True
                applied, notes = ModelDesignationAssigner().apply(root, scan, {root, sub, part})
            saved = [(path, desired.marking) for path, _, desired in (call.args for call in store.save.call_args_list)]
            self.assertEqual(saved, [(root, "P.Q.00.00.000"), (sub, "P.Q.02.00.000"), (part, "P.Q.02.00.001")])
            self.assertEqual((applied, notes), (3, []))

    def test_explicit_numeric_override_omits_inferred_codes_for_new_root(self):
        with TemporaryDirectory() as folder:
            root = Path(folder).resolve() / "root.a3d"
            scan = AssemblyScan([SpecificationRow("P.Q.00.00.001", "", 1, True)], ())
            with patch("services.designation.KompasModelProperties") as factory:
                store = factory.return_value
                store.read.return_value = ModelProperties("", "", "", "")
                store.save.return_value = True
                applied, notes = ModelDesignationAssigner().apply(root, scan, {root}, project_codes=("", ""))
            self.assertEqual(store.save.call_args.args[-1].marking, "00.00.000")
            self.assertEqual((applied, notes), (1, []))
