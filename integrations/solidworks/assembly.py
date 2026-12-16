from core.cancellation import checkpoint
from collections import Counter
from dataclasses import replace
from math import isfinite
from pathlib import Path, PureWindowsPath

from core.models import AssemblyScan, SpecificationRow


PROG_ID = "SldWorks.Application"
SW_DOC_ASSEMBLY = 2
SW_DONT_REBUILD_ACTIVE_DOC = 1
MODEL_SUFFIXES = {".sldprt", ".sldasm"}


class SolidWorksAssemblyReader:
    def scan(self, path: Path) -> list[SpecificationRow]:
        return self.scan_with_documents(path).rows

    def scan_with_documents(self, path: Path, *, refresh_sources: bool = False) -> AssemblyScan:
        if path.suffix.casefold() != ".sldasm" or not path.is_file():
            raise ValueError("Выберите существующий файл сборки .sldasm.")
        if refresh_sources:
            raise ValueError("Сканирование SOLIDWORKS не предусматривает перестроение сборки.")

        import pythoncom
        from pywintypes import com_error
        from win32com.client import GetActiveObject

        pythoncom.CoInitialize()
        try:
            try:
                application = GetActiveObject(PROG_ID)
            except com_error as error:
                raise RuntimeError("Запустите SOLIDWORKS и повторите сканирование.") from error
            return self._scan_document(application, str(path.resolve()))
        finally:
            pythoncom.CoUninitialize()

    def _scan_document(self, application, path: str) -> AssemblyScan:
        document = application.GetOpenDocumentByName(path)
        opened_here = document is None
        if opened_here:
            options = application.GetOpenDocSpec(path)
            options.ReadOnly = True
            options.Silent = True
            options.UseLightWeightDefault = False
            options.LightWeight = False
            document = application.OpenDoc7(options)
            if document is None:
                raise RuntimeError(f"SOLIDWORKS не открыл сборку «{PureWindowsPath(path).name}» "
                                   f"(код {options.Error}).")

        try:
            if document.GetType() != SW_DOC_ASSEMBLY:
                raise ValueError("Выбранный документ не является сборкой SOLIDWORKS.")
            configuration = document.ConfigurationManager.ActiveConfiguration
            root = configuration.GetRootComponent3(False)
            if root is None:
                raise RuntimeError("SOLIDWORKS не предоставил структуру активной конфигурации. "
                                   "Откройте сборку в разрешённом режиме и повторите сканирование.")
            props = self._properties(document, configuration.Name)
            return AssemblyScan(list(self._rows(application, root)), self._references(application, path),
                                _value(props, "обозначение", "part number", "partno", "number"))
        finally:
            if opened_here:
                application.CloseDoc(document.GetTitle())

    def _rows(self, application, parent) -> tuple[SpecificationRow, ...]:
        quantities = Counter()
        for component in parent.GetChildren() or ():
            checkpoint()
            if component.IsSuppressed() or component.ExcludeFromBOM:
                continue
            configuration = component.ReferencedConfiguration or ""
            source = component.GetPathName() or ""
            model = component.GetModelDoc2()
            detail = (PureWindowsPath(source).suffix.casefold() != ".sldasm" if model is None
                      else model.GetType() != SW_DOC_ASSEMBLY)
            name = PureWindowsPath(source).stem or component.Name2.rsplit("/", 1)[-1]
            path = "" if component.IsVirtual else source
            props = self._properties(model, configuration)
            children = () if detail else self._rows(application, component)
            row = SpecificationRow(
                _value(props, "обозначение", "part number", "partno", "number"),
                _value(props, "наименование", "description", "name") or name,
                1, detail, children,
                source_key=f"{source or component.Name2}\0{configuration}".casefold(),
                section=_value(props, "раздел спецификации", "раздел", "spcsection", "section")
                or ("Детали" if detail else "Сборочные единицы"),
                file_path=path,
                note=_value(props, "примечание", "note", "comments"),
                material=_value(props, "материал", "material") if detail else "",
                mass_kg=_mass_kg(_value(props, "масса, кг", "mass (kg)", "mass_kg")) if detail else 0.0,
                attached_documents=self._references(application, path) if path else (),
                sheet_formats=_value(props, "формат", "format"),
                manufacturing_method=_value(
                    props, "способ изготовления", "метод изготовления", "manufacturing method"
                ),
            )
            quantities[row] += 1

        return tuple(replace(row, quantity=quantity) for row, quantity in sorted(
            quantities.items(), key=lambda item: (item[0].marking, item[0].name, item[0].source_key),
        ))

    @staticmethod
    def _properties(document, configuration: str) -> dict[str, str]:
        if document is None:
            return {}

        from pythoncom import DISPATCH_PROPERTYGET, VT_BYREF, VT_VARIANT
        from win32com.client import VARIANT
        from win32com.client.dynamic import DumbDispatch

        extension = document.Extension._oleobj_
        property_manager_id = extension.GetIDsOfNames(0, "CustomPropertyManager")
        managers = [extension.Invoke(property_manager_id, 0, DISPATCH_PROPERTYGET, True, "")]
        if configuration:
            config = document.GetConfigurationByName(configuration)
            if config is not None:
                managers.append(config.CustomPropertyManager)

        props = {}
        for manager in managers:
            checkpoint()
            names, types, values, resolved, links = [VARIANT(VT_BYREF | VT_VARIANT, None) for _ in range(5)]
            dispatch = DumbDispatch(manager)
            dispatch._FlagAsMethod("GetAll3")
            dispatch.GetAll3(names, types, values, resolved, links)
            props.update((str(name).casefold(), str(value).strip())
                         for name, value in zip(names.value or (), values.value or ()) if value is not None)
        return props

    @staticmethod
    def _references(application, path: str) -> tuple[str, ...]:
        # With AddReadOnlyInfo disabled the result alternates file names and full paths.
        found = application.GetDocumentDependencies2(path, False, False, False) or ()
        unique = {}
        for reference in found[1::2]:
            checkpoint()
            candidate = PureWindowsPath(reference)
            if candidate.is_absolute() and candidate.suffix.casefold() not in MODEL_SUFFIXES:
                unique.setdefault(candidate, str(candidate))
        return tuple(unique.values())


