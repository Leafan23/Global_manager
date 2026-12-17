from core.cancellation import checkpoint
from math import isfinite
from pathlib import Path
from xml.etree import ElementTree

from core.models import SpecificationRow
from core.materials import known_unit, parse_amount


EMBODIMENTS_MANAGER_IID = "{C1948CE8-0933-4D75-9446-3E143928D045}"
KS_PRODUCT_EMBODIMENT_OBJECT = 2
KS_PRODUCT_GEOMETRY_OBJECTS = 4 | 8 | 64 | 128


def _value(properties, *paths):
    for path in paths:
        nodes = "./" + "/".join(f"property[@id='{part}']" for part in path.split("/"))
        item = properties.find(nodes)
        if item is None and "/" in path:
            item = properties.find(f"./property[@id='{path}']")
        if item is not None and (value := item.get("value", "").strip()):
            return value
    return ""


def _marking(properties):
    marking = _value(properties, "marking")
    if marking:
        return marking
    marking = _value(properties, "marking/base")
    for suffix in ("embodiment", "additional", "document"):
        number = _value(properties, f"marking/{suffix}Number")
        if number:
            node = properties.find(f"./property[@id='marking']/property[@id='{suffix}Delimiter']")
            marking += (node.get("value", "") if node is not None else "") + number
    return marking


def _quantity(value):
    try:
        number = float(str(value).replace(",", "."))
    except (TypeError, ValueError):
        return 1
    if not isfinite(number) or number < 0:
        return 1
    return int(number) if number.is_integer() else number


def material_amount(properties, quantity=None, unit=""):
    node = properties.find("./property[@id='quantity']")
    raw = _value(properties, "quantity/value", "quantity", "count")
    unit = unit or _value(properties, "quantity/unit", "quantity/unitName", "unit", "unitName",
                          "measureUnit", "unitOfMeasure")
    if node is not None:
        unit = unit or node.get("unitName") or node.get("unit", "")
    if not unit and raw:
        _, unit = parse_amount(raw)
    amount, unit = parse_amount(raw if quantity in (None, "") else quantity, unit)
    return amount, unit or known_unit(_value(properties, "note"))


def _row(properties, key, quantity, links, unit=""):
    section = _value(properties, "SPCSection/sectionName", "SPCSection")
    name = _value(properties, "name", "material/name", "material")
    marking = _marking(properties)
    if not name and not marking:
        return None
    amount = _quantity(quantity)
    if section.casefold() == "материалы":
        amount, unit = material_amount(properties, quantity, unit)
    return SpecificationRow(
        marking, name or "Без наименования", amount if amount is not None else 0,
        unit=unit, quantity_missing=amount is None,
        detail=section.casefold() == "детали", source_key=key, section=section,
        note=_value(properties, "note"), material=_value(properties, "material/name", "material"),
        mass_kg=None, attached_documents=links, sheet_formats=_value(properties, "format"),
        position=_value(properties, "position"),
    )


def _link_quantity(manager, product, embodiment):
    import pythoncom

    dispatch = manager._oleobj_
    ok, value, _ = dispatch.InvokeTypes(
        dispatch.GetIDsOfNames(0, "GetObjectLinkPropertyValue"), 0, pythoncom.DISPATCH_METHOD,
        (pythoncom.VT_BOOL, 0),
        ((pythoncom.VT_DISPATCH, 1), (pythoncom.VT_DISPATCH, 1), (pythoncom.VT_BSTR, 1),
         (pythoncom.VT_VARIANT | pythoncom.VT_BYREF, 2), (pythoncom.VT_BOOL | pythoncom.VT_BYREF, 2)),
        product, embodiment, "quantity",
    )
    return value if ok else None


def _link_unit(manager, product, embodiment):
    import pythoncom
    from pywintypes import com_error

    raw = manager._oleobj_
    for attribute in ("unitName", "unit", "measureUnit"):
        try:
            value = raw.Invoke(raw.GetIDsOfNames(0, "ObjectLinkAttribute"), 0,
                               pythoncom.DISPATCH_PROPERTYGET, True,
                               product, embodiment, "quantity", attribute)
        except com_error:
            continue
        if isinstance(value, str) and value.strip():
            return value.strip()
    return ""


def read_product_extras(document, directory: str | Path) -> list[SpecificationRow]:
    """Read manual composition rows from the open model's current embodiment without changing it."""
    from win32com.client import Dispatch

    from integrations.kompas.assembly import PRODUCT_DATA_IID, PROPERTY_KEEPER_IID, KompasAssemblyReader, _dispatch_items

    reader = KompasAssemblyReader
    manager = reader.cast(document, PRODUCT_DATA_IID)
    embodiment_manager = reader.cast(document, EMBODIMENTS_MANAGER_IID)
    current = embodiment_manager.CurrentEmbodiment
    if current is None:
        return []
    current_key = reader.cast(current, PROPERTY_KEEPER_IID).UniqueMetaObjectKey
    embodiments = {
        Dispatch(item).UniqueMetaObjectKey: item
        for item in _dispatch_items(reader.indexed_property(manager, "ProductObjects", KS_PRODUCT_EMBODIMENT_OBJECT))
    }
    embodiment = embodiments.get(current_key)
    if embodiment is None:
        return []

    seen = set(embodiments)
    seen.update(
        Dispatch(item).UniqueMetaObjectKey
        for item in _dispatch_items(reader.indexed_property(manager, "ProductObjects", KS_PRODUCT_GEOMETRY_OBJECTS))
    )
    rows = []
    for item in _dispatch_items(reader.indexed_property(manager, "ChildObjects", embodiment)):
        checkpoint()
        keeper = Dispatch(item)
        key = keeper.UniqueMetaObjectKey
        if key in seen or reader.indexed_property(manager, "Geometry", item):
            continue
        seen.add(key)
        properties = ElementTree.fromstring(keeper.Properties or "<infObject/>")
        quantity = _link_quantity(manager, item, embodiment)
        if quantity is None:
            quantity = _value(properties, "quantity", "count")
        documents = _dispatch_items(reader.indexed_property(manager, "ObjectAttachedDocuments", item))
        links = tuple(dict.fromkeys(str(Path(directory) / link) for link in documents if link and ">" not in link))
        unit = ""
        if _value(properties, "SPCSection/sectionName", "SPCSection").casefold() == "материалы":
            unit = _link_unit(manager, item, embodiment)
        row = _row(properties, key, quantity, links, unit)
        if row is not None:
            rows.append(row)
    return rows
