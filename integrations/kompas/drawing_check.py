from pathlib import Path
from xml.etree import ElementTree

from validation.file_check import CheckIssue, IssueKind
import integrations.kompas.api as kapi
from integrations.kompas.assembly import KompasAssemblyReader, PROPERTY_KEEPER_IID


_DRAWING = 1
_STAMP_FIELDS = (
    (2, CheckIssue(IssueKind.STAMP_MARKING, "В основной надписи не заполнено обозначение.")),
    (1, CheckIssue(IssueKind.STAMP_NAME, "В основной надписи не заполнено наименование.")),
)


def check_drawing(path: Path) -> tuple[str, ...]:
    """Check the designation and name on the first sheet without saving the drawing."""
    from pywintypes import com_error

    path = Path(path)
    if path.suffix.casefold() != ".cdw" or not path.is_file():
        raise ValueError("Выберите существующий чертёж КОМПАС‑3D (.cdw).")
    path = path.resolve()
    with kapi.com_session():
        try:
            application = kapi.active_application()
        except com_error as error:
            raise RuntimeError("Откройте КОМПАС‑3D и повторите проверку чертежа.") from error

        try:
            return _check_open_drawing(application, path)
        except com_error as error:
            raise RuntimeError(f"КОМПАС‑3D не смог проверить основную надпись «{path.name}».") from error


def _check_open_drawing(application, path: Path) -> tuple[str, ...]:
    with kapi.managed_document(application.Documents, path, quiet_application=application) as (document, _):
        props = ElementTree.fromstring(KompasAssemblyReader.cast(document, PROPERTY_KEEPER_IID).Properties)
        return _drawing_issues(document, path, props)


def _model_views(doc, path):
    from pywintypes import com_error

    api = kapi.api7_module()
    views = api.IDrawingDocument(doc).ViewsAndLayersManager.Views
    for index in range(1, views.Count):
        view = views.Item(index)
        try:
            association = api.IAssociationView(view)
            name = association.SourceFileName
        except com_error as error:
            # Обычный вид может не поддерживать интерфейс или само свойство.
            if error.hresult in (-2147467262, -2147352573):
                continue
            raise
        if name and Path(name).suffix.lower() in {".a3d", ".m3d"}:
            yield (path.parent / name).resolve(), association


def _linked(marking):
    return marking is not None and marking.get("fromSource", "").lower() in {"true", "1"}


def _drawing_issues(doc, path, props, owners=()):
    first = next(iter(_model_views(doc, path)), None)
    return _view_issues(_check_stamp(doc), first, props, owners)


def _view_issues(stamp, first, props, owners):
    if first is None:
        return stamp
    source, _ = first
    if owners and source not in owners:
        kind = IssueKind.VIEW_SOURCE
        expected = "\n".join(map(str, sorted(owners)))
        message = f"{kind.value}.\nИсточник вида — {source}\nРодитель чертежа — {expected}"
        automatic = len(owners) == 1 and next(iter(owners)).is_file()
        return (*stamp, CheckIssue(kind, message, automatic, source))
    marking = props.find("./property[@id='marking']")
    if _linked(marking):
        return stamp
    kind = IssueKind.MARKING_LINK
    automatic = marking is not None and source.is_file()
    # Не записываем вручную то же поле, которое будет получать значение из модели.
    return (*(i for i in stamp if i.kind != IssueKind.STAMP_MARKING),
            CheckIssue(kind, kind.value, automatic, frozenset({source})))


