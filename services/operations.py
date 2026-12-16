from pathlib import Path
from os import startfile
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

    def repair(self, source, embodiment, paths, kinds, configured_codes, default_codes):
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
