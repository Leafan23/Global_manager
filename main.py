import customtkinter as ctk

from ui.main_window import SpecificationApp


def main():
    ctk.set_appearance_mode("dark")
    SpecificationApp().mainloop()


if __name__ == "__main__":
    main()
