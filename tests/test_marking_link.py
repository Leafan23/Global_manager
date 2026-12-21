from pathlib import Path
from unittest import TestCase
from unittest.mock import Mock, PropertyMock, patch
from xml.etree import ElementTree as ET

from integrations.kompas import drawing_check as check
from validation.file_check import IssueKind


class MarkingLinkTests(TestCase):
    def issues(self, flag, sources, owners=()):
        props = ET.fromstring(f'<root><property id="marking" fromSource="{flag}"/></root>')
        with (
            patch.object(check, "_check_stamp", return_value=()),
            patch.object(check, "_model_views", return_value=[(p, None) for p in sources]),
        ):
            return check._drawing_issues(None, Path("drawing.cdw"), props, owners)

    def test_only_first_associative_view_matters(self):
        parent = Path(__file__)
        other = Path("wrong.a3d")
        self.assertEqual(self.issues("true", [parent, other], {parent}), ())
        issue, = self.issues("true", [other, parent], {parent})
        self.assertEqual(issue.kind, IssueKind.VIEW_SOURCE)
        self.assertEqual(issue.target, other)
        self.assertTrue(issue.automatic)

    def test_multiple_parents_do_not_allow_automatic_replacement(self):
        issue, = self.issues("true", [Path("wrong.a3d")], {Path(__file__), Path("another.a3d")})
        self.assertFalse(issue.automatic)

    def test_scheme_without_model_views(self):
        self.assertEqual(self.issues("false", []), ())

    def test_ordinary_view_without_source_property(self):
        class ComError(Exception):
            hresult = -2147352573

        api = Mock()
        api.IDrawingDocument.return_value.ViewsAndLayersManager.Views.Count = 2
        type(api.IAssociationView.return_value).SourceFileName = PropertyMock(side_effect=ComError)
        with (
            patch.dict("sys.modules", {"pywintypes": Mock(com_error=ComError)}),
            patch.object(check.kapi, "api7_module", return_value=api),
        ):
            self.assertEqual(list(check._model_views(None, Path("scheme.cdw"))), [])

    def test_linked_needs_no_value_comparison(self):
        self.assertEqual(self.issues("true", [Path(__file__)]), ())

    def test_repeated_views_of_one_model(self):
        issue, = self.issues("false", [Path(__file__)] * 2)
        self.assertEqual(issue.kind, IssueKind.MARKING_LINK)
        self.assertTrue(issue.automatic)

    def test_ambiguous_source(self):
        issue, = self.issues("false", [Path("a.m3d"), Path("b.m3d")])
        self.assertFalse(issue.automatic)

    def test_code_in_base(self):
        marking = ET.fromstring('<property><property id="base" value="ABC СБ"/>'
                                '<property id="documentNumber" value=""/>'
                                '<property id="documentDelimiter" value=""/></property>')
        self.assertEqual(check._enable_source(marking), "СБ")
        self.assertTrue(check._linked(marking))
        self.assertEqual(marking[0].get("value"), "ABC")
        self.assertEqual(marking[2].get("value"), " ")
