from core.cancellation import checkpoint
from collections import Counter
from dataclasses import dataclass, replace
from functools import cached_property
from pathlib import Path
from shutil import copyfile
from tempfile import NamedTemporaryFile
from xml.etree import ElementTree

import integrations.kompas.api as kapi
from integrations.kompas.api import KD_DO_NOT_SAVE_CHANGES
from services.write_scope import ProjectWriteScope
from core.models import AssemblyScan, SpecificationRow
from services.specification import SpecificationBuilder


KS_DOCUMENT_ASSEMBLY = 5
KS_ALL_PARTS = 0
DOCUMENT_3D_IID = "{7B60E769-06C3-4FDC-9677-7B5EF5180308}"
DOCUMENT_LINKS_IID = "{58890FE8-E671-4561-994A-600DD29032E4}"
FEATURE_IID = "{EF4343FA-985D-4FE9-AD5F-439BC8F92958}"
PROPERTY_KEEPER_IID = "{AE7377CB-28C6-468E-B667-73117BCDC300}"
BODY_IID = "{4F122E22-0AA6-46E1-841F-A2504B145995}"
MASS_INERTIA_IID = "{666C987F-2700-4C35-B8CE-DB8BFB5AAF02}"
RESULT_BODIES_DISPID = 2010
PRODUCT_DATA_IID = "{468578BC-BEAF-4053-AED9-4E10C48305C1}"
KS_PRODUCT_DOCUMENT_OBJECT = 1
KS_EFT_SPC_CONNECTED_TO_SHEET = 14


