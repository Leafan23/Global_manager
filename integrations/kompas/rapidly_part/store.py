from pathlib import Path

from integrations.kompas.manufacturing import (
    FEATURE_IID, KS_PROPERTY_STRING, RESULT_BODIES_DISPID, KompasManufacturingStore, _dispatch_items,
)

from .formatting import format_dimension, format_mass
from .models import PartData, format_number
from .serialization import parse_name_property, parse_part_data, serialize_part_data


_DATA = "property_for_rapidly_part"
_FORMAT = "Форматы листов документа"
_NAME = "Наименование"
_NOTE = "Примечание"


class RapidPartStore(KompasManufacturingStore):
    def _properties(self, document, manager):
        from win32com.client import Dispatch

        properties = {}
        for item in _dispatch_items(self._manager_call(manager, "GetProperties", document)):
            prop = Dispatch(item)
            properties.setdefault(prop.Name, prop)
        return properties

    def read_form(self, path: Path):
        from pythoncom import DISPATCH_PROPERTYGET, IID_IDispatch
        from win32com.client import Dispatch, gencache

        with self._open_model(path, read_only=True) as (document, root):
            api = gencache.EnsureModule("{69AC2981-37C0-4379-84FD-5DD2F3C0A520}", 0, 1, 0)
            obj = api.IModelObject(root._oleobj_.QueryInterface(api.IModelObject.CLSID, IID_IDispatch))
            owner = obj.Owner
            feature = self._reader.cast(owner, FEATURE_IID)._oleobj_
            bodies = Dispatch(feature.Invoke(RESULT_BODIES_DISPID, 0, DISPATCH_PROPERTYGET, True))
            bounds = bodies.GetGabarit()
            if not bounds[0]:
                raise RuntimeError("КОМПАС‑3D не определил габариты детали.")
            dims = [format_number(high - low) for low, high in zip(bounds[1:4], bounds[4:7])]
            manager, keeper = self._property_interfaces(document, root)
            props = self._properties(document, manager)
            stored = self._get_method(keeper, props.get(_DATA))
            name = self._get_method(keeper, props.get(_NAME))
            if stored:
                data = parse_part_data(stored)
            elif "@/" in name:
                data = parse_name_property(name)
                data.show_it_grade = data.show_tolerance = True
            else:
                data = parse_part_data("")
            return dims, data

    def save_form(self, path: Path, data: PartData | None, *, scope):
        from pythoncom import Empty
        from win32com.client import Dispatch

        path = scope.require(path)
        with self._open_model(path, read_only=False) as (document, root):
            scope.require_open_document(document, path)
            if document.ReadOnly or document.Changed:
                raise RuntimeError("Убедитесь, что документ сохранён и доступен для записи.")
            manager, keeper = self._property_interfaces(document, root)
            props = self._properties(document, manager)
            original = {key: self._get_method(keeper, props.get(key)) for key in (_NAME, _NOTE, _FORMAT, _DATA)}
            if data is None and original[_FORMAT].casefold() != "бч":
                return
            base = original[_NAME].partition("@/")[0]
            changes = {_FORMAT: "", _NOTE: "", _NAME: base}
            if data is not None:
                mass = root.Mass
                changes = {
                    _FORMAT: "БЧ",
                    _NOTE: format_mass(mass / 1000),
                    _NAME: self._format_name(base, root.Material or "", data),
                    _DATA: serialize_part_data(data),
                }
            if missing := set(changes) - props.keys() - {_DATA}:
                raise RuntimeError("В детали отсутствуют свойства: " + ", ".join(sorted(missing)))
            created = None
            attempted = []
            try:
                if _DATA in changes and _DATA not in props:
                    created = Dispatch(self._manager_call(manager, "AddProperty", document, Empty))
                    created.Name = _DATA
                    created.DataType = KS_PROPERTY_STRING
                    if not created.Update():
                        raise RuntimeError("КОМПАС‑3D не создал свойство настроек БЧ.")
                    props[_DATA] = created
                for key, value in changes.items():
                    if value != original[key]:
                        attempted.append(key)
                        if not self._set_method(keeper, props[key], value):
                            raise RuntimeError(f"КОМПАС‑3D не записал свойство «{key}».")
                if scope.save_document(document, path) is False or document.Changed:
                    raise RuntimeError(f"КОМПАС‑3D не сохранил «{path.name}».")
            except Exception:
                for key in reversed(attempted):
                    if key != _DATA or created is None:
                        self._set_method(keeper, props[key], original[key])
                if created is not None:
                    self._manager_call(manager, "RemoveProperty", document, created._oleobj_)
                raise

    @staticmethod
    def _format_name(base, material, data):
        lines = [base, material]
        dimensions = [
            format_dimension(dim, data.show_it_grade, data.show_tolerance)
            for dim in data.dimensions if dim.visible
        ]
        if any(dimensions):
            lines.append(" ".join(filter(None, dimensions)))
        if data.end_processing:
            lines.append("Обработка торцов @+171~ " + data.end_processing_value)
        return "@/".join(lines)
