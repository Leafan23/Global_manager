from datetime import date
from pathlib import Path
from xml.etree import ElementTree

import integrations.kompas.api as kapi
from integrations.kompas.assembly import KompasAssemblyReader


STAMP_FIELDS = {
    110: "Разработал", 111: "Проверил", 112: "Технический контроль",
    114: "Нормоконтроль", 115: "Утвердил", 9: "Организация",
}


def _cast(interface, value):
    from pythoncom import IID_IDispatch

    return interface(value._oleobj_.QueryInterface(interface.CLSID, IID_IDispatch))


def first_application(marking: str, folder: Path) -> str:
    parts = marking.removesuffix(" СБ").split(".")
    for index in range(len(parts) - 1, -1, -1):
        segment = parts[index]
        if not segment.isdigit() or not int(segment):
            continue
        if len(segment) <= 3:
            parts[index] = segment[0] + "00" if (
                len(segment) == 3 and index == len(parts) - 1 and segment[0] != "0" and segment[-1] != "0"
            ) else "0" * (3 if len(segment) == 3 else 2)
        candidate = ".".join(parts)
        return candidate if (folder / f"{candidate}.a3d").is_file() else ""
    return ""


class DrawingFiller:
    def fill(self, path: Path, fields: dict, overwrite: bool = False, *, scope):

        def edit(application, document):
            api = kapi.api7_module()
            self._apply(api, application, document, path, fields, overwrite)
            self._save(document, path, scope)

        self._edit(path, edit, scope)

    def change_specification_marking(self, path, before, after, *, scope):
        from win32com.client import Dispatch

        if path.suffix.lower() != ".spw":
            raise ValueError("Выберите спецификацию.")

        def edit(_, document):
            indexed = KompasAssemblyReader.indexed_property
            stamp = Dispatch(indexed(document.LayoutSheets, "Item", 0)).Stamp
            text = Dispatch(indexed(stamp, "Text", 2))
            original = text.Str or ""
            if original.strip() != before.strip():
                raise ValueError("Обозначение спецификации изменилось. Повторите проверку.")
            try:
                text.Str = after
                stamp.Update()
                if Dispatch(indexed(stamp, "Text", 2)).Str.strip() != after:
                    raise RuntimeError("КОМПАС не подтвердил изменение обозначения спецификации.")
                self._save(document, path, scope)
            except Exception:
                text.Str = original
                stamp.Update()
                raise

        self._edit(path, edit, scope)

    def fill_missing_titles(self, path: Path, values: dict[int, str], *, scope, overwrite=False):
        from win32com.client import Dispatch

        def edit(_, document):
            indexed = KompasAssemblyReader.indexed_property
            stamp = Dispatch(indexed(document.LayoutSheets, "Item", 0)).Stamp
            changes = []
            try:
                for number, value in values.items():
                    text = Dispatch(indexed(stamp, "Text", number))
                    original = text.Str or ""
                    if not original.strip() or overwrite:
                        changes.append((text, original))
                        text.Str = value
                if changes:
                    stamp.Update()
                    self._save(document, path, scope)
            except Exception:
                for text, original in changes:
                    text.Str = original
                if changes:
                    stamp.Update()
                raise

        self._edit(path, edit, scope)

    @staticmethod
    def _save(document, path, scope):
        if scope.save_document(document, path) is False or document.Changed:
            raise RuntimeError(f"КОМПАС‑3D не сохранил «{path.name}».")

    def _edit(self, path, action, scope):
        path = scope.require(path)
        if path.suffix.casefold() not in {".cdw", ".spw"} or not path.is_file():
            raise ValueError("Выберите существующий чертёж или спецификацию КОМПАС‑3D.")
        with kapi.connected_application() as application:
            with kapi.managed_document(application.Documents, path, read_only=False) as (document, _):
                scope.require_open_document(document, path)
                if document.ReadOnly or document.Changed:
                    raise RuntimeError("Убедитесь, что документ сохранён и доступен для записи.")
                action(application, document)

    def _apply(self, api, application, document, path, fields, overwrite):
        from win32com.client import Dispatch

        def cell(number):
            return Dispatch(KompasAssemblyReader.indexed_property(stamp, "Text", number))

        layouts = document.LayoutSheets
        if not layouts.Count:
            raise RuntimeError("В документе нет листов оформления.")
        stamp = Dispatch(KompasAssemblyReader.indexed_property(layouts, "Item", 0)).Stamp
        is_spec = document.DocumentType == 3
        marking = cell(2).Str or ""
        values = {number: fields.get(str(number), "") for number in STAMP_FIELDS
                  if number != 112 or not is_spec}
        values[130] = date.today().strftime("%d.%m.%y")
        if not is_spec:
            source_type = self._model_type(api, document)
            if source_type == ".a3d":
                description = document.SpecificationDescriptions.Active
                on_sheet = bool(description and description.ShowOnSheet)
                base = marking.removesuffix(" СБ")
                if base and (marking.endswith(" СБ") == on_sheet):
                    self._set_drawing_number(api, application, document, base, "" if on_sheet else "СБ")
                values[25] = first_application(base, path.parent) if on_sheet else base
            elif source_type == ".m3d":
                roughness = _cast(api.IDrawingDocument, document).SpecRough
                if not roughness.IsCreated and fields.get("roughness"):
                    roughness.Text = fields["roughness"]
                    roughness.SignType = 0
                    roughness.AddSign = True
                    roughness.Update()
                values[25] = first_application(marking, path.parent)
            self._round_mass(api, document, cell(5).Str or "")
        else:
            values[25] = first_application(marking, path.parent)
        for number, value in values.items():
            if value:
                text = cell(number)
                if overwrite or not (text.Str or "").strip():
                    text.Str = value
        stamp.Update()

    @staticmethod
    def _model_type(api, document):
        from pywintypes import com_error
        from win32com.client import Dispatch

        views = _cast(api.IKompasDocument2D, document).ViewsAndLayersManager.Views
        for index in range(views.Count):
            view = Dispatch(KompasAssemblyReader.indexed_property(views, "Item", index))
            try:
                suffix = Path(_cast(api.IAssociationView, view).SourceFileName or "").suffix.casefold()
            except com_error:
                continue
            if suffix in {".a3d", ".m3d"}:
                return suffix
        return ""

    @staticmethod
    def _set_drawing_number(api, application, document, base, suffix):
        manager = _cast(api.IPropertyMng, application)
        keeper = _cast(api.IPropertyKeeper, document)
        prop = manager.GetProperty(document, 4.0)
        root = ElementTree.Element("property", id="marking", fromSource="true", direction="")
        for key, value in (("base", base), ("documentDelimiter", " "), ("documentNumber", suffix)):
            ElementTree.SubElement(root, "property", id=key, type="string", value=value)
        if not keeper.SetComplexPropertyValue(prop, ElementTree.tostring(root, encoding="unicode")):
            raise RuntimeError("КОМПАС‑3D не записал код сборочного чертежа.")
        prop.Update()

    @staticmethod
    def _round_mass(api, document, text):
        settings = _cast(api.IDrawingDocumentSettings, document.DocumentSettings)
        if settings.SheetStampMassUnit == 4:
            return
        try:
            mass = float(text.replace(",", ".").split()[0])
        except (ValueError, IndexError):
            return
        settings.SheetStampMassDigitsCount = 2 if mass < 10 else 1 if mass < 100 else 0
