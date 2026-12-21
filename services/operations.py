from collections import Counter
from concurrent.futures import CancelledError
from dataclasses import replace
from pathlib import Path
from core.cancellation import scan_until_stopped
from os import startfile
from validation.engine import MARKING, ATTACH, reverse_results
from validation.file_check import CheckIssue, IssueKind
from validation.file_check_repair import FileCheckRepair, verify_files
from integrations.kompas.embodiments import list_embodiments
from integrations.kompas.export import export_dxf, export_pdf
from integrations.kompas.manufacturing import KompasManufacturingStore
from integrations.kompas.properties import KompasModelProperties
from integrations.kompas.rename import KompasFileRenamer
from services.designation import infer_designation_codes
from services.inventory import attach_suggested_document, scan_project_inventory
from integrations.kompas.drawing_fill import DrawingFiller
from core.structure import reference_path


def _issue_key(path, issue):
    ref = None
    if issue.kind == IssueKind.LOCATION and issue.target:
        ref = issue.target[0]
    elif issue.kind in {IssueKind.DETACH, IssueKind.OCCURRENCE_LINK, IssueKind.OCCURRENCE_STALE}:
        ref = issue.target
    return path, issue.kind, ref


def _limit_attempts(results, attempts, from_file):
    def limit(path, issue):
        active = getattr(issue, "reverse", issue) if from_file else issue
        if attempts[_issue_key(path, active)] < 3:
            return issue
        return CheckIssue(active.kind, f"Не получилось исправить ({active.kind.value})\n{active}", False)

    return [replace(row, issues=tuple(limit(row.path, issue) for issue in row.issues))
            for row in results]


def export_name(source, extension, template):
    pattern = template.get(extension, "{name}")
    stem = str(pattern).replace("{name}", source.stem)
    if extension == "pdf" and source.suffix.casefold() == ".spw" and not stem.upper().endswith(" СП"):
        stem += " СП"
    filename = stem + f".{extension}"
    return filename


def batch_sources(scan, index, selected, extension, scope):
    """None selects the whole tree. Keep attachments specific to each occurrence."""
    found = {}
    def include(path):
        path = Path(path).resolve()
        suffixes = (".m3d",) if extension == "dxf" else (".cdw", ".spw")
        if path.suffix.lower() in suffixes and scope.is_inside(path) and path.is_file():
            found[path] = None

    if selected is None and extension != "dxf":
        for link in scan.attached_documents:
            include(reference_path(link, index.root))
    for item in index.occurrences:
        owner = item
        while owner and selected is not None and owner.row is not selected:
            owner = owner.parent
        if selected is not None and owner is None:
            continue
        if extension == "dxf":
            if item.model_path:
                include(item.model_path)
        else:
            parent = item
            while parent and not parent.model_path:
                parent = parent.parent
            for link in item.row.attached_documents:
                include(reference_path(link, parent.model_path if parent else index.root))
    return sorted(found)


def run_files(paths, action):
    done, errors = [], []
    for path in dict.fromkeys(paths):
        try:
            action(path)
        except Exception as error:
            errors.append(f"{path}: {error}")
        else:
            done.append(path)
    return done, errors


