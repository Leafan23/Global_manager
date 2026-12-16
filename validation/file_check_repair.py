from dataclasses import replace
from pathlib import Path

from core.structure import ProjectIndex

from validation.file_check import CheckIssue, FileCheck, IssueKind, file_exists
from integrations.kompas.drawing_check import check_drawing
from integrations.kompas.drawing_fill import DrawingFiller
from integrations.kompas.properties import KompasModelProperties
from integrations.kompas.rename import KompasFileRenamer
from services.designation import ModelDesignationAssigner
from services.inventory import attach_suggested_document, check_inventory
from services.write_scope import ProjectWriteScope


_ATTACH = {IssueKind.DRAWING_MISSING: ".cdw", IssueKind.SPECIFICATION_MISSING: ".spw"}
_STAMP = {IssueKind.STAMP_MARKING: 2, IssueKind.STAMP_NAME: 1}


def verify_files(source, scan, *, index=None):
    results = FileCheck().run(str(source), scan, exists=lambda path: file_exists(Path(path)), index=index)
    for index, result in enumerate(results):
        if result.path.suffix.casefold() == ".cdw":
            try:
                issues = check_drawing(Path(result.path))
            except Exception as error:
                issues = (CheckIssue(IssueKind.DRAWING_READ, f"Не удалось проверить основную надпись: {error}"),)
            results[index] = replace(result, issues=(*result.issues, *issues))
    return results


class FileCheckRepair:
    def apply(self, assembly, scan, results, kinds, *, current_embodiment=True, project_codes=None):
        scope = ProjectWriteScope.from_assembly(assembly)
        assembly = scope.require(assembly)
        root = scope.root
        owners = self._document_owners(assembly, scan)
        tasks = [(result, issue.kind) for result in results for issue in result.issues
                 if issue.kind in kinds and issue.kind.automatic]
        suggestions = {}
        if any(kind in _ATTACH for _, kind in tasks):
            suggestions = {(item.model_path, item.extension): item for item in
                           check_inventory(root, assembly, scan).document_suggestions}
        notes = []
        applied = 0
        marking_paths = {Path(result.path).resolve() for result, kind in tasks if kind == IssueKind.MODEL_MARKING}
        if marking_paths:
            if current_embodiment:
                applied, notes = ModelDesignationAssigner().apply(
                    assembly, scan, marking_paths, project_codes=project_codes, scope=scope,
                )
            else:
                notes.append("Для присвоения обозначений выберите «Текущее исполнение» и повторите проверку.")
        renamer = KompasFileRenamer()
        related = set(owners)
        for result, kind in sorted(tasks, key=lambda task: task[1] == IssueKind.FILE_NAME):
            if kind == IssueKind.MODEL_MARKING:
                continue
            path = Path(result.path).resolve()
            try:
                scope.require(path)
                if not path.is_file():
                    raise FileNotFoundError(f"Файл «{path.name}» отсутствует.")
                if kind in _ATTACH:
                    suggestion = suggestions.get((path, _ATTACH[kind]))
                    if suggestion is None or len(suggestion.candidates) != 1:
                        reason = "найдено несколько подходящих файлов" if suggestion and suggestion.candidates else (
                            "подходящий файл не найден"
                        )
                        raise ValueError(reason)
                    candidate, = suggestion.candidates
                    attach_suggested_document(root, suggestion, candidate)
                    related.add(candidate)
                elif kind in _STAMP:
                    model_paths = owners.get(path, set())
                    if len(model_paths) != 1:
                        raise ValueError("Не удалось однозначно определить модель чертежа.")
                    model = KompasModelProperties().read(next(iter(model_paths)))
                    value = model.marking if kind == IssueKind.STAMP_MARKING else model.name
                    if not value.strip():
                        raise ValueError("В свойствах модели нет значения для этого поля.")
                    DrawingFiller().fill_missing_titles(path, {_STAMP[kind]: value}, scope=scope)
                else:
                    if len(result.designations) != 1 or not result.designations[0]:
                        raise ValueError("Для файла нет единственного обозначения.")
                    target, _, warnings = renamer.rename(assembly, path, result.designations[0], tuple(related),
                                                        scope=scope)
                    if assembly == path:
                        assembly = target
                    related.discard(path)
                    related.add(target)
                    notes.extend(f"Не удалось повторно открыть «{name}»." for name in warnings)
                applied += 1
            except Exception as error:
                notes.append(f"{path.name} · {kind.value}: {error}")
        return assembly, applied, notes

    @staticmethod
    def _document_owners(assembly, scan):
        owners: dict[Path, set[Path]] = {}

        index = ProjectIndex.build(assembly, scan)
        for document, models in index.document_owners.items():
            owners.setdefault(Path(document).resolve(), set()).update(Path(model).resolve() for model in models)
        return owners
