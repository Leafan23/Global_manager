from threading import Event
from tkinter import Menu, ttk
import customtkinter as ctk
from validation.file_check import FileCheckResult, IssueKind
from ui.opening import _open_files, bind_location
from ui.tree_icons import _create_tree_icons, file_icon
from validation.engine import reverse_results


_COLORS = {"pass": "#D5F5DC", "warning": "#FFF1B5", "error": "#FFD6D6"}
_FILE_GROUPS = {".a3d": 0, ".m3d": 1, ".cdw": 2, ".spw": 3}


def _result_order(result):
    path = result.path
    return _FILE_GROUPS.get(path.suffix.casefold(), 4), path.name.casefold(), path

_ACTIONS = {
    IssueKind.NAME_CONFLICT: "Проверить существующий файл и освободить имя",
    IssueKind.DRAWING_PROJECT: "Перестроить чертёж по родительской модели",
    IssueKind.SPEC_PROJECT: "Заменить код проекта в обозначении спецификации",
    IssueKind.VIEW_SOURCE: "Заменить источник первого ассоциативного вида на родительскую модель",
    IssueKind.FROM_FILE: "Изменить свойства по имени файла",
    IssueKind.DETACH: "Открепить лишний документ от чертежа или спецификации",
    IssueKind.PROJECT: "Исправить код предприятия или проекта в обозначении",
    IssueKind.LEVEL: "Привести обозначение в соответствие с иерархией",
    IssueKind.DUPLICATE: "Заменить повторяющееся обозначение свободным",
    IssueKind.LOCATION: "Заменить ссылку на файл из папки проекта",
    IssueKind.DRAWING_MISSING: "Прикрепить найденный чертёж",
    IssueKind.SPECIFICATION_MISSING: "Прикрепить найденную спецификацию",
    IssueKind.STAMP_MARKING: "Заполнить обозначение в основной надписи",
    IssueKind.STAMP_NAME: "Заполнить наименование в основной надписи",
    IssueKind.MARKING_LINK: "Включить получение обозначения из модели",
    IssueKind.OCCURRENCE_LINK: "Включить получение обозначения вхождения из исходной модели",
    IssueKind.OCCURRENCE_STALE: "Перестроить родительскую сборку",
    IssueKind.OCCURRENCE_READ: "Проверить доступность модели",
    IssueKind.MODEL_MARKING: "Присвоить обозначение модели",
    IssueKind.DRAWING_READ: "Проверить основную надпись документа",
    IssueKind.MATERIAL_UNIT: "Указать единицу измерения в начале примечания материала",
}
_RENAME = {
    ".cdw": "Переименовать файл чертежа",
    ".spw": "Переименовать файл спецификации",
    ".a3d": "Переименовать файл сборки",
    ".m3d": "Переименовать файл детали",
}


def action_label(kind, suffix):
    if kind == IssueKind.FILE_NAME:
        return _RENAME.get(suffix, f"Переименовать файл {suffix}")
    return _ACTIONS[kind]


def repair_options(results):
    actions = {}
    for result in results:
        for issue in result.issues:
            suffix = result.path.suffix.casefold() if issue.kind == IssueKind.FILE_NAME else ""
            key = issue.kind, suffix
            actions[key] = actions.get(key, False) or issue.automatic
    for key, available in actions.items():
        kind, suffix = key
        yield key, action_label(kind, suffix), available


