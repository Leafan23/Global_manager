from dataclasses import replace
from pathlib import Path

from core.structure import ProjectIndex
from core.progress import report_progress
from validation.engine import validate, MARKING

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


def verify_files(source, scan, *, index=None, policy=None, current=True):
    if policy is not None:
        return validate(source, scan, policy, index, current)
    results = FileCheck().run(str(source), scan, exists=lambda path: file_exists(Path(path)), index=index)
    for index, result in enumerate(results):
        report_progress(index, len(results))
        if result.path.suffix.casefold() == ".cdw":
            try:
                issues = check_drawing(Path(result.path))
            except Exception as error:
                issues = (CheckIssue(IssueKind.DRAWING_READ, f"Не удалось проверить основную надпись: {error}"),)
            results[index] = replace(result, issues=(*result.issues, *issues))
    report_progress(len(results), len(results))
    return results


class FileCheckRepair:
    def apply(self, assembly, scan, results, kinds, *, current_embodiment=True, project_codes=None):
        scope = ProjectWriteScope.from_assembly(assembly)
        assembly = scope.require(assembly)
        root = scope.root
        owners = self._document_owners(assembly, scan)
        tasks = [(result, issue) for result in results for issue in result.issues
                 if issue.kind in kinds and issue.automatic]
        suggestions = {}
        if any(i.kind in _ATTACH and not i.target for _, i in tasks):
            suggestions = {(item.model_path, item.extension): item for item in
                           check_inventory(root, assembly, scan).document_suggestions}
        notes = []
        applied = 0
        marking_paths = {Path(result.path).resolve() for result, i in tasks if i.kind == IssueKind.MODEL_MARKING and not i.target}
        if marking_paths:
            if current_embodiment:
                applied, notes = ModelDesignationAssigner().apply(
                    assembly, scan, marking_paths, project_codes=project_codes, scope=scope,
                )
            else:
                notes.append("Для присвоения обозначений выберите «Текущее исполнение» и повторите проверку.")
        renamer = KompasFileRenamer()
        related = set(owners).union(*owners.values())
        changed = set()
        for result, issue in sorted(tasks, key=lambda task: task[1].kind == IssueKind.FILE_NAME):
            kind = issue.kind
            if kind == IssueKind.MODEL_MARKING and not issue.target:
                continue
            path = Path(result.path).resolve()
            try:
                scope.require(path)
                if not path.is_file():
                    raise FileNotFoundError(f"Файл «{path.name}» отсутствует.")
                if kind in MARKING:
                    if path in changed or not current_embodiment:
                        continue
                    if any(i.kind in MARKING and i.automatic and i.kind not in kinds for i in result.issues):
                        raise ValueError("Выберите все связанные ошибки обозначения этого файла.")
                    store = KompasModelProperties()
                    model = store.read(path)
                    if (model.marking.strip(),) != result.designations:
                        raise ValueError("Обозначение исходного файла отличается от вхождения.")
                    if not store.save(path, model, replace(model, marking=issue.target), scope=scope):
                        continue
                    changed.add(path)
                elif kind == IssueKind.LOCATION:
                    renamer.redirect(path, *issue.target, scope)
                elif kind in _ATTACH:
                    suggestion = issue.target or suggestions.get((path, _ATTACH[kind]))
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
                elif kind == IssueKind.FILE_NAME:
                    if not issue.target and (len(result.designations) != 1 or not result.designations[0]):
                        raise ValueError("Для файла нет единственного обозначения.")
                    target, _, warnings = renamer.rename(assembly, path, issue.target or result.designations[0], tuple(related),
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