class ProjectOperations:
    def __init__(self, project):
        self.project = project

    verify = staticmethod(verify_files)
    inventory = staticmethod(scan_project_inventory)
    attach = staticmethod(attach_suggested_document)
    embodiments = staticmethod(list_embodiments)
    properties = KompasModelProperties
    manufacturing = KompasManufacturingStore

    @staticmethod
    def rename(assembly, source, stem, related):
        return KompasFileRenamer().rename(assembly, source, stem, related)

    @staticmethod
    def print_files(files):
        return run_files(files, lambda filename: startfile(filename, "print"))

    @staticmethod
    def export(source, output, scope, extension):
        convert = {"dxf": export_dxf, "pdf": export_pdf}[extension]
        return convert(source, output, scope=scope)

    def export_many(self, paths, folder, extension, template, scope):
        folder = scope.require(folder)
        def convert(path):
            scope.require(path)
            name = export_name(path, extension, template)
            target = scope.require(folder / name)
            if target.parent != folder or target.exists():
                raise ValueError(f"Недоступное или занятое имя: {name}")
            self.export(path, target, scope, extension)
        return run_files(paths, convert)

    @staticmethod
    def fill(paths, fields, overwrite, scope):
        def write(path):
            DrawingFiller().fill(scope.require(path), fields, overwrite, scope=scope)
        return run_files(paths, write)

    def repair(self, source, embodiment, paths, kinds, configured_codes, default_codes, policy=None,
               *, rename_types=None, stop_event=None):
        if policy is not None:
            return self._repair_stages(source, embodiment, paths, kinds, policy, rename_types, stop_event)
        fresh = self.project.read(source, embodiment=embodiment)
        candidates = [result for result in verify_files(source, fresh) if result.path in paths]
        project_codes = configured_codes or infer_designation_codes(fresh) or default_codes
        target, applied, notes = FileCheckRepair().apply(
            source, fresh, candidates, kinds, current_embodiment=embodiment is None,
            project_codes=project_codes,
        )
        try:
            if applied:
                try:
                    updated = self.project.read(target, refresh_sources=True, embodiment=embodiment)
                except Exception as error:
                    notes.append(f"Не удалось обновить сборку после перестроения: {error}")
                    updated = self.project.read(target, embodiment=embodiment)
            else:
                updated = self.project.read(target, embodiment=embodiment)
            return target, applied, notes, updated, verify_files(target, updated)
        except Exception as error:
            notes.append(f"Не удалось повторить проверку: {error}")
            return target, applied, notes, None, []


    def _repair_stages(self, source, embodiment, paths, kinds, policy, rename_types, stop_event):
        total, notes = 0, []
        current = embodiment in (None, 0)
        attempts = Counter()

        def refresh(rebuild=False):
            def read():
                scan = self.project.read(source, embodiment=embodiment, refresh_sources=rebuild)
                return scan, verify_files(source, scan, policy=policy, current=current)
            return scan_until_stopped(stop_event, read)

        def stopped():
            return source, total, notes, None, None

        try:
            scan, results = refresh()
        except CancelledError:
            return stopped()
        from_file = IssueKind.FROM_FILE in kinds
        protected = {r.path for r in results if from_file and any(
            hasattr(i, "reverse") and i.reverse.target[1] and i.reverse.target[0][0] != i.reverse.target[1][0]
            for i in r.issues)}
        stages = [{IssueKind.LOCATION}, set(ATTACH), {IssueKind.DETACH}, {IssueKind.VIEW_SOURCE},
                  {IssueKind.FROM_FILE}, MARKING,
                  {IssueKind.OCCURRENCE_LINK, IssueKind.OCCURRENCE_STALE},
                  {IssueKind.MARKING_LINK}, {IssueKind.DRAWING_PROJECT, IssueKind.SPEC_PROJECT},
                  {IssueKind.STAMP_MARKING, IssueKind.STAMP_NAME},
                  {IssueKind.FILE_NAME}]
        deferred_files = set()
        title_actions = {IssueKind.FILE_NAME, IssueKind.FROM_FILE, IssueKind.STAMP_MARKING, IssueKind.STAMP_NAME}
        while stages:
            if stop_event is not None and stop_event.is_set():
                return stopped()
            group = stages.pop(0)
            selected = group.intersection(kinds)
            view = reverse_results(results) if from_file else results
            candidates = [r for r in view if r.path in paths and (group != MARKING or r.path not in protected) and
                          not (selected & title_actions and r.path in deferred_files) and
                          (IssueKind.FILE_NAME not in group or rename_types is None
                           or r.path.suffix.casefold() in rename_types) and
                          any(i.automatic and i.kind in selected for i in r.issues)]
            if not candidates:
                continue
            if selected & {IssueKind.VIEW_SOURCE, IssueKind.LOCATION, IssueKind.DRAWING_PROJECT,
                           IssueKind.SPEC_PROJECT, IssueKind.MARKING_LINK}:
                # Bulk choices for other files must not overwrite newly refreshed properties.
                deferred_files.update(r.path for r in candidates)
            pending = {_issue_key(r.path, i) for r in candidates for i in r.issues
                       if i.automatic and i.kind in selected}
            source, count, errors = FileCheckRepair().apply(
                source, scan, candidates, selected, current_embodiment=current, stop_event=stop_event)
            attempts.update(pending)
            try:
                scan, results = refresh(bool(count))
            except CancelledError:
                total += count
                return stopped()
            except Exception as error:
                notes.append(f"Не удалось обновить сборку · {error}")
                try:
                    scan, results = refresh()
                except CancelledError:
                    total += count
                    return stopped()
                except Exception as retry:
                    return source, total + count, [*notes, *errors, str(retry)], None, []
            results = _limit_attempts(results, attempts, from_file)
            remaining = {_issue_key(r.path, i) for r in (reverse_results(results) if from_file else results)
                         for i in r.issues}
            total += min(count, len(pending - remaining))
            notes.extend(e for e in errors if e not in notes)
            # Recheck dependencies after every batch, including parent numbering.
            if group == MARKING or pending & remaining:
                stages.insert(0, group)
        return source, total, notes, scan, results
