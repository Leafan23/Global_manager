from tkinter import Menu


def enable_clipboard(root):
    """Use Windows virtual keys even with a Cyrillic keyboard layout."""
    commands = {65: "SelectAll", 67: "Copy", 86: "Paste", 88: "Cut", 90: "Undo"}
    labels = {"SelectAll": "Выделить всё", "Copy": "Копировать", "Paste": "Вставить",
              "Cut": "Вырезать", "Undo": "Отменить"}

    def send(widget, command):
        if command == "SelectAll":
            if widget.winfo_class() == "Text":
                widget.tag_add("sel", "1.0", "end-1c")
            else:
                widget.selection_range(0, "end")
        else:
            widget.event_generate(f"<<{command}>>")
        return "break"

    def shortcut(event):
        command = commands.get(event.keycode)
        if command:
            return send(event.widget, command)

    def popup(event):
        widget = event.widget
        widget.focus_set()
        menu = Menu(widget, tearoff=False)
        for key, command in commands.items():
            if command == "Undo" and widget.winfo_class() != "Text":
                continue
            menu.add_command(label=labels[command], accelerator="Ctrl+" + chr(key),
                             command=lambda c=command: send(widget, c))
        try:
            menu.tk_popup(event.x_root, event.y_root)
        finally:
            menu.grab_release()
            menu.destroy()
        return "break"

    for name in ("Entry", "TEntry", "TCombobox", "Text"):
        root.bind_class(name, "<Control-KeyPress>", shortcut, add="+")
        root.bind_class(name, "<Button-3>", popup, add="+")
