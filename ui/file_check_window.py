from tkinter import ttk
import customtkinter as ctk
from validation.file_check import FileCheckResult, IssueKind
from ui.opening import _open_files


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
            self, columns=("file", "type", "marking", "status"), show="headings", selectmode="browse",
            style="Specification.Treeview",
        )
        self._table.heading("file", text="Файл")
        self._table.heading("type", text="Тип файла")
        self._table.heading("marking", text="Обозначение модели")
        self._table.heading("status", text="Результат")
        self._table.column("file", width=265, minwidth=140)
        self._table.column("type", width=125, minwidth=100)
        self._table.column("marking", width=180, minwidth=130)
        self._table.column("status", width=100, minwidth=90, stretch=False)
        self._table.tag_configure("error", background="#FFE9D6", foreground="#442917")
        self._table.grid(row=1, column=0, sticky="nsew", padx=(16, 0), pady=(0, 16))
        scroll = ttk.Scrollbar(self, orient="vertical", command=self._table.yview)
        scroll.grid(row=1, column=1, sticky="ns", pady=(0, 16))
        self._table.configure(yscrollcommand=scroll.set)

        panel = ctk.CTkFrame(self)
        panel.grid(row=1, column=2, sticky="ns", padx=16, pady=(0, 16))
        ctk.CTkLabel(panel, text="Результат проверки", font=ctk.CTkFont(size=16, weight="bold")).pack(
            anchor="w", padx=12, pady=(10, 4)
        )
        self._description = ctk.CTkTextbox(panel, width=270, wrap="word")
        self._description.pack(fill="both", expand=True, padx=12, pady=(0, 12))

        self._fix = ctk.CTkButton(panel, text="Исправить", command=lambda: self._choose_repairs(False))
        self._fix.pack(fill="x", padx=12, pady=(0, 6))
        self._fix_all = ctk.CTkButton(panel, text="Исправить все", command=lambda: self._choose_repairs(True))
        self._fix_all.pack(fill="x", padx=12, pady=(0, 12))
        self._table.bind("<<TreeviewSelect>>", self._show_result)
        self._table.bind("<Double-1>", self._open_row)
        self.set_results(results)

    def set_results(self, results):
        flagged = sum(bool(result.issues) for result in results)
        self._summary.configure(text=f"Проверено файлов: {len(results)}  ·  С ошибками: {flagged}")
        self._table.delete(*self._table.get_children())
        self._results.clear()
        for result in results:
            item = self._table.insert(
                "", "end",
                values=(result.path.name, result.file_type,
                        ", ".join(value for value in result.designations if value),
                        "Ошибка" if result.issues else "Пройдено"),
                tags=("error",) if result.issues else (),
            )
            self._results[item] = result
        self._show_result()

    def _choose_repairs(self, all_files):
        title = "Исправить все" if all_files else "Исправить"
        selected = self._table.selection()
        results = tuple(self._results.values()) if all_files else tuple(self._results[item] for item in selected)
        kinds = {issue.kind for result in results for issue in result.issues}
        if not kinds or self._repair is None or self._repair_running:
            return
        dialog = ctk.CTkToplevel(self)
        dialog.title(title)
        dialog.transient(self)
        dialog.resizable(False, False)
        ctk.CTkLabel(dialog, text="Выберите типы ошибок для исправления").pack(
            anchor="w", padx=18, pady=(14, 8),
        )
        options = {}
        for kind in IssueKind:
            if kind not in kinds:
                continue
            variable = ctk.BooleanVar(master=dialog, value=kind.automatic)
            options[kind] = variable
            label = kind.value if kind.automatic else f"{kind.value} (вручную)"
            ctk.CTkCheckBox(dialog, text=label, variable=variable,
                            state="normal" if kind.automatic else "disabled").pack(
                anchor="w", padx=18, pady=5,
            )

        def apply():
            enabled = {kind for kind, variable in options.items() if variable.get()}
            dialog.destroy()
            if enabled:
                self._repair(self, {result.path for result in results}, enabled)

        buttons = ctk.CTkFrame(dialog, fg_color="transparent")
        buttons.pack(fill="x", padx=18, pady=14)
        ctk.CTkButton(buttons, text="Отмена", command=dialog.destroy).pack(side="right", padx=(8, 0))
        ctk.CTkButton(buttons, text="Применить", command=apply,
                      state="normal" if any(kind.automatic for kind in kinds) else "disabled").pack(side="right")
        dialog.wait_visibility()
        dialog.grab_set()

    def set_repair_running(self, running):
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
        self._fix.configure(state="normal" if can_repair and result and result.issues else "disabled")
        self._fix_all.configure(state="normal" if can_repair and any(
            row.issues for row in self._results.values()
        ) else "disabled")
        self._selected_path.configure(text=str(result.path) if result is not None else "")
        text = "Выберите файл в списке."
        if result is not None:
            text = "\n\n".join(result.issues) if result.issues else "Файл прошёл проверку."
        self._description.configure(state="normal")
        self._description.delete("1.0", "end")
        self._description.insert("1.0", text)
        self._description.configure(state="disabled")
