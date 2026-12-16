import unittest
from types import SimpleNamespace
from unittest.mock import Mock, patch

from integrations.solidworks.assembly import SolidWorksAssemblyReader


def component(path, configuration, *, children=(), excluded=False, suppressed=False):
    return SimpleNamespace(
        Name2="instance-1",
        IsVirtual=False,
        IsSuppressed=lambda: suppressed,
        ExcludeFromBOM=excluded,
        ReferencedConfiguration=configuration,
        GetPathName=lambda: path,
        GetChildren=lambda: children,
        GetModelDoc2=lambda: None,
    )


class SolidWorksAssemblyTests(unittest.TestCase):
    def test_scanner_opens_new_document_read_only_and_closes_it_on_failure(self):
        app = Mock()
        app.GetOpenDocumentByName.return_value = None
        app.OpenDoc7.return_value.GetType.return_value = 1
        app.OpenDoc7.return_value.GetTitle.return_value = "bad.sldasm"

        with self.assertRaises(ValueError):
            SolidWorksAssemblyReader()._scan_document(app, r"C:\Models\bad.sldasm")

        options = app.GetOpenDocSpec.return_value
        self.assertTrue(options.ReadOnly)
        self.assertTrue(options.Silent)
        self.assertFalse(options.LightWeight)
        app.CloseDoc.assert_called_once_with("bad.sldasm")

    def test_scanner_leaves_existing_document_open(self):
        app = Mock()
        document = app.GetOpenDocumentByName.return_value
        document.GetType.return_value = 2
        root = document.ConfigurationManager.ActiveConfiguration.GetRootComponent3.return_value
        root.GetChildren.return_value = ()
        app.GetDocumentDependencies2.return_value = ()
        reader = SolidWorksAssemblyReader()

        with patch.object(reader, "_properties", return_value={"обозначение": "123"}):
            result = reader._scan_document(app, r"C:\Models\assembly.sldasm")

        self.assertEqual(result.marking, "123")
        app.OpenDoc7.assert_not_called()
        app.CloseDoc.assert_not_called()

    def test_groups_by_configuration_and_reads_nested_occurrences(self):
        part = r"C:\Models\part.sldprt"
        nested = component(r"C:\Models\nested.sldasm", "Default", children=(
            component(part, "One"), component(part, "One"), component(part, "Two"),
            component(part, "Excluded", excluded=True),
            component(part, "Suppressed", suppressed=True),
        ))
        reader = SolidWorksAssemblyReader()
        with patch.object(reader, "_references", return_value=()):
            rows = reader._rows(Mock(), SimpleNamespace(GetChildren=lambda: (nested,)))

        self.assertEqual(len(rows), 1)
        row, = rows
        self.assertFalse(row.detail)
        self.assertEqual([child.quantity for child in row.children], [2, 1])
        self.assertEqual({child.file_path for child in row.children}, {part})
        self.assertTrue(all(child.detail for child in row.children))

    def test_dependencies_return_non_component_file_paths_once(self):
        app = Mock()
        app.GetDocumentDependencies2.return_value = (
            "part.sldprt", r"C:\Models\part.sldprt",
            "notes.pdf", r"C:\Models\notes.pdf",
            "NOTES.PDF", r"C:\Models\NOTES.PDF",
        )
        self.assertEqual(SolidWorksAssemblyReader._references(app, r"C:\Models\main.sldasm"),
                         (r"C:\Models\notes.pdf",))
