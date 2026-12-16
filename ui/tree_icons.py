from tkinter import PhotoImage


def _create_tree_icons(master) -> dict[str, PhotoImage]:
    # Pixel silhouettes stay sharp in the small Treeview image slot.
    designs = {
        "assembly": (
            ("#27719f", "#83c9ec", "#4399cb"),
            (
                "     aaaa     ",
                "   aabbbbaa   ",
                "  abbbbbbbba  ",
                "  acbbbbbcca  ",
                "  accbbbccca  ",
                " aaccacccaaaa ",
                "abbaaacaaabbba",
                "abbbbaaabbbbba",
                "acbbccaccbbcca",
                "acccccacccccca",
                "accccaaaccccca",
                " aaaa   aaaa  ",
            ),
        ),
        "part": (
            ("#22765e", "#a0dfc0", "#4aae8b"),
            (
                "      aa      ",
                "    aabbaa    ",
                "  aabbbbbbaa  ",
                " abbbbbbbbbba ",
                " accbbbbbccca ",
                " accccbcccca  ",
                " accccacccca  ",
                " accccacccca  ",
                " accccacccca  ",
                "  acccaccca   ",
                "    acaca     ",
                "      aa      ",
            ),
        ),
        "document": (
            ("#7158aa", "#f0e9fa", "#b4a1d6"),
            (
                "  aaaaaaa     ",
                "  abbbbbca    ",
                "  abbbbbcca   ",
                "  abbbbbaaaa  ",
                "  abbbbbbbba  ",
                "  abcccccbba  ",
                "  abbbbbbbba  ",
                "  abcccccbba  ",
                "  abbbbbbbba  ",
                "  abcccbbbba  ",
                "  abbbbbbbba  ",
                "  aaaaaaaaaa  ",
            ),
        ),
        "other_product": (
            ("#935127", "#ffd6a2", "#db924d"),
            (
                "   aaaaaaaa   ",
                "  abbbbbbbba  ",
                " abbbccccbbba ",
                " abbbccccbbba ",
                " aaaaaaaaaaaa ",
                " acccbbbbccca ",
                " acccbbbbccca ",
                " acccbbbbccca ",
                " acccccccccca ",
                " accbccccccca ",
                " accbccccccca ",
                " aaaaaaaaaaaa ",
            ),
        ),
        "standard_product": (
            ("#526276", "#eef4fb", "#a4b4c6"),
            (
                "  aaaaaaa     ",
                " abbbbbba     ",
                " abccccba     ",
                " abbbbbba     ",
                "  aaaaaabcaa  ",
                "   accbcccba  ",
                "    acbcccbaa ",
                "     aacbccba ",
                "      acbccba ",
                "       aaccba ",
                "        acbaa ",
                "         aaa  ",
            ),
        ),
        "material": (
            ("#796318", "#ffed9d", "#d4ab36"),
            (
                "              ",
                "    aaaaaaaaa ",
                "   abbbbbbbca ",
                "  abbbbbbbca  ",
                " acccccccca   ",
                " aaaaaaaaa    ",
                "   abbbbbbbca ",
                "  acccccccca  ",
                " aaaaaaaaaa   ",
                "   abbbbbbbca ",
                "  acccccccca  ",
                " aaaaaaaaaa   ",
            ),
        ),
    }
    icons = {}
    for kind, (palette, rows) in designs.items():
        colors = dict(zip("abc", palette))
        icon = PhotoImage(master=master, width=18, height=16)
        for y, row in enumerate(rows, 2):
            for x, pixel in enumerate(row, 2):
                if pixel in colors:
                    icon.put(colors[pixel], (x, y))
        icons[kind] = icon.zoom(2)
    return icons
