from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path

import integrations.kompas.api as kapi


_MODEL_TYPES = (4, 5)
_COMPLETE_MARKING = -1


@dataclass(frozen=True)
class Embodiment:
    index: int
    marking: str
    name: str
    is_current: bool


def list_embodiments(path: Path) -> tuple[Embodiment, ...]:
    """Read execution metadata without selecting another execution."""
    path = Path(path)
    if path.suffix.casefold() not in (".m3d", ".a3d") or not path.is_file():
        raise ValueError("Выберите существующий файл детали или сборки КОМПАС‑3D.")
    path = path.resolve()
    with kapi.quiet_application("Откройте КОМПАС‑3D и повторите чтение исполнений.") as application:
        with kapi.managed_document(application.Documents, path) as (document, _):
            return _list_from_document(document)


def _list_from_document(document) -> tuple[Embodiment, ...]:
    manager = _embodiments_manager(document)
    current = manager.CurrentEmbodimentIndex
    return tuple(
        Embodiment(
            index=index,
            marking=(manager.GetEmbodimentMarking(index, _COMPLETE_MARKING, False) or "").strip(),
            name=(manager.Embodiment(index).Name or "").strip(),
            is_current=index == current,
        )
        for index in range(manager.EmbodimentCount)
    )


@contextmanager
def use_embodiment(document, index: int | None):
    """Temporarily select an execution without saving.

    Switching can leave the document marked as changed even after restoration.
    Pass an independently owned document when selecting a different execution.
    """
    if index is None:
        yield document
        return

    manager = _embodiments_manager(document)
    if not 0 <= index < manager.EmbodimentCount:
        raise ValueError("Выбранное исполнение отсутствует в модели КОМПАС‑3D.")
    original = manager.CurrentEmbodimentIndex
    if index == original:
        yield document
        return

    try:
        if not manager.SetCurrentEmbodiment(index) or manager.CurrentEmbodimentIndex != index:
            raise RuntimeError("КОМПАС‑3D не переключился на выбранное исполнение.")
        yield document
    finally:
        if manager.CurrentEmbodimentIndex != original:
            if not manager.SetCurrentEmbodiment(original) or manager.CurrentEmbodimentIndex != original:
                raise RuntimeError("КОМПАС‑3D не восстановил исходное исполнение.")


def _embodiments_manager(document):

    if document.DocumentType not in _MODEL_TYPES:
        raise ValueError("Выбранный документ не является моделью КОМПАС‑3D.")
    api = kapi.api7_module()
    model = api.IKompasDocument3D(document)
    return api.IEmbodimentsManager(model.TopPart)
