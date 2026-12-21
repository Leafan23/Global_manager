import os
import shutil
from pathlib import Path, PureWindowsPath
from tempfile import mkdtemp

import integrations.kompas.api as kapi
from core.project_links import project_link_name
from integrations.kompas.assembly import DOCUMENT_LINKS_IID, KompasAssemblyReader
from services.write_scope import ProjectWriteScope


CAD_EXTENSIONS = {".a3d", ".m3d", ".cdw", ".spw", ".frw", ".kdw"}


class KompasFileRenamer:
    def __init__(self):
        self._reader = KompasAssemblyReader()

    @staticmethod
    def destination(source: Path, stem: str) -> Path:
        if (
            not stem or stem != stem.strip() or stem.endswith(".")
            or any(character in '<>:"/\\|?*' or ord(character) < 32 for character in stem)
        ):
            raise ValueError("Введите допустимое имя файла без расширения.")
        name = f"{stem}{source.suffix}"
        reserved = os.path.isreserved(name) if hasattr(os.path, "isreserved") else PureWindowsPath(name).is_reserved()
        if reserved:
            raise ValueError("Это имя зарезервировано в Windows.")
        destination = source.with_name(name)
        if destination == source:
            raise ValueError("Укажите новое имя файла.")
        if destination.exists() or destination.is_symlink():
            raise FileExistsError(
                f"Невозможно переименовать «{source.name}». Файл «{destination}» уже существует. "
                "Перезапись запрещена. Удаление возможно только вручную.")
        return destination

    def rename(
        self, assembly: Path, source: Path, stem: str, related: tuple[Path, ...], *, scope=None,
    ) -> tuple[Path, int, tuple[str, ...]]:
        scope = scope or ProjectWriteScope.from_assembly(assembly)
        assembly = scope.require(assembly)
        source = scope.require(source)
        if not assembly.is_file() or not source.is_file():
            raise ValueError("Файл должен находиться в папке исходной сборки или её подпапке.")
        target = scope.require(self.destination(source, stem))

        with kapi.connected_application() as application, kapi.suppress_prompts(application):
            documents = application.Documents
            return self._rename(documents, assembly, source, target, related, scope)

    def redirect(self, owner, old, target, scope, prefix=""):
        owner, target = scope.require(owner), scope.require(target)
        expected = project_link_name(old.name, prefix)
        if (not target.is_file() or target == owner or not expected
                or target.name.casefold() != expected.casefold()):
            raise ValueError("Недопустимая замена ссылки.")
        with kapi.connected_application() as app:
            with kapi.managed_document(app.Documents, owner, read_only=False) as (doc, opened):
                scope.require_open_document(doc, owner)
                if not opened or doc.ReadOnly or doc.Changed:
                    raise RuntimeError("Закройте документ перед заменой ссылки.")
                links = self._matching_links(doc, owner, old)
                if not links:
                    raise ValueError("Исходная ссылка не найдена.")
                ext = self._reader.cast(doc, DOCUMENT_LINKS_IID)
                for link in links:
                    if not ext.ReplaceExternalFilesNames(False, link, str(target)):
                        raise RuntimeError("Не удалось заменить ссылку.")
                if self._matching_links(doc, owner, old) or not self._matching_links(doc, owner, target):
                    raise RuntimeError("Замена ссылки не подтверждена.")
                if scope.save_document(doc, owner) is False or doc.Changed:
                    raise RuntimeError("Не удалось сохранить документ.")

    def _rename(self, documents, assembly, source, target, related, scope):
        folder = scope.root
        candidates = set()
        for path in (*folder.rglob("*.a3d"), *related, assembly):
            if ">" in str(path) or "://" in str(path):
                continue
            path = folder / path
            resolved = path.resolve()
            if (
                path.suffix.casefold() in CAD_EXTENSIONS and resolved.is_relative_to(folder)
                and resolved.is_file() and resolved != source
            ):
                candidates.add(resolved)

        changes = {}
        for path in sorted(candidates):
            with kapi.managed_document(
                documents, path, close_error=f"КОМПАС‑3D не закрыл «{path.name}»."
            ) as (document, _):
                links = self._matching_links(document, path, source)
                if links:
                    changes[scope.require(path)] = links

        opened = {}
        for path in (source, *changes):
            document = self._reader._find_open_document(documents, path)
            if document is not None:
                if document.Changed:
                    raise RuntimeError(f"Сохраните изменения в «{path.name}» и повторите переименование.")
                opened[path] = (document, bool(document.Visible), bool(document.ReadOnly))

        closed = {}
        warnings = []
        committed = False
        try:
            for path, (document, visible, read_only) in opened.items():
                self._close(document, path)
                closed[path] = (visible, read_only)
            self._apply(documents, source, target, changes, scope)
            committed = True
        finally:
            for path, (visible, read_only) in closed.items():
                reopen = target if committed and path == source else path
                try:
                    kapi.open_document(documents, reopen, visible=visible, read_only=read_only)
                except Exception:
                    warnings.append(reopen.name)
        return target, len(changes), tuple(warnings)

    def _apply(self, documents, source, target, changes, scope):
        backup_dir = Path(mkdtemp(prefix="kompas-rename-"))
        backups = {}
        write_attempted = []
        created = False
        keep_backups = False
        try:
            for index, path in enumerate(changes):
                backup = backup_dir / str(index) / path.name
                backup.parent.mkdir()
                shutil.copy2(path, backup)
                backups[path] = backup

            scope.require(source)
            scope.require(target)
            with source.open("rb") as original, target.open("xb") as renamed:
                created = True
                shutil.copyfileobj(original, renamed)
            shutil.copystat(source, target)

            for path, links in changes.items():
                document = self._open(documents, scope.require(path), read_only=False)
                try:
                    scope.require_open_document(document, path)
                    if document.ReadOnly:
                        raise PermissionError(f"Файл «{path.name}» открыт только для чтения.")
                    ext = self._reader.cast(document, DOCUMENT_LINKS_IID)
                    for link in links:
                        if not ext.ReplaceExternalFilesNames(False, link, str(target)):
                            raise RuntimeError(f"КОМПАС‑3D не заменил ссылку в «{path.name}».")
                    write_attempted.append(path)
                    if scope.save_document(document, path) is False or document.Changed:
                        raise RuntimeError(f"КОМПАС‑3D не сохранил «{path.name}».")
                finally:
                    self._close(document, path)

            for path in changes:
                document = self._open(documents, path, read_only=True)
                try:
                    if (
                        self._matching_links(document, path, source)
                        or not self._matching_links(document, path, target)
                    ):
                        raise RuntimeError(f"Не удалось подтвердить замену ссылок в «{path.name}».")
                finally:
                    self._close(document, path)
            scope.require(source).unlink()
        except Exception as error:
            failures = []
            for path in reversed(write_attempted):
                try:
                    shutil.copy2(backups[path], scope.require(path))
                except OSError:
                    failures.append(path.name)
            if failures:
                keep_backups = True
                raise RuntimeError(
                    f"{error}\nНе удалось восстановить: {', '.join(failures)}. "
                    f"Резервные копии: {backup_dir}"
                ) from error
            if created:
                try:
                    scope.require(target).unlink()
                except OSError as cleanup_error:
                    raise RuntimeError(
                        f"{error}\nИсходные ссылки восстановлены. Копия осталась по пути: {target}"
                    ) from cleanup_error
            raise
        finally:
            if not keep_backups:
                shutil.rmtree(backup_dir, ignore_errors=True)

    def _matching_links(self, document, path: Path, target: Path) -> tuple[str, ...]:
        return tuple(name for name in self.external_links(document, path)
                     if (path.parent / name).resolve() == target)

    def external_links(self, document, path):
        import pythoncom

        ext = self._reader.cast(document, DOCUMENT_LINKS_IID)._oleobj_
        ok, names, _ = ext.InvokeTypes(
            ext.GetIDsOfNames(0, "GetExternalFilesNamesEx"), 0, pythoncom.DISPATCH_METHOD,
            (pythoncom.VT_BOOL, 0),
            ((pythoncom.VT_BOOL, 1), (pythoncom.VT_VARIANT | pythoncom.VT_BYREF, 2),
             (pythoncom.VT_VARIANT | pythoncom.VT_BYREF, 2)),
            False,
        )
        if not ok:
            raise RuntimeError(f"КОМПАС‑3D не прочитал ссылки в «{path.name}».")
        return tuple(dict.fromkeys(
            name for name in (names or ())
            if name and ">" not in name and "://" not in name
        ))

    @staticmethod
    def _open(documents, path, *, read_only):
        return kapi.open_document(documents, path, read_only=read_only)

    @staticmethod
    def _close(document, path):
        kapi.close_document(document, error=f"КОМПАС‑3D не закрыл «{path.name}».")
