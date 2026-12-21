from __future__ import annotations

import codecs
import os
import re
from dataclasses import dataclass, field
from decimal import Decimal
from pathlib import Path
from tempfile import NamedTemporaryFile


def validate_text(text):
    if not text.strip() or any(c in text for c in "{}=|\r\n\0"):
        raise ValueError("Введите текст без скобок { }, знаков =, | и переносов строки.")
    return text.strip()


@dataclass(frozen=True)
class Assortment:
    kind: str
    upper: str
    lower: str
    space: str = " "

    @classmethod
    def parse(cls, text):
        match = re.fullmatch(r"([^$;]+?)(\s*)\$d([^;$]+);([^;$]+)\$", text)
        if match:
            kind, space, upper, lower = match.groups()
            return cls(kind, upper, lower, space)
        return None

    def format(self):
        parts = [validate_text(s) for s in (self.kind, self.upper, self.lower)]
        if any("$" in s or ";" in s for s in parts):
            raise ValueError("Символы $ и ; зарезервированы для записи дроби.")
        return f"{parts[0]}{self.space}$d{parts[1]};{parts[2]}$"


@dataclass(frozen=True)
class Material:
    name: str
    density: Decimal
    style: int = 0
    library: str = ""

    @property
    def assortment(self):
        return Assortment.parse(self.name)

    @classmethod
    def create(cls, name, density, style, library=""):
        value = density.strip().replace(",", ".")
        if not re.fullmatch(r"\d+(?:\.\d+)?", value) or Decimal(value) <= 0:
            raise ValueError("Плотность должна быть положительным числом в г/см³.")
        if not style.strip().isdecimal() or int(style) > 2147483647:
            raise ValueError("Введите целый неотрицательный номер штриховки.")
        if library.strip():
            validate_text(library)
        return cls(validate_text(name), Decimal(value), int(style), library.strip())

    def line(self):
        hatch = f"{self.library} | " if self.library else ""
        return f"{self.name} = {self.density:f} | {hatch}{self.style}"

    @classmethod
    def parse(cls, text):
        name, sep, values = text.rpartition("=")
        fields = values.split("|")
        if not sep or len(fields) not in (2, 3):
            raise ValueError("Неизвестный формат материала.")
        return cls.create(name, fields[0], fields[-1], fields[1] if len(fields) == 3 else "")


@dataclass(eq=False)
class Node:
    title: str
    material: Material | None = None
    children: list[Node] = field(default_factory=list)
    original: str = ""
    closing: str = ""
    opaque: bool = False

    @property
    def group(self):
        return not self.opaque and self.material is None

    def walk(self):
        for child in self.children:
            yield child
            yield from child.walk()

    def shift(self, child, direction):
        if direction not in (-1, 1) or child.opaque:
            return False
        start = self.children.index(child)
        end = start + direction
        while 0 <= end < len(self.children):
            if not self.children[end].opaque:
                self.children[start], self.children[end] = self.children[end], child
                return True
            end += direction
        return False


