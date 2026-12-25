"""Start the Slotwise desktop application."""
from pathlib import Path
import tkinter as tk

from ui import Slotwise


def main():
    root = tk.Tk()
    Slotwise(root, Path(__file__).resolve().parent / "data")
    root.mainloop()


if __name__ == "__main__":
    main()
