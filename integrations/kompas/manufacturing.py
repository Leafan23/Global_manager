from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path
from types import SimpleNamespace

from integrations.kompas.assembly import (
    FEATURE_IID,
    PROPERTY_KEEPER_IID,
    RESULT_BODIES_DISPID,
    _dispatch_items,
)
from integrations.kompas.properties import PROPERTY_MANAGER_IID, KompasModelProperties


MANUFACTURING_PROPERTY = "Способ изготовления"
KS_OPERATION_TREE = 0
KS_PROPERTY_STRING = 3


@dataclass(frozen=True)
class ManufacturingInfo:
    first_feature: str
    manufacturing_method: str
    material: str


def suggest_manufacturing_method(material: str, first_feature: str,
                                 rules: Mapping[tuple[str, str], str]) -> str:
    key = (_normalized(material), _normalized(first_feature))
    if not all(key):
        return ""
    for (rule_material, rule_feature), method in rules.items():
        if key == (_normalized(rule_material), _normalized(rule_feature)):
            return method.strip()
    return ""


def _normalized(value: str) -> str:
    return " ".join(value.casefold().split())


def _first_active_feature(features, result_bodies) -> str:
    for feature in sorted(features, key=lambda item: item.OrderNumber):
        if not feature.Valid or feature.Excluded or feature.IsRollBacked:
            continue
        if result_bodies(feature):
            name = (feature.Label or feature.Name or "").strip()
            if name:
                return name
    return ""


class KompasManufacturingStore(KompasModelProperties):
    def read(self, path: Path) -> ManufacturingInfo:
        with self._open_model(path, read_only=True) as (document, root):
            return self.read_model(document, root)

    def read_model(self, document, root) -> ManufacturingInfo:
        manager, keeper = self._property_interfaces(document, root)
        prop = self._find_property(manager, document)
        return ManufacturingInfo(self._first_feature(root), self._get_method(keeper, prop),
                                 (root.Material or "").strip())

    def write(self, path: Path, manufacturing_method: str, *, scope) -> bool:
        from pythoncom import Empty
        from win32com.client import Dispatch

        method = manufacturing_method.strip()
        path = scope.require(path)
        with self._open_model(path, read_only=False) as (document, root):
            scope.require_open_document(document, path)
            manager, keeper = self._property_interfaces(document, root)
            prop = self._find_property(manager, document)
            previous = self._get_method(keeper, prop)
            if previous == method:
                return False
            if document.ReadOnly:
                raise PermissionError(f"Файл «{path.name}» открыт только для чтения.")
            if document.Changed:
                raise RuntimeError(f"Сначала сохраните открытый документ «{path.name}» в КОМПАС‑3D.")

            created = prop is None
            try:
                if created:
                    result = self._manager_call(manager, "AddProperty", document, Empty)
                    if result is None:
                        raise RuntimeError(f"КОМПАС‑3D не добавил свойство «{MANUFACTURING_PROPERTY}».")
                    prop = Dispatch(result)
                    prop.Name = MANUFACTURING_PROPERTY
                    prop.DataType = KS_PROPERTY_STRING
                    if not prop.Update():
                        raise RuntimeError(f"КОМПАС‑3D не создал свойство «{MANUFACTURING_PROPERTY}».")
                if not self._set_method(keeper, prop, method) or self._get_method(keeper, prop) != method:
                    raise RuntimeError(f"КОМПАС‑3D не записал свойство «{MANUFACTURING_PROPERTY}».")
                if scope.save_document(document, path) is False or document.Changed:
                    raise RuntimeError(f"КОМПАС‑3D не сохранил «{path.name}».")
            except Exception as error:
                try:
                    if prop is not None:
                        restored = (self._manager_call(manager, "RemoveProperty", document, prop._oleobj_)
                                    if created else self._set_method(keeper, prop, previous))
                        if not restored:
                            raise RuntimeError("КОМПАС‑3D не вернул исходное значение свойства.")
                except Exception as rollback_error:
                    raise RuntimeError(f"{error}\n{rollback_error}") from error
                raise
            return True

    def _first_feature(self, root) -> str:
        from pythoncom import DISPATCH_PROPERTYGET
        from win32com.client import Dispatch

        feature = self._reader.cast(root, FEATURE_IID)._oleobj_
        items = feature.Invoke(2009, 0, DISPATCH_PROPERTYGET, True, KS_OPERATION_TREE, True, False)
        features = []
        for item in _dispatch_items(items):
            dispatch = self._reader.cast(Dispatch(item), FEATURE_IID)._oleobj_
            values = {
                name: dispatch.Invoke(dispid, 0, DISPATCH_PROPERTYGET, True)
                for name, dispid in (
                    ("OrderNumber", 2019), ("Valid", 2004), ("Excluded", 2005),
                    ("IsRollBacked", 2017), ("Label", 2016), ("Name", 2001),
                )
            }
            features.append(SimpleNamespace(_oleobj_=dispatch, **values))

        def result_bodies(item):
            return item._oleobj_.Invoke(RESULT_BODIES_DISPID, 0, DISPATCH_PROPERTYGET, True)

        return _first_active_feature(features, result_bodies)

    def _property_interfaces(self, document, root):
        manager = self._reader.cast(document.Application, PROPERTY_MANAGER_IID)._oleobj_
        return manager, self._reader.cast(root, PROPERTY_KEEPER_IID)

    def _find_property(self, manager, document):
        from win32com.client import Dispatch

        for item in _dispatch_items(self._manager_call(manager, "GetProperties", document)):
            prop = Dispatch(item)
            if _normalized(prop.Name or "") == _normalized(MANUFACTURING_PROPERTY):
                return prop
        return None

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
