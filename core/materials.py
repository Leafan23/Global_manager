import re
from decimal import Decimal


_AMOUNT = re.compile(r"([0-9]+(?:[.,][0-9]+)?(?:[eE][+-]?[0-9]+)?)\s*([A-Za-zА-Яа-яЁёµ%][\w./²³-]*)?")
_UNITS = {
    "м": ("м", "1"), "мм": ("м", "0.001"), "см": ("м", "0.01"), "км": ("м", "1000"),
    "л": ("л", "1"), "мл": ("л", "0.001"), "м³": ("л", "1000"), "см³": ("л", "0.001"),
    "кг": ("кг", "1"), "г": ("кг", "0.001"), "мг": ("кг", "0.000001"), "т": ("кг", "1000"),
    "м²": ("м²", "1"), "см²": ("м²", "0.0001"), "мм²": ("м²", "0.000001"),
}


def normalize_unit(text):
    unit = str(text or "").strip().rstrip(".")
    key = unit.casefold().replace("м2", "м²").replace("м3", "м³")
    return key if key in _UNITS else unit


def known_unit(text):
    unit = normalize_unit(text)
    return unit if unit in _UNITS else ""


def parse_amount(value, unit=""):
    match = _AMOUNT.fullmatch(str(value).strip())
    explicit = normalize_unit(unit)
    if not match:
        return None, explicit
    try:
        amount = Decimal(match[1].replace(",", "."))
    except ArithmeticError:
        return None, explicit
    suffix = normalize_unit(match[2])
    if suffix and explicit and suffix != explicit:
        return None, explicit
    if amount.adjusted() > 300 or amount.adjusted() < -300:
        return None, suffix or explicit
    return (int(amount) if amount == int(amount) else float(amount)), suffix or explicit


def conversion(unit):
    base, factor = _UNITS.get(unit, (unit, "1"))
    return base, Decimal(factor)


def amount_text(value):
    return format(Decimal(str(value)).normalize(), "f").replace(".", ",")
