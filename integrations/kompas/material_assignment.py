from collections import defaultdict
from math import isclose
from pathlib import Path

from integrations.kompas import api
from integrations.kompas.assembly import KompasAssemblyReader, KompasComponent, DOCUMENT_3D_IID
from integrations.kompas.embodiments import _embodiments_manager
from services.write_scope import ProjectWriteScope


def standard_library():
    import winreg

    try:
        clsid = winreg.QueryValue(winreg.HKEY_CLASSES_ROOT, r"KOMPAS.Application.7\CLSID")
        command = winreg.QueryValue(winreg.HKEY_CLASSES_ROOT, rf"CLSID\{clsid}\LocalServer32")
        end = command.lower().index(".exe") + 4
        executable = Path(command[:end].strip().strip('"'))
        return executable.parent.parent / "Sys" / "GRAPHIC.DNS"
    except (OSError, ValueError):
        return None


def targets(index, selected, embodiment=None, *, include_root=False, read_only=False):
    """Report rows reference the same objects as the scan, including grouped bodies."""
    scope = ProjectWriteScope.from_assembly(index.root)
    ids = {id(row) for row in selected if row and (row.is_body or
           Path(row.file_path).suffix.lower() in {".m3d", ".a3d"})}
    if not ids.issubset({id(item.row) for item in index.occurrences}):
        raise ValueError("Среди выбранных позиций есть недоступные компоненты. Обновите дерево.")
    groups = defaultdict(dict)
    if include_root:
        root = scope.require(index.root)
        if not root.is_file():
            raise FileNotFoundError(f"Файл не найден · {root}")
        groups[root][embodiment, None] = None
    for item in index.occurrences:
        row = item.row
        if id(row) not in ids:
            continue
        if row.is_body:
            owner = item.parent
            path = owner.model_path if owner else index.root
            execution = owner.row.execution if owner else embodiment
            if not row.body_ids or not path or path.suffix.lower() != ".a3d":
                raise ValueError(f"Для тела «{row.name}» обновите дерево кнопкой «Сканировать».")
            keys = row.body_ids
        else:
            path, execution = item.model_path, row.execution
            keys = (None,)
        path = Path(path).resolve() if read_only else scope.require(path)
        if not read_only and not path.is_file():
            raise FileNotFoundError(f"Файл не найден · {path}")
        for key in keys:
            groups[path][execution, key] = row
    if not groups:
        raise ValueError("Выберите детали, сборки или тела для назначения материала.")
    return dict(groups)


def _objects(doc, path, entries, *, reading=False):
    model = KompasAssemblyReader.cast(doc, DOCUMENT_3D_IID)
    root = model.TopPart
    manager = _embodiments_manager(doc)
    bodies = {}
    if any(key is not None for _, key in entries):
        bodies = {b.body_id: b for b in KompasComponent(root, path.parent)._own_bodies(path.parent)}
    objects = []
    for (execution, key), row in entries.items():
        if execution is None or execution < 0:
            if manager.EmbodimentCount > 1:
                raise ValueError("Не определено исполнение. Выберите его явно.")
        elif execution != manager.CurrentEmbodimentIndex:
            raise ValueError("Выбрано неактивное исполнение документа.")
        if key is None:
            objects.append((root, root))
        else:
            body = bodies.get(key)
            if not body or (not reading and (body.marking.strip() != row.marking or
                    body.name.strip() != (row.property_name if row.property_name is not None else row.name))):
                raise ValueError(f"Тело «{row.name}» изменилось. Повторите сканирование.")
            objects.append((body._dispatch, body._mass_properties))
    return model, objects


def _check(objects, material):
    for _, props in objects:
        if props.Material != material.name or not isclose(props.Density, float(material.density), rel_tol=1e-8):
            raise RuntimeError("КОМПАС не подтвердил название или плотность материала.")


def _set_material(obj, props, material):
    if props.Material == material.name and isclose(props.Density, float(material.density)):
        return
    if not props.SetMaterial(material.name, float(material.density)) or not obj.Update():
        raise RuntimeError("КОМПАС отклонил изменение материала.")


