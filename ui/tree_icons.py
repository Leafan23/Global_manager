from functools import cache

from PIL import Image, ImageDraw, ImageTk


_COLORS = {
    "assembly": "#55b3e4",
    "part": "#4aae8b",
    "document": "#a185cf",
    "specification": "#a185cf",
    "standard_product": "#91a7bf",
    "other_product": "#db924d",
    "material": "#d4ab36",
}


def file_icon(path):
    return {".a3d": "assembly", ".m3d": "part",
            ".spw": "specification"}.get(path.suffix.casefold(), "document")


def _cube(draw, x, y, radius):
    h = radius // 2
    draw.polygon([(x, y - radius), (x + radius, y - h), (x + radius, y + h),
                  (x, y + radius), (x - radius, y + h), (x - radius, y - h)], 255)
    draw.line([(x - radius, y - h), (x, y), (x + radius, y - h)], 0, 4)
    draw.line([(x, y), (x, y + radius)], 0, 4)


@cache
def _icon_image(kind):
    """Draw at four times the display size for smooth transparent edges."""
    mask = Image.new("L", (96, 96))
    draw = ImageDraw.Draw(mask)
    if kind == "part":
        _cube(draw, 48, 48, 42)
    elif kind == "assembly":
        for x, y in ((48, 26), (25, 66), (71, 66)):
            _cube(draw, x, y, 20)
    elif kind in {"document", "specification"}:
        draw.rounded_rectangle((13, 5, 82, 90), 7, 255)
        draw.rectangle((56, 4, 83, 31), 0)
        draw.polygon([(62, 5), (82, 25), (62, 25)], 255)
        if kind == "document":
            for y, end in ((36, 54), (53, 72), (70, 72)):
                draw.rounded_rectangle((23, y, end, y + 6), 3, 0)
        else:
            draw.rectangle((20, 36, 75, 82), outline=0, width=5)
            draw.line((39, 36, 39, 82), 0, 5)
            for y in (52, 66):
                draw.line((20, y, 75, y), 0, 5)
    elif kind == "standard_product":
        draw.polygon([(56, 6), (72, 6), (90, 24), (90, 40), (82, 48), (48, 14)], 255)
        draw.polygon([(49, 23), (73, 47), (30, 90), (15, 90), (6, 81), (6, 66)], 255)
        for x in range(12, 49, 10):
            draw.line((x, 72 - x, x + 24, 96 - x), 0, 5)
    elif kind == "other_product":
        draw.polygon([(6, 34), (21, 10), (75, 10), (90, 34)], 255)
        draw.rounded_rectangle((6, 41, 90, 85), 5, 255)
        draw.polygon([(41, 9), (55, 9), (58, 58), (48, 51), (38, 58)], 0)
    elif kind == "material":
        for y in (68, 48, 28):
            draw.polygon([(4, y), (48, y - 21), (92, y), (48, y + 21)], 255)
            draw.line([(4, y + 3), (48, y + 24), (92, y + 3)], 0, 6)
    image = Image.new("RGBA", (24, 24), _COLORS[kind])
    image.putalpha(mask.resize(image.size, Image.Resampling.LANCZOS))
    return image


def _create_tree_icons(master):
    return {kind: ImageTk.PhotoImage(_icon_image(kind), master=master) for kind in _COLORS}