def replace_view_source(path, owners, previous, scope):
    path = scope.require(path)
    if path.suffix.lower() != ".cdw" or len(owners) != 1:
        raise ValueError("Не удалось однозначно определить родительскую модель.")
    target = scope.require(next(iter(owners)))
    if not target.is_file() or target.suffix.lower() not in {".a3d", ".m3d"}:
        raise ValueError("Родительская модель недоступна.")
    with kapi.connected_application() as app:
        with kapi.managed_document(app.Documents, path, read_only=False, quiet_application=app) as (doc, owned):
            scope.require_open_document(doc, path)
            if not owned or doc.ReadOnly or doc.Changed:
                raise RuntimeError("Закройте чертёж перед заменой источника вида.")
            first = next(_model_views(doc, path), None)
            if not first or first[0] != previous:
                raise ValueError("Источник вида изменился. Повторите проверку.")
            keeper = KompasAssemblyReader.cast(doc, PROPERTY_KEEPER_IID)
            props = ElementTree.fromstring(keeper.Properties)
            marking = props.find("./property[@id='marking']")
            code = ""
            if _linked(marking):
                # Rebuilding replaces the base designation, including any inline СБ.
                previous_xml = ElementTree.tostring(marking)
                code = _enable_source(marking)
                if ElementTree.tostring(marking) != previous_xml:
                    keeper.Properties = ElementTree.tostring(props, encoding="unicode")
            view = first[1]
            view.SourceFileName = str(target)
            if not view.Update() or not view.Rebuild():
                raise RuntimeError("Не удалось обновить ассоциативный вид.")
            updated = next(_model_views(doc, path), None)
            if not updated or updated[0] != target:
                raise RuntimeError("КОМПАС не подтвердил замену источника вида.")
            if code:
                _verify_code(ElementTree.fromstring(keeper.Properties).find("./property[@id='marking']"), code)
            if scope.save_document(doc, path) is False or doc.Changed:
                raise RuntimeError("Не удалось сохранить чертёж.")


def _enable_source(marking):
    marking.set("fromSource", "true")
    base = marking.find("./property[@id='base']")
    number = marking.find("./property[@id='documentNumber']")
    if base is not None and base.get("value", "").rstrip().endswith(" СБ"):
        if number is None:
            raise ValueError("В обозначении нет отдельного поля для кода документа СБ.")
        if not number.get("value"):
            number.set("value", "СБ")
            delimiter = marking.find("./property[@id='documentDelimiter']")
            if delimiter is not None:
                delimiter.set("value", " ")
        base.set("value", base.get("value").rstrip()[:-3])
    return number.get("value", "") if number is not None else ""


def _verify_code(marking, code):
    number = marking.find("./property[@id='documentNumber']") if marking is not None else None
    if code and (number is None or number.get("value") != code):
        raise RuntimeError("Не удалось сохранить код документа.")


def enable_marking_link(path, owners, scope, *, rebuild_for=None):
    from integrations.kompas.product_extras import _marking
    path = scope.require(path)
    if path.suffix.lower() != ".cdw" or len(owners) != 1:
        raise ValueError("Не удалось однозначно определить модель чертежа.")
    with kapi.connected_application() as app:
        with kapi.managed_document(app.Documents, path, read_only=False, quiet_application=app) as (doc, owned):
            scope.require_open_document(doc, path)
            if not owned or doc.ReadOnly or doc.Changed:
                raise RuntimeError("Закройте чертёж перед включением связи.")
            first = next(_model_views(doc, path), None)
            if not first or first[0] not in owners or not first[0].is_file():
                raise ValueError("Источник видов не соответствует модели чертежа.")
            keeper = KompasAssemblyReader.cast(doc, PROPERTY_KEEPER_IID)
            props = ElementTree.fromstring(keeper.Properties)
            marking = props.find("./property[@id='marking']")
            if marking is None:
                raise ValueError("Не найдено свойство обозначения.")
            if rebuild_for is not None:
                if not _linked(marking):
                    raise ValueError("Сначала включите связь обозначения с моделью.")
                if _marking(props).strip().startswith(rebuild_for):
                    return
            elif _linked(marking):
                return
            code = _enable_source(marking)
            keeper.Properties = ElementTree.tostring(props, encoding="unicode")
            if not first[1].Rebuild():
                raise RuntimeError("Не удалось перестроить вид.")
            if not kapi.api7_module().IKompasDocument2D1(doc).RebuildDocument():
                raise RuntimeError("Не удалось перестроить чертёж.")
            refreshed = ElementTree.fromstring(keeper.Properties)
            current = refreshed.find("./property[@id='marking']")
            if not _linked(current):
                raise RuntimeError("КОМПАС не включил связь обозначения.")
            _verify_code(current, code)
            if rebuild_for and not _marking(refreshed).strip().casefold().startswith(rebuild_for.casefold()):
                raise RuntimeError("После перестроения обозначение осталось от другого проекта. Проверьте модель.")
            if scope.save_document(doc, path) is False or doc.Changed:
                raise RuntimeError("Не удалось сохранить чертёж.")


