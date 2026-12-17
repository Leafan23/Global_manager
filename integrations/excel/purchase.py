"""Plain Excel table with the purchase statement columns from GOST R 2.106–2019."""
import re


HEADERS = (
    "№ строки", "Наименование", "Код продукции", "Обозначение документа на поставку",
    "Поставщик", "Куда входит (обозначение)", "Количество на изделие",
    "Количество в комплекты", "Количество на регулировку", "Количество всего", "Примечание",
)


def build_purchase(book, entries, marking=""):
    sheet = book.active
    sheet.title = "Ведомость покупных"
    sheet.append(HEADERS)

    def sort_key(entry):
        return [int(s) if s.isdigit() else s for s in re.split(r"(\d+)", entry[0].casefold())]

    for name, code, note, owners, *supply in sorted(entries, key=sort_key):
        label = name if code.casefold() in name.casefold() else f"{name} {code}".strip()
        for (owner, kit), quantity in sorted(owners.items()):
            row = sheet.max_row + 1
            sheet.cell(row, 1, row - 1)
            for column, value in ((2, label), *enumerate(supply, 3), (6, owner), (11, note)):
                if value:
                    cell = sheet.cell(row, column, str(value))
                    cell.data_type = "s"
            sheet.cell(row, 8 if kit else 7, quantity)
            sheet.cell(row, 10, f"=SUM(G{row}:I{row})")
    for letter, width in zip("ABCDEFGHIJK", (12, 48, 22, 38, 25, 30, 26, 28, 30, 24, 38)):
        sheet.column_dimensions[letter].width = width
