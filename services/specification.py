from core.cancellation import checkpoint
from collections import Counter
from dataclasses import dataclass, replace
from pathlib import PureWindowsPath

from core.models import PURCHASE_SECTIONS, SpecificationRow
from core.structure import iter_occurrences


class SpecificationBuilder:
    def build(self, root, extra_rows=None) -> list[SpecificationRow]:
        return list(self._group_children(root, extra_rows))

    def _group_children(self, parent, extra_rows) -> tuple[SpecificationRow, ...]:
        quantities = Counter()
        for component in parent.children():
            checkpoint()
            detail = component.detail
            is_body = component.is_body
            marking = component.marking.strip()
            name = component.name.strip()
            source = component.source
            name = name or PureWindowsPath(source).stem or "Без наименования"
            file_path = "" if source.startswith(">") else source
            children = () if detail else self._group_children(component, extra_rows)
            if not detail and extra_rows is not None:
                children += extra_rows(source)
            missing = getattr(component, "missing_children", ())
            row = SpecificationRow(
                marking, name, 1, detail, children,
                source_key=source.casefold(), section=component.section, file_path=file_path,
                missing_children=missing if isinstance(missing, tuple) else (),
                note=component.note, is_body=is_body,
                material=component.material if detail else "",
                mass_kg=component.mass_kg if detail else 0.0,
                attached_documents=component.attached_documents,
                sheet_formats=component.sheet_formats,
                manufacturing_method=getattr(component, "manufacturing_method", "") if detail else "",
                first_operation=getattr(component, "first_operation", "") if detail else "",
            )
            quantities[row] += 1

        return tuple(replace(row, quantity=quantities[row]) for row in sorted(quantities))


@dataclass(frozen=True)
class PurchaseReportRow:
    marking: str
    name: str
    quantity: int | float
    note: str
    file_paths: tuple[str, ...] = ()


class PurchaseReport:
    INCLUDED_SECTIONS = PURCHASE_SECTIONS

    def __init__(self, rows: list[SpecificationRow], assembly_path: str = ""):
        quantities = Counter()
        paths = {}
        self.gost = {}
        for item in iter_occurrences(rows, assembly_path):
            checkpoint()
            row, quantity, path = item.row, item.quantity, item.opening_path
            if row.section.strip().casefold() in self.INCLUDED_SECTIONS:
                key = (row.marking, row.name, row.note)
                if row.section.strip().casefold() == "прочие изделия":
                    parent = item.parent
                    owner = parent.row.marking if parent else ""
                    kit = False
                    while parent:
                        kit |= parent.row.section.strip().casefold() == "комплекты"
                        parent = parent.parent
                    self.gost.setdefault(key, Counter())[owner, kit] += quantity
                quantities[key] += quantity
                if path:
                    paths.setdefault(key, set()).add(path)

        self.rows = [
            PurchaseReportRow(*key[:2], quantity, key[2], tuple(sorted(paths.get(key, ()))))
            for key, quantity in sorted(quantities.items())
        ]
        self.total_quantity = sum(quantities.values())


@dataclass(frozen=True)
class DetailsReportRow:
    marking: str
    name: str
    quantity: int | float
    material: str
    mass_kg: float | None
    note: str
    file_paths: tuple[str, ...] = ()
    manufacturing_method: str = ""


class DetailsReport:
    def __init__(self, rows: list[SpecificationRow], assembly_path: str = ""):
        quantities = Counter()
        paths = {}
        for row, quantity, path in _occurrences(rows, assembly_path):
            checkpoint()
            if row.detail and row.section.strip().casefold() == "детали":
                key = (row.marking, row.name, row.material, row.mass_kg, row.note, row.manufacturing_method)
                quantities[key] += quantity
                if path:
                    paths.setdefault(key, set()).add(path)

        self.rows = [
            DetailsReportRow(*key[:2], quantity, *key[2:5], tuple(sorted(paths.get(key, ()))), key[5])
            for key, quantity in sorted(
                quantities.items(),
                key=lambda item: (*item[0][:3], -1 if item[0][3] is None else item[0][3], *item[0][4:]),
            )
        ]
        self.total_quantity = sum(quantities.values())


def _occurrences(rows: list[SpecificationRow], assembly_path: str):
    for item in iter_occurrences(rows, assembly_path):
        yield item.row, item.quantity, item.opening_path