class FileCheckWindow(ctk.CTkToplevel):
    def __init__(self, parent, results: list[FileCheckResult], repair=None, *, source=None):
        super().__init__(parent)
        self.title("Проверка правильности оформления")
        self.geometry("1130x500")
        self.minsize(800, 340)
        self.transient(parent)
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)
        self._results = {}
        self._repair = repair
        self._source = source
        self._repair_running = False

        self._summary = ctk.CTkLabel(self)
        self._summary.grid(
            row=0, column=0, columnspan=2, sticky="sw", padx=16, pady=(12, 8)
        )
        self._selected_path = ctk.CTkLabel(self, text="", anchor="w", justify="left", wraplength=282)
        self._selected_path.grid(row=0, column=2, sticky="sew", padx=16, pady=(12, 8))
        self._table = ttk.Treeview(
            self, columns=("type", "marking", "status"), show="tree headings", selectmode="browse",
            style="Specification.Treeview",
        )
        self._icons = _create_tree_icons(self._table)
        self._table.heading("#0", text="Файл")
        self._table.heading("type", text="Тип файла")
        self._table.heading("marking", text="Обозначение")
        self._table.heading("status", text="Результат")
        self._table.column("#0", width=305, minwidth=170)
        self._table.column("type", width=125, minwidth=100)
        self._table.column("marking", width=180, minwidth=130)
        self._table.column("status", width=100, minwidth=90, stretch=False)
        for tag, color in _COLORS.items():
            self._table.tag_configure(tag, background=color, foreground="#202020")
        self._table.grid(row=1, column=0, sticky="nsew", padx=(16, 0), pady=(0, 16))
        scroll = ttk.Scrollbar(self, orient="vertical", command=self._table.yview)
        scroll.grid(row=1, column=1, sticky="ns", pady=(0, 16))
        self._table.configure(yscrollcommand=scroll.set)

        panel = ctk.CTkFrame(self)
        panel.grid(row=1, column=2, sticky="ns", padx=16, pady=(0, 16))
        ctk.CTkLabel(panel, text="Результат проверки", font=ctk.CTkFont(size=16, weight="bold")).pack(
            anchor="w", padx=12, pady=(10, 4)
        )
        self._direction = ctk.CTkSegmentedButton(
            panel, values=["Имя файла → Свойства", "Свойства → Имя файла"],
            command=lambda _: self.set_results(self._original))
        self._direction.set("Имя файла → Свойства")
        if repair:
            self._direction.pack(fill="x", padx=12, pady=6)
        bind_location(self._table, lambda item: (self._results[item].path,))
        self._description = ctk.CTkTextbox(panel, width=270, wrap="word")
        for tag, color in _COLORS.items():
            self._description.tag_config(tag, background=color, foreground="#202020", spacing1=3, spacing3=3)
            self._description.tag_lower(tag, "sel")
        self._description.bind("<Button-1>", lambda event: event.widget.focus_set())
        self._description.bind("<Control-KeyPress>", self._description_shortcut)
        self._description.bind("<Button-3>", self._description_menu)
        self._copy_menu = Menu(self, tearoff=False)
        self._copy_menu.add_command(label="Копировать", accelerator="Ctrl+C", command=self._copy_description)
        self._copy_menu.add_command(label="Копировать всё", command=lambda: self._copy_description(whole=True))

        self._fix = ctk.CTkButton(panel, text="Исправить", command=lambda: self._choose_repairs(False))
        self._fix_all = ctk.CTkButton(panel, text="Исправить все", command=lambda: self._choose_repairs(True))
        self.stop_event = Event()
        self.protocol("WM_DELETE_WINDOW", self._close_window)
        self._stop = ctk.CTkButton(panel, text="■ СТОП", fg_color="#bd2828", hover_color="#941e1e",
                                   state="disabled", command=self._stop_repair)
        self._fix_all.pack(side="bottom", fill="x", padx=12, pady=(0, 6))
        self._fix.pack(side="bottom", fill="x", padx=12, pady=(0, 6))
        self._description.pack(fill="both", expand=True, padx=12, pady=(0, 12))
        self._table.bind("<<TreeviewSelect>>", self._show_result)
        self._table.bind("<Double-1>", self._open_row)
        self.set_results(results)

    def set_results(self, results):
        self._original = results
        if self._direction.get() == "Имя файла → Свойства":
            results = reverse_results(results)
        flagged = sum(bool(result.issues) for result in results)
        self._summary.configure(text=f"Проверено файлов: {len(results)}  ·  С ошибками: {flagged}")
        self._table.delete(*self._table.get_children())
        self._results.clear()
        for result in sorted(results, key=_result_order):
            item = self._table.insert(
                "", "end",
                text=result.path.name, image=self._icons[file_icon(result.path)],
                values=(result.file_type,
                        ", ".join(value for value in result.designations if value),
                        {"pass": "Пройдено", "warning": "Исправимо", "error": "Вручную"}[result.status]),
                tags=(result.status,),
            )
            self._results[item] = result
        self._show_result()

    def _copy_description(self, whole=False):
        box = self._description
        if not whole and not box.tag_ranges("sel"):
            return
        text = box.get("1.0", "end-1c") if whole else box.get("sel.first", "sel.last")
        if text:
            self.clipboard_clear()
            self.clipboard_append(text)

    def _description_shortcut(self, event):
        # Windows virtual keys stay the same with a Russian keyboard layout.
        if event.keycode == 67:  # Ctrl+C
            self._copy_description()
            return "break"
        if event.keycode == 65:  # Ctrl+A
            self._description.tag_add("sel", "1.0", "end-1c")
            return "break"

    def _description_menu(self, event):
        menu = self._copy_menu
        menu.entryconfigure(0, state="normal" if self._description.tag_ranges("sel") else "disabled")
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()
        return "break"

    def _choose_repairs(self, all_files):
        title = "Исправить все" if all_files else "Исправить"
        selected = self._table.selection()
        results = tuple(self._results.values()) if all_files else tuple(self._results[item] for item in selected)
        actions = list(repair_options(results))
        if not actions or self._repair is None or self._repair_running:
            return
        dialog = ctk.CTkToplevel(self)
        dialog.title(title)
        dialog.transient(self)
        dialog.resizable(False, False)
        ctk.CTkLabel(dialog, text="Выберите действия").pack(
            anchor="w", padx=18, pady=(14, 8),
        )
        options = {}
        for key, label, available in actions:
            variable = ctk.BooleanVar(master=dialog, value=available)
            options[key] = variable
            if not available:
                label += " (вручную)"
            ctk.CTkCheckBox(dialog, text=label, variable=variable,
                            state="normal" if available else "disabled").pack(
                anchor="w", padx=18, pady=5,
            )

        def apply():
            enabled = {key for key, variable in options.items() if variable.get()}
            dialog.destroy()
            if enabled:
                self._repair(self, {result.path for result in results},
                             {kind for kind, _ in enabled}, {ext for _, ext in enabled if ext})

        buttons = ctk.CTkFrame(dialog, fg_color="transparent")
        buttons.pack(fill="x", padx=18, pady=14)
        ctk.CTkButton(buttons, text="Отмена", command=dialog.destroy).pack(side="right", padx=(8, 0))
        ctk.CTkButton(buttons, text="Применить", command=apply,
                      state="normal" if any(v.get() for v in options.values()) else "disabled").pack(side="right")
        dialog.wait_visibility()
        dialog.grab_set()

    def _close_window(self):
        if self._repair_running:
            self._stop_repair()
        else:
            self.destroy()

    def _stop_repair(self):
        self.stop_event.set()
        self._stop.pack_forget()
        self._summary.configure(text="Останавливаю исправление…")

    def set_repair_running(self, running):
        if running:
            self.stop_event.clear()
            self._stop.pack(side="bottom", before=self._fix_all, fill="x", padx=12, pady=(0, 12))
        else:
            self._stop.pack_forget()
            if self.stop_event.is_set():
                self._summary.configure(text="Исправление остановлено")
        self._stop.configure(state="normal" if running else "disabled", text="■ СТОП")
        self._direction.configure(state="disabled" if running else "normal")
        self._repair_running = running
        self._show_result()

    def _open_row(self, event):
        item = self._table.identify_row(event.y)
        if item:
            _open_files(self, (str(self._results[item].path),), self._source)

    def _show_result(self, event=None):
        item = next(iter(self._table.selection()), "")
        result = self._results.get(item)
        can_repair = self._repair is not None and not self._repair_running
        self._fix.configure(state="normal" if can_repair and result and any(i.automatic for i in result.issues) else "disabled")
        self._fix_all.configure(state="normal" if can_repair and any(
            i.automatic for row in self._results.values() for i in row.issues
        ) else "disabled")
        self._selected_path.configure(text=str(result.path) if result is not None else "")
        self._description.configure(state="normal")
        self._description.delete("1.0", "end")
        if result is None:
            self._description.insert("end", "Выберите файл в списке.")
        elif not result.issues:
            self._description.insert("end", "Файл прошёл проверку.")
        else:
            for n, issue in enumerate(result.issues):
                if n:
                    self._description.insert("end", "\n\n", ())
                action = action_label(issue.kind, result.path.suffix.casefold())
                status = "Автоматически" if issue.automatic else "Вручную"
                tag = "warning" if issue.automatic else "error"
                self._description.insert("end", f"{issue}\n{status} · {action}", (tag,))
        self._description.configure(state="disabled")