class KompasComponent:
    is_body = False
    missing_children = ()

    @cached_property
    def execution(self):
        from integrations.kompas.product_extras import EMBODIMENTS_MANAGER_IID
        from pywintypes import com_error

        try:
            return KompasAssemblyReader.cast(self._dispatch, EMBODIMENTS_MANAGER_IID).CurrentEmbodimentIndex
        except (com_error, AttributeError):
            return -1

    def __init__(self, dispatch, directory: Path, attachments=None):
        self._dispatch = dispatch
        self._directory = directory
        self._attachments = attachments

    @property
    def detail(self) -> bool:
        return self._dispatch.Detail

    @property
    def marking(self) -> str:
        return self._dispatch.Marking or ""

    @property
    def name(self) -> str:
        return self._dispatch.Name or ""

    @property
    def source(self) -> str:
        filename = self._dispatch.FileName or ""
        if not filename or filename.startswith(">"):
            return filename
        return str(self._directory / filename)

    @cached_property
    def _properties(self) -> ElementTree.Element:
        keeper = KompasAssemblyReader.cast(self._dispatch, PROPERTY_KEEPER_IID)
        return ElementTree.fromstring(keeper.Properties or "<infObject/>")

    @property
    def note(self) -> str:
        note = self._properties.find("./property[@id='note']")
        value = note.get("value", "") if note is not None else ""
        if value.strip():
            return value
        if self._attachments is None or self.is_body or not self.source:
            return ""
        return self._attachments.note_for_source(self.source, self._dispatch, self.marking)

    @property
    def sheet_formats(self) -> str:
        formats = self._properties.find("./property[@id='format']")
        return formats.get("value", "") if formats is not None else ""

    @property
    def supply(self):
        if self.is_body or self._attachments is None:
            return {}
        return self._attachments.supply_for_source(self.source, self.execution)

    @property
    def material_amount(self):
        from integrations.kompas.product_extras import material_amount

        return material_amount(self._properties)

    @property
    def material(self) -> str:
        return (self._dispatch.Material or "").strip()

    @property
    def mass_kg(self) -> float:
        return self._dispatch.Mass / 1000  # IPart7.Mass возвращает граммы.

    @property
    def section(self) -> str:
        section = self._properties.find("./property[@id='SPCSection']")
        value = _section_name(section)
        if self._attachments is not None and (not value or section.get("fromSource") == "true"):
            source_value = self._attachments.section_for_source(self.source)
            if source_value:
                return source_value

        default = "Детали" if self.detail else "Сборочные единицы"
        if value and value != default:
            return value
        if self._dispatch.Standard:
            return "Стандартные изделия"
        return default

    @property
    def attached_documents(self) -> tuple[str, ...]:
        if self._attachments is None:
            return ()
        return self._attachments.for_component(self._dispatch, self.source)

    @property
    def manufacturing_method(self) -> str:
        return self._attachments.manufacturing_for_source(self.source)[0] if self._attachments else ""

    @property
    def first_operation(self) -> str:
        return self._attachments.manufacturing_for_source(self.source)[1] if self._attachments else ""

    def children(self):
        from win32com.client import Dispatch

        source = self.source
        directory = Path(source).parent if source and not source.startswith(">") else self._directory
        parts = KompasAssemblyReader.indexed_property(self._dispatch, "PartsEx", KS_ALL_PARTS)
        references = set()
        for part in _dispatch_items(parts):
            checkpoint()
            dispatch = Dispatch(part)
            references.add(getattr(dispatch, "Reference", None))
            feature = KompasAssemblyReader.cast(dispatch, FEATURE_IID)
            if (not feature.Excluded and not dispatch.IsLayoutGeometry and not dispatch.IsBillet
                    and getattr(dispatch, "CreateSpcObjects", True)):
                yield KompasComponent(dispatch, directory, self._attachments)

        if not self.detail:
            collection = getattr(self._dispatch, "Parts", None)
            if collection is not None and collection.Count > len(_dispatch_items(parts)):
                self.missing_children = self._missing_parts(collection, references, directory)
            yield from self._own_bodies(directory)

    def _missing_parts(self, collection, references, directory):
        """PartsEx omits unresolved occurrences. Keep them out of the BOM."""
        from win32com.client import Dispatch

        missing = Counter()
        for index in range(collection.Count):
            checkpoint()
            part = Dispatch(KompasAssemblyReader.indexed_property(collection, "Item", index))
            if part.Reference in references or not part.FileName or part.FileName.startswith(">"):
                continue
            path = directory / part.FileName
            if path.suffix.casefold() not in {".a3d", ".m3d"} or path.is_file():
                continue
            if (part.IsLayoutGeometry or part.IsBillet or not getattr(part, "CreateSpcObjects", True)
                    or KompasAssemblyReader.cast(part, FEATURE_IID).Excluded):
                continue
            detail = path.suffix.casefold() == ".m3d"
            row = SpecificationRow(
                (part.Marking or "").strip(), (part.Name or "").strip() or path.stem, 1, detail,
                source_key=str(path).casefold(), file_path=str(path),
                section="Детали" if detail else "Сборочные единицы",
            )
            missing[row] += 1
        return tuple(replace(row, quantity=count) for row, count in missing.items())

    def _own_bodies(self, directory: Path):
        import pythoncom
        from win32com.client import Dispatch

        feature = KompasAssemblyReader.cast(self._dispatch, FEATURE_IID)
        # KOMPAS v24 exposes this property by DISPID but does not resolve its name.
        bodies = feature._oleobj_.Invoke(RESULT_BODIES_DISPID, 0, pythoncom.DISPATCH_PROPERTYGET, True)
        owner_reference = self._dispatch.Reference
        seen = set()
        for item in _dispatch_items(bodies):
            checkpoint()
            body = KompasAssemblyReader.cast(Dispatch(item), BODY_IID)
            parent = body.Parent
            if parent is None or parent.Reference != owner_reference or not body.IsSolid:
                continue
            if not getattr(body, "CreateSpcObjects", True) or body.BodyId in seen:
                continue
            seen.add(body.BodyId)
            yield KompasBody(body, directory, self._attachments)


