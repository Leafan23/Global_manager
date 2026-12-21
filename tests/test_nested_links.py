from contextlib import nullcontext
from pathlib import Path
from types import SimpleNamespace
from unittest import TestCase
from unittest.mock import Mock, patch

from integrations.kompas import drawing_check as check


class AttachmentTests(TestCase):
    def test_detach_keeps_embedded_and_matching_links(self):
        for suffix in (".cdw", ".spw"):
            path = Path("drawing" + suffix).resolve()
            keep = Mock(ShowOnSheet=True, SpecificationDocumentName="keep.spw", Name="keep.spw")
            extra = Mock(ShowOnSheet=False, SpecificationDocumentName="extra.spw", Name="extra.spw")
            items = [keep, extra]
            collection = Mock(Count=2)
            doc = Mock(Changed=False, ReadOnly=False, SpecificationDescriptions=collection,
                       AttachedDocuments=collection)
            scope = Mock()
            scope.require.return_value = path
            def delete():
                items.pop()
                collection.Count = 1
                return True
            extra.Delete.side_effect = delete
            with (
                patch.dict("sys.modules", {"win32com.client": SimpleNamespace(Dispatch=lambda obj: obj)}),
                patch.object(check.kapi, "connected_application", return_value=nullcontext(Mock())),
                patch.object(check.kapi, "managed_document", return_value=nullcontext((doc, True))),
                patch.object(check.kapi, "api7_module", return_value=SimpleNamespace(ISpecificationDocument=lambda d: d)),
                patch.object(check.KompasAssemblyReader, "indexed_property", side_effect=lambda c, k, i: items[i]),
            ):
                check.detach_link(path, path.parent / "extra.spw", scope)
                scope.save_document.assert_called_once_with(doc, path)
                keep.Delete.assert_not_called()
                self.assertEqual(keep.SpecificationDocumentName, "keep.spw")
