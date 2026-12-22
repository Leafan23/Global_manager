from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk
import customtkinter as ctk
from integrations.excel.specification import LengthReport
from services.write_scope import ProjectWriteScope
from services.materials import MaterialsReport
from services.specification import DetailsReport, PurchaseReport, SpecificationRow
from ui.opening import _open_files, bind_location


def _display(row):
    return row.name + (" *" if any(r.unsaved for r in row.sources) else "")


class ReportPage(ctk.CTkFrame):
    NUMBER_COLUMNS = {"quantity": float, "mass": float, "length_mm": float, "length_m": float,
                      "price": float, "cost": float}

    def __init__(self, parent, assembly: str, rows, total_quantity: int | float | None, *, totals=None, source=None):
        super().__init__(parent)
        self._assembly = assembly
        self._source = source
        self._totals = {"quantity": total_quantity} if totals is None else totals
        self._columns = tuple(column for column, _, _ in self.COLUMNS)
        self._file_paths: dict[str, tuple[str, ...]] = {}
        self.columnconfigure(0, weight=1)
        self.rowconfigure(1, weight=1)

        ctk.CTkLabel(self, text=assembly, anchor="w").grid(
            row=0, column=0, sticky="ew", padx=16, pady=(12, 8)
        )
        self._table = ttk.Treeview(
            self, columns=self._columns,
            show="headings", style="Specification.Treeview",
        )
        for column, heading, width in self.COLUMNS:
            numeric = column in self.NUMBER_COLUMNS
            self._table.heading(column, text=heading)
            self._table.column(
                column, width=width, minwidth=90 if numeric else 75,
                anchor="e" if numeric else "w", stretch=not numeric,
            )
        self._table.grid(row=1, column=0, sticky="nsew", padx=(16, 0))
        scroll = ttk.Scrollbar(self, orient="vertical", command=self._table.yview)
        scroll.grid(row=1, column=1, sticky="ns", padx=(0, 16))
        self._table.configure(yscrollcommand=scroll.set)
        self._table.bind("<Double-1>", self._open_row)

        for values, paths in rows:
            item = self._table.insert("", "end", values=values)
            self._file_paths[item] = paths

        bind_location(self._table, lambda item: self._file_paths.get(item) or (self._source,),
                      self._context)
        self._data = []
        self._notes = {}
        summary = self.summary(len(rows), total_quantity)
        footer = ctk.CTkFrame(self, fg_color="transparent")
        self._footer = footer
        footer.grid(row=2, column=0, columnspan=2, sticky="ew", padx=16, pady=(8, 12))
        self._summary = ctk.CTkLabel(footer, text=summary, anchor="w", wraplength=320)
        self._summary.pack(side="left", fill="x", expand=True)
        ctk.CTkButton(footer, text="Экспорт в Excel", command=self._export_excel).pack(side="right")
        if "note" in self._columns:
            ctk.CTkButton(footer, text="Примечание для экспорта", command=self._edit_note).pack(
                side="right", padx=(0, 8)
            )

    def _context(self, menu, item):
        if hasattr(self, "_assign_selected"):
            menu.add_command(label="Назначить материал…", command=self._assign_selected)
        if hasattr(self, "_edit_selected"):
            menu.add_command(label="Свойства файла", command=self._edit_selected)

    def summary(self, count, quantity):
        text = f"Позиций: {count}" if count else self.EMPTY_MESSAGE
        if count and quantity is not None:
            text += f"  ·  Общее количество: {quantity}"
        return text

    def selected_sources(self, all_items=False):
        items = self._table.get_children() if all_items else self._table.selection()
        return [r for key in items for r in self._data[self._table.index(key)].sources]

    def enable_material(self, rows, assign, on_selection, on_refresh):
        self._data = rows
        self._assign_selected = lambda: assign(self.selected_sources(), self)
        buttons = ctk.CTkFrame(self, fg_color="transparent")
        buttons.grid(row=0, column=0, sticky="e", padx=12, pady=6)
        ctk.CTkButton(buttons, text="Назначить материал…", command=self._assign_selected).pack(side="right")
        if on_selection:
            self._table.bind("<ButtonRelease-1>", lambda _: on_selection(self), add="+")
            self._table.bind("<KeyRelease>", lambda _: on_selection(self), add="+")
        if on_refresh:
            from tkinter import Menu
            menu = Menu(self, tearoff=False)
            for label, all_items in (("Выбранные позиции", False), ("Вся ведомость", True)):
                menu.add_command(label=label, command=lambda all_rows=all_items:
                                 on_refresh(self.selected_sources(all_rows), self.winfo_toplevel()))
            refresh = ctk.CTkButton(buttons, text="Обновить свойства ▾",
                                    command=lambda: menu.tk_popup(refresh.winfo_rootx(),
                                                                  refresh.winfo_rooty()+refresh.winfo_height()))
            refresh.pack(side="right", padx=8)

    def sync(self, report, replacements):
        selected, notes = set(), {}
        selection = set(self._table.selection())
        for key, old in zip(self._file_paths, self._data):
            ids = {id(replacements.get(id(r), r)) for r in old.sources}
            if key in selection:
                selected.update(ids)
            if key in self._notes:
                notes.update(dict.fromkeys(ids, self._notes[key]))
        self._report = report
        self._data = report.rows
        rows = self.values(report)
        self._summary.configure(text=self.summary(len(rows), None))
        keys = list(self._file_paths)
        self._notes.clear()
        keep = []
        for n, ((values, paths), data) in enumerate(zip(rows, report.rows)):
            key = keys[n] if n < len(keys) else self._table.insert("", "end")
            ids = [id(r) for r in data.sources]
            if selected.intersection(ids):
                keep.append(key)
            note = next((notes[i] for i in ids if i in notes), None)
            if note is not None:
                self._notes[key] = note
                values = (*values[:-1], note)
            self._file_paths[key] = paths
            if tuple(map(str, self._table.item(key, "values"))) != tuple(map(str, values)):
                self._table.item(key, values=values)
        for key in keys[len(rows):]:
            self._table.delete(key)
            del self._file_paths[key]
        if set(keep) != selection:
            self._table.selection_set(keep)


    def enable_edit(self, rows, edit):
        def selected():
            item = next(iter(self._table.selection()), "")
            if not item:
                messagebox.showinfo("Свойства файла", "Выберите позицию ведомости.", parent=self)
                return
            edit(self._data[self._table.index(item)].sources)

        self._data = rows
        self._edit_selected = selected
        ctk.CTkButton(self._footer, text="Свойства файла", command=selected).pack(side="right", padx=(0, 8))

    def _open_row(self, event):
        item = self._table.identify_row(event.y)
        if item and self._file_paths.get(item):
            _open_files(self, self._file_paths[item][:1], self._source)

    def _edit_note(self):
        item = next(iter(self._table.selection()), "")
        if not item:
            return
        note = simpledialog.askstring(
            "Примечание", self._table.set(item, "name"), parent=self,
            initialvalue=self._table.set(item, "note"),
        )
        if note is not None:
            self._notes[item] = note
            self._table.set(item, "note", note)

    def _export_excel(self):
        try:
            from openpyxl import Workbook
            from openpyxl.styles import Font
            from openpyxl.utils import get_column_letter
            from openpyxl.utils.exceptions import IllegalCharacterError
        except ImportError:
            messagebox.showerror(
                "Экспорт в Excel", "Установите зависимости командой python -m pip install -r requirements.txt.",
                parent=self,
            )
            return

        filename = filedialog.asksaveasfilename(
            parent=self, title=self.REPORT_TITLE,
            initialdir=str(ProjectWriteScope.from_assembly(self._source).root) if self._source else None,
            initialfile=f"{Path(self._assembly).stem} — {self.SHEET_TITLE.lower()}.xlsx",
            defaultextension=".xlsx", filetypes=[("Книга Excel", "*.xlsx")],
        )
        if not filename:
            return
        if self._source is not None and Path(filename).resolve() == self._source.resolve():
            messagebox.showerror("Экспорт в Excel", "Выберите имя, отличное от исходной книги.", parent=self)
            return

        workbook = Workbook()
        try:
            if getattr(self, "_gost", None) and self._gost.get():
                from integrations.excel.purchase import build_purchase
                entries = []
                for item, row in zip(self._file_paths, self._report.rows):
                    owners = self._report.gost.get(row.key)
                    if owners:
                        entries.append((row.name, row.marking, self._table.set(item, "note"), owners,
                                        row.product_code, row.supply_document, row.supplier))
                build_purchase(workbook, entries, self._marking)
            else:
                self._build_list(workbook, Font, get_column_letter)
            workbook.save(ProjectWriteScope.from_assembly(self._source).require(filename))
        except (OSError, ValueError, IllegalCharacterError) as error:
            messagebox.showerror("Ошибка экспорта", str(error), parent=self)
            return
        finally:
            workbook.close()
        messagebox.showinfo("Экспорт в Excel", f"Ведомость сохранена:\n{filename}", parent=self)

    def _build_list(self, workbook, Font, get_column_letter):
        sheet = workbook.active
        sheet.title = self.SHEET_TITLE
        sheet.append([heading for _, heading, _ in self.COLUMNS])
        for cell in sheet[1]:
            cell.font = Font(bold=True)
        for index, item in enumerate(self._file_paths, start=2):
            values = list(self._table.item(item, "values"))
            if getattr(self, "_data", None) and "name" in self._columns:
                values[self._columns.index("name")] = self._data[index - 2].name
            for position, (column, value) in enumerate(zip(self._columns, values), start=1):
                if not value and value != 0:
                    continue
                if column in self.NUMBER_COLUMNS:
                    sheet.cell(index, position, self.NUMBER_COLUMNS[column](value))
                else:
                    sheet.cell(index, position, str(value)).data_type = "s"
        sheet.auto_filter.ref = sheet.dimensions
        total_row = sheet.max_row + 1
        if self._totals:
            sheet.cell(total_row, 1, "Итого")
        for column, value in self._totals.items():
            if value is not None:
                sheet.cell(total_row, self._columns.index(column) + 1, value)
        sheet.freeze_panes = "A2"
        for position, (_, _, width) in enumerate(self.COLUMNS, start=1):
            sheet.column_dimensions[get_column_letter(position)].width = max(15, width // 7)


class PurchaseReportPage(ReportPage):
    REPORT_TITLE = "Ведомость покупных изделий"
    SHEET_TITLE = "Ведомость покупных"
    EMPTY_MESSAGE = "В сборке нет позиций из разделов «Прочие изделия» и «Стандартные изделия»."
    COLUMNS = (("name", "Наименование", 220), ("quantity", "Количество", 105),
               ("mass", "Масса ед., кг", 110), ("usage", "Применяемость", 180),
               ("product_code", "Код продукции", 130),
               ("supply_document", "Обозначение документа на поставку", 265),
               ("supplier", "Поставщик", 165), ("note", "Примечание", 165))

    def __init__(self, parent, assembly: str, report: PurchaseReport, *, source=None, marking=""):
        self._report = report
        super().__init__(parent, assembly, self.values(report), None, totals={}, source=source)
        self._marking = marking
        self._gost = ctk.BooleanVar(master=self, value=False)
        ctk.CTkCheckBox(self, text="Столбцы по ГОСТ Р 2.106–2019 (без стандартных изделий)",
                        variable=self._gost).grid(row=3, column=0, columnspan=2, sticky="w", padx=16, pady=(0, 10))


    @staticmethod
    def values(report):
        rows = []
        for row in report.rows:
            mass = row.sources[0].mass_kg
            usage = ", ".join(code or Path(path).stem for (code, path), count in row.owners)
            rows.append(((_display(row), row.quantity, mass if mass is not None else "", usage,
                          row.product_code, row.supply_document, row.supplier, row.note), row.file_paths))
        return rows

    def _context(self, menu, item):
        from tkinter import Menu
        super()._context(menu, item)
        owners = Menu(menu, tearoff=False)
        for (code, path), count in self._report.rows[self._table.index(item)].owners:
            owners.add_command(label=f"{code or Path(path).stem} — {count} шт.",
                               command=lambda p=path: _open_files(self, (p,), self._source),
                               state="normal" if path else "disabled")
        menu.add_cascade(label="Применяемость", menu=owners)


class DetailsReportPage(ReportPage):
    REPORT_TITLE = "Детали и производство"
    SHEET_TITLE = REPORT_TITLE
    EMPTY_MESSAGE = "В сборке нет позиций из раздела «Детали»."
    COLUMNS = (("marking", "Обозначение", 150), ("name", "Наименование", 220),
               ("quantity", "Количество", 105), ("material", "Материал", 210),
               ("mass", "Масса, кг", 105), ("method", "Способ изготовления", 175),
               ("note", "Примечание", 165))

    def __init__(self, parent, assembly: str, report: DetailsReport, *, source=None):
        self._report = report
        super().__init__(parent, assembly, self.values(report), None, totals={}, source=source)

    def summary(self, count, quantity):
        report = self._report
        self._totals = {"mass": float(report.total_mass)}
        text = f"Позиций: {count} · Общая масса: {report.total_mass:.3f} кг"
        if report.missing_mass:
            text += f" · Без массы: {report.missing_mass}"
        return text

    def _build_list(self, workbook, Font, get_column_letter):
        super()._build_list(workbook, Font, get_column_letter)
        sheet = workbook.active
        label = "Общая масса, кг"
        if self._report.missing_mass:
            label += f" (без данных: {self._report.missing_mass})"
        sheet.cell(sheet.max_row, 1, label)

    @staticmethod
    def values(report):
        return [((row.marking, _display(row), row.quantity, row.material,
                  row.mass_kg if row.mass_kg is not None else "", row.manufacturing_method, row.note), row.file_paths)
                for row in report.rows]


class MaterialsReportPage(ReportPage):
    REPORT_TITLE = SHEET_TITLE = "Ведомость материалов"
    EMPTY_MESSAGE = "В сборке нет позиций из раздела «Материалы»."
    COLUMNS = (("marking", "Обозначение", 155), ("name", "Наименование", 235),
               ("material", "Материал", 200), ("quantity", "Количество", 115),
               ("unit", "Ед. изм.", 105), ("note", "Примечание", 230))

    def __init__(self, parent, source: Path, report: MaterialsReport):
        super().__init__(parent, source.name, self.values(report), None, totals={}, source=source)

    @staticmethod
    def values(report):
        return [((row.marking, _display(row), row.material,
                  format(row.quantity.normalize(), "f") if row.quantity is not None else "",
                  row.unit, row.note), row.file_paths) for row in report.rows]


class LengthReportPage(ReportPage):
    REPORT_TITLE = SHEET_TITLE = "Ведомость длин"
    EMPTY_MESSAGE = "В исходном листе нет позиций с длиной."
    COLUMNS = (
        ("material", "Тип материала / профиля", 280), ("quantity", "Всего отрезков, шт.", 140),
        ("length_mm", "Общая длина, мм", 132), ("length_m", "Общая длина, м", 132),
        ("price", "Цена за метр, ₽", 119), ("cost", "Общая стоимость, ₽", 135),
    )

    def __init__(self, parent, source: Path, report: LengthReport):
        rows = [
            ((row.material, row.quantity, row.length_mm, row.length_m,
              row.price_per_metre if row.price_per_metre is not None else "",
              round(row.cost, 2) if row.cost is not None else ""), row.file_paths)
            for row in report.rows
        ]
        totals = {
            "quantity": report.total_quantity, "length_mm": report.total_length_mm,
            "length_m": report.total_length_mm / 1000,
            "cost": round(report.total_cost, 2) if report.total_cost is not None else None,
        }
        super().__init__(
            parent, source.name, rows, report.total_quantity, totals=totals, source=source
        )
        self._table.insert("", "end", values=(
            "Итого", report.total_quantity, report.total_length_mm, report.total_length_mm / 1000,
            "", totals["cost"] if totals["cost"] is not None else "",
        ), tags=("total",))
        self._table.tag_configure("total", background="#34475c" if ctk.get_appearance_mode() == "Dark" else "#e5edf6")


class DocumentList(ReportPage):
    REPORT_TITLE = SHEET_TITLE = "Документы"
    EMPTY_MESSAGE = "Нет прикреплённых документов."

    def __init__(self, parent, source, documents):
        from collections import Counter
        totals = Counter()
        for doc in documents:
            totals.update(doc.counts)
        formats = sorted(totals)
        self.COLUMNS = (("marking", "Обозначение", 160), ("name", "Наименование", 190),
                        ("kind", "Тип", 124), *((fmt, fmt, max(90, 10 * len(fmt))) for fmt in formats),
                        ("sheets", "Листов", 94), ("path", "Путь", 305), ("error", "Замечание", 230))
        self.NUMBER_COLUMNS = dict.fromkeys([*formats, "sheets"], int)
        rows = [((doc.marking, doc.name or doc.path.name, doc.kind,
                  *(doc.counts.get(fmt, "") for fmt in formats), sum(doc.counts.values()) or "",
                  str(doc.path), doc.error), (str(doc.path),)) for doc in documents]
        super().__init__(parent, source.name, rows, None,
                         totals={**totals, "sheets": sum(totals.values())}, source=source)
        summary = f"Документов: {len(rows)} · Листов: {sum(totals.values())}"
        missing = sum(not doc.counts for doc in documents)
        if missing:
            summary += f" · Без данных: {missing}"
        self._summary.configure(text=summary + "\n" + "   ".join(f"{k} — {totals[k]}" for k in formats),
                                wraplength=620)
        self._footer.grid(row=3)
        scroll = ttk.Scrollbar(self, orient="horizontal", command=self._table.xview)
        scroll.grid(row=2, column=0, sticky="ew", padx=(16, 0))
        self._table.configure(xscrollcommand=scroll.set)
        self._table.tag_configure("error", background="#ffd6d6", foreground="#521818")
        for key, doc in zip(self._file_paths, documents):
            if doc.error:
                self._table.item(key, tags=("error",))


class DocumentsPage(ctk.CTkFrame):
    def __init__(self, parent, source, scan):
        super().__init__(parent)
        self.source, self.scan = source, scan
        self.cache, self.documents = {}, []
        self.table = None
        self.busy = False
        bar = ctk.CTkFrame(self, fg_color="transparent")
        bar.pack(fill="x", padx=12, pady=6)
        self.mode = ctk.CTkSegmentedButton(bar, values=["Все документы", "Чертежи", "Спецификации"],
                                            command=self.display)
        self.mode.set("Все документы")
        self.mode.pack(side="left")
        self.reload = ctk.CTkButton(bar, text="Обновить свойства", command=lambda: self.load(True))
        self.reload.pack(side="right")
        self.status = ctk.CTkLabel(bar, text="")
        self.status.pack(side="right", padx=8)

    def load(self, force=False):
        from services.documents import attached_paths, read_documents
        if self.busy:
            return
        app = self.winfo_toplevel().master
        if app._background_active or app._choose.cget("state") == "disabled":
            self.status.configure(text="Ожидание завершения операции…")
            self.after(350, lambda: self.load(force))
            return
        self.busy = True
        self.reload.configure(state="disabled")
        self.status.configure(text="Чтение листов…")
        def done(result):
            if not self.winfo_exists():
                return
            self.busy = False
            self.reload.configure(state="normal")
            if isinstance(result, Exception):
                self.status.configure(text=str(result))
                return
            self.status.configure(text="")
            self.documents, self.cache = result
            self.display()
        source, scan, cache = self.source, self.scan, self.cache
        def loaded(result):
            done(result)
            app._status.configure(text=f"Прочитано документов — {len(result[0])}")
        app._run_job("Чтение листов", lambda: read_documents(attached_paths(source, scan), cache, force),
                     loaded, on_error=lambda: done(ValueError("Не удалось прочитать листы")),
                     show_progress=True)

    def display(self, *_):
        if self.table:
            self.table.destroy()
        kind = {"Чертежи": "Чертёж", "Спецификации": "Спецификация"}.get(self.mode.get())
        self.table = DocumentList(self, self.source, [d for d in self.documents if not kind or d.kind == kind])
        self.table.pack(fill="both", expand=True)


class ReportsWindow(ctk.CTkToplevel):
    def __init__(self, parent, source: Path, rows: list[SpecificationRow], *, marking="", edit=None, assign=None,
                 scan=None, on_selection=None, on_refresh=None):
        super().__init__(parent)
        self.title("Ведомости")
        self.geometry("1140x540")
        self.minsize(850, 360)
        self.transient(parent)
        self._source = source
        self._edit = edit
        self._assign = assign
        self._scan = scan
        self._on_selection = on_selection
        self._on_refresh = on_refresh
        self._tabs = None
        self.refresh(rows, marking)

    def refresh(self, rows, marking):
        active = self._tabs.get() if self._tabs else "Покупные"
        gost = self._purchase._gost.get() if self._tabs else False
        if self._tabs:
            self._tabs.destroy()
        tabs = self._tabs = ctk.CTkTabview(self, command=self._changed_tab)
        tabs.pack(fill="both", expand=True, padx=12, pady=12)
        source = self._source
        model_path = "" if source.suffix.casefold() == ".xlsx" else str(source)
        purchase = PurchaseReport(rows, model_path, marking)
        details = DetailsReport(rows, model_path)
        materials = MaterialsReport(rows, model_path)
        self._purchase = PurchaseReportPage(tabs.add("Покупные"), source.name, purchase,
                                            source=source, marking=marking)
        self._purchase._gost.set(gost)
        pages = (
            (self._purchase, purchase),
            (DetailsReportPage(tabs.add("Детали и производство"), source.name, details, source=source), details),
            (MaterialsReportPage(tabs.add("Материалы"), source, materials), materials),
        )
        self.pages = [page for page, _ in pages]
        for page, data in pages:
            page.pack(fill="both", expand=True)
            if self._edit:
                page.enable_edit(data.rows, self._edit_sources)
            if self._assign:
                page.enable_material(data.rows, self._assign, self._on_selection, self._on_refresh)
        LengthReportPage(tabs.add("Длины"), source, LengthReport(rows)).pack(fill="both", expand=True)
        if self._scan and source.suffix.lower() == ".a3d":
            self.documents = DocumentsPage(tabs.add("Документы"), source, self._scan)
            self.documents.pack(fill="both", expand=True)
        tabs.set(active)

    def _changed_tab(self):
        if self._tabs.get() == "Документы":
            self.documents.load()

    def sync(self, scan, replacements):
        self._scan = scan
        path = str(self._source)
        self._purchase._marking = scan.marking
        for page, report in zip(self.pages, (PurchaseReport(scan.rows, path, scan.marking),
                                             DetailsReport(scan.rows, path), MaterialsReport(scan.rows, path))):
            page.sync(report, replacements)
        if hasattr(self, "documents"):
            self.documents.scan = scan

    def _edit_sources(self, rows):
        options = {(Path(r.file_path), r.execution, r.marking): r for r in rows
                   if r.file_path and not r.is_body and Path(r.file_path).suffix.lower() in {".m3d", ".a3d"}}
        if not options:
            messagebox.showinfo("Свойства файла", "У позиции нет отдельного файла модели.", parent=self)
            return
        if len(options) == 1:
            self._edit(next(iter(options.values())), self)
            return
        dialog = ctk.CTkToplevel(self)
        dialog.title("Выберите файл для изменения")
        dialog.transient(self)
        labels = [f"{path} · {code} · {index if index >= 0 else 'текущее'}" for path, index, code in options]
        choice = ctk.CTkComboBox(dialog, values=labels, width=660, state="readonly")
        choice.set(labels[0])
        choice.pack(padx=16, pady=16)

        def open_selected():
            row = list(options.values())[labels.index(choice.get())]
            dialog.destroy()
            self._edit(row, self)

        ctk.CTkButton(dialog, text="Открыть", command=open_selected).pack(pady=(0, 16))
        dialog.wait_visibility()
        dialog.grab_set()
