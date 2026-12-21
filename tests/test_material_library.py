from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from config.settings import AppSettings
from core.models import AssemblyScan, SpecificationRow
from core.structure import ProjectIndex
from integrations.kompas.material_assignment import targets
from material_library.library import Assortment, Library, Material, Node
from services.specification import DetailsReport


class LibraryTests(TestCase):
    def setUp(self):
        self.folder = Path(self.enterContext(TemporaryDirectory())).resolve()
        self.path = self.folder / "GRAPHIC.DNS"
        self.data = ("{ Металлы   \r\n\r\n  { Трубы\r\n"
                     "    Труба $d57х3,5 ГОСТ 8732-78;20 ГОСТ 8731-74$ = 7.85 | 0\r\n"
                     "  }\r\n  Нестандартная запись\r\n  Сталь 10 = 7.856|0\r\n}").encode("utf-16")
        self.path.write_bytes(self.data)

    def test_exact_roundtrip_and_fraction(self):
        library = Library.load(self.path)
        self.assertEqual(library.encode(), self.data)
        first, second = [n.material for n in library.root.walk() if n.material]
        self.assertEqual(first.assortment, Assortment("Труба", "57х3,5 ГОСТ 8732-78", "20 ГОСТ 8731-74"))
        self.assertEqual(first.line(), "Труба $d57х3,5 ГОСТ 8732-78;20 ГОСТ 8731-74$ = 7.85 | 0")
        self.assertIsNone(second.assortment)
        text = "Свой профиль$dВ-20;С235$"
        self.assertEqual(Assortment.parse(text).format(), text)

    def test_save_reload_and_backup(self):
        library = Library.load(self.path)
        steel = library.root.children[0].children[-1]
        steel.material = Material.create("Моя сталь", "7,81", "2", "Пример.lhs")
        steel.title, steel.original = steel.material.name, ""
        backup = library.save()
        self.assertEqual(backup.read_bytes(), self.data)
        saved = Library.load(self.path)
        self.assertEqual(saved.root.children[0].children[-1].material, steel.material)
        self.assertIn("Нестандартная запись", saved.original.decode("utf-16"))
        self.assertEqual(library.encode(), saved.original)
        self.assertIsNone(library.save())

    def test_external_change_and_occupied_copy(self):
        library = Library.load(self.path)
        library.root.children.append(Node("Раздел"))
        self.path.write_bytes(b"modified")
        with self.assertRaises(ValueError):
            library.save()
        self.assertEqual(self.path.read_bytes(), b"modified")
        with self.assertRaises(FileExistsError):
            Library().save(self.path)

    def test_new_copy(self):
        library = Library.load(self.path)
        other = self.folder / "Моя.dns"
        library.save(other)
        self.assertEqual(other.read_bytes(), self.data)
        self.assertEqual(library.path, other)

    def test_invalid_inputs(self):
        for text in ("{ Незакрытый", "}", "{\n}"):
            with self.assertRaises(ValueError):
                Library.decode(text.encode())
        for density in ("0", "-1", "nan", "7.1.1"):
            with self.assertRaises(ValueError):
                Material.create("А", density, "0")
        with self.assertRaises(ValueError):
            Assortment("Труба", "Сталь;20", "ГОСТ").format()

    def test_targets_in_grouped_report_and_cache(self):
        source = self.folder / "main.a3d"
        sub = self.folder / "sub.a3d"
        detail = self.folder / "part.m3d"
        for path in (source, sub, detail):
            path.touch()
        part = SpecificationRow("P", "Деталь", 3, True, file_path=str(detail), section="Детали")
        body = replace(part, is_body=True, file_path="", body_ids=(1, 2, 3))
        parent = SpecificationRow("A", "Узел", 4, False, (body, part), file_path=str(sub), execution=0)
        settings = AppSettings()
        settings.remember_tree(source, AssemblyScan([parent, part], ()), None)
        scan, _ = settings.restore_tree(source)
        report = DetailsReport(scan.rows, str(source))
        self.assertEqual(len(report.rows), 1)
        groups = targets(ProjectIndex.build(source, scan), report.rows[0].sources)
        self.assertEqual(len(groups[detail]), 1)
        self.assertEqual(set(groups[sub]), {(0, 1), (0, 2), (0, 3)})

    def test_mixed_selection_excludes_documents_and_keeps_assemblies(self):
        source = self.folder / "root.a3d"
        source.touch()
        rows = []
        for name in ("unit.a3d", "part.m3d", "part.cdw", "unit.spw"):
            path = self.folder / name
            path.touch()
            rows.append(SpecificationRow("", name, 1, name.endswith(".m3d"), file_path=str(path)))
        index = ProjectIndex.build(source, AssemblyScan(rows, ()))
        groups = targets(index, [None, *rows], include_root=True)
        self.assertEqual({p.name for p in groups}, {"root.a3d", "unit.a3d", "part.m3d"})
        with self.assertRaises(ValueError):
            targets(index, rows[2:])

    def test_shift_preserves_unknown_lines_and_section_boundaries(self):
        library = Library.load(self.path)
        group = library.root.children[0]
        steel = group.children[-1]
        self.assertFalse(group.shift(steel, 1))
        self.assertTrue(group.shift(steel, -1))
        library.save()
        group = Library.load(self.path).root.children[0]
        first = next(child for child in group.children if not child.opaque)
        self.assertEqual(first.title, steel.title)
        self.assertEqual(group.children[-2].title, "Нестандартная запись")
        self.assertFalse(group.shift(first, -1))
        self.assertTrue(group.shift(first, 1))
        self.assertEqual(group.children[-1].title, steel.title)

    def test_external_and_unidentified_bodies_blocked(self):
        source = self.folder / "main.a3d"
        for row in (SpecificationRow("", "A", 1, True, file_path=str(self.folder.parent / "part.m3d")),
                    SpecificationRow("", "Тело", 1, True, is_body=True)):
            with self.assertRaises((PermissionError, ValueError)):
                targets(ProjectIndex.build(source, AssemblyScan([row], ())), [row])
