import os
from stat import FILE_ATTRIBUTE_REPARSE_POINT
from collections import defaultdict
from dataclasses import dataclass, field
from pathlib import Path

import integrations.kompas.api as kapi
from validation.file_check import FILE_TYPES
from integrations.kompas.assembly import (
    KS_PRODUCT_DOCUMENT_OBJECT, PRODUCT_DATA_IID,
    KompasAssemblyReader, _dispatch_items,
)
from integrations.kompas.rename import DOCUMENT_LINKS_IID
from services.write_scope import ProjectWriteScope
from core.models import AssemblyScan, PURCHASE_SECTIONS


KS_ALL_PRODUCT_OBJECTS = -1
FOFX_RECYCLEONDELETE = 0x00080000
FOFX_EARLYFAILURE = 0x00100000


@dataclass(frozen=True)
class DocumentSuggestion:
    model_path: Path
    extension: str
    candidates: tuple[Path, ...]
    expected_names: tuple[str, ...]


@dataclass(frozen=True)
class InventoryResult:
    external_references: tuple[Path, ...]
    unused_candidates: tuple[Path, ...]
    document_suggestions: tuple[DocumentSuggestion, ...]
    warnings: tuple[str, ...]


@dataclass
class _Model:
    names: set[str] = field(default_factory=set)
    links: set[Path] = field(default_factory=set)
    requires: set[str] = field(default_factory=set)


def _ordered(values):
    return tuple(sorted(values, key=lambda value: (str(value).casefold(), str(value))))


def _reference(path: str | Path, relative_to: Path) -> Path:
    return (relative_to / path).resolve()


def _project_files(root: Path, warnings: list[str]) -> set[Path]:
    def report_error(error):
        warnings.append(f"Не удалось прочитать папку проекта: {error}")

    def is_local(path: Path) -> bool:
        try:
            attributes = getattr(path.lstat(), "st_file_attributes", 0)
            return not path.is_symlink() and not attributes & FILE_ATTRIBUTE_REPARSE_POINT
        except OSError as error:
            report_error(error)
            return False

    files = set()
    for folder, directories, filenames in os.walk(root, onerror=report_error):
        directory = Path(folder)
        directories[:] = [
            name for name in directories
            if is_local(directory / name)
        ]
        files.update(
            directory / name for name in filenames
            if Path(name).suffix.casefold() in FILE_TYPES and is_local(directory / name)
        )
    return files


def check_inventory(
    project_root: str | Path,
    assembly_path: str | Path,
    scan: AssemblyScan,
    *,
    references_complete: bool = False,
) -> InventoryResult:
    """Compare project files with the scan. Completeness must be verified by the scan provider."""
    return _check_inventory(project_root, assembly_path, scan, references_complete=references_complete)


def scan_project_inventory(
    project_root: str | Path, assembly_path: str | Path, scan: AssemblyScan,
) -> InventoryResult:
    return _check_inventory(project_root, assembly_path, scan, read_links=_read_project_links)


def recycle_unused_file(
    project_root: str | Path, assembly_path: str | Path, scan: AssemblyScan, filename: str | Path,
) -> None:
    root = Path(project_root).resolve(strict=True)
    selected = Path(filename).absolute()
    path = selected.resolve(strict=True)
    if path != selected or not path.is_relative_to(root) or not path.is_file():
        raise ValueError("Выберите обычный файл в папке проверенного проекта.")
    before = _file_snapshot((path,))
    report = scan_project_inventory(root, assembly_path, scan)
    if report.warnings or path not in report.unused_candidates or _file_snapshot((path,)) != before:
        raise RuntimeError("Повторная проверка не подтвердила, что выбранный файл можно переместить в корзину.")
    _recycle_file(ProjectWriteScope(root).require(path))


def attach_suggested_document(
    project_root: str | Path, suggestion: DocumentSuggestion, filename: str | Path,
) -> None:
    root = Path(project_root).resolve(strict=True)
    model = suggestion.model_path.resolve(strict=True)
    path = Path(filename).absolute()
    if (
        model != suggestion.model_path or not model.is_relative_to(root) or not model.is_file()
        or model.suffix.casefold() not in {".a3d", ".m3d"}
        or path not in suggestion.candidates or path.resolve(strict=True) != path
        or not path.is_relative_to(root) or not path.is_file()
        or path.suffix.casefold() != suggestion.extension or suggestion.extension not in {".cdw", ".spw"}
    ):
        raise ValueError("Выберите предложенный чертёж или спецификацию в папке проекта.")
    _attach_model_document(model, path, scope=ProjectWriteScope(root))


