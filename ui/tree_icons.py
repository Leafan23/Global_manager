from functools import cache

from PIL import Image, ImageDraw, ImageTk


_COLORS = {
    "assembly": "#4399cb",
    "part": "#4aae8b",
    "document": "#7158aa",
    "specification": "#7158aa",
    "standard_product": "#526276",
    "other_product": "#db924d",
    "material": "#d4ab36",
}


def file_icon(path):
    return {".a3d": "assembly", ".m3d": "part",
            ".spw": "specification"}.get(path.suffix.casefold(), "document")


def _cube(draw, x, y, radius, color):
    h = radius // 2
    draw.polygon([(x, y - radius), (x + radius, y - h), (x + radius, y + h),
                  (x, y + radius), (x - radius, y + h), (x - radius, y - h)], "white")
    draw.line([(x - radius, y - h), (x, y), (x + radius, y - h)], color, 4)
    draw.line([(x, y), (x, y + radius)], color, 4)


@cache
def _icon_image(kind):
    """Draw at four times the display size for smooth transparent edges."""
    color = _COLORS[kind]
    image = Image.new("RGBA", (96, 96))
    draw = ImageDraw.Draw(image)
    draw.ellipse((0, 0, 95, 95), color)
    if kind == "part":
        _cube(draw, 48, 48, 29, color)
    elif kind == "assembly":
        for x, y in ((48, 31), (31, 59), (65, 59)):
            _cube(draw, x, y, 15, color)
    elif kind in {"document", "specification"}:
        draw.rounded_rectangle((23, 16, 73, 80), 5, "white")
        draw.rectangle((54, 15, 74, 35), color)
        draw.polygon([(58, 16), (73, 31), (58, 31)], "white")
        if kind == "document":
            for y, end in ((39, 50), (52, 66), (65, 66)):
                draw.rounded_rectangle((30, y, end, y + 5), 2, color)
        else:
            draw.rectangle((28, 39, 68, 74), outline=color, width=4)
            draw.line((42, 40, 42, 73), color, 4)
            for y in (51, 62):
                draw.line((29, y, 67, y), color, 4)
    elif kind == "standard_product":
        draw.polygon([(54, 17), (66, 17), (80, 31), (80, 43), (74, 49), (48, 23)], "white")
        draw.polygon([(49, 31), (65, 47), (34, 78), (23, 78), (18, 73), (18, 62)], "white")
        for x in range(23, 49, 8):
            draw.line((x, 80 - x, x + 17, 97 - x), color, 4)
    elif kind == "other_product":
        draw.polygon([(20, 39), (31, 23), (65, 23), (76, 39)], "white")
        draw.rounded_rectangle((20, 44, 76, 72), 3, "white")
        draw.polygon([(42, 22), (54, 22), (55, 55), (48, 50), (41, 55)], color)
    elif kind == "material":
        for y in (62, 48, 34):
            draw.polygon([(15, y), (48, y - 16), (81, y), (48, y + 16)], "white")
            draw.line([(15, y + 2), (48, y + 18), (81, y + 2)], color, 5)
    return image.resize((24, 24), Image.Resampling.LANCZOS)


def _create_tree_icons(master):
    return {kind: ImageTk.PhotoImage(_icon_image(kind), master=master) for kind in _COLORS}
