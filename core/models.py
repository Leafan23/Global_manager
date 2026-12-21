from dataclasses import dataclass, field


SUPPLY_FIELDS = {
    "product_code": "Код продукции",
    "supply_document": "Обозначение документа на поставку",
    "supplier": "Поставщик",
}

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
    property_name: str | None = field(default=None, compare=False)
    missing_children: tuple["SpecificationRow", ...] = ()
    unit: str = ""
    quantity_missing: bool = False
    execution: int = -1
    product_code: str = ""
    supply_document: str = ""
    supplier: str = ""
    body_ids: tuple[int, ...] = field(default=(), compare=False)

    @property
    def is_other_assembly(self) -> bool:
        return not self.detail and self.section.strip().casefold() == "прочие изделия"


@dataclass(frozen=True)
class AssemblyScan:
    rows: list[SpecificationRow]
    attached_documents: tuple[str, ...]
    marking: str = ""
    warnings: tuple[str, ...] = ()
    drawings_with_specification: frozenset[str] = frozenset()
    missing_children: tuple[SpecificationRow, ...] = ()
    name: str = ""
    section: str = ""
    note: str = ""
    execution: int = -1
    product_code: str = ""
    supply_document: str = ""
    supplier: str = ""
