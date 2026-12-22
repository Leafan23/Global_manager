from collections import defaultdict
from dataclasses import replace
from graphlib import CycleError, TopologicalSorter
from pathlib import Path

from core.models import PURCHASE_SECTIONS
from core.materials import DEFAULT_UNITS, known_unit
from core.project_links import project_link_name
from core.progress import report_progress
from core.cancellation import checkpoint
from core.structure import ProjectIndex, reference_path
from integrations.kompas.occurrence_links import model_state, rebuild_occurrences
from integrations.kompas.drawing_check import document_info
from integrations.kompas.rename import KompasFileRenamer
from services.inventory import DocumentSuggestion, _project_files
from services.write_scope import ProjectWriteScope
from validation.file_check import FileCheck, IssueKind as K, CheckIssue, file_exists, is_document_link

ATTACH = {K.DRAWING_MISSING: ".cdw", K.SPECIFICATION_MISSING: ".spw"}
MARKING = {K.MODEL_MARKING, K.PROJECT, K.LEVEL, K.DUPLICATE}
EXCLUDED = PURCHASE_SECTIONS | {"материалы"}


def writable(scope, path):
    try:
        return scope.require(path).is_file()
    except OSError:
        return False


def numbering(policy, index, scan, scope, current):
    issues = defaultdict(list)
    if not policy.hierarchical or not policy.company:
        return issues
    models = {index.root: {(scan.marking.strip(), "")}}
    bodies = {}
    parent_files = defaultdict(set)
    names = defaultdict(set)
    names[index.root].add(policy.stem(scan.marking, scan.name))
    used = defaultdict(set)
    for item in index.occurrences:
        row = item.row
        section = row.section.strip().casefold()
        if section in EXCLUDED:
            continue
        parent = item.parent.row.marking if item.parent else scan.marking
        if row.is_body and section == "детали":
            owner = item.parent.model_path if item.parent else index.root
            key = (owner, row.source_key or row.name, row.marking)
            bodies[key] = (row, parent)
            used[row.marking.strip().casefold()].add(key)
        elif item.model_path:
            owner = item.parent.model_path if item.parent else index.root
            if owner:
                parent_files[item.model_path, row.marking.strip()].add(owner.name)
            names[item.model_path].add(policy.stem(row.marking, row.name if row.property_name is None else row.property_name))
            models.setdefault(item.model_path, set()).add((row.marking.strip(), parent.strip()))
    for path, pairs in models.items():
        for value, _ in pairs:
            used[value.casefold()].add(path)

    def evaluate(path, value, parents, editable, body=""):
        valid, number = policy.split(value)
        assembly = not body and path.suffix.casefold() == ".a3d"
        head = path == index.root and not body
        options = [policy.prefix + ".".join(number) if number else policy.root] if head else [
            child for parent in sorted(parents) for child in policy.children(parent, assembly)]
        actual = policy.prefix + ".".join(number)
        failures = []
        if not value:
            failures.append(K.MODEL_MARKING)
        else:
            if (number or head) and not valid:
                failures.append(K.PROJECT)
            if not head and actual not in options:
                failures.append(K.LEVEL)
            if len(used[value.casefold()]) > 1:
                failures.append(K.DUPLICATE)
        if head and value and not number:
            options = []
        if not failures:
            return
        if failures == [K.DUPLICATE] and path == index.root and not body:
            # The root must keep the only valid root number.
            return
        if actual in options:
            options.insert(0, actual)
        target = next((v for v in options if not used.get(v.casefold())), None) if editable else None
        if target:
            used[target.casefold()].add(path)
        for kind in failures:
            title = kind.value
            if kind == K.LEVEL:
                files = {path.name} if body else parent_files[path, value]
                title += " (" + ", ".join(sorted(files)) + ")"
            if kind == K.PROJECT:
                title = "Код предприятия или проекта не соответствует текущему проекту"
            message = f"{body}{title}"
            if value:
                message += f"\nТекущее обозначение — «{value}»."
            if not options and not head:
                if not any(policy.split(parent)[1] for parent in parents):
                    message += "\nУ родительской сборки нет распознаваемого обозначения."
                elif assembly and all(parent.endswith("00") and not parent.endswith("000") for parent in parents):
                    message += "\nВ сборку последнего уровня нельзя добавить подсборку по текущей схеме."
                else:
                    message += "\nПо обозначению родителя нельзя определить допустимые номера."
            if target:
                message += f"\nПредлагаемое обозначение — «{target}»."
            elif options and editable:
                message += "\nНет свободного номера среди допустимых обозначений."
            issues[path].append(CheckIssue(kind, message, bool(target), target))

    def priority(item):
        path, pairs = item
        # Reserve a free original suffix before assigning new numbers to blank files.
        return (not any(policy.split(v)[1] for v, _ in pairs), str(path).casefold())

    for path, pairs in sorted(models.items(), key=priority):
        expected = {stem.casefold() for stem in names[path] if stem}
        if expected and path.stem.casefold() not in expected:
            continue
        values = {value for value, _ in pairs}
        for value in sorted(values):
            parents = {parent for v, parent in pairs if v == value}
            evaluate(path, value, parents, current and len(values) == 1 and writable(scope, path))
    for (owner, _, _), (row, parent) in bodies.items():
        evaluate(owner, row.marking.strip(), {parent}, False, f"Тело «{row.name}» · ")
    return issues


