"""Read direct occurrences and restore marking inheritance in their owner."""
from collections import Counter
from pathlib import Path
from xml.etree import ElementTree

from integrations.kompas import api
from integrations.kompas.assembly import DOCUMENT_3D_IID, PROPERTY_KEEPER_IID, KompasComponent


def _components(model, owner, wanted):
    from win32com.client import Dispatch

    root = KompasComponent(Dispatch(model.TopPart), owner.parent)
    for part in root.children():
        if part.is_body or not part.source or part.source.startswith(">"):
            continue
        path = Path(part.source).resolve()
        if path not in wanted or part.execution > 0:
            continue
        keeper = api.cast(part._dispatch, PROPERTY_KEEPER_IID)
        props = ElementTree.fromstring(keeper.Properties)
        node = props.find("./property[@id='marking']")
        if node is None:
            raise ValueError(f"Нет свойства обозначения у вхождения «{path.name}».")
        linked = node.get("fromSource", "").lower() in {"true", "1"}
        yield path, part.marking.strip(), linked, keeper, props


def model_state(path, children):
    with api.connected_application() as app:
        with api.managed_document(app.Documents, path, quiet_application=app) as (doc, _):
            model = api.cast(doc, DOCUMENT_3D_IID)
            marking = (model.TopPart.Marking or "").strip()
            occurrences = [(p, value, linked) for p, value, linked, *_ in
                           _components(model, path, children)] if children else []
            return marking, occurrences


def restore_occurrence(owner, source, scope, *, enable):
    source = scope.require(source)
    expected, _ = model_state(source, set())
    rebuild_occurrences(owner, {source: expected}, scope, enable=enable)


def rebuild_occurrences(owner, expected, scope, *, enable=False):
    """Rebuild and save one assembly only after checking all requested occurrences."""
    owner = scope.require(owner)
    expected = {scope.require(path): value for path, value in expected.items()}
    if owner.suffix.lower() != ".a3d" or owner in expected or not expected:
        raise ValueError("Не удалось определить родительскую сборку.")
    with api.connected_application() as app:
        with api.managed_document(app.Documents, owner, read_only=False, quiet_application=app) as (doc, owned):
            scope.require_open_document(doc, owner)
            if not owned or doc.ReadOnly or doc.Changed:
                raise RuntimeError(f"Закройте сборку «{owner.name}» перед исправлением.")
            model = api.cast(doc, DOCUMENT_3D_IID)
            parts = list(_components(model, owner, expected))
            counts = Counter(part[0] for part in parts)
            if counts.keys() != expected.keys():
                raise ValueError("Вхождение больше не найдено.")
            for _, _, linked, keeper, props in parts:
                if not linked:
                    if not enable:
                        raise ValueError("Связь отключена. Повторите проверку.")
                    props.find("./property[@id='marking']").set("fromSource", "true")
                    keeper.Properties = ElementTree.tostring(props, encoding="unicode")
            if not enable and all(value == expected[path] for path, value, *_ in parts):
                return False
            if not api.rebuild(model):
                raise RuntimeError("Не удалось перестроить родительскую сборку.")
            updated = list(_components(model, owner, expected))
            if Counter(part[0] for part in updated) != counts or any(
                    not linked or value != expected[path] for path, value, linked, *_ in updated):
                raise RuntimeError("Не удалось получить обозначение из модели. Сборка не сохранена.")
            if scope.save_document(doc, owner) is False or doc.Changed:
                raise RuntimeError("Не удалось сохранить родительскую сборку.")
            return True
