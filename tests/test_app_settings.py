import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from config.settings import AppSettings, SettingsStore
from core.models import AssemblyScan, SpecificationRow
from core.cancellation import scan_until_stopped, checkpoint, CancelledError
from threading import Event


class SettingsTests(unittest.TestCase):
    def test_tree_limit_and_restart(self):
        with tempfile.TemporaryDirectory() as folder:
            store = SettingsStore(Path(folder) / "settings.json")
            settings = AppSettings()
            paths = [Path(folder) / f"{n}.a3d" for n in range(12)]
            part = SpecificationRow("P", "Plate", 2, True, attached_documents=("P.cdw",))
            scan = AssemblyScan([SpecificationRow("A", "A", 3, False, (part,))], ("A.spw",),
                                "A", ("warning",), frozenset({"P.cdw"}))
            for path in paths:
                path.touch()
                settings.set_designation_codes(path, ("A", "B"))
                settings.remember_tree(path, scan, 0)
            store.save(settings)
            restored = store.load()
            self.assertEqual(len(restored.trees), 10)
            self.assertEqual(restored.recent_assemblies, list(map(str, paths[:1:-1])))
            self.assertIsNone(restored.designation_codes(paths[0]))
            self.assertIsNone(restored.restore_tree(paths[1]))
            self.assertEqual(restored.restore_tree(paths[-1]), (scan, 0))

    def test_cancel_stops_traversal(self):
        stop = Event()
        def read():
            stop.set()
            checkpoint()
            self.fail("continued after stop")
        with self.assertRaises(CancelledError):
            scan_until_stopped(stop, read)
        checkpoint()

    def test_prunes_deleted_entries_and_preserves_order(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            existing = [directory / "assembly.a3d", directory / "report.xlsx"]
            for path in existing:
                path.touch()
            settings = AppSettings(recent_assemblies=[
                str(existing[0]), str(directory / "deleted.a3d"), str(existing[1]), str(directory),
            ])
            self.assertTrue(settings.prune_recent_assemblies())
            self.assertEqual(settings.recent_assemblies, list(map(str, existing)))
            self.assertFalse(settings.prune_recent_assemblies())

    def test_preserves_an_entry_if_access_is_denied(self):
        settings = AppSettings(recent_assemblies=["assembly.a3d"])
        with patch.object(Path, "stat", side_effect=PermissionError):
            self.assertFalse(settings.prune_recent_assemblies())
        self.assertEqual(settings.recent_assemblies, ["assembly.a3d"])

    def test_corrupt_file_defaults_and_valid_data_round_trips(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "settings.json"
            store = SettingsStore(path)
            path.write_bytes(b"\xff")
            self.assertEqual(store.load(), AppSettings())
            settings = AppSettings(templates={"Цех": {"path": "Шаблон.xlsx"}}, options={"check": True})
            settings.remember_assembly(r"C:\Projects\old.a3d")
            settings.remember_assembly(r"C:\Projects\MAIN.a3d")
            settings.remember_assembly(r"c:/projects/main.a3d")
            store.save(settings)
            self.assertEqual(store.load(), settings)
            self.assertEqual(len(settings.recent_assemblies), 2)
            self.assertEqual(list(path.parent.iterdir()), [path])


if __name__ == "__main__":
    unittest.main()