def _attach_model_document(model, path, *, scope):
    import pythoncom
    from win32com.client import Dispatch, VARIANT

    model = scope.require(model)
    path = scope.require(path)
    with kapi.connected_application() as application:
        reader = KompasAssemblyReader()
        with kapi.managed_document(
            application.Documents, model, read_only=False,
            close_error=f"КОМПАС‑3D не закрыл «{model.name}»."
        ) as (document, opened_here):
            scope.require_open_document(document, model)
            if document.ReadOnly or document.Changed:
                raise RuntimeError(f"Для прикрепления откройте «{model.name}» на запись и сохраните текущие изменения.")
            manager = reader.cast(document, PRODUCT_DATA_IID)
            products = _dispatch_items(reader.indexed_property(manager, "ProductObjects", KS_PRODUCT_DOCUMENT_OBJECT))
            if len(products) > 1 and path.suffix.casefold() == ".spw":
                # The assembly's own document object includes its model among its links.
                products = [item for item in products if any(
                    name and ">" not in name and _reference(name, model.parent) == model
                    for name in _dispatch_items(reader.indexed_property(
                        manager, "ObjectAttachedDocuments", Dispatch(item)._oleobj_))
                )]
            if len(products) != 1:
                raise RuntimeError("Не удалось однозначно определить объект документа в составе изделия.")
            product = Dispatch(products[0])._oleobj_
            raw = manager._oleobj_
            dispid = raw.GetIDsOfNames(0, "ObjectAttachedDocuments")

            def set_links(links):
                raw.InvokeTypes(
                    dispid, 0, pythoncom.DISPATCH_PROPERTYPUT, (pythoncom.VT_VOID, 0),
                    ((pythoncom.VT_DISPATCH, 1), (pythoncom.VT_VARIANT, 1)),
                    product, VARIANT(pythoncom.VT_ARRAY | pythoncom.VT_BSTR, links),
                )

            original = _dispatch_items(reader.indexed_property(manager, "ObjectAttachedDocuments", product))
            attached = {_reference(name, model.parent) for name in original if name and ">" not in name}
            if path in attached:
                return
            if any(link.suffix.casefold() == path.suffix.casefold() and link.is_file() for link in attached):
                raise RuntimeError("К модели уже прикреплён действующий документ этого типа.")
            try:
                set_links((*original, str(path)))
                confirmed = _dispatch_items(reader.indexed_property(manager, "ObjectAttachedDocuments", product))
                if path not in {_reference(name, model.parent) for name in confirmed if name and ">" not in name}:
                    raise RuntimeError("КОМПАС‑3D не подтвердил прикрепление документа.")
                if scope.save_document(document, model) is False or document.Changed:
                    raise RuntimeError("КОМПАС‑3D не подтвердил сохранение модели.")
            except Exception:
                if not opened_here:
                    set_links(original)
                raise


def _recycle_file(path):
    import pythoncom
    import win32con
    import win32file
    from win32com.shell import shell, shellcon

    if win32file.GetDriveType(path.anchor) != win32con.DRIVE_FIXED:
        raise RuntimeError("Перемещение в корзину доступно для файлов на локальном диске.")
    with kapi.connected_application() as application:
        documents = application.Documents
        if KompasAssemblyReader()._find_open_document(documents, path) is not None:
            raise RuntimeError("Закройте выбранный документ КОМПАС‑3D и повторите проверку.")
        operation = pythoncom.CoCreateInstance(
            shell.CLSID_FileOperation, None, pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IFileOperation,
        )
        operation.SetOperationFlags(FOFX_RECYCLEONDELETE | FOFX_EARLYFAILURE | shellcon.FOF_NOERRORUI)
        item = shell.SHCreateItemFromParsingName(str(path), None, shell.IID_IShellItem)
        operation.DeleteItem(item, None)
        operation.PerformOperations()
        if operation.GetAnyOperationsAborted() or path.exists():
            raise RuntimeError("Windows не переместила файл в корзину.")


