from pathlib import Path
from tkinter import messagebox, simpledialog, ttk
import customtkinter as ctk
from integrations.kompas.properties import SPECIFICATION_SECTIONS, KompasModelProperties, ModelProperties
from integrations.kompas.rename import KompasFileRenamer


class RenameFileDialog(simpledialog.Dialog):
    def __init__(self, parent, paths: tuple[Path, ...]):
        self._paths = paths
        super().__init__(parent, "Переименовать файл")

    def body(self, frame):
        ttk.Label(frame, text="Файл").grid(row=0, column=0, sticky="w", padx=8, pady=4)
        self._file = ttk.Combobox(
            frame, values=[str(path) for path in self._paths], width=78, state="readonly"
        )
        self._file.grid(row=1, column=0, sticky="ew", padx=8)
        self._file.current(0)
        ttk.Label(frame, text="Новое имя без расширения").grid(
            row=2, column=0, sticky="w", padx=8, pady=(8, 4)
        )
        self._name = ttk.Entry(frame)
        self._name.grid(row=3, column=0, sticky="ew", padx=8, pady=(0, 8))
        self._file.bind("<<ComboboxSelected>>", self._fill_name)
        self._fill_name()
        return self._name

    def _fill_name(self, event=None):
        self._name.delete(0, "end")
        self._name.insert(0, self._paths[self._file.current()].stem)
        self._name.selection_range(0, "end")

    def validate(self):
        source = self._paths[self._file.current()]
        stem = self._name.get()
        try:
            target = KompasFileRenamer.destination(source, stem)
        except (ValueError, OSError) as error:
            messagebox.showerror("Переименовать файл", str(error), parent=self)
            return False
        if not messagebox.askyesno(
            "Подтвердите переименование",
            f"Переименовать «{source.name}» в «{target.name}» и обновить ссылки "
            "в папке исходной сборки и её подпапках?",
            parent=self,
        ):
            return False
        self.result = (source, stem)
        return True


class ExportSettingsDialog(simpledialog.Dialog):
    def __init__(self, parent, template):
        self._template = template
        super().__init__(parent, "Настройки экспорта")

    def body(self, frame):
        self._fields = {}
        for index, (key, label, default) in enumerate((
            ("folder", "Папка экспорта", ""),
            ("dxf", "Имя DXF без расширения", "{name}"),
            ("pdf", "Имя PDF без расширения", "{name}"),
        )):
            ttk.Label(frame, text=label).grid(row=index * 2, column=0, sticky="w", padx=8)
            entry = ttk.Entry(frame, width=62)
            entry.grid(row=index * 2 + 1, column=0, sticky="ew", padx=8, pady=(0, 8))
            entry.insert(0, self._template.get(key, default))
            self._fields[key] = entry
        ttk.Label(frame, text="{name} подставляет имя исходного файла.").grid(
            row=6, column=0, sticky="w", padx=8, pady=(0, 8)
        )
        return self._fields["folder"]

    def validate(self):
        values = {key: entry.get().strip() for key, entry in self._fields.items()}
        for key in ("dxf", "pdf"):
            pattern = values[key]
            if not pattern or any(character in '<>:"/\\|?*' for character in pattern):
                messagebox.showerror("Настройки экспорта", f"Недопустимый шаблон {key.upper()}.", parent=self)
                return False
        self.result = values
        return True


class ManufacturingRulesDialog(simpledialog.Dialog):
    def __init__(self, parent, rules):
        self._rules = rules
        super().__init__(parent, "Правила изготовления")

    def body(self, frame):
        ttk.Label(frame, text="Одна строка на правило: материал | первая операция | способ").pack(
            padx=8, pady=8, anchor="w"
        )
        self._field = ctk.CTkTextbox(frame, width=680, height=245)
        self._field.pack(padx=8, pady=(0, 8))
        self._field.insert("1.0", "\n".join(" | ".join((*key, value)) for key, value in self._rules.items()))
        return self._field

    def validate(self):
        rows = []
        for line in self._field.get("1.0", "end-1c").splitlines():
            if not line.strip():
                continue
            row = [part.strip() for part in line.split("|")]
            if len(row) != 3 or not all(row):
                messagebox.showerror("Правила изготовления", "В каждой строке нужны три заполненных поля.",
                                     parent=self)
                return False
            rows.append(row)
        self.result = rows
        return True


class ModelPropertiesWindow(ctk.CTkToplevel):
    def __init__(self, parent, path: Path, store: KompasModelProperties,
                 original: ModelProperties, on_saved, *, scope):
        super().__init__(parent)
        self.title("Свойства файла")
        self.geometry("620x430")
        self.minsize(460, 360)
        self.transient(parent)
        self._path = path
        self._store = store
        self._original = original
        self._scope = scope
        self._on_saved = on_saved
        self.columnconfigure(0, weight=1)
        self.rowconfigure(5, weight=1)
        ctk.CTkLabel(self, text=path.name, font=ctk.CTkFont(size=17, weight="bold")).grid(
            row=0, column=0, sticky="w", padx=16, pady=(12, 8)
        )

        self._fields = {}
        for index, (key, label) in enumerate((
            ("marking", "Обозначение"),
            ("name", "Наименование"),
            ("section", "Раздел спецификации"),
        ), start=1):
            field = ctk.CTkFrame(self, fg_color="transparent")
            field.grid(row=index, column=0, sticky="ew", padx=16, pady=(0, 6))
            ctk.CTkLabel(field, text=label).pack(anchor="w")
            if key == "section":
                choices = list(dict.fromkeys((original.section, *SPECIFICATION_SECTIONS)))
                entry = ctk.CTkComboBox(field, values=choices, state="readonly")
                entry.set(original.section)
            else:
                entry = ctk.CTkEntry(field)
                entry.insert(0, getattr(original, key))
            entry.pack(fill="x")
            self._fields[key] = entry

        ctk.CTkLabel(self, text="Примечание").grid(row=4, column=0, sticky="w", padx=16)
        self._note = ctk.CTkTextbox(self, height=85, wrap="word")
        self._note.grid(row=5, column=0, sticky="nsew", padx=16)
        self._note.insert("1.0", original.note)

        footer = ctk.CTkFrame(self, fg_color="transparent")
        footer.grid(row=6, column=0, sticky="e", padx=16, pady=12)
        ctk.CTkButton(footer, text="Принять", command=self._apply).pack(side="left", padx=(0, 8))
        ctk.CTkButton(footer, text="Закрыть", command=self.destroy).pack(side="left")
        self.bind("<Escape>", lambda event: self.destroy())
        self.wait_visibility()
        self.grab_set()
        self._fields["marking"].focus_set()

    def _apply(self):
        desired = ModelProperties(
            marking=self._fields["marking"].get(),
            name=self._fields["name"].get(),
            section=self._fields["section"].get(),
            note=self._note.get("1.0", "end-1c"),
        )
        try:
            changed = self._store.save(self._path, self._original, desired, scope=self._scope)
        except Exception as error:
            messagebox.showerror("Свойства файла", str(error), parent=self)
            return
        self.destroy()
        if changed:
            self._on_saved()