class KompasBody(KompasComponent):
    execution = -1
    is_body = True
    detail = True
    source = ""

    @property
    def body_id(self):
        return self._dispatch.BodyId

    @property
    def section(self):
        from integrations.kompas.product_extras import _value

        return _value(self._properties, "SPCSection/sectionName", "SPCSection") or "Детали"

    @property
    def marking(self):
        from integrations.kompas.product_extras import _marking

        return super().marking.strip() or _marking(self._properties)

    @property
    def name(self):
        from integrations.kompas.product_extras import _value

        return _value(self._properties, "name") or super().name

    @cached_property
    def _mass_properties(self):
        return KompasAssemblyReader.cast(self._dispatch, MASS_INERTIA_IID)

    @property
    def material(self) -> str:
        return (self._mass_properties.Material or "").strip()

    @property
    def mass_kg(self) -> float:
        factor = {0: 0.001, 1: 1.0, 2: 1000.0}.get(self._mass_properties.MassUnits)
        if factor is not None:
            return self._mass_properties.Mass * factor
        mass = self._properties.find("./property[@id='mass']")
        return float(mass.get("value", "0") or "0") if mass is not None else 0.0


def _dispatch_items(value):
    if value is None:
        return ()
    return value if isinstance(value, (tuple, list)) else (value,)


def _section_name(section: ElementTree.Element | None) -> str:
    name = section.find("property[@id='sectionName']") if section is not None else None
    return name.get("value", "").strip() if name is not None else ""


@dataclass(frozen=True)
class _SourceProperties:
    section: str = ""
    links: tuple[str, ...] = ()
    manufacturing_method: str = ""
    first_operation: str = ""
    extras: tuple[SpecificationRow, ...] = ()
    note: str = ""
    # Indexed by the source model's execution number, including blank notes.
    execution_notes: tuple[tuple[str, str], ...] = ()


