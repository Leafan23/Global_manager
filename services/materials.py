from dataclasses import dataclass
from decimal import Decimal

from core.materials import conversion, normalize_unit
from core.structure import iter_occurrences


@dataclass(frozen=True)
class MaterialRow:
    marking: str
    name: str
    material: str
    quantity: Decimal | None
    unit: str
    note: str
    file_paths: tuple[str, ...]
    sources: tuple = ()


class MaterialsReport:
    def __init__(self, rows, assembly_path=""):
        groups = {}
        for item in iter_occurrences(rows, assembly_path, expand_other=False):
            row = item.row
            if row.section.strip().casefold() != "материалы":
                continue
            unit = normalize_unit(row.unit)
            base, factor = conversion(unit)
            identity = (row.marking.strip(), row.name.strip(), row.material.strip())
            key = (*identity, base, 0 if unit else len(groups) + 1)
            groups.setdefault(key, []).append((item, unit, factor))

        self.rows = []
        for (marking, name, material, base, _), entries in sorted(groups.items()):
            units = {unit for _, unit, _ in entries}
            target = base if len(units) > 1 else units.pop()
            total = Decimal(0)
            notes, paths = set(), set()
            incomplete = False
            for item, unit, factor in entries:
                row = item.row
                incomplete |= row.quantity_missing
                parent_count = item.parent.quantity if item.parent else 1
                amount = Decimal(str(row.quantity)) * Decimal(str(parent_count))
                total += amount if unit == target else amount * factor
                if row.note.strip():
                    notes.add(row.note.strip())
                if item.opening_path:
                    paths.add(item.opening_path)
            if incomplete:
                notes.add("Количество указано не для всех вхождений")
            self.rows.append(MaterialRow(marking, name, material, None if incomplete else total,
                                         target, ", ".join(sorted(notes)), tuple(sorted(paths)),
                                         tuple(item.row for item, _, _ in entries)))
