from dataclasses import replace
from pathlib import Path

from config.settings import AppSettings
from core.models import AssemblyScan, SUPPLY_FIELDS
from core.structure import ProjectIndex
from integrations.excel.specification import ExcelSpecification
from integrations.kompas.assembly import KompasAssemblyReader
from integrations.kompas.manufacturing import suggest_manufacturing_method
from services.designation import infer_designation_codes
from integrations.solidworks.assembly import SolidWorksAssemblyReader


class ProjectManager:
    def __init__(self, settings: AppSettings):
        self._settings = settings
        self._reader = KompasAssemblyReader()
        self.path: Path | None = None
        self.embodiment: int | None = None
        self.scan: AssemblyScan | None = None
        self.index: ProjectIndex | None = None
        self.detected_codes: tuple[str, str] | None = None

    def set_scan(self, result: AssemblyScan | None):
        source = self.path if self.path and self.path.suffix.casefold() != ".xlsx" else None
        self.index = ProjectIndex.build(source, result) if result is not None else None
        self.scan = result
        self.detected_codes = infer_designation_codes(result) if result is not None else None

    def updated_properties(self, path, selected, execution, original, desired):
        """Patch only the saved fields. Other fields can be overridden in an occurrence."""
        if selected is None:
            return replace(self.scan, execution=execution, **vars(desired)), {}

        changes = {key: value for key, value in vars(desired).items() if getattr(original, key) != value}
        if desired.section.strip().casefold() == "прочие изделия":
            changes.update({key: getattr(desired, key) for key in SUPPLY_FIELDS})
        targets = {id(item.row) for item in self.index.by_model.get(path, ())
                   if item.row.execution == execution or
                   (item.row.execution < 0 and item.row.marking == selected.marking)}
        targets.add(id(selected))
        replacements = {}

        def update(row):
            fields = {}
            children = tuple(update(child) for child in row.children)
            if any(a is not b for a, b in zip(row.children, children)):
                fields["children"] = children
            if id(row) in targets:
                fields.update(changes, execution=execution)
                if "name" in changes:
                    fields["property_name"] = desired.name
                    fields["name"] = desired.name.strip() or path.stem
            if not fields:
                return row
            replacements[id(row)] = replace(row, **fields)
            return replacements[id(row)]

        return replace(self.scan, rows=[update(row) for row in self.scan.rows]), replacements

    def read(self, path: Path, *, refresh_sources=False, embodiment=None) -> AssemblyScan:
        suffix = path.suffix.casefold()
        if suffix == ".xlsx":
            return ExcelSpecification().read(path)
        if suffix == ".sldasm":
            return SolidWorksAssemblyReader().scan_with_documents(path)
        return self._read_kompas_scan(path, refresh_sources=refresh_sources, embodiment=embodiment)

    def _read_kompas_scan(self, path, *, refresh_sources=False, embodiment=None):
        result = self._reader.scan_with_documents(path, refresh_sources=refresh_sources, embodiment=embodiment)
        rules = self._settings.manufacturing_rules()
        if not rules:
            return result

        def apply_rules(row):
            method = row.manufacturing_method or suggest_manufacturing_method(
                row.material, row.first_operation, rules
            )
            return replace(row, manufacturing_method=method,
                           children=tuple(apply_rules(child) for child in row.children))

        return replace(result, rows=[apply_rules(row) for row in result.rows])
