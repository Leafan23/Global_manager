from pathlib import Path

from validation.file_check import CheckIssue, IssueKind
import integrations.kompas.api as kapi
from integrations.kompas.assembly import KompasAssemblyReader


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
        return _check_stamp(document)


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


def document_info(path):
    from xml.etree import ElementTree
    from integrations.kompas.assembly import PROPERTY_KEEPER_IID
    from integrations.kompas.product_extras import _marking, _value
    from integrations.kompas.rename import KompasFileRenamer

    with kapi.connected_application() as app:
        with kapi.managed_document(app.Documents, path, quiet_application=app) as (doc, _):
            props = ElementTree.fromstring(KompasAssemblyReader.cast(doc, PROPERTY_KEEPER_IID).Properties)
            stamp = _check_stamp(doc) if path.suffix.casefold() == ".cdw" else ()
            links = KompasFileRenamer().external_links(doc, path)
            return _marking(props), _value(props, "name"), stamp, links
