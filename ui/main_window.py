from functools import partial
from concurrent.futures import CancelledError
from threading import Event
from core.cancellation import scan_until_stopped
from pathlib import Path
from ui.jobs import submit
from tkinter import filedialog, messagebox, simpledialog, ttk
import customtkinter as ctk
from config.settings import SettingsStore
from integrations.kompas.properties import ModelProperties
from integrations.kompas.manufacturing import suggest_manufacturing_method
from services.operations import ProjectOperations, export_name, batch_sources
from services.write_scope import ProjectWriteScope
from core.models import AssemblyScan, SUPPLY_FIELDS
from validation.naming import Naming, FORMATS
from services.project_manager import ProjectManager
from ui.dialogs import ExportSettingsDialog, ManufacturingRulesDialog, ModelPropertiesWindow, RenameFileDialog
from ui.file_check_window import FileCheckWindow
from ui.opening import bind_location, OpenSourceDialog, _open_files
from ui.reports import ReportsWindow
from ui.material_library import LibraryWindow, FILTER
from integrations.kompas.material_assignment import standard_library, targets, assign_material, refresh_models
from ui.assembly_tree import AssemblyTree


class SpecificationApp(ctk.CTk):
    def __init__(self):
        super().__init__(fg_color="#191919")
        self.title("Спецификация изделия")
        self.geometry("1480x620")
        self.minsize(1000, 400)
        self._reports_window: ReportsWindow | None = None
        self._background_active = False
        self._library_window = None
        self._selection_page = None
        self._explicit_rows = None
        from ui.clipboard import enable_clipboard
        enable_clipboard(self)
        self._settings_store = SettingsStore()
        self._settings = self._settings_store.load()
        self._project = ProjectManager(self._settings)
        self._ops = ProjectOperations(self._project)
        history_changed = self._settings.prune_recent_assemblies()

        self.columnconfigure(1, weight=1)
        self.rowconfigure(2, weight=1)
        ctk.CTkButton(self, text="Настройки", command=self._show_settings).grid(
            row=0, column=0, columnspan=2, sticky="w", padx=24, pady=(20, 12)
        )
        ctk.CTkButton(self, text="Недавние файлы", command=self._toggle_recent).grid(
            row=0, column=2, sticky="e", padx=24, pady=(20, 12)
        )

        controls = ctk.CTkFrame(self, fg_color="#242424")
        controls.grid(row=1, column=0, columnspan=3, sticky="ew", padx=24, pady=(0, 12))
        controls.columnconfigure(1, weight=1)
        self._choose = ctk.CTkButton(controls, text="Выбрать файл", command=self._choose_file)
        self._choose.grid(row=0, column=0, padx=12, pady=12)
        self._file = ctk.CTkEntry(controls)
        self._file.insert(0, "Файл .a3d, .sldasm или .xlsx не выбран")
        self._file.configure(state="readonly")
        self._file.grid(row=0, column=1, sticky="ew")
        self._scan = ctk.CTkButton(
            controls, text="Сканировать", command=self._start_scan, state="disabled"
        )
        self._scan.grid(row=0, column=3, padx=12)
        self._stop_event = None
        self._stop_button = ctk.CTkButton(controls, text="■ СТОП", width=82, fg_color="#bd2828",
                                          hover_color="#941e1e", command=self._stop_scan)
        self._stop_button.grid(row=0, column=4, padx=(0, 12))
        self._stop_button.grid_remove()
        self._embodiment_button = ctk.CTkButton(
            controls, text="Исполнение", command=self._choose_embodiment, state="disabled",
        )
        self._embodiment_button.grid(row=0, column=2, padx=(10, 0))

        table_frame = ctk.CTkFrame(self)
        table_frame.grid(row=2, column=1, sticky="nsew", padx=(24, 12))
        self._recent = ctk.CTkScrollableFrame(self, width=210, label_text="Недавние источники", fg_color="#212121")
        if self._settings.options.get("show_recent", True):
            self._recent.grid(row=2, column=0, sticky="ns", padx=(24, 0))
        self._fill_recent()
        table_frame.columnconfigure(0, weight=1)
        table_frame.rowconfigure(0, weight=1)
        self._configure_theme()
        self._table = ttk.Treeview(
            table_frame, columns=("position", "name", "section", "kind", "quantity", "category", "method", "path", "material"),
            displaycolumns=("name", "section", "kind", "quantity", "category", "material", "method", "path"),
            show="tree headings", style="Assembly.Specification.Treeview",
        )
        self._tree = AssemblyTree(self._table)
        self._table.heading("#0", text="Обозначение")
        self._table.heading("position", text="Позиция")
        self._table.heading("name", text="Наименование")
        self._table.heading("section", text="Раздел спецификации")
        self._table.heading("kind", text="Тип")
        self._table.heading("quantity", text="Количество")
        self._table.heading("category", text="Категория")
        self._table.heading("method", text="Способ изготовления")
        self._table.heading("path", text="Путь к файлу")
        self._table.heading("material", text="Материал")
        self._table.column("material", width=220, stretch=False)
        self._table.column("#0", width=220, minwidth=145, stretch=False)
        self._table.column("position", width=90, minwidth=75, stretch=False)
        self._table.column("name", width=260, minwidth=130, stretch=False)
        self._table.column("section", width=170, minwidth=140, stretch=False)
        self._table.column("kind", width=175, stretch=False)
        self._table.column("quantity", width=105, anchor="e", stretch=False)
        self._table.column("category", width=123, stretch=False)
        self._table.column("method", width=150, stretch=False)
        self._table.column("path", width=540, minwidth=220)
        self._table.grid(row=0, column=0, sticky="nsew")
        scroll = ttk.Scrollbar(table_frame, orient="vertical", command=self._table.yview)
        scroll.grid(row=0, column=1, sticky="ns")
        horizontal = ttk.Scrollbar(table_frame, orient="horizontal", command=self._table.xview)
        horizontal.grid(row=1, column=0, sticky="ew")
        self._table.configure(yscrollcommand=scroll.set, xscrollcommand=horizontal.set)

        self._create_actions_panel()
        self._table.bind("<Double-1>", self._open_tree_row)
        self._table.bind("<KeyRelease>", lambda _: self._selection_changed(), add="+")
        self._table.bind("<ButtonRelease-1>", lambda _: self._selection_changed(), add="+")
        bind_location(self._table, self._tree_paths, self._material_menu)

        self._status = ctk.CTkLabel(
            self, text="Выберите сборку КОМПАС‑3D, SolidWorks или спецификацию Excel.", justify="left"
        )
        self._progress = ctk.CTkProgressBar(self, height=8)
        self._progress.grid(row=3, column=0, columnspan=3, sticky="ew", padx=24, pady=(8, 0))
        self._progress.grid_remove()
        self._status.grid(row=4, column=0, columnspan=3, sticky="ew", padx=24, pady=(8, 14))
        self._status.bind("<Configure>", self._wrap_status)
        if history_changed:
            self._save_settings()

    def _configure_theme(self):
        style = ttk.Style(self)
        style.theme_use("clam")
        style.configure("Specification.Treeview", background="#212121", fieldbackground="#212121",
                        foreground="#f0f0f0", bordercolor="#404040", rowheight=27, font=("Segoe UI", 10))
        style.configure("Assembly.Specification.Treeview", rowheight=40)
        style.configure("Specification.Treeview.Heading", background="#303030", foreground="#f0f0f0",
                        lightcolor="#404040", darkcolor="#404040", bordercolor="#484848")
        style.map("Specification.Treeview", background=[("selected", "#145da0")],
                  foreground=[("selected", "#ffffff")])
        style.map("Specification.Treeview.Heading", background=[("active", "#424242")])
        style.configure("TScrollbar", troughcolor="#252525", background="#585858", arrowcolor="#eeeeee",
                        bordercolor="#303030", lightcolor="#585858", darkcolor="#585858")
        style.map("TScrollbar", background=[("pressed", "#888888"), ("active", "#707070")])

    def _create_actions_panel(self):
        panel = ctk.CTkScrollableFrame(self, width=248, label_text="Действия", fg_color="#212121")
        panel.grid(row=2, column=2, sticky="ns", padx=(0, 24))
        ctk.CTkButton(panel, text="Ведомости", height=34, command=self._show_reports).pack(
            fill="x", padx=12, pady=(0, 8)
        )
        self._check_button = ctk.CTkButton(
            panel, text="Проверить правильность оформления", height=34, command=self._show_file_check
        )
        self._check_button.pack(fill="x", padx=12, pady=(0, 8))
        self._rename_button = ctk.CTkButton(
            panel, text="Переименовать файл", height=34, command=self._start_rename,
            state="disabled",
        )
        self._rename_button.pack(fill="x", padx=12, pady=(0, 8))
        self._properties_button = ctk.CTkButton(
            panel, text="Свойства файла", height=34, command=self._show_model_properties,
            state="disabled",
        )
        self._properties_button.pack(fill="x", padx=12, pady=(0, 8))
        ctk.CTkButton(panel, text="Библиотека материалов", height=34,
                      command=self._library).pack(fill="x", padx=12, pady=(0, 8))
        ctk.CTkLabel(panel, text="DXF, PDF и заполнение чертежей").pack()
        self._mode = ctk.CTkOptionMenu(panel, values=["Один файл", "Выбранная ветка", "Вся сборка"])
        self._mode.pack(fill="x", padx=12, pady=(0, 8))
        for label, command in (
            ("Проверить файлы проекта", self._show_inventory),
            ("Создать DXF", self._create_dxf),
            ("Создать PDF", self._create_pdf),
            ("Безчертёжная деталь", self._edit_rapid_part),
            ("Заполнить чертёж", self._fill_drawing),
            ("Пакетная печать PDF", self._print_pdf),
            ("Способ изготовления", self._edit_manufacturing),
        ):
            ctk.CTkButton(panel, text=label, height=32, command=command).pack(
                fill="x", padx=12, pady=(0, 6)
            )

    def _tree_paths(self, item):
        while item:
            if item in self._tree.documents:
                return (self._tree.documents[item],)
            row = self._tree.rows.get(item)
            if row and row.file_path:
                return (row.file_path,)
            item = self._table.parent(item)
        return (self._project.path,) if self._project.path else ()

    def _open_tree_row(self, event):
        item = self._table.identify_row(event.y)
        if not item or self._table.identify_element(event.x, event.y).endswith(".indicator"):
            return
        if item in self._tree.documents:
            _open_files(self, (self._tree.documents[item],), self._project.path)
            return "break"
        while item:
            row = self._tree.rows.get(item)
            if row is not None and row.file_path:
                _open_files(self, (row.file_path,), self._project.path)
                return "break"
            item = self._table.parent(item)
        if self._project.path is not None and not self._is_excel():
            _open_files(self, (str(self._project.path),), self._project.path)

    def _show_file_check(self):
        if self._project.path is None or self._project.scan is None:
            messagebox.showinfo(
                "Проверка правильности оформления", "Сначала отсканируйте сборку.", parent=self
            )
            return
        scan = self._project.scan
        source = self._project.path

        policy = Naming.load(self._settings, source, scan) if self._is_kompas() else None

        rebuilt = set()

        def display(outcome):
            results, refreshed = outcome
            if refreshed is not None:
                self._refresh_tree(refreshed)
            FileCheckWindow(self, results, repair if self._is_kompas() else None, source=source)
            message = "Проверка оформления завершена."
            if rebuilt:
                message += f" Перестроено и сохранено сборок: {len(rebuilt)}."
            self._status.configure(text=message)

        embodiment = self._project.embodiment

        def repair(window, paths, kinds, rename_types):
            if (self._project.path != source or self._project.embodiment != embodiment
                    or Naming.load(self._settings, source, self._project.scan) != policy):
                messagebox.showinfo("Исправление ошибок", "Повторите проверку текущей сборки и исполнения.",
                                    parent=window)
                return
            if self._background_active or self._choose.cget("state") == "disabled":
                return
            window.set_repair_running(True)
            configured_codes = self._settings.designation_codes(source)
            default_codes = self._settings.designation_codes(None)

            work = partial(self._ops.repair, source, embodiment, paths, kinds, configured_codes, default_codes,
                           policy, rename_types=rename_types, stop_event=window.stop_event)

            def completed(outcome):
                nonlocal source
                target, count, notes, updated, results = outcome
                if target != source.resolve():
                    self._settings.move_designation_codes(source, target)
                    self._set_path(target)
                    self._save_settings()
                source = self._project.path
                if results is None:
                    if count:
                        self._settings.forget_tree(source)
                        self._save_settings()
                        self._refresh_tree(None)
                    if window.winfo_exists():
                        window.set_repair_running(False)
                        if count:
                            window.destroy()
                    message = f"Исправление остановлено. Выполнено исправлений: {count}."
                    if count:
                        message += " Обновите дерево кнопкой «Сканировать»."
                    self._status.configure(text=message)
                    return
                self._refresh_tree(updated)
                visible = window.winfo_exists()
                if visible:
                    window.set_results(results)
                    window.set_repair_running(False)
                message = f"Выполнено исправлений: {count}."
                self._status.configure(text=message)
                if notes:
                    messagebox.showwarning("Исправление ошибок", message + "\n\n" + "\n".join(notes),
                                           parent=window if visible else self)

            def failed():
                if window.winfo_exists():
                    window.set_repair_running(False)

            self._run_job("Исправление ошибок", work, completed, on_error=failed)

        index = self._project.index
        def verify():
            results = self._ops.verify(source, scan, index=index, policy=policy,
                                       current=embodiment in (None, 0), rebuilt=rebuilt)
            refreshed = self._project.read(source, embodiment=embodiment) if rebuilt else None
            return results, refreshed
        self._run_job("Проверка оформления", verify, display, show_progress=True)

    def _show_reports(self):
        if self._project.scan is None or self._project.path is None:
            messagebox.showinfo("Ведомости", "Сначала загрузите состав изделия.", parent=self)
            return
        if self._reports_window is not None and self._reports_window.winfo_exists():
            self._reports_window.deiconify()
            self._reports_window.lift()
            return
        self._reports_window = ReportsWindow(self, self._project.path, self._project.scan.rows,
                                             marking=self._project.scan.marking,
                                             scan=self._project.scan,
                                             on_selection=self._selection_changed,
                                             on_refresh=self._refresh_models if self._is_kompas() else None,
                                             assign=self._select_material if self._is_kompas() else None,
                                             edit=self._edit_model if self._is_kompas() else None)

    def _show_inventory(self):
        if self._background_active:
            return
        if self._project.scan is None or not self._is_kompas():
            messagebox.showinfo("Файлы проекта", "Сначала отсканируйте сборку КОМПАС‑3D.", parent=self)
            return
        source = self._project.path
        scan = self._project.scan

        def display(result):
            window = ctk.CTkToplevel(self)
            window.title("Файлы проекта")
            window.geometry("950x520")
            window.transient(self)
            tabs = ctk.CTkTabview(window)
            tabs.pack(fill="both", expand=True, padx=14, pady=14)
            needed_tab = tabs.add("Нужные документы")
            needed = ttk.Treeview(
                needed_tab, columns=("model", "file"), show="headings", selectmode="browse",
                style="Specification.Treeview",
            )
            needed.heading("model", text="Модель")
            needed.heading("file", text="Подходящий документ")
            needed.pack(fill="both", expand=True)
            suggestions = {}
            for entry in result.document_suggestions:
                if not entry.candidates:
                    needed.insert("", "end", values=(str(entry.model_path),
                                                     "Искали: " + ", ".join(entry.expected_names)))
                for candidate in entry.candidates:
                    item = needed.insert("", "end", values=(str(entry.model_path), str(candidate)))
                    suggestions[item] = (entry, candidate)

            def attach():
                item = next(iter(needed.selection()), "")
                choice = suggestions.get(item)
                if choice is None:
                    return
                entry, candidate = choice
                if messagebox.askyesno("Прикрепить документ",
                                       f"Прикрепить «{candidate.name}» к «{entry.model_path.name}»?",
                                       parent=window):
                    def completed(_):
                        if window.winfo_exists():
                            window.destroy()
                        self._start_scan(refresh_sources=True)
                    self._run_job("Прикрепление документа", lambda: self._ops.attach(
                        source.parent, entry, candidate
                    ), completed)

            ctk.CTkButton(needed_tab, text="Прикрепить выбранный", command=attach,
                          state="normal" if suggestions else "disabled").pack(anchor="e", pady=8)
            field = ctk.CTkTextbox(tabs.add("Внешние ссылки"), wrap="word")
            field.pack(fill="both", expand=True)
            field.insert("1.0", "\n\n".join(map(str, result.external_references)) or "Внешние ссылки не найдены.")
            field.configure(state="disabled")
            unused = tabs.add("Неиспользуемые")
            description = "Файлы без найденных ссылок в папке проекта." if result.unused_candidates else (
                "Неиспользуемые файлы не найдены."
            )
            ctk.CTkLabel(
                unused, text="\n".join(result.warnings) or description,
                wraplength=800, justify="left",
            ).pack(anchor="w", padx=8, pady=8)
            table = ttk.Treeview(unused, columns=("name",), show="headings", selectmode="none",
                                 style="Specification.Treeview")
            table.heading("name", text="Имя файла")
            scroll = ttk.Scrollbar(unused, orient="vertical", command=table.yview)
            scroll.pack(side="right", fill="y")
            table.configure(yscrollcommand=scroll.set)
            table.pack(side="left", fill="both", expand=True)
            for path in result.unused_candidates:
                table.insert("", "end", values=(path.name,))
            self._status.configure(text="Проверка файлов проекта завершена.")

        self._run_job(
            "Проверка файлов проекта", lambda: self._ops.inventory(source.parent, source, scan), display
        )

    def _selected_path(self) -> Path | None:
        item = next(iter(self._table.selection()), "")
        document = self._tree.documents.get(item)
        row = self._tree.rows.get(item)
        filename = document or (row.file_path if row else "")
        return Path(filename) if filename else None

    def _write_scope(self, title, path=None):
        try:
            scope = ProjectWriteScope.from_assembly(self._project.path)
            if path is not None:
                scope.require(path)
            return scope
        except (OSError, ValueError) as error:
            messagebox.showwarning(title, str(error), parent=self)
            return None

    def _batch_paths(self, extension):
        if not self._is_kompas() or self._project.scan is None:
            messagebox.showinfo("Обработка", "Сначала отсканируйте сборку КОМПАС.", parent=self)
            return []
        selected = None
        if self._mode.get() == "Выбранная ветка":
            items = self._table.selection()
            if len(items) != 1 or items[0] in self._tree.documents:
                messagebox.showinfo("Обработка", "Выберите одну сборку или деталь в дереве.", parent=self)
                return []
            selected = self._tree.rows.get(items[0])
        scope = self._write_scope("Обработка")
        if scope is None:
            return []
        paths = batch_sources(self._project.scan, self._project.index, selected, extension, scope)
        if not paths:
            messagebox.showinfo("Обработка", "Подходящих файлов в папке проекта нет.", parent=self)
        return paths

    def _batch_result(self, result):
        done, errors = result
        summary = f"Выполнено: {len(done)}. Пропущено: {len(errors)}."
        self._status.configure(text=summary)
        if errors:
            if len(errors) <= 8:
                messagebox.showwarning("Обработка", "\n".join([summary, *errors]), parent=self)
                return
            report = ctk.CTkToplevel(self)
            report.title("Результаты обработки")
            report.transient(self)
            report.geometry("760x420")
            ctk.CTkLabel(report, text=summary).pack(pady=8)
            details = ctk.CTkTextbox(report, wrap="word")
            details.pack(fill="both", expand=True, padx=12, pady=(0, 12))
            details.insert("1.0", "\n\n".join(errors))
            details.configure(state="disabled")

    def _batch_export(self, extension):
        paths = self._batch_paths(extension)
        if not paths:
            return
        scope = self._write_scope("Экспорт")
        template = dict(self._settings.templates.get("export", {}))
        folder = Path(template.get("folder") or scope.root)
        output = filedialog.askdirectory(parent=self, title=f"{extension.upper()} · файлов: {len(paths)}",
                                         initialdir=str(folder if folder.is_dir() and scope.is_inside(folder) else scope.root))
        if output and self._write_scope("Экспорт", output):
            self._run_job("Экспорт " + extension.upper(),
                          partial(self._ops.export_many, paths, Path(output), extension, template, scope),
                          self._batch_result)

    def _create_dxf(self):
        if self._background_active:
            return
        if self._mode.get() != "Один файл":
            return self._batch_export("dxf")
        source = self._selected_path()
        if source is None or source.suffix.casefold() != ".m3d":
            messagebox.showinfo("Создать DXF", "Выберите деталь КОМПАС‑3D (.m3d) в дереве.", parent=self)
            return
        output = self._ask_export_path(source, "dxf")
        if output and (scope := self._write_scope("Создание DXF", output)):
            self._run_job("Создание DXF", lambda: self._ops.export(source, output, scope, "dxf"))

    def _create_pdf(self):
        if self._background_active:
            return
        if self._mode.get() != "Один файл":
            return self._batch_export("pdf")
        source = self._selected_path()
        if source is None or source.suffix.casefold() not in {".cdw", ".spw"}:
            filename = filedialog.askopenfilename(
                parent=self, title="Выберите чертёж или спецификацию",
                filetypes=[("Документы КОМПАС‑3D", "*.cdw *.spw")],
            )
            if not filename:
                return
            source = Path(filename)
        output = self._ask_export_path(source, "pdf")
        if output and (scope := self._write_scope("Создание PDF", output)):
            self._run_job("Создание PDF", lambda: self._ops.export(source, output, scope, "pdf"))

    def _ask_export_path(self, source: Path, extension: str) -> Path | None:
        scope = self._write_scope(f"Сохранить {extension.upper()}")
        if scope is None:
            return None
        template = self._settings.templates.get("export", {})
        folder = Path(template.get("folder") or scope.root)
        filename = export_name(source, extension, template)
        result = filedialog.asksaveasfilename(
            parent=self, title=f"Сохранить {extension.upper()}", initialfile=filename,
            initialdir=str(folder if folder.is_dir() and scope.is_inside(folder) else scope.root),
            defaultextension=f".{extension}", filetypes=[(extension.upper(), f"*.{extension}")],
        )
        return Path(result) if result else None

    def _edit_rapid_part(self):
        from integrations.kompas.rapidly_part.dialog import RapidPartDialog
        from integrations.kompas.rapidly_part.store import RapidPartStore

        path = self._selected_path()
        if not self._is_kompas() or path is None or path.suffix.casefold() != ".m3d":
            messagebox.showinfo("Безчертёжная деталь", "Выберите деталь КОМПАС‑3D в дереве.", parent=self)
            return
        store = RapidPartStore()
        scope = self._write_scope("Безчертёжная деталь", path)
        if scope is None:
            return

        def display(form):
            dialog = RapidPartDialog(self, *form)
            self.wait_window(dialog)
            if dialog.result is not None or dialog.restore_drawing:
                self._run_job(
                    "Сохранение свойств детали", lambda: store.save_form(path, dialog.result, scope=scope),
                    lambda _: self._start_scan(refresh_sources=True),
                )

        self._run_job("Чтение параметров детали", lambda: store.read_form(path), display)

    def _fill_drawing(self):
        from integrations.kompas.drawing_fill import STAMP_FIELDS

        if self._background_active:
            return
        batch = self._mode.get() != "Один файл"
        if batch:
            paths = self._batch_paths("stamp")
            if not paths:
                return
            path = paths[0]
        else:
            path = self._selected_path()
            paths = [path]
        if path is None or path.suffix.casefold() not in {".cdw", ".spw"}:
            messagebox.showinfo("Заполнить чертёж", "Выберите чертёж или спецификацию в дереве.", parent=self)
            return
        scope = self._write_scope("Заполнить чертёж", path)
        if scope is None:
            return
        template = self._settings.templates.get("stamp", {})
        window = ctk.CTkToplevel(self)
        window.title("Заполнить основную надпись")
        window.transient(self)
        window.columnconfigure(1, weight=1)
        window.minsize(460, 360)
        label = f"Документов: {len(paths)}" if batch else path.name
        ctk.CTkLabel(window, text=label).grid(row=0, columnspan=2, padx=16, pady=10)
        entries = {}
        labels = {str(number): label for number, label in STAMP_FIELDS.items()}
        if any(p.suffix.casefold() == ".cdw" for p in paths):
            labels["roughness"] = "Неуказанная шероховатость"
        for row, (key, label) in enumerate(labels.items(), 1):
            ctk.CTkLabel(window, text=label).grid(row=row, column=0, sticky="w", padx=12, pady=4)
            entry = ctk.CTkEntry(window)
            entry.insert(0, str(template.get(key, "Ra 12,5" if key == "roughness" else "")))
            entry.grid(row=row, column=1, sticky="ew", padx=12, pady=4)
            entries[key] = entry
        overwrite = ctk.BooleanVar(master=window, value=bool(template.get("overwrite", False)))
        ctk.CTkCheckBox(window, text="Заменять заполненные поля", variable=overwrite).grid(
            row=len(entries) + 1, columnspan=2, sticky="w", padx=12, pady=8,
        )

        def apply():
            fields = {key: entry.get().strip() for key, entry in entries.items()}
            replace = overwrite.get()
            if batch and not messagebox.askyesno("Заполнение", f"Сохранить изменения в {len(paths)} документах?",
                                                  parent=window):
                return
            window.destroy()

            def saved(result):
                done, errors = result
                if done:
                    self._settings.templates["stamp"] = {**template, **fields, "overwrite": replace}
                    self._save_settings()
                if batch or errors:
                    self._batch_result(result)
                else:
                    self._status.configure(text=f"Основная надпись сохранена: {path.name}")

            self._run_job("Заполнение основной надписи",
                          partial(self._ops.fill, paths, fields, replace, scope), saved)

        ctk.CTkButton(window, text="Заполнить и сохранить", command=apply).grid(
            row=len(entries) + 2, column=1, sticky="e", padx=12, pady=8,
        )
        window.wait_visibility()
        window.grab_set()

    def _library_path(self):
        path = self._settings.options.get("material_library")
        return Path(path) if path else standard_library()

    def _material_menu(self, menu, item):
        if self._is_kompas() and any(key not in self._tree.documents for key in self._table.selection()):
            menu.add_command(label="Назначить материал…", command=lambda: self._library(strict=True))

    def _selection_changed(self, page=None):
        self._selection_page = page
        self._explicit_rows = None
        self._update_library()

    def _current_groups(self):
        if not self._is_kompas() or not self._project.index:
            raise ValueError("Сначала отсканируйте сборку.")
        page = self._selection_page
        root = False
        if self._explicit_rows is not None:
            rows = self._explicit_rows
        elif page is not None:
            if not page.winfo_exists():
                raise ValueError("Повторите выбор моделей.")
            rows = page.selected_sources()
        else:
            keys = self._table.selection()
            rows = [self._tree.rows[key] for key in keys if key in self._tree.rows]
            root = bool(set(keys).intersection(self._table.get_children("")))
        return targets(self._project.index, rows, self._project.scan.execution, include_root=root)

    def _update_library(self):
        window = self._library_window
        if window and window.winfo_exists():
            label = "Ведомость" if self._selection_page else "Дерево"
            if self._explicit_rows is not None:
                label = "Свойства"
            try:
                count = 0 if self._background_active else sum(map(len, self._current_groups().values()))
            except (ValueError, OSError):
                count = 0
            window.set_selection(label, count)
            window.active_button.configure(state="normal" if not self._background_active
                                           and window.current().material else "disabled")

    def _library(self, strict=False):
        if strict:
            self._selection_changed()
        self._show_library(strict)

    def _select_material(self, rows, parent):
        if hasattr(parent, "selected_sources"):
            self._selection_changed(parent)
        else:
            self._selection_page = None
            self._explicit_rows = rows
        self._show_library(True)

    def _show_library(self, strict):
        if self._background_active:
            return
        if strict:
            try:
                self._current_groups()
            except (ValueError, OSError) as error:
                messagebox.showwarning("Назначение материала", str(error), parent=self)
                return
        if not self._library_window or not self._library_window.winfo_exists():
            self._library_window = LibraryWindow(self, self._library_path(), self._assign_selected,
                                                 on_active=self._active_changed)
        self._update_library()
        self._library_window.deiconify()
        self._library_window.lift()

    def _assign_selected(self, material):
        if self._background_active:
            return
        try:
            groups = self._current_groups()
        except (ValueError, OSError) as error:
            messagebox.showwarning("Материал", str(error), parent=self._library_window)
            return
        count = sum(map(len, groups.values()))
        names = "\n".join(str(p.relative_to(self._project.path.resolve().parent)) for p in list(groups)[:8])
        if len(groups) > 8:
            names += f"\n… ещё {len(groups) - 8}"
        if messagebox.askyesno("Назначение материала",
                f"Назначить «{material.name}» ({material.density} г/см³)?\n"
                f"Объектов — {count}. Файлов — {len(groups)}.\n{names}\n\n"
                "Закрытые модели будут сохранены. Открытые сохраните вручную в КОМПАСе.\n"
                "Изменятся все вхождения выбранных моделей. Штриховка отдельно не задаётся.",
                parent=self._library_window):
            self._sync_models(groups, material)

    def _active_changed(self, name):
        if not self._project.index or not self._is_kompas() or self._background_active:
            return
        path = Path(name).resolve()
        index = self._project.index
        if path not in index.by_model:
            return
        rows = [item.row for item in index.by_model[path]]
        groups = targets(index, rows, self._project.scan.execution,
                         include_root=path == index.root, read_only=True)
        self._sync_models(groups, material_only=True)

    def _refresh_models(self, rows, parent):
        if self._background_active or not self._project.index:
            return
        try:
            groups = targets(self._project.index, rows, self._project.scan.execution, read_only=True)
        except (OSError, ValueError) as error:
            messagebox.showwarning("Обновить свойства", str(error), parent=parent)
            return
        self._sync_models(groups)

    def _sync_models(self, groups, material=None, material_only=False):
        source, scan = self._project.path, self._project.scan
        count = sum(map(len, groups.values()))
        title = "Назначение материала" if material else "Обновление свойств"
        work = (partial(assign_material, source, groups, material) if material else
                partial(refresh_models, groups, full=not material_only))

        def complete(result):
            changes, errors = result
            if source != self._project.path or scan is not self._project.scan:
                self._status.configure(text="Состав изменился. Повторите обновление.")
                return
            if changes:
                replacements = self._project.apply_snapshots(changes)
                updated = self._project.scan
                if material or material_only:
                    self._tree.update_materials(updated, replacements)
                else:
                    self._redraw_rows(updated, replacements)
                if self._explicit_rows:
                    self._explicit_rows = [replacements.get(id(r), r) for r in self._explicit_rows]
                reports = self._reports_window
                if reports and reports.winfo_exists():
                    reports.sync(updated, replacements)
                self._settings.remember_tree(source, updated, self._project.embodiment)
                self._save_settings()
            text = f"{title} · {len(changes)} из {count}"
            if any(fields["unsaved"] for fields in changes.values()):
                text += "   * Сохраните изменения в КОМПАСе"
            self._status.configure(text=text)
            self._update_library()
            if errors:
                messagebox.showwarning(title, text + "\n" + "\n".join(errors), parent=self)

        self._run_job(title, work, complete, show_progress=True)

    def _redraw_rows(self, updated, replacements):
        selected = set(self._table.selection())
        keep, expanded = set(), set()
        for key, row in self._tree.rows.items():
            identity = id(replacements.get(id(row), row))
            if key in selected:
                keep.add(identity)
            if self._table.item(key, "open"):
                expanded.add(identity)
        scroll = self._table.yview()[0]
        self._tree.reset(False)
        self._tree.render(self._project.path, updated)
        for key, row in self._tree.rows.items():
            if id(row) in expanded:
                self._table.item(key, open=True)
            if id(row) in keep:
                self._table.selection_add(key)
        self._table.yview_moveto(scroll)


    def _unit_settings(self, parent):
        from core.materials import DEFAULT_UNITS, normalize_unit

        window = ctk.CTkToplevel(parent)
        window.title("Единицы измерения материалов")
        window.transient(parent)
        ctk.CTkLabel(window, text="Укажите сокращения через пробел или запятую.\n"
                     "Первое слово примечания задаёт единицу измерения. Пример — м с запасом.",
                     justify="left").pack(padx=16, pady=12)
        editor = ctk.CTkTextbox(window, width=560, height=120, wrap="word")
        editor.pack(padx=16)

        def fill(units):
            editor.delete("1.0", "end")
            editor.insert("1.0", ", ".join(units))

        def save():
            units = {}
            for value in editor.get("1.0", "end").replace(",", " ").replace(";", " ").split():
                unit = normalize_unit(value)
                if unit:
                    units.setdefault(unit.casefold(), unit)
            if not units:
                messagebox.showwarning("Единицы измерения", "Введите хотя бы одну единицу.", parent=window)
                return
            self._settings.options["material_units"] = list(units.values())
            if self._is_kompas() and self._project.scan:
                scan, changed = self._project.with_units(self._project.scan)
                self._project.set_scan(scan)
                if changed:
                    self._redraw_rows(scan, changed)
                    if self._reports_window and self._reports_window.winfo_exists():
                        self._reports_window.sync(scan, changed)
                    self._selection_changed()
            self._save_settings()
            window.destroy()

        fill(self._settings.material_units())
        ctk.CTkButton(window, text="По умолчанию", command=lambda: fill(DEFAULT_UNITS)).pack(
            side="left", padx=16, pady=12)
        ctk.CTkButton(window, text="Принять", command=save).pack(side="right", padx=16, pady=12)
        window.wait_visibility()
        window.grab_set()
        self.wait_window(window)

    def _library_settings(self, parent):
        from material_library.library import Library
        window = ctk.CTkToplevel(parent)
        window.title("Библиотека материалов")
        window.transient(parent)
        custom = ctk.BooleanVar(master=window, value=bool(self._settings.options.get("material_library")))
        auto = standard_library()
        ctk.CTkLabel(window, text=f"Стандартная библиотека КОМПАС\n{auto or 'Путь не найден'}",
                     wraplength=530).pack(padx=16, pady=14)
        ctk.CTkCheckBox(window, text="Использовать другой файл", variable=custom).pack(anchor="w", padx=16)
        entry = ctk.CTkEntry(window, width=540)
        entry.pack(padx=16, pady=12)
        entry.insert(0, self._settings.options.get("material_library", ""))

        def browse():
            path = filedialog.askopenfilename(parent=window, filetypes=FILTER)
            if path:
                custom.set(True)
                entry.delete(0, "end")
                entry.insert(0, path)

        def save():
            if custom.get():
                try:
                    path = Library.load(entry.get().strip()).path
                except (ValueError, OSError) as error:
                    messagebox.showwarning("Библиотека", str(error), parent=window)
                    return
                self._settings.options["material_library"] = str(path)
            else:
                self._settings.options.pop("material_library", None)
            self._save_settings()
            window.destroy()
        ctk.CTkButton(window, text="Выбрать файл", command=browse).pack(side="left", padx=16, pady=12)
        ctk.CTkButton(window, text="Принять", command=save).pack(side="right", padx=16, pady=12)
        window.wait_visibility()
        window.grab_set()
        self.wait_window(window)

    def _show_settings(self):
        window = ctk.CTkToplevel(self)
        window.title("Настройки программы")
        window.transient(self)
        window.resizable(False, False)
        show_recent = ctk.BooleanVar(master=window, value=self._settings.options.get("show_recent", True))
        ctk.CTkCheckBox(
            window, text="Показывать недавние источники", variable=show_recent,
            command=lambda: self._set_recent_visibility(show_recent.get()),
        ).pack(anchor="w", padx=20, pady=(20, 12))

        self._add_designation_settings(window)

        def edit(command):
            command(window)
            if window.winfo_exists():
                window.grab_set()

        ctk.CTkButton(window, text="Библиотека материалов", command=lambda: edit(self._library_settings)).pack(
            fill="x", padx=20, pady=(0, 8))
        ctk.CTkButton(window, text="Единицы измерения материалов", command=lambda: edit(self._unit_settings)).pack(
            fill="x", padx=20, pady=(0, 8))
        ctk.CTkButton(window, text="Настройки экспорта", command=lambda: edit(self._export_settings)).pack(
            fill="x", padx=20, pady=(0, 8),
        )
        ctk.CTkButton(
            window, text="Правила изготовления", command=lambda: edit(self._edit_manufacturing_rules),
        ).pack(fill="x", padx=20, pady=(0, 16))
        close = ctk.CTkButton(window, text="Закрыть", command=window.destroy)
        close.pack(anchor="e", padx=20, pady=(0, 16))
        window.bind("<Escape>", lambda _: window.destroy())
        window.wait_visibility()
        window.grab_set()
        close.focus_set()

    def _add_designation_settings(self, window):
        source = self._project.path
        panel = ctk.CTkFrame(window)
        panel.pack(fill="x", padx=20, pady=(0, 12))
        panel.columnconfigure(1, weight=1)
        ctk.CTkLabel(panel, text="Обозначения", font=ctk.CTkFont(weight="bold")).grid(
            row=0, columnspan=2, sticky="w", padx=12, pady=(10, 4),
        )
        profile = Naming.load(self._settings, source, self._project.scan)
        modes = ("Свободный", "Иерархический")
        fields = []
        for row, (title, values) in enumerate((
            ("Режим", modes), ("Код предприятия", None), ("Код проекта", None),
            ("Число групп 00", None), ("Имя файла", FORMATS), ("Разделитель", None),
        ), 1):
            ctk.CTkLabel(panel, text=title).grid(row=row, column=0, sticky="w", padx=12, pady=3)
            widget = (ctk.CTkOptionMenu(panel, values=list(values), width=245, command=lambda _: preview())
                      if values else ctk.CTkEntry(panel))
            widget.grid(row=row, column=1, sticky="ew", padx=(0, 12), pady=3)
            widget.bind("<KeyRelease>", lambda _: preview())
            fields.append(widget)
        mode, company, project, depth, layout, separator = fields
        status = ctk.CTkLabel(panel, text="", wraplength=390)
        status.grid(row=7, columnspan=2, padx=12, pady=6)

        def get_profile():
            a, b = company.get().strip(), project.get().strip()
            hierarchical = mode.get() == modes[1]
            if hierarchical and not a:
                raise ValueError("Укажите код предприятия.")
            if hierarchical and not depth.get().isdecimal():
                raise ValueError("Число групп должно быть целым и неотрицательным.")
            sep = separator.get()
            fmt = FORMATS.index(layout.get())
            if hierarchical and any(c.isspace() or c == "." for c in a+b):
                raise ValueError("Коды не должны содержать пробелы или точки.")
            if any(c in '<>:"/\\|?*' or ord(c) < 32 for c in a+b+sep):
                raise ValueError("Недопустимый символ в коде или разделителе.")
            groups = int(depth.get()) if hierarchical else profile.groups
            if hierarchical and groups * 3 + len(a+b) + 8 > 255:
                raise ValueError("Обозначение длиннее допустимого имени файла Windows.")
            return Naming(a, b, groups, hierarchical, fmt, sep)

        def preview():
            for field in (company, project, depth):
                field.configure(state="normal" if mode.get() == modes[1] else "disabled")
            separator.configure(state="normal" if FORMATS.index(layout.get()) >= 2 else "disabled")
            try:
                value = get_profile()
                example = value.root if value.hierarchical else "ABC-123"
                status.configure(text=value.stem(example + " СБ", "Корпус") + ".cdw")
            except ValueError as error:
                status.configure(text=str(error))

        def load(value):
            mode.set(modes[int(value.hierarchical)])
            layout.set(FORMATS[value.layout])
            for entry, text in ((company, value.company), (project, value.project),
                                (depth, str(value.groups)), (separator, value.separator)):
                entry.configure(state="normal")
                entry.delete(0, "end")
                entry.insert(0, text)
            preview()

        def save():
            try:
                get_profile().save(self._settings, source)
            except ValueError as error:
                status.configure(text=str(error))
                return
            self._save_settings()
            status.configure(text="Настройки сохранены. Повторите проверку.")

        def reset():
            self._settings.set_designation_codes(source, None)
            self._save_settings()
            load(Naming.load(self._settings, source, self._project.scan))

        load(profile)
        ctk.CTkButton(panel, text="Сохранить", command=save).grid(row=8, column=1, sticky="e", padx=12, pady=8)
        ctk.CTkButton(panel, text="Сбросить", command=reset).grid(row=8, column=0, padx=12, pady=8)

    def _export_settings(self, parent):
        template = self._settings.templates.get("export", {})
        dialog = ExportSettingsDialog(parent, template)
        if dialog.result is not None:
            self._settings.templates["export"] = dialog.result
            self._save_settings()

    def _edit_manufacturing_rules(self, parent):
        if self._choose.cget("state") == "disabled":
            return
        dialog = ManufacturingRulesDialog(parent, self._settings.manufacturing_rules())
        if dialog.result is not None:
            self._settings.templates["manufacturing"] = {"rules": dialog.result}
            self._save_settings()
            if self._is_kompas() and self._project.scan is not None:
                self._start_scan()

    def _edit_manufacturing(self):
        if self._choose.cget("state") == "disabled":
            return
        path = self._selected_path()
        if not self._is_kompas() or path is None or path.suffix.casefold() != ".m3d":
            messagebox.showinfo("Способ изготовления", "Выберите деталь КОМПАС‑3D в папке сборки.", parent=self)
            return
        store = self._ops.manufacturing()
        scope = self._write_scope("Способ изготовления", path)
        if scope is None:
            return

        def display(info):
            suggested = info.manufacturing_method or suggest_manufacturing_method(
                info.material, info.first_feature, self._settings.manufacturing_rules()
            )
            value = simpledialog.askstring(
                "Способ изготовления",
                f"{path.name}\nМатериал: {info.material or '—'}\nПервая операция: {info.first_feature or '—'}",
                initialvalue=suggested, parent=self,
            )
            if value is not None:
                def saved(changed):
                    if changed:
                        self._start_scan(refresh_sources=True)
                    else:
                        self._status.configure(text="Способ изготовления не изменился.")
                self._run_job("Сохранение способа изготовления", lambda: store.write(path, value, scope=scope),
                              saved)
            else:
                self._status.configure(text="Способ изготовления не изменился.")

        self._run_job("Чтение способа изготовления", lambda: store.read(path), display)

    def _print_pdf(self):
        if self._background_active:
            return
        files = filedialog.askopenfilenames(
            parent=self, title="Выберите PDF для печати", filetypes=[("PDF", "*.pdf")],
        )
        if files and messagebox.askyesno(
            "Пакетная печать PDF", f"Отправить на печать файлов: {len(files)}?", parent=self
        ):
            def finished(result):
                done, errors = result
                self._status.configure(text=f"Передано программе печати: {len(done)}.")
                if errors:
                    messagebox.showerror("Пакетная печать PDF", "\n".join(errors), parent=self)
            self._run_job("Пакетная печать PDF", partial(self._ops.print_files, files), finished)

    def _run_job(self, title, action, on_success=None, *, on_error=None, show_progress=False):
        if self._background_active or self._choose.cget("state") == "disabled":
            return
        self._background_active = True
        self._update_library()
        controls = (self._choose, self._scan, self._rename_button, self._properties_button,
                    self._embodiment_button)
        states = [control.cget("state") for control in controls]
        for control in controls:
            control.configure(state="disabled")
        self._status.configure(text=f"{title}…")
        if show_progress:
            self._progress.configure(mode="indeterminate")
            self._progress.grid()
            self._progress.start()

        def update_progress(done, total):
            if self._stop_event is not None and self._stop_event.is_set():
                return
            if total:
                if self._progress.cget("mode") != "determinate":
                    self._progress.stop()
                    self._progress.configure(mode="determinate")
                self._progress.set(done / total)
                self._status.configure(text=f"{title} · {done} из {total} файлов ({done / total:.0%})")
            else:
                self._status.configure(text=f"{title} · Обработано компонентов: {done}")

        def finish(result):
            if show_progress:
                self._progress.stop()
                self._progress.grid_remove()
            self._background_active = False
            self.after_idle(self._update_library)
            for control, state in zip(controls, states):
                control.configure(state=state)
            if self._stop_event is not None:
                cancelled = self._stop_event.is_set() or isinstance(result, CancelledError)
                self._stop_event = None
                self._stop_button.grid_remove()
                if cancelled:
                    cached = self._settings.restore_tree(self._project.path)
                    if cached:
                        previous, self._project.embodiment = cached
                        self._refresh_tree(previous, restored=True)
                    self._status.configure(text="Сканирование остановлено." + (
                        " Показано последнее сохранённое дерево." if cached else ""))
                    return
            if isinstance(result, Exception):
                self._status.configure(text=f"{title}: ошибка.")
                if on_error is not None:
                    on_error()
                messagebox.showerror(title, str(result), parent=self)
            elif on_success is not None:
                on_success(result)
            else:
                self._status.configure(text=f"Сохранено: {result}")

        submit(self, action, finish, progress=update_progress if show_progress else None)

    def _show_model_properties(self):
        scan = self._project.scan
        if self._project.path is None or scan is None or self._background_active:
            return
        item = next(iter(self._table.selection()), "")
        if item in self._tree.documents:
            messagebox.showinfo("Свойства файла", "Выберите трёхмерную модель.", parent=self)
            return
        row = self._tree.rows.get(item)
        self._edit_model(row)

    def _edit_model(self, row, report=None):
        scan = self._project.scan
        if scan is None or self._background_active:
            return
        if row is not None and not row.file_path:
            messagebox.showinfo("Свойства файла", "У выбранного объекта нет отдельного файла.", parent=self)
            return
        if row is not None and not any(i.row is row for i in self._project.index.occurrences):
            messagebox.showinfo("Свойства файла", "Файл отсутствует. Повторите сканирование.", parent=self)
            return
        path = (Path(row.file_path) if row is not None else self._project.path).resolve()
        scope = ProjectWriteScope.from_assembly(path)
        if scope is None:
            return
        cached = row or scan
        name = row.property_name if row and row.property_name is not None else cached.name
        snapshot = ModelProperties(cached.marking, name, cached.section, cached.note,
                                   **{key: getattr(cached, key) for key in SUPPLY_FIELDS})
        execution = cached.execution
        if row is None and self._project.embodiment is not None:
            execution = self._project.embodiment

        def saved(original, desired, index):
            updated, replacements = self._project.updated_properties(path, row, index, original, desired)
            def identity(value):
                return id(replacements.get(id(value), value))

            expanded = {identity(value) for key, value in self._tree.rows.items()
                        if self._table.item(key, "open")}
            scroll = self._table.yview()[0]
            keep_report = self._reports_window
            self._reports_window = None
            self._refresh_tree(updated)
            if keep_report is not None and keep_report.winfo_exists():
                self._reports_window = keep_report
                keep_report.sync(updated, replacements)
            selected = None if row else next(iter(self._table.get_children()), None)
            for key, value in self._tree.rows.items():
                if id(value) in expanded:
                    self._table.item(key, open=True)
                if row and id(value) == identity(row):
                    selected = key
            self._table.yview_moveto(scroll)
            if selected:
                self._table.selection_set(selected)
                self._table.focus(selected)
                self._table.see(selected)

        choose_material = None
        if row and row.detail and path.suffix.lower() == ".m3d":
            choose_material = partial(self._select_material, [row], report or self)
        ModelPropertiesWindow(
            report or self, path, self._ops.properties(), snapshot, saved, scope=scope, execution=execution,
            select_material=choose_material,
        )

    def _wrap_status(self, event):
        self._status.configure(wraplength=event.width)

    def _start_rename(self):
        if self._project.path is None or self._project.scan is None:
            return
        scope = self._write_scope("Переименовать файл", self._project.path)
        if scope is None:
            return
        assembly = self._project.path
        item = next(iter(self._table.selection()), "")
        selected_document = self._tree.documents.get(item)
        selected = self._tree.rows.get(self._table.parent(item) if selected_document else item)
        model = Path(selected.file_path) if selected and selected.file_path else None
        attached = selected.attached_documents if selected else self._project.scan.attached_documents
        related = tuple(Path(link) for link in attached)
        if selected is None:
            model = assembly
        if model is not None:
            related = (model, *related)
        if selected_document:
            related = (Path(selected_document), *related)
        paths = tuple(dict.fromkeys(
            path.resolve() for path in related
            if path.is_file() and scope.is_inside(path)
        ))
        if not paths:
            messagebox.showinfo(
                "Переименовать файл", "У выбранного объекта нет файлов в папке сборки.", parent=self
            )
            return

        dialog = RenameFileDialog(self, paths)
        if dialog.result is None:
            return
        source, stem = dialog.result
        related = (*related, *(Path(link) for link in self._project.scan.attached_documents))
        self._run_job("Поиск и обновление ссылок", partial(self._ops.rename, assembly, source, stem, related),
                      partial(self._show_rename_result, source))

    def _show_rename_result(self, source, result):
        target, updated, warnings = result
        self._settings.forget_tree(self._project.path)
        if self._project.path is not None and self._project.path.resolve() == source:
            self._settings.move_designation_codes(source, target)
            self._set_path(target)
        self._save_settings()
        message = f"Файл переименован в «{target.name}». Обновлено документов: {updated}."
        if warnings:
            message += "\nНе удалось повторно открыть: " + ", ".join(warnings)
        messagebox.showinfo("Переименование завершено", message, parent=self)
        self._start_scan(refresh_sources=True)

    def _choose_file(self):
        filename = filedialog.askopenfilename(
            parent=self, title="Выберите исходные данные",
            filetypes=[("Поддерживаемые файлы", "*.a3d *.sldasm *.xlsx"), ("Сборка КОМПАС‑3D", "*.a3d"),
                       ("Сборка SolidWorks", "*.sldasm"),
                       ("Спецификация Excel", "*.xlsx")],
        )
        if not filename:
            return
        self._choose_source(Path(filename))

    def _choose_source(self, path: Path):
        if self._choose.cget("state") == "disabled":
            return
        if not path.is_file():
            messagebox.showerror("Выбрать файл", f"Файл не найден:\n{path}", parent=self)
            return
        self._set_path(path)
        self._mode.set("Один файл")
        self._project.embodiment = None
        self._refresh_tree(None)
        self._scan.configure(state="normal")
        self._embodiment_button.configure(state="normal" if self._is_kompas() else "disabled")
        cached = self._settings.restore_tree(path)
        if cached is None:
            self._status.configure(text="Дерево ещё не сохранено. Нажмите «Сканировать».")
            return
        result, self._project.embodiment = cached
        self._refresh_tree(result, restored=True)
        self._status.configure(text="Сохранённое дерево. Для обновления нажмите «Сканировать».  "
                               + self._status.cget("text"))

    def _choose_embodiment(self):
        if not self._is_kompas() or self._choose.cget("state") == "disabled":
            return
        source = self._project.path

        def display(entries):
            options = {"Текущее исполнение": None}
            for entry in entries:
                details = " — ".join(text for text in (entry.marking, entry.name) if text)
                options[f"{entry.index + 1}. {details}"] = entry.index
            chosen = OpenSourceDialog(self, tuple(options), title="Выберите исполнение сборки").result
            if chosen is not None:
                self._project.embodiment = options[chosen]
                self._start_scan()
            else:
                self._status.configure(text="Исполнение не изменено.")

        self._run_job("Чтение исполнений", lambda: self._ops.embodiments(source), display)

    def _toggle_recent(self):
        self._set_recent_visibility(not self._settings.options.get("show_recent", True))

    def _set_recent_visibility(self, visible):
        if visible:
            self._recent.grid(row=2, column=0, sticky="ns", padx=(24, 0))
        else:
            self._recent.grid_remove()
        self._settings.options["show_recent"] = visible
        self._save_settings()

    def _fill_recent(self):
        for widget in self._recent.winfo_children():
            widget.destroy()
        for filename in self._settings.recent_assemblies:
            path = Path(filename)
            ctk.CTkButton(
                self._recent, text=path.name, anchor="w", command=lambda file=path: self._choose_source(file)
            ).pack(fill="x", pady=(0, 4))

    def _save_settings(self):
        try:
            self._settings_store.save(self._settings)
        except (OSError, ValueError, TypeError) as error:
            messagebox.showwarning("Настройки", str(error), parent=self)

    def _is_excel(self) -> bool:
        return self._project.path is not None and self._project.path.suffix.casefold() == ".xlsx"

    def _is_kompas(self) -> bool:
        return self._project.path is not None and self._project.path.suffix.casefold() == ".a3d"

    def _set_path(self, path: Path):
        self._project.path = path
        self._file.configure(state="normal")
        self._file.delete(0, "end")
        self._file.insert(0, str(path))
        self._file.configure(state="readonly")

    def _clear_table(self):
        if self._reports_window is not None and self._reports_window.winfo_exists():
            self._reports_window.destroy()
        self._reports_window = None
        self._project.set_scan(None)
        self._selection_changed()
        self._rename_button.configure(state="disabled")
        self._properties_button.configure(state="disabled")
        self._check_button.configure(state="normal" if self._is_kompas() else "disabled")
        self._tree.reset(self._is_excel())

    def _stop_scan(self):
        if self._stop_event is not None:
            self._stop_event.set()
            self._stop_button.grid_remove()
            self._status.configure(text="Останавливаю сканирование…")

    def _start_scan(self, *, refresh_sources: bool = False):
        if self._project.path is None or self._background_active:
            return
        path = self._project.path
        self._stop_event = Event()
        self._stop_button.configure(state="normal")
        self._stop_button.grid()
        self._refresh_tree(None)
        read = partial(self._project.read, path, refresh_sources=refresh_sources,
                       embodiment=self._project.embodiment)
        self._run_job(f"Сканирование «{path.name}»", partial(scan_until_stopped, self._stop_event, read),
                      self._refresh_tree, show_progress=True)

    def _refresh_tree(self, result: AssemblyScan | None, *, restored=False):
        self._clear_table()
        if result is None:
            return
        if self._is_kompas():
            result, _ = self._project.with_units(result)
        self._project.set_scan(result)
        if self._project.path is not None:
            if restored:
                self._settings.remember_assembly(self._project.path)
            else:
                self._settings.remember_tree(self._project.path, result, self._project.embodiment)
            self._save_settings()
            self._fill_recent()
        if self._is_kompas():
            self._rename_button.configure(state="normal")
            self._properties_button.configure(state="normal")
        if not result.rows and not result.attached_documents and not result.missing_children:
            self._status.configure(text="\n".join(("В сборке нет компонентов для отображения.", *result.warnings)))
            return

        summary = self._tree.render(self._project.path, result)
        self._status.configure(text="\n".join((summary, *result.warnings)))
