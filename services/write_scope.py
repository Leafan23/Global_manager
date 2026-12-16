from dataclasses import dataclass
from pathlib import Path

import integrations.kompas.api as kapi


@dataclass(frozen=True)
class ProjectWriteScope:
    root: Path

    @classmethod
    def from_assembly(cls, assembly: Path | str | None):
        if not assembly:
            raise PermissionError("Выберите головную сборку, чтобы определить папку проекта.")
        return cls(Path(assembly).absolute().parent.resolve())

    def is_inside(self, path: Path | str) -> bool:
        return Path(path).resolve().is_relative_to(self.root)

    def require(self, path: Path | str) -> Path:
        resolved = Path(path).resolve()
        if not resolved.is_relative_to(self.root):
            raise PermissionError(f"Файл «{resolved.name}» находится за пределами папки головной сборки.")
        if resolved.is_file() and resolved.stat().st_nlink > 1:
            raise PermissionError(f"Файл «{resolved.name}» имеет жёсткие ссылки. Запись заблокирована.")
        return resolved

    def require_open_document(self, document, path: Path) -> None:
        if not document.PathName or self.require(document.PathName) != self.require(path):
            raise PermissionError(f"КОМПАС‑3D открыл другой документ вместо «{path.name}».")

    def save_document(self, document, path: Path):
        return kapi.save_document(document, path, scope=self)