def filtered_scan(scan):
    def included(row):
        return row.execution <= 0 and row.section.strip().casefold() not in EXCLUDED

    def visible(rows):
        return tuple(replace(row, children=visible(row.children),
                             missing_children=tuple(r for r in row.missing_children if included(r)))
                     for row in rows if included(row))

    return replace(scan, rows=list(visible(scan.rows)), missing_children=visible(scan.missing_children))


def reverse_results(results):
    return [replace(row, issues=tuple(getattr(issue, "reverse", issue) for issue in row.issues))
            for row in results]


def occurrence_checks(index, scope, current, rebuilt=None):
    children = defaultdict(set)
    for item in index.occurrences:
        owner = item.parent.model_path if item.parent else index.root
        if owner and item.model_path and not item.row.is_body:
            children[Path(owner).resolve()].add(Path(item.model_path).resolve())
    issues = defaultdict(list)
    markings = {}
    groups = defaultdict(list)
    paths = set(children).union(*children.values())
    for n, path in enumerate(sorted(paths)):
        checkpoint()
        report_progress(n, 2 * len(paths))
        if path.suffix.lower() not in {".a3d", ".m3d"} or not path.is_file():
            continue
        try:
            marking, entries = model_state(path, children.get(path, set()))
        except Exception as error:
            issues[path].append(CheckIssue(K.OCCURRENCE_READ, f"{K.OCCURRENCE_READ.value}. {error}", False))
            continue
        markings[path] = marking
        for child, value, linked in entries:
            groups[path, child].append((value, linked))
    pending = defaultdict(dict)
    for (owner, child), entries in groups.items():
        if child not in markings:
            continue
        expected = markings[child]
        if not all(linked for _, linked in entries):
            kind = K.OCCURRENCE_LINK
        elif any(value != expected for value, _ in entries):
            kind = K.OCCURRENCE_STALE
        else:
            continue
        values = ", ".join(sorted({value or "не задано" for value, _ in entries}))
        message = (f"{kind.value} в сборке «{owner.name}».\n"
                   f"Во вхождении — «{values}». В файле модели — «{expected}».")
        auto = current and writable(scope, owner) and writable(scope, child)
        if kind == K.OCCURRENCE_STALE and auto and rebuilt is not None:
            pending[owner][child] = expected
        else:
            issues[child].append(CheckIssue(kind, message, auto, owner))

    if pending:
        # Dependencies include intermediate assemblies even if they need no update.
        try:
            order = list(TopologicalSorter(children).static_order())
        except CycleError:
            issues[index.root].append(CheckIssue(K.OCCURRENCE_READ,
                "Циклическая ссылка в составе изделия. Автоматическое перестроение отменено.", False))
            return markings, issues
        for owner in order:
            checkpoint()
            if owner not in pending:
                continue
            expected = pending[owner]
            try:
                if rebuild_occurrences(owner, expected, scope):
                    rebuilt.add(owner)
            except Exception as error:
                for child in expected:
                    message = f"Не удалось обновить вхождение в сборке «{owner.name}». {error}"
                    issues[child].append(CheckIssue(K.OCCURRENCE_STALE, message, False, owner))
    return markings, issues


