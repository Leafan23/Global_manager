from dataclasses import replace
from pathlib import Path

from config.settings import AppSettings
from core.models import AssemblyScan, SUPPLY_FIELDS
from core.materials import known_unit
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

    def with_units(self, scan):
        units = tuple(self._settings.material_units())
        replacements = {}

        def update(row):
            children = tuple(update(child) for child in row.children)
            unit = known_unit(row.note, units) if row.section.strip().casefold() == "материалы" else row.unit
            if unit == row.unit and all(a is b for a, b in zip(children, row.children)):
                return row
            replacements[id(row)] = replace(row, unit=unit, children=children)
            return replacements[id(row)]

        return replace(scan, rows=[update(row) for row in scan.rows], material_units=units), replacements

    def _update_row(self, row, fields):
        updated = replace(row, **fields)
        if updated.section.strip().casefold() == "материалы":
            updated = replace(updated, unit=known_unit(updated.note, self._settings.material_units()))
        return updated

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
            replacements[id(row)] = self._update_row(row, fields)
            return replacements[id(row)]

        return replace(self.scan, rows=[update(row) for row in self.scan.rows]), replacements

    def apply_snapshots(self, changes):
        """Replace only changed occurrences and their ancestors. No CAD access."""
        patches = {}
        rules = self._settings.manufacturing_rules()
        for item in self.index.occurrences:
            row = item.row
            if row.is_body:
                owner = item.parent
                path = owner.model_path if owner else self.index.root
                execution = owner.row.execution if owner else self.scan.execution
                keys = row.body_ids
            else:
                path, execution, keys = item.model_path, row.execution, (None,)
            for key in keys:
                fields = changes.get((path, execution, key))
                if fields:
                    fields = fields.copy()
                    if "name" in fields:
                        fields["property_name"] = fields["name"]
                        fields["name"] = fields["name"] or (path.stem if not row.is_body else "Без наименования")
                    if rules and fields.get("manufacturing_method") == "":
                        fields["manufacturing_method"] = suggest_manufacturing_method(
                            fields["material"], fields["first_operation"], rules)
                    patches[id(row)] = fields
                    break
        replacements = {}

        def update(row):
            fields = patches.get(id(row), {})
            children = tuple(update(child) for child in row.children)
            if any(a is not b for a, b in zip(row.children, children)):
                fields["children"] = children
            if fields:
                row_id = id(row)
                row = self._update_row(row, fields)
                replacements[row_id] = row
            return row

        root = changes.get((self.index.root, self.scan.execution, None), {})
        updated = replace(self.scan, rows=[update(row) for row in self.scan.rows],
                          **{k: v for k, v in root.items() if hasattr(self.scan, k)})
        self.set_scan(updated)
        return replacements

    def read(self, path: Path, *, refresh_sources=False, embodiment=None) -> AssemblyScan:
        suffix = path.suffix.casefold()
        if suffix == ".xlsx":
            return ExcelSpecification().read(path)
        if suffix == ".sldasm":
            return SolidWorksAssemblyReader().scan_with_documents(path)
        return self._read_kompas_scan(path, refresh_sources=refresh_sources, embodiment=embodiment)

    def _read_kompas_scan(self, path, *, refresh_sources=False, embodiment=None):
        result = self._reader.scan_with_documents(path, refresh_sources=refresh_sources, embodiment=embodiment)
        result, _ = self.with_units(result)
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
