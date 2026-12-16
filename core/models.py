from dataclasses import dataclass, field


PURCHASE_SECTIONS = frozenset({"прочие изделия", "стандартные изделия"})


@dataclass(frozen=True, order=True)
class SpecificationRow:
    marking: str
    name: str
    quantity: int | float
    detail: bool
    children: tuple["SpecificationRow", ...] = ()
    source_key: str = ""
    section: str = ""
    file_path: str = field(default="", compare=False)
    note: str = ""
    material: str = ""
    mass_kg: float | None = 0.0
    is_body: bool = False
    attached_documents: tuple[str, ...] = ()
    sheet_formats: str = ""
    position: str = ""
    length_mm: float | None = None
    manufacturing_method: str = ""
    unit_price: float | None = None
    price_per_metre: float | None = None
    first_operation: str = ""
    missing_children: tuple["SpecificationRow", ...] = ()


@dataclass(frozen=True)
class AssemblyScan:
    rows: list[SpecificationRow]
    attached_documents: tuple[str, ...]
    marking: str = ""
    warnings: tuple[str, ...] = ()
    drawings_with_specification: frozenset[str] = frozenset()
    missing_children: tuple[SpecificationRow, ...] = ()
