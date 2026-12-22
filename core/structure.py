"""Two views of one scan: grouped tree occurrences and Windows file identities."""

from collections import defaultdict
from dataclasses import dataclass
from ntpath import normpath
from pathlib import PureWindowsPath
from typing import Iterator

from core.models import AssemblyScan, SpecificationRow


@dataclass(frozen=True)
class Occurrence:
    row: SpecificationRow
    parent: "Occurrence | None"
    quantity: int | float
    opening_path: str
    model_path: PureWindowsPath | None


def reference_path(value, owner):
    path = PureWindowsPath(value)
    if owner is not None:
        path = owner.parent / path
    return PureWindowsPath(normpath(path))


def iter_occurrences(rows, assembly_path="", *, expand_other=True) -> Iterator[Occurrence]:
    """Keep local row quantities intact. Embedded rows open in their nearest owner."""
    root = reference_path(assembly_path, None) if assembly_path else None
    pending = [(row, None, root) for row in reversed(rows)]
    while pending:
        row, parent, owner = pending.pop()
        model = reference_path(row.file_path, owner) if row.file_path else None
        quantity = row.quantity * (parent.quantity if parent else 1)
        opening_path = row.file_path or (parent.opening_path if parent else str(assembly_path))
        item = Occurrence(row, parent, quantity, opening_path, model)
        yield item
        if not expand_other and row.is_other_assembly:
            continue
        pending.extend((child, item, model or owner) for child in reversed(row.children))


@dataclass(frozen=True)
class ProjectIndex:
    root: PureWindowsPath | None
    occurrences: tuple[Occurrence, ...]
    by_model: dict[PureWindowsPath, tuple[Occurrence, ...]]
    document_owners: dict[PureWindowsPath, frozenset[PureWindowsPath]]

    @classmethod
    def build(cls, assembly_path, scan: AssemblyScan):
        root = reference_path(assembly_path, None) if assembly_path else None
        items = tuple(iter_occurrences(scan.rows, assembly_path))
        models = defaultdict(list)
        owners = defaultdict(set)

        def add_documents(model, links):
            for link in links:
                if link:
                    owners[reference_path(link, model)].add(model)

        if root:
            models[root] = []  # The head assembly has no component row.
            add_documents(root, scan.attached_documents)
        for item in items:
            if item.model_path:
                models[item.model_path].append(item)
                add_documents(item.model_path, item.row.attached_documents)
        return cls(root, items, {path: tuple(group) for path, group in models.items()},
                   {path: frozenset(group) for path, group in owners.items()})