class KompasAttachments:
    def __init__(self, reader, documents, document, path: Path):
        self._reader = reader
        self._documents = documents
        self._document = document
        self._manager = reader.cast(document, PRODUCT_DATA_IID)
        self._directory = path.parent
        self._supply = {}
        self._source_cache: dict[Path, _SourceProperties] = {}
        self._path = path
        self._drawing_specs: dict[Path, tuple[tuple[str, ...], bool]] = {}
        self.warnings: list[str] = []

    def for_assembly(self) -> tuple[str, ...]:
        return self._model_links(self._document, self._directory, self._manager)

    def _model_links(self, document, directory, manager=None):
        from pywintypes import com_error

        try:
            if manager is None:
                manager = self._reader.cast(document, PRODUCT_DATA_IID)
            links = self._document_links(manager, directory)
        except (com_error, AttributeError) as error:
            self.warnings.append(f"Не удалось прочитать прикреплённые документы · {error}")
            links = ()
        return self._complete_links(links, document, directory)

    @property
    def drawings_with_specification(self) -> frozenset[str]:
        return frozenset(str(path) for path, (_, on_sheet) in self._drawing_specs.items() if on_sheet)

    def for_component(self, component, source: str) -> tuple[str, ...]:
        own = self._source_properties(source).links
        if source and ">" not in source and Path(source).suffix.casefold() == ".a3d":
            # The occurrence's product object can carry the parent assembly's documents.
            model_path = Path(source).resolve()
            return tuple(link for link in own if Path(link).resolve() != model_path)
        return own

    def section_for_source(self, source: str) -> str:
        return self._source_properties(source).section

    def supply_for_source(self, source, execution):
        from integrations.kompas.properties import KompasModelProperties
        from integrations.kompas.product_extras import EMBODIMENTS_MANAGER_IID
        from pywintypes import com_error
        from win32com.client import Dispatch

        if not source or source.startswith(">"):
            return {}
        path = Path(source).resolve()
        key = (path, execution)
        if key not in self._supply:
            self._supply[key] = {}
            try:
                with kapi.managed_document(self._documents, path) as (doc, _):
                    root = self._reader.cast(doc, DOCUMENT_3D_IID).TopPart
                    manager = self._reader.cast(root, EMBODIMENTS_MANAGER_IID)
                    if execution >= 0 and execution != manager.CurrentEmbodimentIndex:
                        root = Dispatch(self._reader.indexed_property(manager, "Embodiment", execution))
                    self._supply[key] = KompasModelProperties().read_supply(doc, root)
            except (com_error, ValueError, RuntimeError, AttributeError) as error:
                self.warnings.append(f"Не прочитаны свойства поставки «{path.name}» · {error}")
        return self._supply[key]

    def note_for_source(self, source, occurrence, marking):
        data = self._source_properties(source)
        if not data.execution_notes:
            return data.note
        from integrations.kompas.product_extras import EMBODIMENTS_MANAGER_IID
        from pywintypes import com_error

        try:
            index = self._reader.cast(occurrence, EMBODIMENTS_MANAGER_IID).CurrentEmbodimentIndex
        except (com_error, AttributeError):
            index = None
        if isinstance(index, int) and 0 <= index < len(data.execution_notes):
            return data.execution_notes[index][1]
        key = marking.strip().casefold()
        matches = [value for code, value in data.execution_notes if key and code.casefold() == key]
        return matches[0] if len(matches) == 1 else ""

    def _read_notes(self, component, path):
        from integrations.kompas.product_extras import EMBODIMENTS_MANAGER_IID
        from pywintypes import com_error
        from win32com.client import Dispatch

        try:
            manager = self._reader.cast(component._dispatch, EMBODIMENTS_MANAGER_IID)
            count = manager.EmbodimentCount
            if count <= 1 and component.note:
                return _SourceProperties(note=component.note)
            current = manager.CurrentEmbodimentIndex
            notes = []
            for index in range(count):
                checkpoint()
                code = (manager.GetEmbodimentMarking(index, -1, False) or "").strip()
                value = component.note if index == current else ""
                if not value:
                    try:
                        obj = self._reader.indexed_property(manager, "Embodiment", index)
                        value = KompasComponent(Dispatch(obj), path.parent).note
                    except (com_error, AttributeError, ElementTree.ParseError) as error:
                        self.warnings.append(f"Не прочитано примечание «{path.name}», исполнение {index}: {error}")
                notes.append((code, value))
            if count <= 1:
                return _SourceProperties(note=notes[0][1] if notes else component.note)
            return _SourceProperties(execution_notes=tuple(notes))
        except (com_error, AttributeError, ElementTree.ParseError) as error:
            self.warnings.append(f"Не удалось прочитать примечания «{path.name}»: {error}")
            return _SourceProperties()

    def manufacturing_for_source(self, source: str) -> tuple[str, str]:
        data = self._source_properties(source)
        return data.manufacturing_method, data.first_operation

    def extras_for_source(self, source: str) -> tuple[SpecificationRow, ...]:
        return self._source_properties(source).extras

    def _source_properties(self, source: str) -> _SourceProperties:
        if not source or ">" in source:
            return _SourceProperties()

        path = Path(source).resolve()
        if path == self._path:
            return _SourceProperties()
        if path not in self._source_cache:
            self._source_cache[path] = self._read_source(path)
        return self._source_cache[path]

    def _read_source(self, path: Path) -> _SourceProperties:
        from pywintypes import com_error
        from integrations.kompas.manufacturing import KompasManufacturingStore
        from integrations.kompas.embodiments import _list_from_document
        from integrations.kompas.product_extras import read_product_extras

        if not path.is_file():
            return _SourceProperties()
        document = self._reader._find_open_document(self._documents, path)
        opened_here = document is None
        data = _SourceProperties()
        try:
            if opened_here:
                document = kapi.open_document(self._documents, path, optional=True)
            if document is None:
                return _SourceProperties()
            links = self._model_links(document, path.parent)
            data = replace(data, links=links)
            root = self._reader.cast(document, DOCUMENT_3D_IID).TopPart
            component = KompasComponent(root, path.parent)
            data = replace(self._read_notes(component, path), links=links)
            section = _section_name(component._properties.find("./property[@id='SPCSection']"))
            data = replace(data, section=section)
            if path.suffix.casefold() == ".m3d":
                try:
                    info = KompasManufacturingStore().read_model(document, root)
                except (com_error, AttributeError):
                    return data
                return replace(data, manufacturing_method=info.manufacturing_method, first_operation=info.first_feature)
            if path.suffix.casefold() == ".a3d":
                try:
                    if len(_list_from_document(document)) <= 1:
                        return replace(data, extras=tuple(read_product_extras(document, path.parent)))
                    self.warnings.append(
                        f"Для ручных позиций «{path.name}» отсканируйте подсборку отдельно, выбрав исполнение."
                    )
                except (com_error, AttributeError) as error:
                    self.warnings.append(f"Не удалось прочитать ручные позиции «{path.name}»: {error}")
            return data
        except com_error:
            return data
        finally:
            if opened_here and document is not None:
                kapi.close_document(document)

    def _document_links(self, manager, directory: Path) -> tuple[str, ...]:
        from win32com.client import Dispatch

        objects = self._reader.indexed_property(manager, "ProductObjects", KS_PRODUCT_DOCUMENT_OBJECT)
        return tuple(dict.fromkeys(
            path for item in _dispatch_items(objects)
            for path in self._links(manager, Dispatch(item), directory)
        ))

    def _links(self, manager, product, directory: Path) -> tuple[str, ...]:
        links = self._reader.indexed_property(manager, "ObjectAttachedDocuments", product._oleobj_)
        return tuple(dict.fromkeys(
            str(directory / filename) for filename in _dispatch_items(links)
            if filename and ">" not in filename
        ))

    def _complete_links(self, links, document=None, directory=None):
        from pywintypes import com_error

        if document is not None and directory is not None:
            try:
                specs, _ = self._document_specifications(document, directory)
                links = (*links, *specs)
            except (com_error, AttributeError, RuntimeError) as error:
                self.warnings.append(f"Не удалось прочитать спецификации модели · {error}")
        for link in links:
            checkpoint()
            if Path(link).suffix.casefold() == ".cdw":
                self._read_drawing_specifications(Path(link).resolve())
        return tuple(str(path) for path in dict.fromkeys(Path(link).resolve() for link in links))

    def _read_drawing_specifications(self, path: Path):
        from pywintypes import com_error

        if path not in self._drawing_specs:
            result = (), False
            if path.is_file():
                try:
                    with kapi.managed_document(
                        self._documents, path, open_error="КОМПАС‑3D не открыл документ."
                    ) as (drawing, _):
                        result = self._document_specifications(drawing, path.parent, check_sheet=True)
                except (com_error, AttributeError, RuntimeError) as error:
                    self.warnings.append(f"Не удалось проверить спецификацию на чертеже «{path.name}»: {error}")
            self._drawing_specs[path] = result
        return self._drawing_specs[path]

    def _document_specifications(self, document, directory: Path, *, check_sheet=False):
        from pywintypes import com_error
        from win32com.client import Dispatch

        try:
            descriptions = document.SpecificationDescriptions
        except (com_error, AttributeError):
            descriptions = None
        links = []
        on_sheet = False
        for index in range(descriptions.Count if descriptions is not None else 0):
            checkpoint()
            try:
                description = Dispatch(self._reader.indexed_property(descriptions, "Item", index))
                filename = description.SpecificationDocumentName
            except (com_error, AttributeError) as error:
                self.warnings.append(f"Не удалось прочитать описание спецификации №{index + 1} · {error}")
                continue
            if filename and Path(filename).suffix.casefold() == ".spw":
                links.append(str(directory / filename))
            if check_sheet and description.ShowOnSheet:
                on_sheet = True
        if check_sheet or document.DocumentType == KS_DOCUMENT_ASSEMBLY:
            try:
                links.extend(self._external_specification_paths(document, directory))
            except (com_error, AttributeError, RuntimeError) as error:
                self.warnings.append(
                    f"Не удалось прочитать внешние спецификации «{Path(document.PathName).name}»: {error}"
                )
        return tuple(links), on_sheet

    def _external_specification_paths(self, document, directory: Path) -> tuple[str, ...]:
        import pythoncom

        dispatch = self._reader.cast(document, DOCUMENT_LINKS_IID)._oleobj_
        ok, names, types = dispatch.InvokeTypes(
            dispatch.GetIDsOfNames(0, "GetExternalFilesNamesEx"), 0, pythoncom.DISPATCH_METHOD,
            (pythoncom.VT_BOOL, 0),
            ((pythoncom.VT_BOOL, 1), (pythoncom.VT_VARIANT | pythoncom.VT_BYREF, 2),
             (pythoncom.VT_VARIANT | pythoncom.VT_BYREF, 2)),
            False,
        )
        if not ok:
            raise RuntimeError("КОМПАС‑3D не вернул список внешних файлов.")
        return tuple(
            str(directory / name) for name, kind in zip(_dispatch_items(names), _dispatch_items(types))
            if kind == KS_EFT_SPC_CONNECTED_TO_SHEET and name and Path(name).suffix.casefold() == ".spw"
        )