class Library:
    def __init__(self):
        self.root = Node("")
        self.path = None
        self.original = codecs.BOM_UTF16_LE
        self.encoding = "utf-16-le"
        self.bom = codecs.BOM_UTF16_LE
        self.newline = "\r\n"

    @classmethod
    def load(cls, path):
        path = Path(path).resolve()
        result = cls.decode(path.read_bytes())
        result.path = path
        return result

    @classmethod
    def decode(cls, data):
        result = cls()
        result.original = data
        for bom, encoding in ((codecs.BOM_UTF16_LE, "utf-16-le"), (codecs.BOM_UTF16_BE, "utf-16-be"),
                              (codecs.BOM_UTF8, "utf-8")):
            if data.startswith(bom):
                result.encoding, result.bom = encoding, bom
                text = data[len(bom):].decode(encoding)
                break
        else:
            result.bom = b""
            try:
                text = data.decode("utf-8")
                result.encoding = "utf-8"
            except UnicodeDecodeError:
                text = data.decode("cp1251")
                result.encoding = "cp1251"
        if "\0" in text:
            raise ValueError("Неизвестная кодировка библиотеки.")
        result.newline = "\r\n" if "\r\n" in text else "\n"
        stack = [result.root]
        for number, line in enumerate(text.splitlines(keepends=True), 1):
            value = line.strip()
            if value.startswith("{"):
                node = Node(validate_text(value[1:]), original=line)
                stack[-1].children.append(node)
                stack.append(node)
            elif value == "}":
                if len(stack) < 2:
                    raise ValueError(f"Лишняя закрывающая скобка в строке {number}.")
                stack.pop().closing = line
            else:
                try:
                    material = Material.parse(value)
                    node = Node(material.name, material, original=line)
                except ValueError:
                    # Preserve comments, whitespace and unsupported entries verbatim.
                    node = Node(value, original=line, opaque=True)
                stack[-1].children.append(node)
        if len(stack) != 1:
            raise ValueError(f"Не закрыт раздел «{stack[-1].title}».")
        return result

    def _text(self):
        lines = []

        def emit(line):
            if lines and not lines[-1].endswith(("\r", "\n")):
                lines.append(self.newline)
            lines.append(line)

        def visit(parent, indent):
            for node in parent.children:
                if node.original:
                    emit(node.original)
                elif node.group:
                    emit(indent + "{ " + validate_text(node.title) + self.newline)
                else:
                    emit(indent + node.material.line() + self.newline)
                if node.group:
                    visit(node, indent + "  ")
                    emit(node.closing or indent + "}" + self.newline)

        visit(self.root, "")
        return "".join(lines)

    def encode(self):
        return self.bom + self._text().encode(self.encoding)

    @property
    def dirty(self):
        try:
            return self.encode() != self.original
        except UnicodeEncodeError:
            return True

    def save(self, path=None):
        target = Path(path or self.path).absolute()
        if target.suffix.lower() != ".dns" or target.is_symlink():
            raise ValueError("Выберите обычный файл с расширением .dns.")
        target = target.resolve()
        try:
            data = self.encode()
        except UnicodeEncodeError:
            if target == self.path:
                raise ValueError("Кодировка файла не поддерживает новые символы. Сохраните копию в UTF-16.")
            data = codecs.BOM_UTF16_LE + self._text().encode("utf-16-le")
        check = self.decode(data)
        def structure(root):
            return [(n.title, n.material, structure(n)) for n in root.children if not n.opaque]
        if structure(check.root) != structure(self.root):
            raise ValueError("При проверке записи структура библиотеки изменилась.")
        old = target.read_bytes() if target.exists() else None
        if target == self.path and old != self.original:
            raise ValueError("Библиотека изменилась на диске. Откройте её заново или сохраните под другим именем.")
        if old is not None and target != self.path:
            raise FileExistsError("Для копии выберите свободное имя.")
        if old == data:
            return
        backup = None
        with NamedTemporaryFile(dir=target.parent, delete=False) as tmp:
            temporary = Path(tmp.name)
        try:
            temporary.write_bytes(data)
            if temporary.read_bytes() != data:
                raise OSError("Не удалось проверить записанные данные.")
            if old is not None:
                with NamedTemporaryFile(dir=target.parent, prefix=target.name + ".", suffix=".bak",
                                        delete=False) as stream:
                    stream.write(old)
                    backup = Path(stream.name)
                if target.read_bytes() != old:
                    raise ValueError("Файл изменился во время сохранения.")
                os.replace(temporary, target)
            else:
                # Create without overwriting even if a concurrent writer won the race.
                if os.name == "nt":
                    temporary.rename(target)
                else:
                    os.link(temporary, target)
        finally:
            temporary.unlink(missing_ok=True)
        self.encoding, self.bom = check.encoding, check.bom
        self.path, self.original = target, data
        return backup
