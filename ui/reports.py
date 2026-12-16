from pathlib import Path
from tkinter import filedialog, messagebox, simpledialog, ttk
import customtkinter as ctk
from integrations.excel.specification import LengthReport
from services.write_scope import ProjectWriteScope
from services.specification import DetailsReport, PurchaseReport, SpecificationRow
from ui.opening import _open_files


class ReportPage(ctk.CTkFrame):
    NUMBER_COLUMNS = {"quantity": float, "mass": float, "length_mm": float, "length_m": float,
                      "price": float, "cost": float}

    def __init__(self, parent, assembly: str, rows, total_quantity: int, *, totals=None, source=None):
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
        if "note" in self._columns:
            self._table.bind("<Double-1>", self._open_row)

        for values, paths in rows:
            item = self._table.insert("", "end", values=values)
            self._file_paths[item] = paths

        summary = (
            f"Позиций: {len(rows)}  ·  Общее количество: {total_quantity}"
            if rows else self.EMPTY_MESSAGE
        )
        footer = ctk.CTkFrame(self, fg_color="transparent")
        footer.grid(row=2, column=0, columnspan=2, sticky="ew", padx=16, pady=(8, 12))
        ctk.CTkLabel(footer, text=summary, anchor="w", wraplength=280).pack(
            side="left", fill="x", expand=True
        )
        ctk.CTkButton(footer, text="Экспорт в Excel", command=self._export_excel).pack(side="right")
        if "note" in self._columns:
            ctk.CTkButton(footer, text="Изменить примечание", command=self._edit_note).pack(
                side="right", padx=(0, 8)
            )

    def _open_row(self, event):
        item = self._table.identify_row(event.y)
        if item:
            _open_files(self, self._file_paths[item], self._source)

    def _edit_note(self):
        item = next(iter(self._table.selection()), "")
        if not item:
            return
        note = simpledialog.askstring(
            "Примечание", self._table.set(item, "name"), parent=self,
            initialvalue=self._table.set(item, "note"),
        )
        if note is not None:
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
                    owners = self._report.gost.get((row.marking, row.name, row.note))
                    if owners:
                        entries.append((row.name, row.marking, self._table.set(item, "note"), owners))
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
            values = self._table.item(item, "values")
            for position, (column, value) in enumerate(zip(self._columns, values), start=1):
                if not value and value != 0:
                    continue
                if column in self.NUMBER_COLUMNS:
                    sheet.cell(index, position, self.NUMBER_COLUMNS[column](value))
                else:
                    sheet.cell(index, position, str(value)).data_type = "s"
        sheet.auto_filter.ref = sheet.dimensions
        total_row = sheet.max_row + 1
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
    COLUMNS = (("name", "Наименование", 350), ("quantity", "Количество", 105),
               ("note", "Примечание", 250))

    def __init__(self, parent, assembly: str, report: PurchaseReport, *, source=None, marking=""):
        rows = [((row.name, row.quantity, row.note), row.file_paths) for row in report.rows]
        super().__init__(parent, assembly, rows, report.total_quantity, source=source)
        self._report = report
        self._marking = marking
        self._gost = ctk.BooleanVar(master=self, value=False)
        ctk.CTkCheckBox(self, text="Столбцы по ГОСТ Р 2.106–2019 (без стандартных изделий)",
                        variable=self._gost).grid(row=3, column=0, columnspan=2, sticky="w", padx=16, pady=(0, 10))


class DetailsReportPage(ReportPage):
    REPORT_TITLE = "Ведомость деталей"
    SHEET_TITLE = REPORT_TITLE
    EMPTY_MESSAGE = "В сборке нет позиций из раздела «Детали»."
    COLUMNS = (("marking", "Обозначение", 150), ("name", "Наименование", 220),
               ("quantity", "Количество", 105), ("material", "Материал", 210),
               ("mass", "Масса, кг", 105), ("note", "Примечание", 165))

    def __init__(self, parent, assembly: str, report: DetailsReport, *, source=None):
        rows = [((row.marking, row.name, row.quantity, row.material,
                  row.mass_kg if row.mass_kg is not None else "", row.note), row.file_paths)
                for row in report.rows]
        super().__init__(parent, assembly, rows, report.total_quantity, source=source)


class ProductionReportPage(ReportPage):
    REPORT_TITLE = SHEET_TITLE = "Ведомость производства"
    EMPTY_MESSAGE = "В исходных данных нет позиций для изготовления."
    COLUMNS = (
        ("marking", "Обозначение", 155), ("name", "Наименование", 260),
        ("quantity", "Количество", 100), ("material", "Материал", 170),
        ("method", "Способ изготовления", 170), ("note", "Примечание", 155),
    )

    def __init__(self, parent, source: Path, report: DetailsReport):
        rows = [((row.marking, row.name, row.quantity, row.material, row.manufacturing_method, row.note),
                 row.file_paths) for row in report.rows]
        super().__init__(parent, source.name, rows, report.total_quantity, source=source)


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
              round(row.cost, 2) if row.cost is not None else ""), ())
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


class ReportsWindow(ctk.CTkToplevel):
    def __init__(self, parent, source: Path, rows: list[SpecificationRow], *, marking=""):
        super().__init__(parent)
        self.title("Ведомости")
        self.geometry("1140x540")
        self.minsize(850, 360)
        self.transient(parent)
        tabs = ctk.CTkTabview(self)
        tabs.pack(fill="both", expand=True, padx=12, pady=12)
        model_path = "" if source.suffix.casefold() == ".xlsx" else str(source)
        input_path = source
        PurchaseReportPage(
            tabs.add("Покупные"), source.name, PurchaseReport(rows, model_path), source=input_path, marking=marking,
        ).pack(fill="both", expand=True)
        details = DetailsReport(rows, model_path)
        DetailsReportPage(
            tabs.add("Детали"), source.name, details, source=input_path
        ).pack(fill="both", expand=True)
        ProductionReportPage(tabs.add("Производство"), source, details).pack(fill="both", expand=True)
        LengthReportPage(
            tabs.add("Длины"), source, LengthReport(rows)
        ).pack(fill="both", expand=True)