def _check_inventory(project_root, assembly_path, scan, *, references_complete=False, read_links=None):
    root = Path(project_root).resolve(strict=True)
    if not root.is_dir():
        raise NotADirectoryError(root)
    assembly = Path(assembly_path).resolve()
    if not assembly.is_relative_to(root):
        raise ValueError("Главная сборка находится за пределами выбранной папки проекта.")

    warnings = []
    files = _project_files(root, warnings)
    drawings_with_specification = {_reference(path, root) for path in scan.drawings_with_specification}
    if assembly not in files:
        warnings.append("Главная сборка отсутствует среди доступных файлов папки проекта.")
    references = set()
    models = defaultdict(_Model)
    if read_links is not None:
        try:
            snapshot = _file_snapshot(files)
            references.update(read_links(_ordered(files), warnings))
            if _file_snapshot(_project_files(root, warnings)) != snapshot:
                warnings.append("Состав или содержимое папки изменились во время проверки.")
            references_complete = not warnings
        except (OSError, RuntimeError) as error:
            warnings.append(f"Не удалось полностью проверить ссылки КОМПАС‑3D: {error}")

    def add_model(model_path, marking, links, extensions, *, directory):
        base = model_path.parent if model_path else directory
        linked = {_reference(link, base) for link in links if link and not link.startswith(">")}
        references.update(linked)
        if model_path:
            references.add(model_path)
            model = models[model_path]
            marking = marking.strip()
            if marking and not any(character in marking for character in '<>:"/\\|?*'):
                model.names.add(marking)
            model.names.add(model_path.stem)
            model.links.update(linked)
            model.requires.update(extensions)

    add_model(assembly, scan.marking, scan.attached_documents, (".cdw", ".spw"), directory=assembly.parent)
    pending = [(row, assembly.parent) for row in scan.rows]
    while pending:
        row, directory = pending.pop()
        path = _reference(row.file_path, directory) if row.file_path else None
        section = row.section.strip().casefold()
        extensions = ()
        if path and section not in PURCHASE_SECTIONS:
            if path.suffix.casefold() == ".a3d":
                extensions = (".cdw", ".spw")
            elif section == "детали" and row.sheet_formats.strip().casefold() != "бч":
                extensions = (".cdw",)
        add_model(path, row.marking, row.attached_documents, extensions, directory=directory)
        pending.extend((child, path.parent if path else directory) for child in row.children)

    by_name = defaultdict(set)
    for path in files:
        by_name[path.name.casefold()].add(path)
    suggestions = []
    for path in _ordered(models):
        model = models[path]
        if not model.requires or not path.is_relative_to(root):
            continue
        linked_extensions = {link.suffix.casefold() for link in model.links if link.is_file()}
        if model.links & drawings_with_specification:
            linked_extensions.add(".spw")
        for extension in _ordered(model.requires - linked_extensions):
            names = _ordered({f"{name}{extension}" for name in model.names})
            candidates = _ordered({candidate for name in names for candidate in by_name[name.casefold()]})
            suggestions.append(DocumentSuggestion(path, extension, candidates, names))

    if not references_complete:
        warnings.append("Полнота обхода ссылок не подтверждена. Кандидаты в неиспользуемые файлы скрыты.")
    suggested_paths = {candidate for suggestion in suggestions for candidate in suggestion.candidates}
    unused = _ordered(files - references - suggested_paths) if references_complete and not warnings else ()
    external = _ordered(path for path in references if not path.is_relative_to(root))
    return InventoryResult(external, unused, tuple(suggestions), tuple(warnings))


def _file_snapshot(paths):
    snapshot = {}
    for path in paths:
        info = path.stat()
        snapshot[path] = (info.st_ino, info.st_size, info.st_mtime_ns)
    return snapshot


def _read_project_links(paths, warnings):
    from pywintypes import com_error

    known_links = set()
    reader = KompasAssemblyReader()
    with kapi.com_session():
        try:
            documents = kapi.active_application().Documents
        except com_error as error:
            raise RuntimeError("Откройте КОМПАС‑3D, чтобы проверить ссылки в папке проекта.") from error
        for path in paths:
            try:
                known_links.update(_document_references(reader, documents, path))
            except (com_error, OSError, RuntimeError, TypeError) as error:
                warnings.append(f"Не удалось проверить «{path}»: {error}")
    return known_links


def _document_references(reader, documents, path):
    import pythoncom
    from win32com.client import Dispatch

    with kapi.managed_document(
        documents, path, open_error="Документ не открылся.",
        close_error="КОМПАС‑3D не закрыл документ, открытый для проверки."
    ) as (document, opened_here):
        if not opened_here and document.Changed:
            raise RuntimeError("В документе есть несохранённые изменения.")
        dispatch = reader.cast(document, DOCUMENT_LINKS_IID)._oleobj_
        ok, names, _ = dispatch.InvokeTypes(
            dispatch.GetIDsOfNames(0, "GetExternalFilesNamesEx"), 0, pythoncom.DISPATCH_METHOD,
            (pythoncom.VT_BOOL, 0),
            ((pythoncom.VT_BOOL, 1), (pythoncom.VT_VARIANT | pythoncom.VT_BYREF, 2),
             (pythoncom.VT_VARIANT | pythoncom.VT_BYREF, 2)),
            False,
        )
        if not ok:
            raise RuntimeError("КОМПАС‑3D не вернул список внешних файлов.")
        links = list(_dispatch_items(names))
        if path.suffix.casefold() in {".a3d", ".m3d"}:
            manager = reader.cast(document, PRODUCT_DATA_IID)
            objects = reader.indexed_property(manager, "ProductObjects", KS_ALL_PRODUCT_OBJECTS)
            for item in _dispatch_items(objects):
                links.extend(_dispatch_items(
                    reader.indexed_property(manager, "ObjectAttachedDocuments", Dispatch(item)._oleobj_)
                ))
        return {
            target for name in links if name and ">" not in name and "://" not in name
            if (target := _reference(name, path.parent)) != path
        }
