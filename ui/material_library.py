from copy import deepcopy
from pathlib import Path
from tkinter import Menu, filedialog, messagebox, simpledialog, ttk

import customtkinter as ctk

from material_library.library import Assortment, Library, Material, Node, validate_text


KINDS = ["Труба", "Лист", "Круг", "Уголок", "Швеллер", "Полоса", "Квадрат"]
FILTER = [("Библиотека КОМПАС", "*.dns")]


def button(frame, text, command, **options):
    widget = ctk.CTkButton(frame, text=text, command=command, width=92, **options)
    widget.pack(side="left", padx=4, pady=4)
    return widget


def preview(frame, material):
    for child in frame.winfo_children():
        child.destroy()
    if not material:
        return
    a = material.assortment
    if a:
        frame.columnconfigure(1, weight=1)
        ctk.CTkLabel(frame, text=a.kind, wraplength=110).grid(row=0, column=0, rowspan=3, padx=8)
        ctk.CTkLabel(frame, text=a.upper, wraplength=245).grid(row=0, column=1, padx=8, pady=(8, 0))
        ctk.CTkFrame(frame, height=2, fg_color=("#333333", "#dddddd")).grid(
            row=1, column=1, sticky="ew", padx=8)
        ctk.CTkLabel(frame, text=a.lower, wraplength=245).grid(row=2, column=1, padx=8, pady=(0, 8))
    else:
        ctk.CTkLabel(frame, text=material.name, wraplength=360).grid(row=0, column=0, padx=12, pady=12)


class MaterialForm(ctk.CTkToplevel):
    def __init__(self, parent, material, kinds):
        super().__init__(parent)
        self.title("Свойства материала")
        self.transient(parent)
        self.result = None
        self.columnconfigure(1, weight=1)
        self.fields = {}
        self.labels = {}
        a = material.assortment if material else None
        self.space = a.space if a else " "
        self.mode = ctk.CTkSegmentedButton(self, values=["Материал", "Сортамент"], command=self.change)
        self.mode.grid(row=0, columnspan=2, padx=16, pady=14)
        self.mode.set("Сортамент" if a else "Материал")
        defaults = [
            ("name", "Наименование", material.name if material and not a else ""),
            ("kind", "Тип сортамента", a.kind if a else "Труба"),
            ("upper", "Верхняя строка", a.upper if a else ""),
            ("lower", "Нижняя строка", a.lower if a else ""),
            ("density", "Плотность, г/см³", str(material.density) if material else ""),
            ("style", "Номер штриховки", str(material.style) if material else "0"),
            ("library", "Библиотека штриховок", material.library if material else ""),
        ]
        for number, (key, label, value) in enumerate(defaults, 1):
            self.labels[key] = ctk.CTkLabel(self, text=label)
            self.labels[key].grid(row=number, column=0, sticky="w", padx=16)
            variable = ctk.StringVar(master=self, value=value)
            if key == "kind":
                widget = ctk.CTkComboBox(self, values=kinds, variable=variable, width=365)
                widget.set(value)
            else:
                widget = ctk.CTkEntry(self, textvariable=variable, width=365)
            widget.grid(row=number, column=1, padx=(0, 16), pady=4, sticky="ew")
            self.fields[key] = widget
            variable.trace_add("write", self.render)
        self.sample = ctk.CTkFrame(self, height=60)
        self.sample.grid(row=8, columnspan=2, padx=16, pady=10)
        footer = ctk.CTkFrame(self, fg_color="transparent")
        footer.grid(row=9, columnspan=2, sticky="e", padx=12, pady=(0, 12))
        button(footer, "Принять", self.accept)
        button(footer, "Отмена", self.destroy)
        self.change(self.mode.get())
        self.bind("<Escape>", lambda _: self.destroy())
        self.wait_visibility()
        self.grab_set()

    def change(self, mode):
        for key in ("name", "kind", "upper", "lower"):
            for widget in (self.fields[key], self.labels[key]):
                if (key == "name") == (mode == "Материал"):
                    widget.grid()
                else:
                    widget.grid_remove()
        self.render()

    def value(self, sample=False):
        fields = {k: entry.get() for k, entry in self.fields.items()}
        name = fields["name"]
        if self.mode.get() == "Сортамент":
            name = Assortment(fields["kind"], fields["upper"], fields["lower"], self.space).format()
        return Material.create(name, "1" if sample else fields["density"], fields["style"], fields["library"])

    def render(self, *_):
        try:
            preview(self.sample, self.value(True))
        except ValueError:
            preview(self.sample, None)

    def accept(self):
        try:
            self.result = self.value()
        except ValueError as error:
            messagebox.showwarning(self.title(), str(error), parent=self)
            return
        self.destroy()