def _source_markings(scan, root, markings):
    # Only the validation snapshot uses the source values.
    def update(row, parent):
        path = reference_path(row.file_path, parent) if row.file_path else None
        value = row.marking if row.is_body or not path else markings.get(Path(path).resolve(), row.marking)
        return replace(row, marking=value, children=tuple(update(c, path or parent) for c in row.children))

    return replace(scan, marking=markings.get(Path(root).resolve(), scan.marking),
                   rows=[update(row, root) for row in scan.rows])


def document_project_issue(policy, path, marking, parents, source, markings, editable):
    if not policy.hierarchical or not policy.company or not marking.strip():
        return None
    base, space, suffix = marking.strip().partition(" ")
    valid, number = policy.split(base)
    if valid or not number:
        return None
    detail = f"\nТекущее обозначение — «{marking}». Код проекта — «{policy.prefix[:-1]}»."
    if path.suffix.casefold() == ".spw":
        target = policy.prefix + ".".join(number) + space + suffix
        return CheckIssue(K.SPEC_PROJECT, K.SPEC_PROJECT.value + detail + f"\nНовое обозначение — «{target}».",
                          editable, (marking, target))
    if source is None:
        detail += "\nНет ассоциативного вида для обновления обозначения."
    elif parents != {source}:
        detail += "\nНе удалось однозначно определить родительскую модель."
    elif not policy.split(markings.get(source, ""))[0]:
        detail += f"\nСначала проверьте обозначение родительской модели «{source.name}»."
    else:
        return CheckIssue(K.DRAWING_PROJECT, K.DRAWING_PROJECT.value + detail, editable, policy.prefix)
    return CheckIssue(K.DRAWING_PROJECT, K.DRAWING_PROJECT.value + detail, False)


def check_material_units(source, scan, results):
    """Use only the owning assembly's direct documents already present in the check."""
    available = {r.path for r in results}
    inline = {reference_path(p, reference_path(source, None)) for p in scan.drawings_with_specification}
    issues = defaultdict(dict)
    units = scan.material_units or DEFAULT_UNITS

    def visit(owner, links, rows):
        docs = [reference_path(link, owner) for link in links if link]
        specs = [p for p in docs if p in available and p.suffix.lower() == ".spw"]
        drawings = [p for p in docs if p in available and p in inline and p.suffix.lower() == ".cdw"]
        target = (specs or drawings or [owner])[0]
        for row in rows:
            section = row.section.strip().casefold()
            if row.execution > 0 or section in PURCHASE_SECTIONS:
                continue
            if section == "материалы":
                note = row.note.strip()
                if known_unit(note, units):
                    continue
                name = row.name or row.material or row.marking
                message = (f"Не удалось определить единицу измерения материала «{name}».\n"
                           f"Текущее примечание — «{note}»." if note else
                           f"Не указана единица измерения материала «{name}» в спецификации.")
                issues[target][message] = CheckIssue(K.MATERIAL_UNIT, message)
            elif row.children and not row.detail:
                if row.file_path:
                    visit(reference_path(row.file_path, owner), row.attached_documents, row.children)
                else:
                    visit(owner, links, row.children)

    visit(reference_path(source, None), scan.attached_documents, scan.rows)
    return [replace(r, issues=(*r.issues, *issues[r.path].values())) if r.path in issues else r
            for r in results]


