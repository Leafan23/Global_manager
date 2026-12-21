from dataclasses import dataclass
from services.designation import _split_designation, infer_designation_codes

FORMATS = ("Обозначение", "Наименование", "Обозначение + Наименование", "Наименование + Обозначение")


@dataclass(frozen=True)
class Naming:
    company: str = ""
    project: str = ""
    groups: int = 2
    hierarchical: bool = False
    layout: int = 0
    separator: str = " - "

    @classmethod
    def load(cls, settings, source, scan):
        profiles = settings.templates.get("validation", {})
        data = profiles.get(settings._designation_key(source), profiles.get("", {}))
        parsed = _split_designation(scan.marking) if scan else None
        codes = settings.designation_codes(source)
        if codes is None:
            inferred = infer_designation_codes(scan) if scan else None
            codes = inferred or settings.designation_codes(None)
        company, project = (tuple(codes or ()) + ("", ""))[:2]
        if not company:
            company, project = project, ""
        depth = len(parsed[1]) - 1 if parsed else 2
        return cls(company, project, data.get("groups", depth),
                   data.get("hierarchical", bool(company and (parsed or (scan and not scan.marking)))) and bool(company),
                   data.get("layout", 0), data.get("separator", " - "))

    def save(self, settings, path):
        settings.set_designation_codes(path, (self.company, self.project))
        settings.templates.setdefault("validation", {})[settings._designation_key(path)] = {
            "groups": self.groups, "hierarchical": self.hierarchical,
            "layout": self.layout, "separator": self.separator,
        }

    def stem(self, marking, name):
        a, b = marking.strip(), name.strip()
        parts = ((a,), (b,), (a, b), (b, a))[self.layout]
        return self.separator.join(filter(None, parts))

    @property
    def prefix(self):
        return ".".join(filter(None, (self.company, self.project))) + "."

    @property
    def root(self):
        return self.prefix + "00." * self.groups + "000"

    def split(self, value):
        # Explicit prefix disambiguates two-digit project codes.
        if value.casefold().startswith(self.prefix.casefold()):
            number = value[len(self.prefix):]
            parsed = _split_designation(number)
            if parsed and not parsed[0]:
                return True, parsed[1]
        parsed = _split_designation(value)
        return False, parsed[1] if parsed else ()

    def children(self, parent, assembly):
        valid, number = self.split(parent)
        if not number:
            return
        *groups, last = number
        if not last.endswith("00"):
            return
        if "00" in groups:
            level = groups.index("00")
            if assembly and any(g != "00" for g in groups[level:]):
                return
        if not assembly:
            for n in range(1, 100):
                yield self.prefix + ".".join([*groups, f"{int(last)+n:03}"])
        elif last == "000":
            if "00" in groups:
                for n in range(1, 100):
                    groups[level] = f"{n:02}"
                    yield self.prefix + ".".join([*groups, "000"])
            else:
                for n in range(1, 10):
                    yield self.prefix + ".".join([*groups, f"{n}00"])


    def from_filename(self, stem, marking, name):
        if self.layout == 0:
            return stem, name
        if self.layout == 1:
            return marking, stem
        if not self.separator or stem.count(self.separator) != 1:
            return None
        parts = tuple(part.strip() for part in stem.split(self.separator))
        if not all(parts):
            return None
        pair = parts if self.layout == 2 else parts[::-1]
        return pair if self.stem(*pair) == stem else None
