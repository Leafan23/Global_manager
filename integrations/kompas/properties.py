from contextlib import contextmanager
from dataclasses import dataclass, replace
from core.models import SUPPLY_FIELDS
from pathlib import Path
from xml.etree import ElementTree

import integrations.kompas.api as kapi
from integrations.kompas.assembly import (
    DOCUMENT_3D_IID,
    PROPERTY_KEEPER_IID,
    KompasAssemblyReader,
    KompasComponent, _dispatch_items,
)


PROPERTY_MANAGER_IID = "{FD515235-4DBA-4F81-8D5C-6FE87C834562}"
SPECIFICATION_SECTIONS = {
    "Документация": 5, "Комплексы": 10, "Сборочные единицы": 15, "Детали": 20,
    "Программные изделия и базы данных": 23, "Стандартные изделия": 25,
    "Прочие изделия": 30, "Инструмент": 32, "Принадлежности": 33, "Приспособления": 34,
    "Материалы": 35, "Комплекты": 40,
}


@dataclass(frozen=True)
class ModelProperties:
    marking: str
    name: str
    section: str
    note: str
    product_code: str = ""
    supply_document: str = ""
    supplier: str = ""


class KompasModelProperties:
    PROPERTY_IDS = (("marking", 4.0), ("name", 5.0), ("section", 20.0), ("note", 7.0))

    def __init__(self):
        self._reader = KompasAssemblyReader()

    def _execution(self, root, index, marking):
        from integrations.kompas.product_extras import EMBODIMENTS_MANAGER_IID

        manager = self._reader.cast(root, EMBODIMENTS_MANAGER_IID)
        current = manager.CurrentEmbodimentIndex
        count = manager.EmbodimentCount
        if index < 0:
            if count == 1:
                index = current
            else:
                matches = [i for i in range(count) if marking.strip() and
                           (manager.GetEmbodimentMarking(i, -1, False) or "").strip().casefold()
                           == marking.strip().casefold()]
                if len(matches) != 1:
                    raise ValueError("Не удалось определить исполнение. Повторите сканирование.")
                index = matches[0]
        if not 0 <= index < count:
            raise ValueError("Исполнение отсутствует в файле. Повторите сканирование.")
        if current != index:
            code = manager.GetEmbodimentMarking(index, -1, False) or str(index)
            raise ValueError(f"В файле активно другое исполнение. Выберите «{code}» в КОМПАСе и откройте свойства снова.")
        return index

    def read_selected(self, path, index, marking):
        with self._open_model(path, read_only=True) as (document, root):
            index = self._execution(root, index, marking)
            values = self.read_supply(document, root)
            return replace(self._read(root, path), **values), index

    def read(self, path: Path) -> ModelProperties:
        with self._open_model(path, read_only=True) as (_, root):
            return self._read(root, path)

    def save(self, path: Path, original: ModelProperties, desired: ModelProperties, *, scope, execution=None) -> bool:
        path = scope.require(path)
        with self._open_model(path, read_only=False) as (document, root):
            scope.require_open_document(document, path)
            if execution is not None:
                self._execution(root, execution, original.marking)
            return self._apply(document, root, path, original, desired, scope, edit_supply=execution is not None)

    @contextmanager
    def _open_model(self, path: Path, *, read_only: bool):
        if path.suffix.casefold() not in {".m3d", ".a3d"} or not path.is_file():
            raise ValueError("Выберите существующий файл детали или сборки.")
        path = path.resolve()
        with kapi.connected_application() as application, kapi.managed_document(
            application.Documents, path, read_only=read_only
        ) as (document, _):
            model = self._reader.cast(document, DOCUMENT_3D_IID)
            yield document, model.TopPart

    @staticmethod
    def _read(root, path: Path) -> ModelProperties:
        model = KompasComponent(root, path.parent)
        return ModelProperties(model.marking, model.name, model.section, model.note)

    def _apply(self, document, root, path: Path, original: ModelProperties,
               desired: ModelProperties, scope, *, edit_supply=False) -> bool:
        current = self._read(root, path)
        custom = None
        if edit_supply:
            custom = SupplyProperties(self, document, root)
            current = replace(current, **custom.values())
        if current != original:
            raise RuntimeError("Свойства модели уже изменились. Откройте окно заново.")
        changes = [
            (property_id, getattr(original, key), getattr(desired, key))
            for key, property_id in self.PROPERTY_IDS
            if getattr(original, key) != getattr(desired, key)
        ]
        supply_changes = {}
        if custom and desired.section.strip().casefold() == "прочие изделия":
            supply_changes = {key: getattr(desired, key) for key in SUPPLY_FIELDS
                              if key not in custom.props or getattr(original, key) != getattr(desired, key)}
        if not changes and not supply_changes:
            return False
        if document.ReadOnly:
            raise PermissionError(f"Файл «{path.name}» открыт только для чтения.")
        if document.Changed:
            raise RuntimeError(f"Сначала сохраните открытый документ «{path.name}» в КОМПАС‑3D.")

        write = self._writer(document, root) if changes else None
        attempted = []
        try:
            for property_id, old, new in changes:
                attempted.append((property_id, old))
                write(property_id, new)
            for key, value in supply_changes.items():
                custom.write(key, value, getattr(original, key))
            actual = self._read(root, path)
            if custom:
                actual = replace(actual, **custom.values())
            if actual != desired:
                raise RuntimeError("КОМПАС‑3D не применил введённые значения.")
            if scope.save_document(document, path) is False or document.Changed:
                raise RuntimeError(f"КОМПАС‑3D не сохранил «{path.name}».")
        except Exception as error:
            try:
                if custom:
                    custom.rollback()
                for property_id, old in reversed(attempted):
                    write(property_id, old)
            except Exception as rollback_error:
                raise RuntimeError(
                    f"{error}\nНе удалось вернуть исходные свойства: {rollback_error}"
                ) from error
            raise
        return True

    def _writer(self, document, root):
        import pythoncom
        from win32com.client import Dispatch

        manager = self._reader.cast(document.Application, PROPERTY_MANAGER_IID)._oleobj_
        get_property = manager.GetIDsOfNames(0, "GetProperty")
        keeper = self._reader.cast(root, PROPERTY_KEEPER_IID)
        original_section = ElementTree.fromstring(keeper.Properties or "<infObject/>").find(
            "./property[@id='SPCSection']"
        )

        def write(property_id: float, value: str):
            prop = manager.Invoke(
                get_property, 0, pythoncom.DISPATCH_METHOD, True, document._oleobj_, property_id
            )
            if prop is None:
                raise RuntimeError(f"В модели отсутствует свойство {property_id:g}.")
            prop = Dispatch(prop)
            if property_id == 20.0:
                success = keeper.SetComplexPropertyValue(
                    prop, self._section_xml(value, original_section)
                )
            else:
                success = keeper.SetPropertyValue(prop, value, True)
            if not success:
                raise RuntimeError(f"КОМПАС‑3D не изменил свойство {property_id:g}.")

        return write

    @staticmethod
    def _section_xml(value: str, original: ElementTree.Element | None) -> str:
        section = ElementTree.Element("document", {"format": "{$sectionName}", "type": "empty"})
        original_name = original.find("property[@id='sectionName']") if original is not None else None
        if original_name is not None and original_name.get("value") == value:
            section.extend(original)
            return ElementTree.tostring(section, encoding="unicode")
        if value not in SPECIFICATION_SECTIONS:
            raise ValueError(f"Неизвестный раздел спецификации «{value}».")
        ElementTree.SubElement(section, "property", id="sectionName", value=value, type="string")
        ElementTree.SubElement(
            section, "property", id="sectionNumb", value=str(SPECIFICATION_SECTIONS[value]), type="int"
        )
        return ElementTree.tostring(section, encoding="unicode")


    def read_supply(self, document, root):
        return SupplyProperties(self, document, root).values()

    @staticmethod
    def _manager_call(manager, name, document, *args):
        from pythoncom import DISPATCH_METHOD

        dispid = manager.GetIDsOfNames(0, name)
        return manager.Invoke(dispid, 0, DISPATCH_METHOD, True, document._oleobj_, *args)

    @staticmethod
    def _set_method(keeper, prop, value):
        from pythoncom import DISPATCH_METHOD

        dispatch = keeper._oleobj_
        dispid = dispatch.GetIDsOfNames(0, "SetPropertyValue")
        return dispatch.Invoke(dispid, 0, DISPATCH_METHOD, True, prop._oleobj_, value, True)

    @staticmethod
    def _get_method(keeper, prop) -> str:
        if prop is None:
            return ""

        from pythoncom import DISPATCH_METHOD, VT_BOOL, VT_BYREF, VT_VARIANT
        from win32com.client import VARIANT

        value = VARIANT(VT_BYREF | VT_VARIANT, None)
        from_source = VARIANT(VT_BYREF | VT_BOOL, False)
        dispatch = keeper._oleobj_
        dispid = dispatch.GetIDsOfNames(0, "GetPropertyValue")
        found = dispatch.Invoke(dispid, 0, DISPATCH_METHOD, True, prop._oleobj_, value, True, from_source)
        return str(value.value).strip() if found and value.value is not None else ""


