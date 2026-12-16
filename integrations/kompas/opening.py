from pathlib import Path

import integrations.kompas.api as kapi


def open_in_kompas(path: Path, *, read_only=False):
    if not path.is_file():
        raise FileNotFoundError(f"Файл не найден: {path}")
    path = path.resolve()
    with kapi.connected_application() as application:
        documents = application.Documents
        document = kapi.find_open_document(documents, path)
        if document is None:
            document = kapi.open_document(documents, path, visible=True, read_only=read_only)
        application.Visible = True
        document.Active = True
