from dataclasses import dataclass, field
from enum import Enum
from functools import cache
from ntpath import normpath
from pathlib import Path, PureWindowsPath
from stat import S_ISREG

from core.models import AssemblyScan, PURCHASE_SECTIONS
from core.structure import ProjectIndex, reference_path


FILE_TYPES = {
    ".a3d": "Сборка",
    ".m3d": "Деталь",
    ".cdw": "Чертёж",
    ".spw": "Спецификация",
    ".frw": "Фрагмент",
    ".kdw": "Текстовый документ",
}


def file_exists(path: Path) -> bool:
    try:
        return S_ISREG(path.stat().st_mode)
    except (FileNotFoundError, NotADirectoryError, ValueError):
        return False
    except OSError:
        # A temporarily inaccessible file may still exist.
        return True


class IssueKind(Enum):
    FILE_NAME = "Имя файла не соответствует шаблону"
    PROJECT = "Код предприятия или проекта"
    LEVEL = "Структура или иерархия обозначения"
    DUPLICATE = "Повтор обозначения"
    LOCATION = "Внешняя или потерянная ссылка"
    DRAWING_MISSING = "Не прикреплён чертёж"
    SPECIFICATION_MISSING = "Не найдена спецификация"
    STAMP_MARKING = "В основной надписи нет обозначения"
    STAMP_NAME = "В основной надписи нет наименования"
    MODEL_MARKING = "Не заполнено обозначение модели"
    DRAWING_READ = "Не удалось проверить основную надпись"
    BROKEN_LINK = "Прикреплённый файл отсутствует"

    @property
    def automatic(self):
        return self not in {IssueKind.DRAWING_READ, IssueKind.BROKEN_LINK}


class CheckIssue(str):
    def __new__(cls, kind: IssueKind, message: str, automatic=None, target=None):
        issue = super().__new__(cls, message)
        issue.kind = kind
        issue.automatic = kind.automatic if automatic is None else automatic
        issue.target = target
        return issue


@dataclass(frozen=True)
class FileCheckResult:
    path: PureWindowsPath
    designations: tuple[str, ...]
    issues: tuple[str, ...]

    @property
    def status(self):
        if not self.issues:
            return "pass"
        return "warning" if all(issue.automatic for issue in self.issues) else "error"

    @property
    def file_type(self) -> str:
        suffix = self.path.suffix.casefold()
        return FILE_TYPES.get(suffix, suffix[1:].upper() or "Файл")


@dataclass
class _FileEntry:
    designations: set[str] = field(default_factory=set)
    linked_extensions: set[str] = field(default_factory=set)
    is_model: bool = False
    needs_detail_drawing: bool = False
    has_specification_on_drawing: bool = False
    broken_links: set[PureWindowsPath] = field(default_factory=set)


def _check_file_name(path: PureWindowsPath, entry: _FileEntry) -> tuple[str, ...]:
    issues = []
    designations = _ordered_designations(entry)
    if entry.is_model and "" in designations:
        issues.append(CheckIssue(IssueKind.MODEL_MARKING, "Не заполнено обозначение модели."))

    expected_names = [
        f"{designation}{path.suffix}" for designation in designations
        if designation and designation.casefold() != path.stem.casefold()
    ]
    if expected_names:
        expected = ", ".join(f"«{name}»" for name in expected_names)
        issues.append(CheckIssue(IssueKind.FILE_NAME,
                                 f"Имя «{path.name}» не соответствует обозначению модели. Ожидается {expected}."))
    return tuple(issues)


def _check_required_documents(path: PureWindowsPath, entry: _FileEntry) -> tuple[str, ...]:
    is_assembly = entry.is_model and path.suffix.casefold() == ".a3d"
    needs_drawing = is_assembly or entry.needs_detail_drawing
    issues = []
    if needs_drawing and ".cdw" not in entry.linked_extensions:
        issues.append(CheckIssue(IssueKind.DRAWING_MISSING, "Не прикреплён чертёж (.cdw)."))
    if is_assembly and ".spw" not in entry.linked_extensions and not entry.has_specification_on_drawing:
        issues.append(CheckIssue(IssueKind.SPECIFICATION_MISSING, "Не найдена спецификация (.spw или на чертеже)."))
    return tuple(issues)


def _ordered_designations(entry: _FileEntry) -> tuple[str, ...]:
    return tuple(sorted(entry.designations, key=lambda value: (value.casefold(), value)))


def _check_broken_links(path: PureWindowsPath, entry: _FileEntry) -> tuple[str, ...]:
    return tuple(
        CheckIssue(IssueKind.BROKEN_LINK, f"Прикреплённый файл отсутствует: {link}")
        for link in sorted(entry.broken_links)
    )


class FileCheck:
    RULES = (_check_file_name, _check_required_documents, _check_broken_links)

    def run(self, assembly_path: str, scan: AssemblyScan, *, exists=None,
            index: ProjectIndex | None = None) -> list[FileCheckResult]:
        files: dict[PureWindowsPath, _FileEntry] = {}
        on_sheet = {PureWindowsPath(normpath(path)) for path in scan.drawings_with_specification}
        if index is None:
            index = ProjectIndex.build(assembly_path, scan)
        # Cache only within this check. Files may change between checks.
        exists = cache(exists) if exists is not None else None
        self._add_model(files, index.root, scan.marking, scan.attached_documents, on_sheet, exists=exists)
        for model, occurrences in index.by_model.items():
            for item in occurrences:
                row = item.row
                section = row.section.strip().casefold()
                if section in PURCHASE_SECTIONS or section == "материалы":
                    continue
                needs_drawing = section == "детали" and row.sheet_formats.strip().casefold() != "бч"
                self._add_model(files, model, row.marking, row.attached_documents, on_sheet,
                                needs_drawing, exists=exists)
        for item in index.occurrences:
            row = item.row
            if not item.model_path and row.attached_documents and row.section.strip().casefold() not in PURCHASE_SECTIONS:
                self._add_model(files, None, row.marking, row.attached_documents, on_sheet, exists=exists)

        results = []
        for path, entry in sorted(files.items(), key=lambda item: (item[0].name.casefold(), item[0])):
            issues = tuple(issue for rule in self.RULES for issue in rule(path, entry))
            results.append(FileCheckResult(path, _ordered_designations(entry), issues))
        return results

    @staticmethod
    def _add_model(files, model: PureWindowsPath | None, marking: str, links: tuple[str, ...], on_sheet,
                   needs_detail_drawing: bool = False, *, exists=None):
        marking = marking.strip()
        if model is not None and exists is not None and not exists(model):
            return
        broken = set()
        linked = set()
        for link in links:
            if not link:
                continue
            path = reference_path(link, model)
            if exists is not None and not exists(path):
                broken.add(path)
                continue
            linked.add(path)
            files.setdefault(path, _FileEntry()).designations.add(marking)
        if model is not None:
            entry = files.setdefault(model, _FileEntry())
            entry.designations.add(marking)
            entry.is_model = True
            entry.needs_detail_drawing |= needs_detail_drawing
            entry.linked_extensions.update(link.suffix.casefold() for link in linked)
            entry.has_specification_on_drawing |= bool(linked & on_sheet)
            entry.broken_links.update(broken)
