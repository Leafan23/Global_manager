from pathlib import Path
from os import startfile
from tkinter import messagebox, simpledialog, ttk
from integrations.kompas.opening import open_in_kompas
from services.write_scope import ProjectWriteScope
from integrations.solidworks.assembly import open_in_solidworks


class OpenSourceDialog(simpledialog.Dialog):
    def __init__(self, parent, paths: tuple[str, ...], title="Выберите файл для открытия"):
        self._paths = paths
        super().__init__(parent, title)

    def body(self, frame):
        self._file = ttk.Combobox(frame, values=self._paths, width=82, state="readonly")
        self._file.pack(padx=10, pady=10)
        self._file.current(0)
        return self._file

    def apply(self):
        self.result = self._file.get()


def _open_files(parent, paths: tuple[str, ...], source=None):
    if not paths:
        messagebox.showinfo("Открыть в КОМПАС‑3D", "У позиции нет файла для открытия.", parent=parent)
        return
    filename = paths[0] if len(paths) == 1 else OpenSourceDialog(parent, paths).result
    if filename:
        try:
            path = Path(filename)
            extension = path.suffix.casefold()
            read_only = source is None or not ProjectWriteScope.from_assembly(source).is_inside(path)
            if extension in {".sldasm", ".sldprt", ".slddrw"}:
                open_in_solidworks(path, read_only=read_only)
            elif extension in {".a3d", ".m3d", ".cdw", ".spw", ".frw", ".kdw"}:
                open_in_kompas(path, read_only=read_only)
            else:
                startfile(path)
        except Exception as error:
            messagebox.showerror("Открыть в КОМПАС‑3D", str(error), parent=parent)
