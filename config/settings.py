import json
import os
from dataclasses import asdict, dataclass, field
from ntpath import normcase, normpath
from pathlib import Path
from stat import S_ISREG
from tempfile import NamedTemporaryFile


from core.models import AssemblyScan, SpecificationRow, SUPPLY_FIELDS
from core.materials import DEFAULT_UNITS

RECENT_LIMIT = 10


def _restore_row(data):
    row = SpecificationRow(**{**data, "children": tuple(map(_restore_row, data["children"])),
                              "body_ids": tuple(data.get("body_ids", ())),
                              "missing_children": tuple(map(_restore_row, data.get("missing_children", ()))),
                              "attached_documents": tuple(data["attached_documents"])})
    if not isinstance(row.quantity, (float, int)) or not isinstance(row.section, str):
        raise ValueError("Invalid cached row")
    return row


@dataclass
class AppSettings:
    recent_assemblies: list[str] = field(default_factory=list)
    templates: dict[str, dict] = field(default_factory=dict)
    options: dict = field(default_factory=dict)
    trees: dict = field(default_factory=dict)

    def material_units(self):
        units = self.options.get("material_units")
        if isinstance(units, list) and units and all(isinstance(u, str) and u.strip() for u in units):
            return units
        return list(DEFAULT_UNITS)

    def remember_tree(self, path, scan, embodiment):
        self.remember_assembly(path)
        from core.structure import iter_occurrences
        if scan.unsaved or any(item.row.unsaved for item in iter_occurrences(scan.rows)):
            self.forget_tree(path)
            return
        self.trees[self._designation_key(Path(path))] = {
            "material": scan.material,
            "embodiment": embodiment, "rows": [asdict(row) for row in scan.rows],
            "missing_children": [asdict(row) for row in scan.missing_children],
            "attached_documents": scan.attached_documents, "marking": scan.marking, "name": scan.name,
            "section": scan.section, "note": scan.note, "execution": scan.execution,
            **{k: getattr(scan, k) for k in SUPPLY_FIELDS},
            "warnings": scan.warnings, "drawings_with_specification": sorted(scan.drawings_with_specification),
        }

    def forget_tree(self, path):
        self.trees.pop(self._designation_key(Path(path)), None)

    def restore_tree(self, path):
        key = self._designation_key(Path(path))
        try:
            data = self.trees[key]
            return AssemblyScan(list(map(_restore_row, data["rows"])), tuple(data["attached_documents"]),
                                data["marking"], tuple(data["warnings"]),
                                frozenset(data["drawings_with_specification"]),
                                tuple(map(_restore_row, data.get("missing_children", ()))), data.get("name", ""),
                                data.get("section", ""), data.get("note", ""), data.get("execution", -1),
                                material=data.get("material", ""),
                                **{k: data.get(k, "") for k in SUPPLY_FIELDS}), data["embodiment"]
        except (KeyError, TypeError, ValueError, RecursionError):
            self.trees.pop(key, None)
            return None

    def _trim(self):
        for path in self.recent_assemblies[RECENT_LIMIT:]:
            self.set_designation_codes(Path(path), None)
        del self.recent_assemblies[RECENT_LIMIT:]
        keys = {self._designation_key(Path(path)) for path in self.recent_assemblies}
        self.trees = {key: value for key, value in self.trees.items() if key in keys}

    def manufacturing_rules(self):
        values = self.templates.get("manufacturing", {}).get("rules", [])
        return {(row[0], row[1]): row[2] for row in values
                if isinstance(row, list) and len(row) == 3 and all(isinstance(part, str) for part in row)}

    def remember_assembly(self, path: str | Path) -> None:
        filename = str(path)
        if filename.strip():
            key = normcase(normpath(filename))
            remaining = (item for item in self.recent_assemblies if normcase(normpath(item)) != key)
            self.recent_assemblies = [filename, *remaining]
            self._trim()

    def prune_recent_assemblies(self) -> bool:
        remaining = []
        for filename in self.recent_assemblies:
            try:
                exists = S_ISREG(Path(filename).stat().st_mode)
            except (FileNotFoundError, NotADirectoryError):
                exists = False
            except OSError:
                # An access error does not establish that the file has been deleted.
                exists = True
            if exists:
                remaining.append(filename)
            else:
                self.set_designation_codes(Path(filename), None)
        if remaining == self.recent_assemblies:
            return False
        self.recent_assemblies = remaining
        self._trim()
        return True

    @staticmethod
    def _designation_key(path: Path | None) -> str:
        return normcase(normpath(str(path.resolve()))) if path is not None else ""

    def designation_codes(self, path: Path | None) -> tuple[str, str] | None:
        value = self.templates.get("designation", {}).get(self._designation_key(path))
        if isinstance(value, list) and len(value) == 2 and all(isinstance(code, str) for code in value):
            company, project = value
            return company, project
        return None

    def set_designation_codes(self, path: Path | None, codes: tuple[str, str] | None):
        stored = self.templates.setdefault("designation", {})
        key = self._designation_key(path)
        if codes is None:
            stored.pop(key, None)
            self.templates.get("validation", {}).pop(key, None)
        else:
            stored[key] = list(codes)

    def move_designation_codes(self, source: Path, target: Path):
        profiles = self.templates.get("validation", {})
        if self._designation_key(source) in profiles and source != target:
            profiles[self._designation_key(target)] = profiles.pop(self._designation_key(source))
        codes = self.designation_codes(source)
        if codes is not None:
            self.set_designation_codes(target, codes)
            self.set_designation_codes(source, None)


class SettingsStore:
    def __init__(self, path: str | Path | None = None):
        if path is None:
            local = os.environ.get("LOCALAPPDATA")
            directory = Path(local) if local else Path.home() / "AppData" / "Local"
            path = directory / "Global_kompas" / "settings.json"
        self.path = Path(path)

    def load(self) -> AppSettings:
        try:
            data = json.loads(self.path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return AppSettings()
        if not isinstance(data, dict):
            return AppSettings()

        settings = AppSettings()
        recent = data.get("recent_assemblies")
        if isinstance(recent, list):
            seen = set()
            for path in recent:
                if isinstance(path, str) and path.strip() and normcase(normpath(path)) not in seen:
                    seen.add(normcase(normpath(path)))
                    settings.recent_assemblies.append(path)
        templates = data.get("templates")
        if isinstance(templates, dict):
            settings.templates = {name: template for name, template in templates.items() if isinstance(template, dict)}
        options = data.get("options")
        if isinstance(options, dict):
            settings.options = options
        if isinstance(data.get("trees"), dict):
            settings.trees = data["trees"]
        if len(settings.recent_assemblies) > RECENT_LIMIT:
            settings.prune_recent_assemblies()
        settings._trim()
        if isinstance(recent, list) and (recent != settings.recent_assemblies or data.get("trees", {}) != settings.trees):
            try:
                self.save(settings)
            except OSError:
                pass
        return settings

    def save(self, settings: AppSettings) -> None:
        settings._trim()
        content = json.dumps(vars(settings), ensure_ascii=False, allow_nan=False)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        temporary = None
        try:
            with NamedTemporaryFile(
                mode="w", encoding="utf-8", dir=self.path.parent, prefix=".settings-", delete=False,
            ) as file:
                temporary = Path(file.name)
                file.write(content + "\n")
                file.flush()
                os.fsync(file.fileno())
            temporary.replace(self.path)
        finally:
            if temporary is not None:
                temporary.unlink(missing_ok=True)
