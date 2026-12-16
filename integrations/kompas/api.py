import argparse
import sys
from contextlib import contextmanager, nullcontext
from pathlib import Path


PROG_ID = "KOMPAS.Application.7"
KD_DO_NOT_SAVE_CHANGES = 0


def api7_module():
    from win32com.client import gencache

    return gencache.EnsureModule("{69AC2981-37C0-4379-84FD-5DD2F3C0A520}", 0, 1, 0)


@contextmanager
def com_session():
    """Keep COM initialization and cleanup on the calling thread."""
    import pythoncom

    pythoncom.CoInitialize()
    try:
        yield
    finally:
        pythoncom.CoUninitialize()


def active_application():
    from win32com.client import GetActiveObject

    return GetActiveObject(PROG_ID)


@contextmanager
def connected_application():
    with com_session():
        yield active_application()


@contextmanager
def suppress_prompts(application):
    previous = application.HideMessage
    application.HideMessage = 2  # Answer No
    try:
        yield
    finally:
        application.HideMessage = previous


@contextmanager
def quiet_application(connection_error):
    from pywintypes import com_error

    with com_session():
        try:
            application = active_application()
        except com_error as error:
            raise RuntimeError(connection_error) from error
        with suppress_prompts(application):
            yield application


def indexed_property(obj, name, index):
    import pythoncom

    dispatch = obj._oleobj_
    dispid = dispatch.GetIDsOfNames(0, name)
    return dispatch.Invoke(dispid, 0, pythoncom.DISPATCH_PROPERTYGET, True, index)


def cast(obj, iid):
    import pythoncom
    from win32com.client.dynamic import Dispatch

    return Dispatch(obj._oleobj_.QueryInterface(iid, pythoncom.IID_IDispatch))


def find_open_document(documents, path):
    from win32com.client import Dispatch

    for index in range(documents.Count):
        document = Dispatch(indexed_property(documents, "Item", index))
        if document.PathName and Path(document.PathName) == path:
            return document
    return None


def open_document(documents, path, *, read_only=True, visible=False, error=None, optional=False):
    document = documents.Open(str(path), visible, read_only)
    if document is None and not optional:
        raise RuntimeError(error or f"КОМПАС‑3D не открыл «{path.name}».")
    return document


def close_document(document, *, error=None):
    if not document.Close(KD_DO_NOT_SAVE_CHANGES) and error:
        raise RuntimeError(error)


@contextmanager
def managed_document(documents, path, *, read_only=True, quiet_application=None,
                     open_error=None, close_error=None):
    """Borrow an existing document or own a hidden one for the duration of a task."""
    existing = find_open_document(documents, path)
    if existing is not None:
        yield existing, False
        return
    with suppress_prompts(quiet_application) if quiet_application is not None else nullcontext():
        document = open_document(documents, path, read_only=read_only, error=open_error)
        try:
            yield document, True
        finally:
            close_document(document, error=close_error)


def rebuild(model):
    return model.RebuildDocument()


def save_document(document, path, *, scope):
    scope.require_open_document(document, path)
    with suppress_prompts(document.Application):
        return document.Save()


def main() -> int:
    parser = argparse.ArgumentParser(description="Check the KOMPAS-3D COM API 7 connection.")
    parser.add_argument("--start", action="store_true", help="Request COM activation.")
    args = parser.parse_args()

    try:
        from pywintypes import com_error
        from win32com.client import DispatchEx, GetActiveObject
    except ImportError as error:
        print(f"Cannot load pywin32 ({error}). Run: python -m pip install -r requirements.txt",
              file=sys.stderr)
        return 1

    try:
        connect = DispatchEx if args.start else GetActiveObject
        application = connect(PROG_ID)
        document_count = application.Documents.Count
    except com_error as error:
        hresult = error.hresult & 0xFFFFFFFF
        print(f"KOMPAS API 7 check failed (0x{hresult:08X}): {error.strerror}",
              file=sys.stderr)
        return 1
    except AttributeError as error:
        print(f"Cannot read IApplication.Documents.Count: {error}", file=sys.stderr)
        return 1

    print(f"Connected to {PROG_ID}. Open documents: {document_count}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