def validate(source, scan, policy, index=None, current=True, *, rebuilt=None):
    scope = ProjectWriteScope.from_assembly(source)
    if scan.execution > 0:
        return []
    original = scan
    scan = filtered_scan(scan)
    index = ProjectIndex.build(source, scan)
    markings, occurrence_issues = occurrence_checks(index, scope, current, rebuilt)
    if markings:
        scan = _source_markings(scan, index.root, markings)
        index = ProjectIndex.build(source, scan)
    markings = {**markings, Path(index.root).resolve(): scan.marking}
    base = FileCheck().run(str(source), scan, exists=lambda p: file_exists(Path(p)), index=index)
    incomplete = {r.path for r in base if any(i.kind in ATTACH for i in r.issues)}
    extra = numbering(policy, index, scan, scope, current)
    for path, problems in occurrence_issues.items():
        extra[path].extend(problems)
    files = defaultdict(list)
    warnings = []
    prefix = policy.prefix if policy.company or policy.project else ""
    for path in _project_files(scope.root, warnings):
        if path.name.casefold().startswith(prefix.casefold()):
            files[path.name.casefold()].append(path)
    seen = set()

    def link(owner, ref):
        old = (Path(owner).parent / ref).resolve()
        if (old.is_file() and scope.is_inside(old)) or (owner, old) in seen:
            return
        seen.add((owner, old))
        expected = project_link_name(old.name, prefix)
        candidates = sorted(files.get(expected.casefold(), ())) if expected else []
        auto = (len(candidates) == 1 and candidates[0] != owner and writable(scope, candidates[0])
                and writable(scope, owner) and not warnings)
        reason = "Вне проекта" if old.is_file() else "Файл отсутствует"
        if auto:
            detail = f"Замена на {candidates[0]}"
        elif len(candidates) > 1:
            detail = "Найдено несколько файлов\n" + "\n".join(map(str, candidates))
        elif candidates and candidates[0] == owner:
            detail = f"После замены кода проекта получится сам файл «{owner.name}». Проверьте исходную ссылку вручную"
        elif not candidates and expected:
            detail = f"В проекте не найден файл «{expected}»"
        else:
            detail = "Автоматическая замена недоступна"
        extra[owner].append(CheckIssue(K.LOCATION, f"{reason} · {old}. {detail}.", auto,
                                       (old, candidates[0], prefix) if auto and old.name.casefold() != expected.casefold()
                                       else (old, candidates[0]) if auto else None))

    for owner, rows, links in [(index.root, scan.missing_children, scan.attached_documents)] + [
        (item.model_path, item.row.missing_children, item.row.attached_documents)
        for item in index.occurrences if item.model_path and item.row.section.strip().casefold() not in EXCLUDED
    ]:
        for ref in links:
            if is_document_link(ref) and not ref.startswith(">"):
                link(owner, ref)
        for row in rows:
            if row.file_path and row.section.strip().casefold() not in EXCLUDED:
                link(owner, row.file_path)
    for item in index.occurrences:
        if item.model_path and item.row.section.strip().casefold() not in EXCLUDED:
            link((item.parent.model_path if item.parent else None) or index.root, item.model_path)

    results = []
    def has_replacement(issues, ext):
        return any(i.kind == K.LOCATION and i.automatic and i.target
                   and i.target[0].suffix.casefold() == ext for i in issues)

    # Read drawing properties only for the fallback search by designation.
    by_marking = defaultdict(set)
    document_codes = {}
    need_drawing_search = any(
        i.kind == K.DRAWING_MISSING and not has_replacement(extra[r.path], ".cdw")
        and not files.get((r.path.stem + ".cdw").casefold())
        for r in base for i in r.issues
    )
    for group in files.values():
        for candidate in group:
            checkpoint()
            ext = candidate.suffix.lower()
            if ext != ".cdw" or not need_drawing_search or candidate in index.document_owners:
                continue
            try:
                code, *_ = document_info(candidate, inspect_links=False)
            except Exception:
                continue
            if code:
                document_codes[candidate] = code
                by_marking[ext, code.casefold()].add(candidate)
                base_code, space, suffix = code.rpartition(" ")
                if space and suffix.isalpha() and len(suffix) <= 4:
                    by_marking[ext, base_code.casefold()].add(candidate)
    planned = defaultdict(set)
    report_progress(len(base), 2 * len(base))
    for result in base:
        checkpoint()
        path = Path(result.path)
        local = writable(scope, path)
        issues = extra[result.path]
        if not local:
            issues.append(CheckIssue(K.LOCATION, "Внешний или защищённый файл. Запись запрещена.", False))
        values = set()
        if result.path == index.root:
            values.add((scan.marking, scan.name))
        elif result.path in index.by_model:
            values.update((i.row.marking, i.row.name if i.row.property_name is None else i.row.property_name)
                          for i in index.by_model[result.path]
                          if i.row.section.strip().casefold() not in EXCLUDED)
        elif path.suffix.lower() in {".cdw", ".spw"}:
            try:
                owners = index.document_owners.get(result.path, ())
                inspect = bool(owners) and not incomplete.intersection(owners)
                parents = {Path(p).resolve() for p in owners}
                marking, name, stamp, nested, *views = document_info(path, inspect_links=inspect, owners=parents)
                # The first view may supply both title block fields from a different model.
                pending_view = any(issue.kind == K.VIEW_SOURCE for issue in stamp)
                if not pending_view and not any(i.kind == K.MARKING_LINK for i in stamp):
                    project_issue = document_project_issue(
                        policy, path, marking, parents, views[0] if views else None, markings, local and current)
                    if project_issue:
                        issues.append(project_issue)
                    else:
                        values.add((marking, name))
                result = replace(result, designations=(marking,))
                for issue in stamp:
                    if pending_view and issue.kind in {K.STAMP_MARKING, K.STAMP_NAME}:
                        continue
                    if issue.kind == K.VIEW_SOURCE:
                        auto = local and issue.automatic and all(scope.is_inside(p) for p in parents)
                        issues.append(CheckIssue(issue.kind, str(issue), auto, issue.target))
                        continue
                    if issue.kind == K.MARKING_LINK:
                        sources = issue.target
                        valid = len(sources) == 1 and sources == parents
                        issues.append(CheckIssue(issue.kind, str(issue), local and valid and issue.automatic, sources))
                        continue
                    if issue.kind == K.STAMP_MARKING and not policy.hierarchical:
                        continue
                    can_fill = False
                    if len(owners) == 1:
                        owner, = owners
                        model = scan if owner == index.root else index.by_model[owner][0].row
                        can_fill = bool((model.marking if issue.kind == K.STAMP_MARKING else model.name).strip())
                    issues.append(CheckIssue(issue.kind, str(issue), local and can_fill))
                if inspect:
                    allowed_links = {Path(p).resolve() for p, models in index.document_owners.items()
                                     if owners.intersection(models)}
                    for target, _ in nested:
                        if target in allowed_links or not is_document_link(target):
                            continue
                        parent_type = "сборке" if next(iter(owners)).suffix.lower() == ".a3d" else "детали"
                        document_type = "чертежу" if path.suffix.lower() == ".cdw" else "спецификации"
                        message = (f"Имеется документ «{target.name}», прикрепленный к {document_type} "
                                   f"«{path.name}», не соответствующий {parent_type}.")
                        issues.append(CheckIssue(K.DETACH, message, local and len(owners) == 1, target))
            except Exception as error:
                issues.append(CheckIssue(K.DRAWING_READ, f"Не удалось прочитать документ · {error}", False))
        for issue in result.issues:
            if issue.kind in ATTACH:
                ext = ATTACH[issue.kind]
                if has_replacement(issues, ext):
                    continue

                exact = files.get((path.stem + ext).casefold(), ())
                matches = set(exact)
                for pair in (() if exact else values):
                    if policy.hierarchical and not policy.split(pair[0])[0]:
                        continue
                    matches.update(files.get((pair[0].strip() + ext).casefold(), ()))
                    for candidate in by_marking[ext, pair[0].strip().casefold()]:
                        full = document_codes[candidate]
                        if candidate.stem.casefold() in {full.casefold(), policy.stem(full, pair[1]).casefold()}:
                            matches.add(candidate)
                    stem = policy.stem(*pair)
                    if stem:
                        matches.update(files[(stem + ext).casefold()])
                expected = {v.strip().casefold() for v, _ in values if v.strip()}
                if expected and not exact:
                    matches = {p for p in matches if p not in document_codes or
                               any(p in by_marking[ext, code] for code in expected)}
                if ext == ".cdw" and not exact:
                    matches.intersection_update(document_codes)
                auto = (local and len(values) == 1 and len(matches) == 1 and not warnings
                        and not matches.intersection(index.document_owners)
                        and writable(scope, next(iter(matches))))
                target = DocumentSuggestion(path.resolve(), ext, tuple(matches), (next(iter(matches)).name,)) if auto else None
                detail = f" Найден {next(iter(matches))}" if auto else " Нет однозначной замены."
                issues.append(CheckIssue(issue.kind, str(issue) + detail, auto, target))
        pending_link = any(i.kind == K.LOCATION and i.automatic for i in issues)
        stems = set() if pending_link else {policy.stem(*pair) for pair in values}
        if stems == {""} and any(i.kind == K.MODEL_MARKING for i in issues):
            stems.clear()
        if stems and path.stem.casefold() not in {s.casefold() for s in stems}:
            if len(stems) != 1 or "" in stems:
                reason = ("Для одного файла получено несколько разных имён." if len(stems) > 1
                          else "Не заполнены свойства, из которых составляется имя файла.")
                issues.append(CheckIssue(K.FILE_NAME, reason, False))
            else:
                stem, = stems
                try:
                    target = KompasFileRenamer.destination(path, stem)
                    planned[target].add(path)
                    issues.append(CheckIssue(K.FILE_NAME, f"{K.FILE_NAME.value}\nТекущее имя — «{path.name}».\nОжидаемое имя — «{target.name}».", local, stem))
                except FileExistsError as error:
                    issues.append(CheckIssue(K.NAME_CONFLICT, str(error), False))
                except (ValueError, OSError) as error:
                    issues.append(CheckIssue(K.FILE_NAME, str(error), False))
            pair = next(iter(values)) if len(values) == 1 else None
            wanted = policy.from_filename(path.stem, *pair) if pair else None
            allowed = local and current and bool(wanted)
            if wanted and policy.layout != 1 and path.suffix.lower() in {".a3d", ".m3d"}:
                allowed &= not any(r.path != result.path and r.path in index.by_model and
                                   wanted[0].casefold() in {v.casefold() for v in r.designations} for r in base)
            message = (f"{K.FROM_FILE.value}\nТекущие свойства — «{pair[0]}», «{pair[1]}».\nПо имени файла — «{wanted[0]}», «{wanted[1]}»." if wanted else
                       "Имя файла нельзя однозначно разобрать по шаблону.")
            # A current project designation takes precedence over a foreign filename.
            foreign_name = (policy.hierarchical and policy.company and wanted and policy.layout != 1
                            and path.suffix.lower() in {".a3d", ".m3d", ".cdw", ".spw"}
                            and not policy.split(wanted[0].partition(" ")[0])[0]
                            and policy.split(pair[0].partition(" ")[0])[0])
            conflict = issues[-1].kind == K.NAME_CONFLICT
            if foreign_name and not conflict:
                rename = issues.pop()
                issues.insert(0, CheckIssue(K.FILE_NAME,
                    f"Имя файла не соответствует текущему проекту «{policy.prefix[:-1]}».\n{rename}",
                    rename.automatic, rename.target))
            elif not conflict:
                issues[-1].reverse = CheckIssue(K.FROM_FILE, message, allowed, (pair, wanted))
        results.append(replace(result, issues=tuple(issues)))
        report_progress(len(base) + len(results), 2 * len(base))
    conflicts = {p for paths in planned.values() if len(paths) > 1 for p in paths}
    reverse_targets = defaultdict(list)
    for r in results:
        for i in r.issues:
            if hasattr(i, "reverse") and i.reverse.automatic and r.path in index.by_model:
                reverse_targets[i.reverse.target[1][0].casefold()].append(i.reverse)
    for code, changes in reverse_targets.items():
        if code and len(changes) > 1 and policy.layout != 1:
            for change in changes:
                change.automatic = False
    for r in results:
        if r.path in conflicts:
            for issue in r.issues:
                if issue.kind == K.FILE_NAME:
                    issue.automatic = False
    return check_material_units(source, original, results)