def _check_stamp(document) -> tuple[str, ...]:
    from win32com.client import Dispatch

    if document.DocumentType != _DRAWING:
        raise ValueError("Выбранный документ не является чертежом КОМПАС‑3D.")

    layouts = document.LayoutSheets
    if not layouts.Count:
        raise RuntimeError("В чертеже нет листов оформления.")
    indexed = KompasAssemblyReader.indexed_property
    first_sheet = indexed(layouts, "Item", 0)
    stamp = Dispatch(first_sheet).Stamp if first_sheet is not None else None
    if stamp is None:
        raise RuntimeError("На первом листе чертежа нет основной надписи.")

    issues = []
    for cell_id, issue in _STAMP_FIELDS:
        text = indexed(stamp, "Text", cell_id)
        if text is None:
            raise RuntimeError("В основной надписи первого листа нет стандартных полей.")
        if not (Dispatch(text).Str or "").strip():
            issues.append(issue)
    return tuple(issues)


def document_info(path, *, inspect_links=True, owners=()):
    from integrations.kompas.product_extras import _marking, _value

    with kapi.connected_application() as app:
        with kapi.managed_document(app.Documents, path, quiet_application=app) as (doc, _):
            props = ElementTree.fromstring(KompasAssemblyReader.cast(doc, PROPERTY_KEEPER_IID).Properties)
            first, stamp = None, ()
            if path.suffix.casefold() == ".cdw":
                first = next(_model_views(doc, path), None)
                stamp = _view_issues(_check_stamp(doc), first, props, owners)
            links = tuple(nested_links(doc, path)) if inspect_links else ()
            return _marking(props), _value(props, "name"), stamp, links, first[0] if first else None


def nested_links(document, path):
    from win32com.client import Dispatch

    drawing = path.suffix.lower() == ".cdw"
    if drawing:
        collection = document.SpecificationDescriptions
    else:
        collection = kapi.api7_module().ISpecificationDocument(document).AttachedDocuments
    for i in range(collection.Count if collection is not None else 0):
        obj = Dispatch(KompasAssemblyReader.indexed_property(collection, "Item", i))
        if drawing and obj.ShowOnSheet:
            continue
        name = obj.SpecificationDocumentName if drawing else obj.Name
        if name and ">" not in name:
            yield (path.parent / name).resolve(), i


def detach_link(path, target, scope):
    from win32com.client import Dispatch

    path = scope.require(path)
    with kapi.connected_application() as app:
        with kapi.managed_document(app.Documents, path, read_only=False) as (doc, owned):
            scope.require_open_document(doc, path)
            if not owned or doc.ReadOnly or doc.Changed:
                raise RuntimeError("Закройте документ перед откреплением.")
            indices = [i for name, i in nested_links(doc, path) if name == target]
            if len(indices) != 1:
                raise ValueError("Связь не найдена или неоднозначна.")
            drawing = path.suffix.lower() == ".cdw"
            items = (doc.SpecificationDescriptions if drawing else
                     kapi.api7_module().ISpecificationDocument(doc).AttachedDocuments)
            obj = Dispatch(KompasAssemblyReader.indexed_property(items, "Item", indices[0]))
            if drawing:
                obj.SpecificationDocumentName = ""
                if obj.Update() is False:
                    raise RuntimeError("Не удалось обновить связь чертежа.")
            elif not obj.Delete():
                raise RuntimeError("Не удалось открепить документ.")
            if any(name == target for name, _ in nested_links(doc, path)):
                raise RuntimeError("Связь сохранилась.")
            if scope.save_document(doc, path) is False or doc.Changed:
                raise RuntimeError("Не удалось сохранить документ.")