class KompasAssemblyReader:
    def scan(self, path: Path) -> list[SpecificationRow]:
        return self.scan_with_documents(path).rows

    def scan_with_documents(self, path: Path, *, refresh_sources: bool = False,
                            embodiment: int | None = None) -> AssemblyScan:
        if path.suffix.lower() != ".a3d" or not path.is_file():
            raise ValueError("Выберите существующий файл сборки .a3d.")

        scope = ProjectWriteScope.from_assembly(path)
        if refresh_sources or embodiment is not None:
            path = scope.require(path)
        with kapi.com_session():
            path = path.resolve()
            if embodiment is None:
                return self._scan_document(path, refresh_sources=refresh_sources)
            with NamedTemporaryFile(prefix=".gk-execution-", suffix=path.suffix,
                                    dir=path.parent, delete=False) as file:
                scratch = Path(file.name)
            try:
                copyfile(path, scratch)
                return self._scan_document(
                    scratch, refresh_sources=refresh_sources, embodiment=embodiment, original_path=path
                )
            finally:
                scratch.unlink(missing_ok=True)

    def _scan_document(self, path: Path, *, refresh_sources: bool, embodiment: int | None = None,
                       original_path: Path | None = None) -> AssemblyScan:
        from pywintypes import com_error
        from win32com.client import Dispatch
        from integrations.kompas.embodiments import use_embodiment
        from integrations.kompas.product_extras import read_product_extras

        try:
            application = kapi.active_application()
        except com_error as error:
            hresult = error.hresult & 0xFFFFFFFF
            raise RuntimeError(
                f"Не удалось подключиться к КОМПАС‑3D (0x{hresult:08X}). "
                "Откройте КОМПАС‑3D и повторите сканирование."
            ) from error

        documents = application.Documents
        with kapi.managed_document(
            documents, path, open_error=f"КОМПАС‑3D не открыл сборку «{path.name}»."
        ) as (document, _):
            if document.DocumentType != KS_DOCUMENT_ASSEMBLY:
                raise ValueError("Выбранный документ не является сборкой КОМПАС‑3D.")
            with use_embodiment(document, embodiment):
                model = self.cast(document, DOCUMENT_3D_IID)
                if refresh_sources and not kapi.rebuild(model):
                    raise RuntimeError("Свойства сохранены, но КОМПАС‑3D не перестроил сборку.")
                root = model.TopPart
                attachments = KompasAttachments(self, documents, document, original_path or path)
                component = KompasComponent(Dispatch(root), path.parent, attachments)
                rows = SpecificationBuilder().build(component, attachments.extras_for_source)
                try:
                    rows.extend(read_product_extras(document, path.parent))
                except (com_error, AttributeError) as error:
                    attachments.warnings.append(f"Не удалось прочитать ручные позиции сборки: {error}")
                links = tuple(link for link in attachments.for_assembly() if Path(link) != path)
                return AssemblyScan(rows, links, component.marking, tuple(attachments.warnings),
                                    attachments.drawings_with_specification, component.missing_children, component.name,
                                    component.section, component.note, component.execution, material=component.material)

    _find_open_document = staticmethod(kapi.find_open_document)
    indexed_property = staticmethod(kapi.indexed_property)
    cast = staticmethod(kapi.cast)