def _value(properties: dict[str, str], *names: str) -> str:
    return next((properties[name] for name in names if properties.get(name)), "")


def _mass_kg(value: str) -> float | None:
    try:
        mass = float(value.replace(",", "."))
    except ValueError:
        return None
    return mass if isfinite(mass) and mass >= 0 else None


def open_in_solidworks(path: Path, *, read_only=False) -> None:
    import pythoncom
    from win32com.client import GetActiveObject, VARIANT
    from win32com.client.dynamic import DumbDispatch

    if not path.is_file():
        raise FileNotFoundError(f"Файл не найден: {path}")
    path = path.resolve()

    pythoncom.CoInitialize()
    try:
        application = GetActiveObject(PROG_ID)
        document = application.GetOpenDocumentByName(str(path))
        if document is None:
            options = application.GetOpenDocSpec(str(path))
            options.ReadOnly = read_only
            document = application.OpenDoc7(options)
            if document is None:
                raise RuntimeError(f"SOLIDWORKS не открыл «{path.name}» (код {options.Error}).")
        status = VARIANT(pythoncom.VT_BYREF | pythoncom.VT_I4, 0)
        application.Visible = True
        dispatch = DumbDispatch(application)
        dispatch._FlagAsMethod("ActivateDoc3")
        active = dispatch.ActivateDoc3(path.name, False, SW_DONT_REBUILD_ACTIVE_DOC, status)
        if active is None:
            raise RuntimeError(f"SOLIDWORKS не активировал «{path.name}» (код {status.value}).")
    finally:
        pythoncom.CoUninitialize()