def assign_active(material, confirm):
    """Leave saving the active document, including unrelated edits, to the user."""
    from pywintypes import com_error

    # Called on the GUI thread, where pywin32 owns the COM lifetime.
    try:
        app = api.active_application()
    except com_error as error:
        raise RuntimeError("Откройте КОМПАС‑3D для назначения материала.") from error
    doc = app.ActiveDocument
    if doc is None or doc.DocumentType not in (4, 5):
        raise ValueError("Откройте деталь или сборку в КОМПАСе.")
    if doc.ReadOnly:
        raise ValueError("Документ открыт только для чтения.")
    name = doc.PathName or doc.Name
    if not confirm(name):
        return None
    active = app.ActiveDocument
    if active is None or active._oleobj_ != doc._oleobj_ or (doc.PathName or doc.Name) != name:
        raise ValueError("Активный документ изменился. Повторите назначение.")
    with api.suppress_prompts(app):
        model = KompasAssemblyReader.cast(doc, DOCUMENT_3D_IID)
        root = model.TopPart
        _set_material(root, root, material)
        if not api.rebuild(model):
            raise RuntimeError("Не удалось перестроить модель.")
        _check([(root, root)], material)
        return name


def _snapshot(doc, path, entries, unsaved, *, full=False):
    from integrations.kompas.assembly import KompasBody
    from integrations.kompas.manufacturing import KompasManufacturingStore

    objects = _objects(doc, path, entries, reading=True)[1]
    changes = {}
    for (execution, key), (obj, props) in zip(entries, objects):
        body = key is not None
        component = (KompasBody if body else KompasComponent)(obj, path.parent)
        fields = dict(material=component.material, mass_kg=component.mass_kg, unsaved=unsaved)
        if full:
            fields.update(marking=component.marking.strip(), name=component.name.strip(),
                          section=component.section, note=component.note, sheet_formats=component.sheet_formats)
            if not body:
                store = KompasManufacturingStore()
                fields.update(store.read_supply(doc, obj))
                if obj.Detail:
                    info = store.read_model(doc, obj)
                    fields.update(manufacturing_method=info.manufacturing_method, first_operation=info.first_feature)
        changes[path, execution, key] = fields
    return changes


def refresh_models(groups, *, full=True):
    from core.progress import report_progress

    changes, errors = {}, []
    with api.quiet_application("Откройте КОМПАС‑3D для чтения свойств.") as app:
        for n, (path, entries) in enumerate(groups.items(), 1):
            try:
                if not path.is_file():
                    raise FileNotFoundError("Файл отсутствует.")
                with api.managed_document(app.Documents, path) as (doc, opened):
                    if Path(doc.PathName).resolve() != path:
                        raise ValueError("Открыт другой документ.")
                    by_execution = defaultdict(dict)
                    for key, row in entries.items():
                        by_execution[key[0]][key] = row
                    for group in by_execution.values():
                        try:
                            changes.update(_snapshot(doc, path, group, not opened and bool(doc.Changed), full=full))
                        except Exception as error:
                            errors.append(f"{path.name} · {error}")
            except Exception as error:
                errors.append(f"{path.name} · {error}")
            report_progress(n, len(groups))
    return changes, errors


def assign_material(source, groups, material):
    from core.progress import report_progress

    scope = ProjectWriteScope.from_assembly(source)
    changes, errors = {}, []
    with api.quiet_application("Откройте КОМПАС‑3D для назначения материала.") as app:
        for n, (path, entries) in enumerate(groups.items(), 1):
            try:
                path = scope.require(path)
                with api.managed_document(app.Documents, path, read_only=False) as (doc, opened):
                    scope.require_open_document(doc, path)
                    if doc.ReadOnly or (opened and doc.Changed):
                        raise ValueError("Файл защищён от записи или изменился при открытии.")
                    model, objects = _objects(doc, path, entries)
                    for obj, props in objects:
                        _set_material(obj, props, material)
                    if not api.rebuild(model):
                        raise RuntimeError("Не удалось перестроить модель.")
                    _check(_objects(doc, path, entries)[1], material)
                    if not opened:
                        changes.update(_snapshot(doc, path, entries, bool(doc.Changed)))
                        continue
                    if scope.save_document(doc, path) is False or doc.Changed:
                        raise RuntimeError("Не удалось сохранить модель.")
                with api.managed_document(app.Documents, path) as (doc, _):
                    scope.require_open_document(doc, path)
                    _check(_objects(doc, path, entries)[1], material)
                    changes.update(_snapshot(doc, path, entries, False))
            except Exception as error:
                errors.append(f"{path.name} · {error}")
            finally:
                report_progress(n, len(groups))
    return changes, errors
