from core.cancellation import checkpoint
from core.progress import report_progress
from collections import Counter
from decimal import Decimal
from dataclasses import dataclass, replace
from pathlib import PureWindowsPath

from core.models import PURCHASE_SECTIONS, SpecificationRow
from core.structure import iter_occurrences


class SpecificationBuilder:
    def build(self, root, extra_rows=None) -> list[SpecificationRow]:
        self._processed = 0
        return list(self._group_children(root, extra_rows))

    def _group_children(self, parent, extra_rows) -> tuple[SpecificationRow, ...]:
        quantities = Counter()
        body_ids = {}
        for component in parent.children():
            checkpoint()
            detail = component.detail
            is_body = component.is_body
            marking = component.marking.strip()
            property_name = component.name.strip()
            source = component.source
            name = property_name or PureWindowsPath(source).stem or "Без наименования"
            file_path = "" if source.startswith(">") else source
            children = () if detail else self._group_children(component, extra_rows)
            if not detail and extra_rows is not None:
                children += extra_rows(source)
            missing = getattr(component, "missing_children", ())
            section = component.section
            execution = getattr(component, "execution", -1)
            supply = getattr(component, "supply", {}) if section.strip().casefold() == "прочие изделия" else {}
            amount, unit = 1, ""
            if section.strip().casefold() == "материалы":
                amount, unit = getattr(component, "material_amount", (None, ""))
            row = SpecificationRow(
                marking, name, amount if amount is not None else 0, detail, children,
                source_key=source.casefold(), section=section, file_path=file_path,
                unit=unit, quantity_missing=amount is None,
                **(supply if isinstance(supply, dict) else {}),
                execution=execution if isinstance(execution, int) else -1,
                missing_children=missing if isinstance(missing, tuple) else (),
                note=component.note, is_body=is_body, property_name=property_name,
                material=getattr(component, "material", ""),
                mass_kg=component.mass_kg if detail or section.strip().casefold() in PURCHASE_SECTIONS else 0.0,
                attached_documents=component.attached_documents,
                sheet_formats=component.sheet_formats,
                manufacturing_method=getattr(component, "manufacturing_method", "") if detail else "",
                first_operation=getattr(component, "first_operation", "") if detail else "",
            )
            quantities[row] += 1
            if is_body and isinstance(getattr(component, "body_id", None), int):
                body_ids.setdefault(row, []).append(component.body_id)
            self._processed += 1
            report_progress(self._processed)

        def grouped(row):
            quantity = row.quantity * quantities[row]
            if isinstance(row.quantity, float):
                quantity = float(Decimal(str(row.quantity)) * quantities[row])
            return replace(row, quantity=quantity, body_ids=tuple(body_ids.get(row, ())))

        return tuple(grouped(row) for row in sorted(quantities))


@dataclass(frozen=True)
class PurchaseReportRow:
    marking: str
    name: str
    quantity: int | float
    note: str
    file_paths: tuple[str, ...] = ()
    product_code: str = ""
    supply_document: str = ""
    supplier: str = ""
    sources: tuple = ()

    owners: tuple = ()

    @property
    def key(self):
        return purchase_key(self)


def purchase_key(row):
    fields = (row.product_code, row.supply_document, row.supplier)
    return (row.marking, row.name, row.note) + (fields if any(fields) else ())


class PurchaseReport:
    INCLUDED_SECTIONS = PURCHASE_SECTIONS

    def __init__(self, rows: list[SpecificationRow], assembly_path: str = "", marking=""):
        quantities = Counter()
        paths = {}
        sources = {}
        self.gost = {}
        usage = {}
        for item in iter_occurrences(rows, assembly_path, expand_other=False):
            checkpoint()
            row, quantity, path = item.row, item.quantity, item.opening_path
            if row.section.strip().casefold() in self.INCLUDED_SECTIONS:
                key = purchase_key(row)
                parent = item.parent
                owner_path = parent.opening_path if parent else assembly_path
                owner_code = parent.row.marking if parent else marking
                usage.setdefault(key, Counter())[owner_code, owner_path] += quantity
                if row.section.strip().casefold() == "прочие изделия":
                    parent = item.parent
                    owner = parent.row.marking if parent else ""
                    kit = False
                    while parent:
                        kit |= parent.row.section.strip().casefold() == "комплекты"
                        parent = parent.parent
                    self.gost.setdefault(key, Counter())[owner, kit] += quantity
                quantities[key] += quantity
                sources.setdefault(key, []).append(row)
                if path:
                    paths.setdefault(key, set()).add(path)

        self.rows = [
            PurchaseReportRow(*key[:2], quantity, key[2], tuple(sorted(paths.get(key, ()))),
                              *key[3:], sources=tuple(sources[key]), owners=tuple(usage[key].items()))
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
    sources: tuple = ()


class DetailsReport:
    def __init__(self, rows: list[SpecificationRow], assembly_path: str = ""):
        quantities = Counter()
        paths = {}
        sources = {}
        for row, quantity, path in _occurrences(rows, assembly_path):
            checkpoint()
            if row.detail and row.section.strip().casefold() == "детали":
                key = (row.marking, row.name, row.material, row.note, row.manufacturing_method)
                quantities[key] += quantity
                sources.setdefault(key, []).append(row)
                if path:
                    paths.setdefault(key, set()).add(path)

        self.rows = [
            DetailsReportRow(*key[:2], quantity, key[2], sources[key][0].mass_kg, key[3],
                             tuple(sorted(paths.get(key, ()))), key[4], tuple(sources[key]))
            for key, quantity in sorted(quantities.items())
        ]
        self.total_quantity = sum(quantities.values())
        self.total_mass = sum((Decimal(str(r.mass_kg)) * Decimal(str(r.quantity))
                               for r in self.rows if r.mass_kg is not None), Decimal(0))
        self.missing_mass = sum(r.mass_kg is None for r in self.rows)


def _occurrences(rows: list[SpecificationRow], assembly_path: str):
    for item in iter_occurrences(rows, assembly_path, expand_other=False):
        yield item.row, item.quantity, item.opening_path
