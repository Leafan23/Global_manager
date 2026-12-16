from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from integrations.kompas.export import export_pdf
from integrations.kompas.properties import KompasModelProperties, ModelProperties
from services.write_scope import ProjectWriteScope


class ProjectWriteScopeTests(TestCase):
    def test_external_models_and_exports_are_rejected_before_cad_access(self):
        with TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            project = root / "Project"
            outside = root / "Project-old"
            project.mkdir()
            outside.mkdir()
            scope = ProjectWriteScope.from_assembly(project / "assembly.a3d")
            model = outside / "model.m3d"
            drawing = project / "drawing.cdw"
            output = outside / "drawing.pdf"
            model.write_bytes(b"external model")
            drawing.touch()
            output.write_bytes(b"external pdf")
            properties = ModelProperties("", "", "", "")
            store = KompasModelProperties()
            with patch.object(store, "_open_model") as open_model:
                with self.assertRaises(PermissionError):
                    store.save(model, properties, properties, scope=scope)
                open_model.assert_not_called()
            with patch("integrations.kompas.export._connected_application") as connect:
                with self.assertRaises(PermissionError):
                    export_pdf(drawing, output, scope=scope)
                connect.assert_not_called()
            self.assertEqual(model.read_bytes(), b"external model")
            self.assertEqual(output.read_bytes(), b"external pdf")

    def test_blocks_hardlinked_file_and_allows_nested_output(self):
        with TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            project = root / "project"
            nested = project / "nested"
            nested.mkdir(parents=True)
            scope = ProjectWriteScope.from_assembly(project / "assembly.a3d")
            outside = root / "model.m3d"
            outside.touch()
            alias = nested / outside.name
            alias.hardlink_to(outside)
            with self.assertRaises(PermissionError):
                scope.require(alias)
            self.assertEqual(scope.require(nested / "drawing.pdf"), nested / "drawing.pdf")