class LibraryWindow(ctk.CTkToplevel):
    def __init__(self, parent, path=None, assign=None, count=0, on_active=None):
        super().__init__(parent)
        self.title("Библиотека материалов")
        self.geometry("1060x620")
        self.minsize(890, 490)
        self.transient(parent)
        self.library = Library()
        self.nodes = {}
        self.assign = assign
        self.on_active = on_active
        self.count = count
        self.columnconfigure(0, weight=1)
        self.rowconfigure(2, weight=1)
        bar = ctk.CTkFrame(self)
        bar.grid(row=0, columnspan=2, sticky="ew", padx=14, pady=12)
        button(bar, "Открыть", self.open)
        button(bar, "Сохранить", self.save)
        button(bar, "Сохранить как…", lambda: self.save(True))
        self.path_label = ctk.CTkLabel(bar, text="", anchor="w", wraplength=480)
        self.path_label.pack(side="left", padx=12)
        self.search = ctk.CTkEntry(self, placeholder_text="Поиск по названию, размеру, марке или ГОСТу")
        self.search.grid(row=1, column=0, sticky="ew", padx=(14, 8), pady=(0, 8))
        self.search.bind("<KeyRelease>", lambda _: self.refresh())
        left = ctk.CTkFrame(self)
        left.grid(row=2, column=0, sticky="nsew", padx=(14, 8))
        self.tree = ttk.Treeview(left, selectmode="browse", show="tree", style="Specification.Treeview")
        scroll = ttk.Scrollbar(left, command=self.tree.yview)
        scroll.pack(side="right", fill="y")
        self.tree.configure(yscrollcommand=scroll.set)
        self.tree.pack(fill="both", expand=True)
        self.tree.bind("<<TreeviewSelect>>", self.show)
        self.tree.bind("<Button-3>", self.context)
        self.tree.bind("<Double-1>", lambda _: self.edit() if self.current().material else None)
        panel = ctk.CTkFrame(self, width=400)
        panel.grid(row=1, rowspan=2, column=1, sticky="nsew", padx=(4, 14))
        panel.grid_propagate(False)
        panel.columnconfigure(0, weight=1)
        panel.rowconfigure(2, weight=1)
        self.title_label = ctk.CTkLabel(panel, text="", font=ctk.CTkFont(size=17, weight="bold"), wraplength=365)
        self.title_label.grid(row=0, padx=12, pady=12)
        self.sample = ctk.CTkFrame(panel, height=60)
        self.sample.grid(row=1, sticky="ew", padx=12)
        self.info = ctk.CTkTextbox(panel, width=380, wrap="word")
        self.info.grid(row=2, sticky="nsew", padx=12, pady=12)
        actions = ctk.CTkFrame(panel, fg_color="transparent")
        actions.grid(row=3, padx=8, pady=8)
        button(actions, "Изменить", self.edit)
        button(actions, "Копировать", self.copy)
        button(actions, "Удалить", self.delete, fg_color="#a23838")
        if assign:
            self.apply_button = ctk.CTkButton(panel, text=f"Назначить материал · {count}", command=self.apply)
            self.apply_button.grid(row=4, sticky="ew", padx=16, pady=(0, 14))
        moves = ctk.CTkFrame(self, fg_color="transparent")
        moves.grid(row=3, columnspan=2, sticky="w", padx=10, pady=(8, 0))
        self.up = button(moves, "Переместить вверх", lambda: self.shift(-1))
        self.down = button(moves, "Переместить вниз", lambda: self.shift(1))
        self.into = button(moves, "Переместить в раздел", self.move)
        footer = ctk.CTkFrame(self, fg_color="transparent")
        footer.grid(row=4, columnspan=2, sticky="ew", padx=10, pady=(0, 10))
        button(footer, "+ Раздел", lambda: self.edit(new="group"))
        button(footer, "+ Материал", lambda: self.edit(new="material"))
        self.status = ctk.CTkLabel(footer, text="")
        self.status.pack(side="left", padx=10)
        self.active_button = ctk.CTkButton(footer, text="Назначить текущему документу КОМПАС",
                                          command=self.apply_active)
        self.active_button.pack(side="right", padx=4)
        self.bind("<Escape>", lambda _: self.close())
        self.protocol("WM_DELETE_WINDOW", self.close)
        self.refresh()
        self.wait_visibility()
        if path:
            self.load(path)
        else:
            self.path_label.configure(text="Стандартный файл не найден. Выберите «Открыть».")

    def context(self, event):
        item = self.tree.identify_row(event.y)
        menu = Menu(self, tearoff=False)
        if item:
            self.tree.selection_set(item)
            menu.add_command(label="Изменить", command=self.edit)
            menu.add_command(label="Копировать", command=self.copy)
            menu.add_command(label="Переместить вверх", command=lambda: self.shift(-1), state=self.up.cget("state"))
            menu.add_command(label="Переместить вниз", command=lambda: self.shift(1), state=self.down.cget("state"))
            menu.add_command(label="Переместить в раздел", command=self.move)
            menu.add_command(label="Удалить", command=self.delete)
            menu.add_separator()
        else:
            self.tree.selection_remove(*self.tree.selection())
        menu.add_command(label="Добавить раздел", command=lambda: self.edit(new="group"))
        menu.add_command(label="Добавить материал", command=lambda: self.edit(new="material"))
        menu.tk_popup(event.x_root, event.y_root)

    def current(self):
        item = next(iter(self.tree.selection()), "")
        return self.nodes.get(item, (self.library.root, None))[0]

    def refresh(self, selected=None):
        opened = {node for item, (node, _) in self.nodes.items() if self.tree.item(item, "open")}
        if selected:
            self.search.delete(0, "end")
        query = self.search.get().strip().casefold()
        self.tree.delete(*self.tree.get_children())
        self.nodes.clear()

        def add(group, parent, match=False):
            for node in group.children:
                if node.opaque:
                    continue
                found = match or query in node.title.casefold()
                if not found and not any(query in n.title.casefold() for n in node.walk() if not n.opaque):
                    continue
                a = node.material.assortment if node.material else None
                label = f"{a.kind} {a.upper}  /  {a.lower}" if a else node.title
                item = self.tree.insert(parent, "end", text=label, open=bool(query) or node in opened)
                self.nodes[item] = node, group
                add(node, item, found)
                if selected is node:
                    self.tree.selection_set(item)
                    self.tree.see(item)
        add(self.library.root, "")
        dirty = self.library.dirty
        self.path_label.configure(text=("* " if dirty else "") + str(self.library.path or "Новая библиотека"))
        total = sum(bool(node.material) for node in self.library.root.walk())
        shown = sum(bool(node.material) for node, _ in self.nodes.values())
        self.status.configure(text=f"Материалов · {shown} из {total}")
        self.show()

    def show(self, *_):
        node = self.current()
        material = node.material
        self.active_button.configure(state="normal" if material else "disabled")
        item = next(iter(self.tree.selection()), "")
        movable = item and not self.search.get().strip()
        self.up.configure(state="normal" if movable and self.tree.prev(item) else "disabled")
        self.down.configure(state="normal" if movable and self.tree.next(item) else "disabled")
        self.into.configure(state="normal" if item else "disabled")
        preview(self.sample, material)
        if self.assign:
            self.apply_button.configure(state="normal" if material and self.count else "disabled")
        if material:
            a = material.assortment
            title = "Сортамент" if a else "Материал"
            text = (f"Тип сортамента    {a.kind}\nВерхняя строка    {a.upper}\nНижняя строка    {a.lower}\n\n"
                    if a else "")
            text += (f"Плотность    {material.density} г/см³\nСтиль штриховки    {material.style}\n"
                     f"Библиотека    {material.library or 'Системная'}\n\nЗапись в файле\n"
                     f"{node.original.strip() or material.line()}")
        else:
            title = node.title or "Библиотека материалов"
            text = (f"Разделов    {sum(n.group for n in node.walk())}\n"
                    f"Материалов    {sum(bool(n.material) for n in node.walk())}\n\n"
                    "Выберите материал или добавьте запись в текущий раздел.")
        self.title_label.configure(text=title)
        self.info.configure(state="normal")
        self.info.delete("1.0", "end")
        self.info.insert("1.0", text)
        self.info.configure(state="disabled")

    def parent_of(self, node):
        return next(parent for child, parent in self.nodes.values() if child is node)

    def edit(self, new=None):
        node = self.current()
        if not new and node is self.library.root:
            return
        if new:
            parent = node if node.group else self.parent_of(node)
            node = Node("")
        if new == "group" or (not new and node.group):
            title = simpledialog.askstring("Раздел", "Название раздела", initialvalue=node.title, parent=self)
            if title is None:
                return
            try:
                node.title = validate_text(title)
            except ValueError as error:
                messagebox.showwarning("Раздел", str(error), parent=self)
                return
        else:
            kinds = list(dict.fromkeys([*KINDS, *(n.material.assortment.kind for n in self.library.root.walk()
                                                  if n.material and n.material.assortment)]))
            form = MaterialForm(self, node.material, kinds)
            self.wait_window(form)
            if not form.result:
                return
            node.material = form.result
            node.title = node.material.name
        node.original = ""
        if new:
            parent.children.append(node)
        self.refresh(node)

    def copy(self):
        node = self.current()
        if node is self.library.root:
            return
        clone = deepcopy(node)
        parent = self.parent_of(node)
        parent.children.insert(parent.children.index(node) + 1, clone)
        self.refresh(clone)

    def delete(self):
        node = self.current()
        if node is self.library.root:
            return
        if messagebox.askyesno("Удалить", f"Удалить «{node.title}» вместе со всем содержимым?", parent=self):
            self.parent_of(node).children.remove(node)
            self.refresh()

    def shift(self, direction):
        node = self.current()
        if node is self.library.root or self.search.get().strip():
            return
        if self.parent_of(node).shift(node, direction):
            self.refresh(node)

    def move(self):
        node = self.current()
        if node is self.library.root:
            return
        dialog = ctk.CTkToplevel(self)
        dialog.title("Переместить в раздел")
        dialog.transient(self)
        tree = ttk.Treeview(dialog, show="tree", selectmode="browse", style="Specification.Treeview")
        tree.pack(fill="both", expand=True, padx=12, pady=12)
        choices = {}

        def add(group, parent):
            key = tree.insert(parent, "end", text=group.title or "Корень библиотеки", open=True)
            choices[key] = group
            for child in group.children:
                if child.group and child is not node:
                    add(child, key)
        add(self.library.root, "")

        def move():
            if tree.selection():
                self.parent_of(node).children.remove(node)
                choices[tree.selection()[0]].children.append(node)
                dialog.destroy()
                self.refresh(node)
        button(dialog, "Переместить", move)
        dialog.wait_visibility()
        dialog.grab_set()
        self.wait_window(dialog)

    def load(self, path):
        try:
            library = Library.load(path)
        except (ValueError, OSError) as error:
            messagebox.showerror("Библиотека материалов", str(error), parent=self)
            return
        self.library = library
        self.search.delete(0, "end")
        self.refresh()

    def leave(self):
        if not self.library.dirty:
            return True
        answer = messagebox.askyesnocancel("Библиотека материалов", "Сохранить изменения библиотеки?", parent=self)
        return answer is False or (answer is True and self.save())

    def open(self):
        if self.leave():
            path = filedialog.askopenfilename(parent=self, filetypes=[*FILTER, ("Резервная копия", "*.bak")])
            if path:
                self.load(path)

    def save(self, copy=False):
        path = self.library.path
        if not path or path.suffix.casefold() != ".dns" or copy:
            path = filedialog.asksaveasfilename(parent=self, defaultextension=".dns", filetypes=FILTER)
            if not path:
                return False
        try:
            backup = self.library.save(Path(path))
        except PermissionError:
            if not copy and messagebox.askyesno("Нет прав на запись", "Сохранить отдельную копию?", parent=self):
                return self.save(True)
            messagebox.showerror("Библиотека", "Нет прав на запись в выбранную папку.", parent=self)
            return False
        except (OSError, ValueError) as error:
            messagebox.showerror("Библиотека", str(error), parent=self)
            return False
        self.refresh(self.current())
        if backup:
            messagebox.showinfo("Библиотека сохранена", f"Резервная копия\n{backup}", parent=self)
        return True

    def close(self):
        if self.leave():
            self.destroy()

    def apply_active(self):
        if getattr(self.master, "_background_active", False):
            return
        from integrations.kompas.material_assignment import assign_active

        material = self.current().material
        if not material:
            return

        def confirm(name):
            return messagebox.askyesno("Назначение материала",
                f"Назначить «{material.name}» текущему документу?\n{name}\n\n"
                "Сохранить изменения нужно будет в КОМПАСе.", parent=self)

        try:
            name = assign_active(material, confirm)
        except Exception as error:
            messagebox.showwarning("Назначение материала", str(error), parent=self)
            return
        if name:
            self.status.configure(text="Назначено. Сохраните в КОМПАСе.")
            if self.on_active:
                self.on_active(name)

    def set_selection(self, source, count):
        self.count = count
        self.apply_button.configure(text=f"{source} · Назначить материал · {count}",
                                    state="normal" if count and self.current().material else "disabled")

    def apply(self):
        material = self.current().material
        if material and self.assign and self.count:
            self.assign(material)
