from core.cancellation import checkpoint
import re
from collections import defaultdict
from dataclasses import dataclass, replace
from math import isfinite
from pathlib import Path

from core.models import AssemblyScan, SpecificationRow, SUPPLY_FIELDS
from core.materials import parse_amount
from services.specification import _occurrences


class ExcelSpecification:
    def read(self, path: Path) -> AssemblyScan:
        from openpyxl import load_workbook

        workbook = load_workbook(path, read_only=True, data_only=True)
        try:
            sheet = workbook["Лист1"] if "Лист1" in workbook.sheetnames else workbook.worksheets[0]
            documents = self._read_documents(workbook["Документы"].values, path.parent) if "Документы" in workbook.sheetnames else {}
            return self.read_rows(sheet.values, directory=path.parent, documents=documents)
        finally:
            workbook.close()

    def read_rows(self, values, *, directory: Path | None = None, documents=None) -> AssemblyScan:
        documents = documents or {}
        rows = iter(values)
        headers = {_text(value).casefold(): index for index, value in enumerate(next(rows, ()))}
        required = ("позиция", "к-во")
        if any(header not in headers for header in required):
            raise ValueError("В исходном листе нужны столбцы «ПОЗИЦИЯ» и «К-ВО».")

        def cell(row, header):
            index = headers.get(header)
            return row[index] if index is not None and index < len(row) else None

        positions = {}
        for line, row in enumerate(rows, start=2):
            checkpoint()
            if not any(_text(value) for value in row):
                continue
            position = _text(cell(row, "позиция"))
            if not re.fullmatch(r"[0-9]+(?:\.[0-9]+)*", position) or position in positions:
                raise ValueError(f"Строка {line}: недопустимая или повторная позиция «{position}».")
            section = _text(cell(row, "раздел")) or _text(cell(row, "раздел спецификации"))
            unit = ""
            if section.casefold() == "материалы":
                unit = next((_text(cell(row, key)) for key in ("ед. изм.", "ед. изм", "ед.изм.", "единица измерения")
                             if _text(cell(row, key))), "")
                quantity, unit = parse_amount(cell(row, "к-во"), unit)
                if quantity is None or quantity <= 0:
                    raise ValueError(f"Строка {line}: проверьте количество и единицу измерения материала.")
            else:
                quantity = _number(cell(row, "к-во"), line, "К-ВО")
                if quantity is None or quantity < 1 or not quantity.is_integer():
                    raise ValueError(f"Строка {line}: «К-ВО» должно быть положительным целым числом.")
                quantity = int(quantity)
            material = _text(cell(row, "material")) or _text(cell(row, "материал"))
            length = _number(cell(row, "длина"), line, "ДЛИНА")
            name = _text(cell(row, "наименование")) or _text(cell(row, "имя файла"))
            filename = str(cell(row, "путь к файлу") or "").strip()
            file_path = str(directory / filename) if directory is not None and filename else filename
            positions[position] = SpecificationRow(
                marking=_text(cell(row, "обозначение")), name=name, quantity=quantity, unit=unit,
                detail=section.casefold() != "сборочные единицы", section=section,
                **{key: _text(cell(row, label.casefold())) for key, label in SUPPLY_FIELDS.items()},
                material=material, note=_text(cell(row, "примечание")),
                mass_kg=_number(cell(row, "масса единицы, кг"), line, "Масса единицы, кг"),
                position=position, length_mm=length, is_body=length is not None and not name,
                manufacturing_method=_text(cell(row, "метод изготовления")),
                unit_price=_number(cell(row, "цена"), line, "Цена"),
                price_per_metre=_number(cell(row, "цена за метр"), line, "Цена за метр"),
                file_path=file_path, attached_documents=documents.get(position, ()),
            )

        children = defaultdict(list)
        for position in positions:
            checkpoint()
            parent = position.rpartition(".")[0]
            if parent and parent not in positions:
                raise ValueError(f"У позиции «{position}» отсутствует родитель «{parent}».")
            children[parent].append(position)
        if unknown := set(documents) - positions.keys():
            raise ValueError(f"В листе «Документы» указана неизвестная позиция «{sorted(unknown)[0]}».")

        def build(position):
            return replace(positions[position], children=tuple(build(key) for key in children[position]))

        return AssemblyScan([build(key) for key in children[""]], ())

    @staticmethod
    def _read_documents(values, directory: Path):
        rows = iter(values)
        headers = [_text(value).casefold() for value in next(rows, ())]
        if not {"позиция", "путь к файлу"} <= set(headers):
            raise ValueError("В листе «Документы» нужны столбцы «Позиция» и «Путь к файлу».")
        position_index = headers.index("позиция")
        path_index = headers.index("путь к файлу")
        documents = defaultdict(list)
        for line, row in enumerate(rows, start=2):
            checkpoint()
            position, filename = _text(row[position_index]), str(row[path_index] or "").strip()
            if position and filename:
                documents[position].append(str(directory / filename))
            elif position or filename:
                raise ValueError(f"Лист «Документы», строка {line}: заполните позицию и путь к файлу.")
        return {position: tuple(dict.fromkeys(paths)) for position, paths in documents.items()}


def _text(value) -> str:
    return " ".join(str(value).split()) if value is not None else ""


def _number(value, line: int, column: str) -> float | None:
    if not _text(value):
        return None
    try:
        number = float(_text(value).replace(",", "."))
        if isfinite(number) and number >= 0:
            return number
    except ValueError:
        pass
    raise ValueError(f"Строка {line}: «{column}» должно содержать неотрицательное число.")


@dataclass(frozen=True)
class LengthReportRow:
    material: str
    quantity: int
    length_mm: float
    price_per_metre: float | None
    file_paths: tuple[str, ...] = ()

    @property
    def length_m(self) -> float:
        return self.length_mm / 1000

    @property
    def cost(self) -> float | None:
        return self.length_m * self.price_per_metre if self.price_per_metre is not None else None


class LengthReport:
    def __init__(self, rows: list[SpecificationRow]):
        groups = defaultdict(list)
        paths = defaultdict(set)
        for row, quantity, path in _occurrences(rows, ""):
            if row.length_mm is not None:
                if path:
                    paths[row.material].add(path)
                groups[row.material].append((quantity, row.length_mm, row.price_per_metre))

        self.rows = []
        for material, cuts in sorted(groups.items(), key=lambda item: item[0].casefold()):
            prices = {price for _, _, price in cuts}
            price = next(iter(prices)) if len(prices) == 1 else None
            self.rows.append(LengthReportRow(
                material, sum(quantity for quantity, _, _ in cuts),
                sum(quantity * length for quantity, length, _ in cuts), price, tuple(sorted(paths[material])),
            ))
        self.total_quantity = sum(row.quantity for row in self.rows)
        self.total_length_mm = sum(row.length_mm for row in self.rows)
        self.total_cost = (
            sum(row.cost for row in self.rows)
            if self.rows and all(row.cost is not None for row in self.rows) else None
        )
