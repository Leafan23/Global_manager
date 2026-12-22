from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from xml.etree import ElementTree

from core.structure import iter_occurrences
from core.progress import report_progress
from integrations.kompas import api
from integrations.kompas.assembly import KompasAssemblyReader, PROPERTY_KEEPER_IID
from integrations.kompas.product_extras import _marking, _value


@dataclass
class Document:
    path: Path
    marking: str = ""
    name: str = ""
    counts: Counter = field(default_factory=Counter)
    error: str = ""

    @property
    def kind(self):
        return "Чертёж" if self.path.suffix.lower() == ".cdw" else "Спецификация"


def attached_paths(source, scan):
    paths = set()

    def add(owner, links):
        for link in links:
            if link and not link.startswith(">") and Path(link).suffix.lower() in (".cdw", ".spw"):
                paths.add((Path(owner).parent / link).resolve())

    add(source, scan.attached_documents)
    for item in iter_occurrences(scan.rows, source, expand_other=False):
        if item.model_path and not item.row.is_body:
            add(item.model_path, item.row.attached_documents)
    return sorted(paths, key=lambda p: (p.suffix.lower(), p.name.casefold(), p))


def sheet_label(fmt):
    code = int(fmt.Format)
    if 0 <= code <= 5:
        multiple = int(fmt.FormatMultiplicity)
        return f"А{code}" + (f"×{multiple}" if multiple > 1 else "")
    return f"{fmt.FormatWidth:g}×{fmt.FormatHeight:g} мм"


def read_document(app, path):
    from win32com.client import Dispatch

    with api.managed_document(app.Documents, path, quiet_application=app) as (doc, opened):
        sheets = doc.LayoutSheets
        if not sheets.Count:
            raise ValueError("Нет листов оформления")
        counts = Counter(sheet_label(Dispatch(api.indexed_property(sheets, "Item", i)).Format)
                         for i in range(sheets.Count))
        row = Document(path, counts=counts)
        try:
            props = ElementTree.fromstring(KompasAssemblyReader.cast(doc, PROPERTY_KEEPER_IID).Properties)
            row.marking, row.name = _marking(props), _value(props, "name")
        except Exception as error:
            row.error = f"Не прочитаны свойства · {error}"
        return row, opened and not row.error


def read_documents(paths, cache, force=False):
    from contextlib import ExitStack

    rows, updated = [], {}
    with ExitStack() as stack:
        app = None
        for n, path in enumerate(paths, 1):
            try:
                stat = path.stat()
                key = (path, stat.st_mtime_ns, stat.st_size)
                if not force and key in cache:
                    row = updated[key] = cache[key]
                else:
                    if app is None:
                        app = stack.enter_context(api.connected_application())
                    row, reusable = read_document(app, path)
                    if reusable:
                        updated[key] = row
            except FileNotFoundError:
                row = Document(path, error="Файл отсутствует")
            except Exception as error:
                row = Document(path, error=str(error))
            rows.append(row)
            report_progress(n, len(paths))
    return rows, updated