class SupplyProperties:
    def __init__(self, store, document, root):
        from win32com.client import Dispatch

        self.store = store
        self.document = document
        self.manager = store._reader.cast(document.Application, PROPERTY_MANAGER_IID)._oleobj_
        self.keeper = store._reader.cast(root, PROPERTY_KEEPER_IID)
        self.props = {}
        self.undo = []
        names = {label.casefold(): key for key, label in SUPPLY_FIELDS.items()}
        for raw in _dispatch_items(self.call("GetProperties")):
            prop = Dispatch(raw)
            key = names.get(" ".join((prop.Name or "").split()).casefold())
            if key:
                if key in self.props:
                    raise ValueError(f"В файле несколько свойств «{SUPPLY_FIELDS[key]}».")
                self.props[key] = prop

    def call(self, method, *args):
        return self.store._manager_call(self.manager, method, self.document, *args)

    def values(self):
        return {key: self.store._get_method(self.keeper, self.props.get(key)) for key in SUPPLY_FIELDS}

    def write(self, key, value, previous):
        from pythoncom import Empty
        from win32com.client import Dispatch

        prop = self.props.get(key)
        label = SUPPLY_FIELDS[key]
        if prop is None:
            raw = self.call("AddProperty", Empty)
            if raw is None:
                raise RuntimeError(f"Не удалось добавить свойство «{label}».")
            prop = Dispatch(raw)
            self.undo.append((prop, None))
            prop.Name = label
            prop.DataType = 3  # ksPropertyString
            if not prop.Update():
                raise RuntimeError(f"Не удалось создать свойство «{label}».")
            self.props[key] = prop
            if not value:
                return
        else:
            self.undo.append((prop, previous))
        if not self.store._set_method(self.keeper, prop, value):
            raise RuntimeError(f"Не удалось записать свойство «{label}».")

    def rollback(self):
        for prop, previous in reversed(self.undo):
            restored = (self.call("RemoveProperty", prop._oleobj_) if previous is None
                        else self.store._set_method(self.keeper, prop, previous))
            if not restored:
                raise RuntimeError("Не удалось восстановить свойства поставки.")
