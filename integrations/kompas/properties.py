from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path
from xml.etree import ElementTree

import integrations.kompas.api as kapi
from integrations.kompas.assembly import (
    DOCUMENT_3D_IID,
    PROPERTY_KEEPER_IID,
    KompasAssemblyReader,
    KompasComponent,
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


class KompasModelProperties:
    PROPERTY_IDS = (("marking", 4.0), ("name", 5.0), ("section", 20.0), ("note", 7.0))

    def __init__(self):
        self._reader = KompasAssemblyReader()

    def read(self, path: Path) -> ModelProperties:
        with self._open_model(path, read_only=True) as (_, root):
            return self._read(root, path)

    def save(self, path: Path, original: ModelProperties, desired: ModelProperties, *, scope) -> bool:
        path = scope.require(path)
        with self._open_model(path, read_only=False) as (document, root):
            scope.require_open_document(document, path)
            return self._apply(document, root, path, original, desired, scope)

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
               desired: ModelProperties, scope) -> bool:
        if self._read(root, path) != original:
            raise RuntimeError("Свойства модели уже изменились. Откройте окно заново.")
        changes = [
            (property_id, getattr(original, key), getattr(desired, key))
            for key, property_id in self.PROPERTY_IDS
            if getattr(original, key) != getattr(desired, key)
        ]
        if not changes:
            return False
        if document.ReadOnly:
            raise PermissionError(f"Файл «{path.name}» открыт только для чтения.")
        if document.Changed:
            raise RuntimeError(f"Сначала сохраните открытый документ «{path.name}» в КОМПАС‑3D.")

        write = self._writer(document, root)
        attempted = []
        try:
            for property_id, old, new in changes:
                attempted.append((property_id, old))
                write(property_id, new)
            if self._read(root, path) != desired:
                raise RuntimeError("КОМПАС‑3D не применил введённые значения.")
            if scope.save_document(document, path) is False or document.Changed:
                raise RuntimeError(f"КОМПАС‑3D не сохранил «{path.name}».")
        except Exception as error:
            try:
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
