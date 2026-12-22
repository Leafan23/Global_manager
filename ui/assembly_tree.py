import re
from decimal import Decimal
from functools import cache
from pathlib import Path

from core.models import SpecificationRow, PURCHASE_SECTIONS
from core.materials import amount_text
from validation.file_check import file_exists, is_document_link
from ui.tree_icons import _create_tree_icons, file_icon


def _group(row):
    section = row.section.strip().casefold()
    if section == "стандартные изделия":
        return 3
    if section == "прочие изделия":
        return 4
    if section == "сборочные единицы":
        return 1
    if section == "детали":
        return 2
    if section or row.length_mm is not None:
        return 5
    return 2 if row.detail or row.is_body else 1


def _natural(text):
    return tuple(int(chunk) if i % 2 else chunk
                 for i, chunk in enumerate(re.split(r"(\d+)", text.strip().casefold())))


def _display_name(row):
    if not row.name and row.length_mm is not None:
        return f"{row.material} · {row.length_mm:g} мм".lstrip(" ·")
    return row.name


def _row_key(row):
    name = _natural(_display_name(row))
    return _group(row), _natural(row.marking) if row.marking.strip() else name, name


def _visible_children(row):
    if row.is_other_assembly:
        return ()
    return row.children + row.missing_children


class AssemblyTree:
    def __init__(self, table):
        self._table = table
        table.tag_configure("missing", background="#ffd6d6", foreground="#521818")
        self._tree_icons = _create_tree_icons(table)
        self.rows = {}
        self.documents = {}

    def reset(self, excel):
        self.excel = excel
        self.embedded = frozenset()
        self.rows.clear()
        self.documents.clear()
        self._table.delete(*self._table.get_children())
        columns = ("name", "section", "kind", "quantity", "category", "material", "method", "path")
        self._table.configure(displaycolumns=("position", *columns) if self.excel else columns)

    def render(self, path, result):
        self.embedded = result.drawings_with_specification
        parent = ""
        exists = cache(file_exists)
        if not self.excel and path is not None:
            missing = not exists(path)
            parent = self._table.insert(
                "", "end", text=result.marking.strip(), open=True, image=self._tree_icons["assembly"],
                tags=("missing",) if missing else (),
                values=("", path.name, "", "Сборка", 1, "", "", str(path), material_text(result)),
            )
            if missing:
                return f"Файл сборки не найден: {path}"
            self._insert_documents(parent, result.attached_documents, str(path), exists)
        details, assemblies = self._insert_rows(parent, [*result.rows, *result.missing_children], 1, exists)
        if self.excel:
            summary = f"Позиций в исходном листе: {len(self.rows)}"
        else:
            summary = f"Всего деталей: {details}  ·  Подсборок: {assemblies}"
        return summary

    def _insert_documents(self, parent: str, documents: tuple[str, ...], source: str, exists):
        from validation.file_check import FILE_TYPES

        for document in sorted(dict.fromkeys(documents), key=lambda link: _natural(Path(link).name)):
            path = Path(document)
            if not is_document_link(document) or (source and path == Path(source)):
                continue
            missing = not exists(path)
            embedded = not missing and str(path.resolve()) in self.embedded
            kind = "Чертёж со спецификацией" if embedded else FILE_TYPES.get(path.suffix.casefold(), "Документ")
            item = self._table.insert(
                parent, "end", image=self._tree_icons[file_icon(path)],
                tags=("missing",) if missing else (),
                values=("", path.name, "", kind, "", "", "", document),
            )
            self.documents[item] = document

    def _insert_rows(
        self, parent: str, rows: list[SpecificationRow] | tuple[SpecificationRow, ...],
        parent_quantity: int, exists,
    ) -> tuple[int, int]:
        details = assemblies = 0
        for row in sorted(rows, key=_row_key):
            quantity = row.quantity * parent_quantity
            missing = bool(row.file_path) and not exists(Path(row.file_path))
            kind = "Деталь" if row.detail else "Сборка"
            if self.excel and row.is_body:
                kind = "Отрезок"
            name = _display_name(row)
            section = row.section.strip().casefold()
            display_quantity = quantity
            category = ""
            if section in PURCHASE_SECTIONS:
                category = "Покупные"
                if not row.file_path and not row.children and not row.detail:
                    kind = "Позиция"
            elif section == "материалы" or row.length_mm is not None:
                category = "Материалы"
                if section == "материалы":
                    kind = "Материал"
                    amount = ("?" if row.quantity_missing else
                              amount_text(Decimal(str(row.quantity)) * Decimal(str(parent_quantity))))
                    display_quantity = f"{amount} {row.unit}".rstrip()
                    name = name or row.material
            elif section == "детали" or row.manufacturing_method:
                category = "Изготовление"
            icon = {
                "прочие изделия": "other_product",
                "стандартные изделия": "standard_product",
                "материалы": "material",
            }.get(section, "material" if category == "Материалы" else "assembly" if kind == "Сборка" else "part")
            item = self._table.insert(
                parent, "end", text=row.marking.strip(),
                image=self._tree_icons[icon],
                tags=("missing",) if missing else (),
                values=(row.position, name, row.section, kind, display_quantity, category,
                        row.manufacturing_method, row.file_path or "—", material_text(row)),
            )
            self.rows[item] = row
            if missing:
                continue
            if row.detail and section != "материалы":
                details += quantity
            elif kind == "Сборка":
                assemblies += quantity
            self._insert_documents(item, row.attached_documents, row.file_path, exists)
            if children := _visible_children(row):
                child_details, child_assemblies = self._insert_rows(item, children, quantity, exists)
                details += child_details
                assemblies += child_assemblies
        return details, assemblies

    def update_materials(self, scan, replacements):
        for key, row in self.rows.items():
            if id(row) in replacements:
                updated = replacements[id(row)]
                self.rows[key] = updated
                self._table.set(key, "material", material_text(updated))
        roots = self._table.get_children("")
        if roots:
            self._table.set(roots[0], "material", material_text(scan))


def material_text(row):
    return row.material + (" *" if row.unsaved else "")
