import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, call, patch

import integrations.kompas.api as api
from integrations.kompas.opening import open_in_kompas
from services.write_scope import ProjectWriteScope


class KompasApiTests(unittest.TestCase):
    def test_com_cleanup_after_connection_failure(self):
        com = Mock()
        with patch.dict(sys.modules, pythoncom=com), patch.object(
            api, "active_application", side_effect=RuntimeError("offline")
        ):
            with self.assertRaisesRegex(RuntimeError, "offline"), api.connected_application():
                self.fail("connection should have failed")
        self.assertEqual(com.mock_calls, [call.CoInitialize(), call.CoUninitialize()])

    def test_existing_document_is_borrowed_even_on_failure(self):
        app = Mock(HideMessage=1)
        existing = Mock()
        with patch.object(api, "find_open_document", return_value=existing):
            with self.assertRaises(ValueError), api.managed_document(
                app.Documents, Path("part.m3d"), quiet_application=app
            ) as (document, owned):
                self.assertIs(document, existing)
                self.assertFalse(owned)
                self.assertEqual(app.HideMessage, 1)
                raise ValueError
        app.Documents.Open.assert_not_called()
        existing.Close.assert_not_called()
        existing.Save.assert_not_called()

    def test_hidden_document_closes_without_saving_after_failure(self):
        app = Mock(HideMessage=1)
        with patch.object(api, "find_open_document", return_value=None):
            with self.assertRaises(ValueError), api.managed_document(
                app.Documents, Path("part.m3d"), quiet_application=app
            ) as (document, owned):
                self.assertTrue(owned)
                self.assertEqual(app.HideMessage, 2)
                raise ValueError
        app.Documents.Open.assert_called_once_with("part.m3d", False, True)
        document.Close.assert_called_once_with(0)
        document.Save.assert_not_called()
        self.assertEqual(app.HideMessage, 1)

    def test_strict_close_and_prompt_restoration(self):
        app = Mock(HideMessage=0)
        app.Documents.Open.return_value.Close.return_value = False
        with patch.object(api, "find_open_document", return_value=None):
            with self.assertRaisesRegex(RuntimeError, "close failed"), api.managed_document(
                app.Documents, Path("part.m3d"), read_only=False, quiet_application=app,
                close_error="close failed",
            ):
                pass
        app.Documents.Open.assert_called_once_with("part.m3d", False, False)
        self.assertEqual(app.HideMessage, 0)

    def test_save_validates_document_and_restores_prompts(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "part.m3d"
            scope = ProjectWriteScope(Path(folder).resolve())
            document = Mock(PathName=str(path.parent.parent / "other.m3d"))
            document.Application.HideMessage = 1
            with self.assertRaises(PermissionError):
                scope.save_document(document, path)
            document.Save.assert_not_called()
            document.PathName = str(path)
            document.Save.side_effect = RuntimeError("save failed")
            with self.assertRaisesRegex(RuntimeError, "save failed"):
                scope.save_document(document, path)
            self.assertEqual(document.Application.HideMessage, 1)

    def test_interactive_open_leaves_visible_document_open(self):
        with (
            TemporaryDirectory() as folder,
            patch.object(api, "connected_application") as connect,
            patch.object(api, "find_open_document", return_value=None),
        ):
            path = Path(folder) / "part.m3d"
            path.touch()
            app = connect.return_value.__enter__.return_value
            open_in_kompas(path, read_only=True)
            app.Documents.Open.assert_called_once_with(str(path.resolve()), True, True)
            document = app.Documents.Open.return_value
            self.assertTrue(document.Active)
            self.assertTrue(app.Visible)
            document.Close.assert_not_called()
