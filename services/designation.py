import re
from collections import defaultdict
from dataclasses import replace
from pathlib import Path

from integrations.kompas.properties import KompasModelProperties
from services.write_scope import ProjectWriteScope
from core.models import PURCHASE_SECTIONS


_CODE = re.compile(r"[^.\s]+")
_NUMBER = re.compile(r"(?:[0-9]{2}\.){0,3}[0-9]{3}")


def _split_designation(marking: str) -> tuple[tuple[str, ...], tuple[str, ...]] | None:
    parts = marking.strip().split(".")
    for code_count in range(min(2, len(parts) - 1) + 1):
        codes, number = parts[:code_count], parts[code_count:]
        if all(_CODE.fullmatch(code) for code in codes) and _NUMBER.fullmatch(".".join(number)):
            return tuple(codes), tuple(number)
    return None


def designation_codes(marking: str) -> tuple[str, str] | None:
    parsed = _split_designation(marking)
    if parsed is None:
        return None
    codes, _ = parsed
    if len(codes) == 2:
        company, project = codes
        return company, project
    return "", codes[0] if codes else ""


def infer_designation_codes(scan) -> tuple[str, str] | None:
    codes = designation_codes(scan.marking)
    if codes is not None:
        return codes
    found = {}
    pending = list(scan.rows)
    while pending:
        row = pending.pop()
        if row.section.strip().casefold() not in PURCHASE_SECTIONS:
            codes = designation_codes(row.marking)
            if codes is not None:
                found.setdefault(tuple(code.casefold() for code in codes), codes)
        pending.extend(row.children)
    return next(iter(found.values())) if len(found) == 1 else None


def available_designations(parent: str, *, is_assembly: bool):
    parsed = _split_designation(parent)
    if parsed is None or len(parsed[1]) > 3:
        raise ValueError("Обозначение родительской сборки отсутствует или выходит за рамки обычной схемы.")
    codes, number = parsed
    prefix = ".".join((*codes, ""))
    if len(number) < 3:
        if number[-1] != "000":
            raise ValueError("В короткой схеме обозначение родительской сборки должно заканчиваться на 000.")
        if is_assembly:
            if len(number) == 2:
                raise ValueError("Для вложенной подсборки короткой схемы правило обозначения не задано.")
            return (f"{prefix}{index:02d}.000" for index in range(1, 100))
        branch = ".".join((*number[:-1], ""))
        return (f"{prefix}{branch}{index:03d}" for index in range(1, 1000))
    first, second, last = number
    if last != "000" and (first == "00" or second == "00" or not last.endswith("00")):
        raise ValueError("Обозначение родительской сборки не соответствует обычной схеме.")
    if first == "00" and second != "00":
        raise ValueError("Обозначение родительской сборки не соответствует обычной схеме.")
    if not is_assembly:
        return (f"{prefix}{first}.{second}.{int(last) + offset:03d}" for offset in range(1, 100))
    if last != "000":
        raise ValueError("Для подсборки нужна расширенная схема обозначений.")
    if first == "00":
        return (f"{prefix}{index:02d}.00.000" for index in range(1, 100))
    if second == "00":
        return (f"{prefix}{first}.{index:02d}.000" for index in range(1, 100))
    return (f"{prefix}{first}.{second}.{index}00" for index in range(1, 10))


class ModelDesignationAssigner:
    def apply(self, assembly, scan, selected, *, project_codes=None, scope=None):
        scope = scope or ProjectWriteScope.from_assembly(assembly)
        parents = defaultdict(set)
        markings = defaultdict(set)
        order = [assembly]
        markings[assembly].add(scan.marking.strip())
        pending = [(row, assembly) for row in reversed(scan.rows)]
        while pending:
            row, parent = pending.pop()
            path = Path(row.file_path).resolve() if row.file_path else None
            child_parent = parent
            if path is not None and path.suffix.casefold() in {".a3d", ".m3d"}:
                if path not in markings and row.section.strip().casefold() not in PURCHASE_SECTIONS:
                    order.append(path)
                parents[path].add(parent)
                markings[path].add(row.marking.strip())
                child_parent = path
            elif row.children:
                # An embedded parent needs its own numbering before its children can be assigned.
                child_parent = None
            pending.extend((child, child_parent) for child in reversed(row.children))

        used = {value.casefold() for values in markings.values() for value in values if value}
        notes = []
        applied = 0
        store = KompasModelProperties()
        for path in order:
            if path not in selected:
                continue
            try:
                scope.require(path)
                if markings[path] != {""}:
                    raise ValueError("У файла уже есть обозначение в другом вхождении или исполнении.")
                if path == assembly:
                    candidates = (self._root_designation(markings, project_codes),)
                else:
                    if len(parents[path]) != 1 or None in parents[path]:
                        raise ValueError("Для файла нельзя однозначно определить родительскую сборку.")
                    parent, = parents[path]
                    parent_markings = markings[parent]
                    if len(parent_markings) != 1 or "" in parent_markings:
                        raise ValueError("Сначала присвойте обозначение родительской сборке.")
                    candidates = available_designations(
                        next(iter(parent_markings)), is_assembly=path.suffix.casefold() == ".a3d",
                    )
                value = next((candidate for candidate in candidates if candidate.casefold() not in used), None)
                if value is None:
                    raise ValueError("В этой ветви нет свободного номера по обычной схеме.")
                original = store.read(path)
                if original.marking.strip():
                    raise ValueError("В исходном файле уже заполнено обозначение.")
                if store.save(path, original, replace(original, marking=value), scope=scope):
                    markings[path] = {value}
                    used.add(value.casefold())
                    applied += 1
            except Exception as error:
                notes.append(f"{path.name} · Обозначение: {error}")
        return applied, notes

    @staticmethod
    def _root_designation(markings, project_codes):
        prefixes = {}
        for values in markings.values():
            for value in sorted(values):
                parsed = _split_designation(value)
                if parsed is None:
                    continue
                codes, number = parsed
                if len(number) == 4:
                    raise ValueError("В сборке используются обозначения расширенной схемы.")
                prefix = ".".join((*codes, ""))
                prefixes.setdefault(prefix.casefold(), prefix)
        if project_codes is not None:
            prefix = ".".join((*filter(None, project_codes), ""))
            return prefix + "00.00.000"
        if len(prefixes) > 1:
            raise ValueError("В компонентах используются разные префиксы обозначений.")
        return next(iter(prefixes.values()), "") + "00.00.000"
