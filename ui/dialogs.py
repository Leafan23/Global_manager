from pathlib import Path
from tkinter import messagebox, simpledialog, ttk
import customtkinter as ctk
from integrations.kompas.properties import SPECIFICATION_SECTIONS, KompasModelProperties, ModelProperties
from integrations.kompas.rename import KompasFileRenamer
from ui.jobs import submit
from core.models import SUPPLY_FIELDS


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
                 original: ModelProperties, on_saved, *, scope, execution=-1, select_material=None):
        super().__init__(parent)
        self.title("Свойства файла")
        self.geometry("640x510")
        self.minsize(460, 360)
        self.transient(parent)
        self._path = path
        self._store = store
        self._original = original
        self._scope = scope
        self._on_saved = on_saved
        self._saving = False
        self._ready = False
        self.columnconfigure(0, weight=1)
        self.rowconfigure(6, weight=1)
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
                entry = ctk.CTkComboBox(field, values=choices, state="readonly", command=self._section_changed)
                entry.set(original.section)
            else:
                entry = ctk.CTkEntry(field)
                entry.insert(0, getattr(original, key))
            entry.pack(fill="x")
            self._fields[key] = entry

        self._supply = ctk.CTkFrame(self)
        self._supply.columnconfigure(1, weight=1)
        for i, (key, label) in enumerate(SUPPLY_FIELDS.items()):
            ctk.CTkLabel(self._supply, text=label).grid(row=i, column=0, sticky="w", padx=8, pady=3)
            entry = ctk.CTkEntry(self._supply)
            entry.insert(0, getattr(original, key))
            entry.grid(row=i, column=1, sticky="ew", padx=8, pady=3)
            self._fields[key] = entry
        self._section_changed(original.section)
        ctk.CTkLabel(self, text="Примечание").grid(row=5, column=0, sticky="w", padx=16)
        self._note = ctk.CTkTextbox(self, height=85, wrap="word")
        self._note.grid(row=6, column=0, sticky="nsew", padx=16)
        self._note.insert("1.0", original.note)

        self._status = ctk.CTkLabel(self, text="Показаны данные дерева. Проверяю файл…",
                                    wraplength=540, justify="left")
        self._status.grid(row=7, column=0, sticky="w", padx=16)
        footer = ctk.CTkFrame(self, fg_color="transparent")
        footer.grid(row=8, column=0, sticky="e", padx=16, pady=12)
        if select_material:
            def choose():
                if self._saving or not self._ready:
                    return
                if self._values() != self._original:
                    self._status.configure(text="Сначала примите изменения свойств или закройте окно без сохранения.")
                    return
                self.destroy()
                select_material()
            ctk.CTkButton(footer, text="Материал…", width=98, command=choose).pack(side="left", padx=(0, 8))
        self._accept = ctk.CTkButton(footer, text="Принять", state="disabled", command=self._apply)
        self._accept.pack(side="left", padx=(0, 8))
        self._cancel = ctk.CTkButton(footer, text="Закрыть", command=self._close)
        self._cancel.pack(side="left")
        self.protocol("WM_DELETE_WINDOW", self._close)
        self.bind("<Escape>", self._close)
        self.wait_visibility()
        self.grab_set()
        self._fields["marking"].focus_set()
        submit(parent, lambda: store.read_selected(path, execution, original.marking), self._loaded)

    def _section_changed(self, section):
        if section.strip().casefold() == "прочие изделия":
            self._supply.grid(row=4, column=0, sticky="ew", padx=16, pady=4)
            self.minsize(520, 600)
        else:
            self._supply.grid_remove()
            self.minsize(520, 490)

    def _close(self, event=None):
        if not self._saving:
            self.destroy()

    def _values(self):
        return ModelProperties(
            marking=self._fields["marking"].get(),
            name=self._fields["name"].get(),
            section=self._fields["section"].get(),
            note=self._note.get("1.0", "end-1c"),
            **{key: self._fields[key].get().strip() for key in SUPPLY_FIELDS},
        )

    def _loaded(self, result):
        if not self.winfo_exists():
            return
        if isinstance(result, Exception):
            self._status.configure(text=f"Сохранение недоступно. {result}")
            return
        actual, self._execution = result
        current = self._values()
        labels = {"marking": "обозначение", "name": "наименование", "section": "раздел", "note": "примечание", **SUPPLY_FIELDS}
        differences = []
        self._conflicts = {}
        for key, value in vars(actual).items():
            old = getattr(self._original, key)
            if old == value:
                continue
            differences.append(labels[key])
            if getattr(current, key) != old:
                self._conflicts[key] = labels[key]
                continue
            if key == "note":
                self._note.delete("1.0", "end")
                self._note.insert("1.0", value)
            elif key == "section":
                self._fields[key].set(value)
                self._section_changed(value)
            else:
                self._fields[key].delete(0, "end")
                self._fields[key].insert(0, value)
        self._original = actual
        message = "Данные совпадают с файлом."
        if differences:
            message = "В файле отличаются " + ", ".join(differences) + "."
            message += " Ваши правки сохранены в форме." if self._conflicts else " Показаны значения файла."
        self._status.configure(text=message)
        self._ready = True
        self._accept.configure(state="normal")

    def _apply(self):
        if not self._ready or self._saving:
            return
        desired = self._values()
        if desired.section.strip().casefold() != "прочие изделия":
            from dataclasses import replace
            desired = replace(desired, **{key: getattr(self._original, key) for key in SUPPLY_FIELDS})
        if desired == self._original and desired.section.strip().casefold() != "прочие изделия":
            self.destroy()
            return
        conflicts = [f"{label} — «{getattr(self._original, key)}»" for key, label in self._conflicts.items()
                     if getattr(desired, key) != getattr(self._original, key)]
        if conflicts and not messagebox.askyesno(
            "Свойства файла", "Заменить значения файла вашими правками?\n" + "\n".join(conflicts), parent=self
        ):
            return
        self._saving = True
        self._status.configure(text="Сохраняю изменения…")
        self._accept.configure(state="disabled")
        self._cancel.configure(state="disabled")
        for field in (*self._fields.values(), self._note):
            field.configure(state="disabled")

        def finish(result):
            self._saving = False
            if isinstance(result, Exception):
                self._status.configure(text=f"Ошибка сохранения. {result}")
                self._accept.configure(state="normal")
                self._cancel.configure(state="normal")
                for key, field in self._fields.items():
                    field.configure(state="readonly" if key == "section" else "normal")
                self._note.configure(state="normal")
                return
            self.destroy()
            if result:
                self._on_saved(self._original, desired, self._execution)

        submit(self.master, lambda: self._store.save(
            self._path, self._original, desired, scope=self._scope, execution=self._execution
        ), finish)
