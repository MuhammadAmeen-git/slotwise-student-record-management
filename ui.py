"""Slotwise desktop interface. The worker owns the database; Tk owns all widgets."""
import queue
import threading
import tkinter as tk
from collections import deque
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from tkinter import filedialog, font, messagebox, ttk

from record import FIELDS, SIZE, int_to_bytes, validate_record
from storage import StudentStorage

INK = "#1B3040"
BLUE = "#236B77"
TEAL = "#26745C"
RUST = "#AF4D35"
PAPER = "#F2F4F3"
WHITE = "#FFFFFF"
MUTED = "#5B6C75"
FAINT = "#84939B"
LINE = "#DDE4E4"
EDGE = "#B8C7CC"
GREY = "#E6EBEB"
PALE = "#E3EFF0"
NAV = "#172D39"
NAV_HOVER = "#223E4B"
NAV_SELECTED = "#2C505D"
MINT = "#9ED7C5"
# One strong and one pale color per field, in FIELDS order. The form and the
# Hex Viewer share them, so a field keeps its color everywhere.
COLORS = (("#C93F28", "#F9DDD7"), ("#2F4BD8", "#DDE3FB"), ("#0E7C66", "#D3EEE7"), ("#7D45B8", "#EBDFF7"),
          ("#9A5B00", "#FBE7C6"), ("#0B6C98", "#D2EAF5"), ("#A82C68", "#F8DAE7"), ("#5F687A", "#E4E7ED"))
SHORT = ("Delete flag", "ID", "Name", "Department", "CGPA", "Phone", "Date", "Reserved")
PAGES = ("Dashboard", "Records", "Add / Edit", "Hex Viewer", "Storage Map")
COLS = ("student_id", "name", "department", "cgpa", "phone", "offset", "deleted")
LABELS = ("Student ID", "Name", "Department", "CGPA", "Phone", "Offset", "Status")
LIMIT = 100
HELP = {
    "Dashboard": "What is stored, and how full the data file and its index are.",
    "Records": "Every student in the file. Select a row to see where it sits on disk.",
    "Add / Edit": "Fill in the details and watch them become one 64-byte record.",
    "Hex Viewer": "The real bytes on disk. Each color is one field of the record.",
    "Storage Map": "Each box is one 64-byte slot. Seek an ID to watch the hash index find it.",
}


class NavItem(tk.Label):
    """Flat menu entry. macOS ignores tk.Button colors, but honors Label colors."""
    def __init__(self, parent, command, **options):
        super().__init__(parent, anchor="w", cursor="hand2", takefocus=1, **options)
        self.command = command
        for event in ("<Button-1>", "<Return>", "<space>"):
            self.bind(event, lambda e:self.invoke())

    def invoke(self):
        if str(self["state"]) != "disabled":
            self.command()


def field_at(byte):
    return next(i for i, (_, _, start, width) in enumerate(FIELDS) if start <= byte < start+width)


class Slotwise:
    def __init__(self, root, directory):
        self.root = root
        self.directory = Path(directory)
        root.title("Slotwise — Fixed-Length Student Record Management System")
        root.geometry("1150x750")
        root.minsize(940, 640)
        root.configure(bg=PAPER)
        families = set(font.families(root))
        fallback = font.nametofont("TkDefaultFont").actual("family")
        self.sans = next((name for name in ("Helvetica Neue", "Segoe UI", "DejaVu Sans")
                          if name in families), fallback)
        self.mono = next((name for name in ("Menlo", "Consolas", "DejaVu Sans Mono")
                          if name in families), font.nametofont("TkFixedFont").actual("family"))
        self.styles()
        self.jobs, self.results = queue.Queue(), queue.Queue()
        self.busy = False
        self.filter_version = 0
        self.filter_running = False
        self.filter_deferred = False
        self.reveal_slot = None
        self.filter_timer = None
        self.connected = False
        self.rows, self.stats = [], {}
        self.activity = deque(maxlen=60)
        self.page = ""
        self.page_no = self.dept_page = self.map_page = self.slot = 0
        self.sort_key, self.reverse = "offset", False
        self.query, self.mode = "", "Active"
        self.edit = None
        self.hex_field = 1
        self.trace_steps = []
        self.trace_key = ""
        self.timers = set()
        self.page_traces = []
        self.page_variables = []
        self.toast_timer = None
        self.root.protocol("WM_DELETE_WINDOW", self.close)
        self.shell()
        self.thread = threading.Thread(target=self.worker, daemon=True)
        self.thread.start()
        self.poll_timer = self.root.after(30, self.poll)
        self.open_database()

    def f(self, size, family=None, bold=False):
        # Pixel sizes look the same on macOS, Windows and Linux.
        return (family or self.sans, -round(size*4/3), "bold" if bold else "normal")

    def styles(self):
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(".", font=self.f(10), background=PAPER, foreground=INK, focuscolor=BLUE)
        style.configure("TButton", background=WHITE, padding=(12, 7), bordercolor=EDGE, lightcolor=WHITE,
                        darkcolor=WHITE, borderwidth=1, relief="solid")
        style.map("TButton", background=[("disabled", PAPER), ("pressed", LINE), ("active", PALE)],
                  lightcolor=[("disabled", PAPER), ("pressed", LINE), ("active", PALE)],
                  darkcolor=[("disabled", PAPER), ("pressed", LINE), ("active", PALE)],
                  bordercolor=[("disabled", LINE), ("focus", BLUE), ("active", BLUE)],
                  foreground=[("disabled", FAINT)])
        style.configure("Accent.TButton", background=BLUE, foreground=WHITE, bordercolor=BLUE,
                        lightcolor=BLUE, darkcolor=BLUE, focuscolor=WHITE, font=self.f(10, bold=True))
        accent = [("disabled", GREY), ("pressed", INK), ("active", "#185560")]
        style.map("Accent.TButton", background=accent, lightcolor=accent, darkcolor=accent,
                  bordercolor=accent, foreground=[("disabled", MUTED)])
        style.configure("Danger.TButton", foreground=RUST)
        style.configure("TEntry", fieldbackground=WHITE, bordercolor=EDGE, lightcolor=WHITE, padding=6)
        style.map("TEntry", bordercolor=[("focus", BLUE)], lightcolor=[("focus", BLUE)],
                  fieldbackground=[("readonly", PAPER)])
        style.configure("TCombobox", padding=5, fieldbackground=WHITE, background=WHITE,
                        bordercolor=EDGE, lightcolor=WHITE, darkcolor=WHITE, arrowsize=13)
        style.map("TCombobox", fieldbackground=[("readonly", WHITE)], foreground=[("readonly", INK)],
                  selectbackground=[("readonly", WHITE)], selectforeground=[("readonly", INK)],
                  bordercolor=[("focus", BLUE)])
        style.configure("TCheckbutton", indicatorsize=14)
        style.map("TCheckbutton", background=[("active", PAPER)])
        style.configure("Treeview", fieldbackground=WHITE, background=WHITE, font=self.f(10),
                        foreground=INK, rowheight=36, borderwidth=0, bordercolor=LINE,
                        lightcolor=WHITE, darkcolor=WHITE)
        # Tk adds a 4 px inset to data cells before applying their style padding.
        # Both the heading and cell text therefore start 8 px into each column.
        style.configure("Treeview.Cell", padding=(4, 0))
        style.configure("Treeview.Heading", background=PAPER, foreground=MUTED,
                        font=self.f(10, bold=True), padding=(8, 8), borderwidth=0, relief="flat")
        style.map("Treeview.Heading", background=[("active", PALE)], foreground=[("active", BLUE)])
        style.map("Treeview", background=[("selected", BLUE)], foreground=[("selected", WHITE)])
        for name in ("Vertical.TScrollbar", "Horizontal.TScrollbar"):
            style.configure(name, background=LINE, troughcolor=WHITE, bordercolor=WHITE,
                            lightcolor=LINE, darkcolor=LINE, arrowcolor=MUTED, relief="flat")
            style.map(name, background=[("disabled", WHITE), ("active", EDGE)],
                      lightcolor=[("disabled", WHITE)], darkcolor=[("disabled", WHITE)],
                      arrowcolor=[("disabled", LINE)])
        style.configure("Horizontal.TProgressbar", background=BLUE, troughcolor=LINE,
                        bordercolor=LINE, lightcolor=BLUE, darkcolor=BLUE)

    def label(self, parent, text, size=10, color=INK, bg=None, family=None, bold=False, **kw):
        kw.setdefault("padx", 0)
        kw.setdefault("pady", 0)
        kw.setdefault("borderwidth", 0)
        return tk.Label(parent, text=text, fg=color, bg=bg or parent.cget("bg"),
                        font=self.f(size, family, bold), anchor="w", **kw)

    def button(self, parent, text, command, accent=False):
        return ttk.Button(parent, text=text, command=command, width=0,
                          style="Accent.TButton" if accent else "TButton")

    def shell(self):
        root = self.root
        root.columnconfigure(1, weight=1)
        root.rowconfigure(0, weight=1)
        side = tk.Frame(root, bg=NAV, width=184)
        side.grid(row=0, column=0, rowspan=2, sticky="nsew")
        side.pack_propagate(False)
        logo = tk.Canvas(side, height=72, bg=NAV, highlightthickness=0)
        logo.pack(fill="x", pady=(12, 0))
        for i, color in enumerate((MINT, MINT, "#527480", "#35515F")):
            x, y = 20+13*(i%2), 21+13*(i//2)
            logo.create_rectangle(x, y, x+10, y+10, fill=color, outline="")
        logo.create_text(57, 34, text="Slotwise", anchor="w", font=self.f(18, bold=True), fill=WHITE)
        self.label(side, "STUDENT RECORD SYSTEM", 8, "#A7BFC7").pack(anchor="w", padx=20)
        tk.Frame(side, bg="#35505C", height=1).pack(fill="x", padx=20, pady=20)
        self.label(side, "WORKSPACE", 8, "#A7BFC7", bold=True).pack(anchor="w", padx=20, pady=(0, 10))
        self.nav = {}
        for number, page in enumerate(PAGES, 1):
            line = tk.Frame(side, bg=NAV)
            line.pack(fill="x", padx=10, pady=3)
            mark = tk.Frame(line, width=3, bg=NAV)
            mark.pack(side="left", fill="y")
            b = NavItem(line, lambda p=page:self.go(p), text=f"{number:02}   {page}", bg=NAV, fg="#DAE5E8",
                        disabledforeground=FAINT, font=self.f(10), padx=10, pady=12,
                        highlightthickness=1, highlightbackground=NAV, highlightcolor=MINT)
            b.pack(side="left", expand=True, fill="x")
            b.bind("<Enter>", lambda e, p=page:self.nav_color(p, True))
            b.bind("<Leave>", lambda e, p=page:self.nav_color(p, False))
            self.nav[page] = (mark, b)
        note = tk.Frame(side, bg=NAV)
        note.pack(side="bottom", fill="x", padx=20, pady=22)
        self.label(note, "FIXED-LENGTH STORAGE", 8, "#A7BFC7", bold=True).pack(anchor="w")
        self.label(note, "64", 30, MINT, bold=True).pack(anchor="w", pady=(6, 0))
        self.label(note, "bytes per student", 10, "#DAE5E8").pack(anchor="w")
        tk.Frame(note, bg="#35505C", height=1).pack(fill="x", pady=12)
        self.label(note, "offset = slot × 64", 9, "#A7BFC7", family=self.mono).pack(anchor="w")
        shell = tk.Frame(root, bg=PAPER)
        shell.grid(row=0, column=1, sticky="nsew")
        shell.columnconfigure(0, weight=1)
        shell.rowconfigure(1, weight=1)
        head = tk.Frame(shell, bg=PAPER)
        head.grid(row=0, column=0, sticky="ew", padx=22, pady=(18, 0))
        self.eyebrow = self.label(head, "SLOTWISE / WORKSPACE", 8, BLUE, bold=True)
        self.eyebrow.pack(anchor="w")
        self.title = self.label(head, "Opening database", 24, bold=True)
        self.title.pack(anchor="w", pady=(2, 1))
        self.subtitle = self.label(head, "Checking every record and the index.", 10, MUTED)
        self.subtitle.pack(fill="x")
        self.subtitle.bind("<Configure>", lambda e:self.subtitle.configure(wraplength=max(1, e.width)))
        self.body = tk.Frame(shell, bg=PAPER)
        self.body.grid(row=1, column=0, sticky="nsew", padx=22, pady=(14, 14))
        foot = tk.Frame(root, bg=WHITE, highlightthickness=1, highlightbackground=LINE)
        foot.grid(row=1, column=1, sticky="ew")
        self.status = self.label(foot, "Opening storage…", 9, MUTED)
        self.status.pack(side="left", padx=18, pady=7)
        self.progress = ttk.Progressbar(foot, length=72, mode="indeterminate")
        self.toast = self.label(foot, "", 9, WHITE, bg=TEAL, padx=10, pady=5, justify="left")
        foot.bind("<Configure>", lambda e:self.toast.configure(wraplength=max(180, e.width-310)))

    def nav_color(self, page, hover=False):
        mark, button = self.nav[page]
        here = page == self.page
        color = NAV_SELECTED if here else NAV_HOVER if hover else NAV
        mark.configure(bg=MINT if here else color)
        button.configure(bg=color, fg=WHITE if here else "#DAE5E8", highlightbackground=color,
                         disabledforeground=MINT if here else FAINT, font=self.f(10, bold=here))

    def worker(self):
        while True:
            job = self.jobs.get()
            if job is None:
                return
            kind, task = job
            del job
            try:
                value = task()
            except (ValueError, OSError) as exc:
                result = (False, str(exc))
            except Exception:
                result = (False, "Unexpected operation error. Reopen the database and retry.")
            else:
                result = (True, value)
            del task
            self.results.put((kind, *result))

    def run(self, title, task, success, failure=None):
        if self.busy:
            return
        self.busy = True
        self.status.configure(text=title)
        self.progress.pack(side="right", padx=12)
        self.progress.start(12)
        self.disabled = []
        def disable(parent):
            for widget in parent.winfo_children():
                if isinstance(widget, (ttk.Button, ttk.Entry, ttk.Checkbutton, ttk.Combobox)):
                    if not widget.instate(["disabled"]):
                        widget.state(["disabled"])
                        self.disabled.append(widget)
                elif isinstance(widget, NavItem) and str(widget["state"]) != "disabled":
                    widget.configure(state="disabled")
                    self.disabled.append(widget)
                disable(widget)
        disable(self.root)
        self.callbacks = (failure or (lambda error:self.notify(error, True)), success)
        self.jobs.put(("database", task))

    def poll(self):
        try:
            kind, ok, value = self.results.get_nowait()
        except queue.Empty:
            pass
        else:
            if kind != "database":
                self.filter_running = False
                if self.page == "Records" and self.busy:
                    self.filter_deferred = True
                elif self.page == "Records":
                    if kind != self.filter_version:
                        self.draw_records()
                    elif ok:
                        self.show_records(value)
                    else:
                        self.notify(value, True)
                self.poll_timer = self.root.after(15, self.poll)
                return
            callback = self.callbacks[int(ok)]
            self.callbacks = None
            self.busy = False
            self.progress.stop()
            self.progress.pack_forget()
            for widget in self.disabled:
                if widget.winfo_exists():
                    if isinstance(widget, ttk.Widget):
                        widget.state(["!disabled"])
                    else:
                        widget.configure(state="normal")
            self.status.configure(text="Ready")
            callback(value)
            if self.filter_deferred and self.page == "Records" and not self.busy:
                self.filter_deferred = False
                self.draw_records()
        self.poll_timer = self.root.after(30, self.poll)

    def notify(self, message, error=False):
        if self.toast_timer:
            self.root.after_cancel(self.toast_timer)
        self.toast.configure(text=message, bg=RUST if error else TEAL,
                             wraplength=max(180, self.root.winfo_width()-494))
        self.toast.pack(side="right", padx=8)
        self.toast_timer = self.root.after(8500 if error else 4500, self.toast.pack_forget)

    def later(self, delay, callback):
        def fire():
            self.timers.discard(token)
            callback()
        token = self.root.after(delay, fire)
        self.timers.add(token)

    def snapshot(self):
        rows = self.db.get_all_records()
        stats = self.db.get_storage_statistics(rows)
        stats["table"] = list(self.db.index.buckets)  # A copy, only for drawing.
        return rows, stats

    def open_database(self):
        def start():
            self.db = StudentStorage(self.directory)
            try:
                return self.snapshot(), self.db.index_recovered
            except Exception:
                self.db.close()
                raise
        def opened(result):
            (self.rows, self.stats), rebuilt = result
            self.connected = True
            self.log("Database opened" + (" · index initialized or rebuilt" if rebuilt else ""))
            self.go("Dashboard")
            if rebuilt:
                self.notify("Active index initialized from students.dat.")
        def failed(error):
            self.clear()
            self.title.configure(text="Database unavailable")
            self.subtitle.configure(text="Nothing was changed. The reason is below.")
            self.label(self.body, error, 12, wraplength=650).pack(anchor="w", pady=14)
            self.button(self.body, "Retry opening", self.open_database).pack(anchor="w")
            self.status.configure(text="Storage unavailable")
        self.run("Verifying data and index…", start, opened, failed)

    def log(self, message):
        self.activity.appendleft((datetime.now().strftime("%H:%M:%S"), message))

    def change(self, title, action, message, after=None):
        def work():
            result = action()
            return result, self.snapshot()
        def done(value):
            result, (self.rows, self.stats) = value
            self.trace_steps = []
            info = message(result) if callable(message) else message
            self.log(info)
            self.notify(info)
            if after:
                after(result)
            else:
                self.go(self.page)
        self.run(title, work, done)

    def clear(self):
        self.map_choose = None
        self.filter_version += 1
        self.filter_deferred = False
        if self.filter_timer:
            self.root.after_cancel(self.filter_timer)
            self.filter_timer = None
        for variable, token in self.page_traces:
            variable.trace_remove("write", token)
        self.page_traces.clear()
        for token in self.timers:
            self.root.after_cancel(token)
        self.timers.clear()
        for child in self.body.winfo_children():
            child.destroy()
        self.page_variables.clear()
        # Each page owns its grid within a fresh frame.
        self.panel = tk.Frame(self.body, bg=PAPER)
        self.panel.pack(fill="both", expand=True)

    def go(self, page):
        if self.busy or not self.connected:
            return
        if page != "Add / Edit":
            self.edit = None
        if page == "Storage Map" and self.page != page:
            self.map_page = self.slot // 32
        self.clear()
        self.page = page
        self.title.configure(text="Edit student" if page=="Add / Edit" and self.edit else
                             "Register student" if page=="Add / Edit" else page)
        self.subtitle.configure(text=HELP[page])
        self.eyebrow.configure(text=f"SLOTWISE / {PAGES.index(page)+1:02}   {page.upper()}")
        for name in PAGES:
            self.nav_color(name)
        views = dict(zip(PAGES, (self.dashboard, self.records, self.form, self.hex_view, self.storage_map)))
        views[page]()

    def close(self):
        if self.busy:
            self.notify("Wait for the current operation to finish before closing.", True)
            return
        self.root.after_cancel(self.poll_timer)
        if self.toast_timer:
            self.root.after_cancel(self.toast_timer)
        self.clear()
        self.jobs.put(None)
        self.thread.join()
        if self.connected:
            self.db.close()
        self.root.destroy()

    def card(self, parent, padx=16, pady=14):
        return tk.Frame(parent, bg=WHITE, padx=padx, pady=pady, highlightthickness=1,
                        highlightbackground=LINE, highlightcolor=LINE)

    def wrapped(self, parent, text, size=10, color=MUTED, **kw):
        """A label whose text reflows with its actual container width."""
        label = self.label(parent, text, size, color, justify="left", wraplength=240, **kw)
        label.pack(fill="x", anchor="w")
        label.bind("<Configure>", lambda e:label.configure(wraplength=max(1, e.width-4)))
        return label

    def section(self, parent, number, title, detail=None):
        line = tk.Frame(parent, bg=parent.cget("bg"))
        line.pack(fill="x", pady=(0, 10))
        self.label(line, number, 9, BLUE, family=self.mono).pack(side="left", padx=(0, 9))
        self.label(line, title, 12, bold=True).pack(side="left")
        if detail:
            self.label(line, detail, 9, MUTED).pack(side="right")

    def key(self, parent, items):
        """Colored squares with their meaning."""
        row = tk.Frame(parent, bg=parent.cget("bg"))
        for text, color in items:
            tk.Frame(row, width=11, height=11, bg=color).pack(side="left", padx=(0, 6))
            self.label(row, text, 9, MUTED).pack(side="left", padx=(0, 14))
        return row

    def draw_buckets(self, canvas, probed=()):
        """Draw the hash table: bucket number above, stored student ID inside."""
        canvas.delete("all")
        table = self.stats.get("table", [])
        width, height = canvas.winfo_width(), canvas.winfo_height()
        if not table or width < 20:
            return
        shown = table if len(table) <= 128 else table[:128]
        columns = min(len(shown), 8 if width < 600 else 16) if len(shown) <= 32 else min(32, max(8, width//18))
        lines = (len(shown)+columns-1)//columns
        cell_w, cell_h = (width-2)/columns, (height-2)/lines
        small, normal = self.f(8, self.mono), self.f(9, self.mono)
        measure = font.Font(root=self.root, font=normal).measure
        for pos, (state, key, _) in enumerate(shown):
            x, y = 1+pos%columns*cell_w, 1+pos//columns*cell_h
            canvas.create_rectangle(x+1, y+1, x+cell_w-2, y+cell_h-2,
                                    fill=(PAPER, TEAL, RUST)[state],
                                    outline=BLUE if pos in probed else LINE, width=3 if pos in probed else 1)
            if cell_h >= 30 and cell_w >= 30:
                text = str(key) if state == 1 else "freed" if state == 2 else "—"
                if measure(text) > cell_w-6:
                    text = "…"+text[-3:] if state == 1 else "×"
                canvas.create_text(x+cell_w/2, y+cell_h/2-7, text=pos, font=small, fill=WHITE if state else MUTED)
                canvas.create_text(x+cell_w/2, y+cell_h/2+6, text=text, font=normal, fill=WHITE if state else MUTED)

    def preview_bytes(self):
        """Illustrate the form as disk bytes. None marks padding or an incomplete value."""
        data = [None]*SIZE
        for i, (key, _, start, width) in enumerate(FIELDS):
            if key == "deleted":
                part = b"\0"
            elif key == "date_added" and self.edit:
                part = int_to_bytes(self.edit[key], width)
            elif key not in self.entries:
                continue
            else:
                text = self.entries[key].get()
                try:
                    if key == "student_id":
                        part = int_to_bytes(int(text), width)
                    elif key == "cgpa":
                        part = int_to_bytes(int(Decimal(text)*100), width)
                    else:
                        part = text.encode("utf-8")
                except (ValueError, ArithmeticError):
                    continue
            data[start:start+min(width, len(part))] = part[:width]
        return data

    def dashboard(self):
        panel = self.panel
        panel.columnconfigure((0, 1), weight=1, uniform="half")
        # Keep the summary compact even in a tall window; charts should not
        # grow into oversized empty panels when there are no records.
        panel.rowconfigure(1, weight=1)
        panel.rowconfigure(4, weight=1000)
        band = self.card(panel, 0, 0)
        band.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 12))
        metrics = (("Physical slots", "total", INK), ("Active records", "active", TEAL),
                   ("Deleted records", "deleted", RUST), ("Data file · bytes", "size", INK),
                   ("Average CGPA", "average", INK))
        for col, (label, key, color) in enumerate(metrics):
            band.columnconfigure(col, weight=1, uniform="metrics")
            metric = tk.Frame(band, bg=WHITE)
            metric.grid(row=0, column=col, sticky="nsew", padx=(14, 6), pady=11)
            caption = self.label(metric, label, 9, MUTED)
            caption.pack(anchor="w")
            value = self.stats[key]
            number = self.label(metric, f"{value:,}" if isinstance(value, int) else value, 25, color, bold=True)
            number.pack(anchor="w", pady=(1, 0))
            if col:
                tk.Frame(band, bg=LINE, width=1).grid(row=0, column=col, sticky="nsw", pady=15)
            if key in ("active", "deleted"):
                for widget in (metric, caption, number):
                    widget.configure(cursor="hand2")
                    widget.bind("<Button-1>", lambda e, k=key:self.open_records(k.title()))
                metric.configure(takefocus=1, highlightthickness=1, highlightbackground=WHITE, highlightcolor=BLUE)
                for event in ("<Return>", "<space>"):
                    metric.bind(event, lambda e, k=key:self.open_records(k.title()))
        chart = self.card(panel, 16, 12)
        chart.grid(row=1, column=0, sticky="nsew", padx=(0, 6))
        self.section(chart, "01", "Students by department")
        departments = sorted(self.stats["departments"].items(), key=lambda pair:(-pair[1], pair[0]))
        self.dept_page = min(self.dept_page, max(0, (len(departments)-1)//5))
        if not departments:
            self.label(chart, "Ready for your first student" if not self.rows else "No active students", 16, bold=True).pack(anchor="w", pady=(2, 5))
            self.wrapped(chart, "Register a student to create slot 0 at byte offset 0." if not self.rows else
                         "Deleted slots remain on disk. Restore a record or register a student to reuse a slot.")
            self.button(chart, "Register a student", lambda:self.open_form(None), True).pack(anchor="w", pady=(12, 10))
            if self.rows:
                self.button(chart, "View deleted records", lambda:self.open_records("Deleted")).pack(anchor="w")
            else:
                self.wrapped(chart, "Student ID → index → slot 0 · 64 bytes", 9, BLUE)
                reference = tk.Frame(chart, bg=WHITE)
                self.label(reference, "RECORD LAYOUT · BYTE POSITIONS", 8, MUTED, bold=True).pack(anchor="w", pady=(12, 6))
                anatomy = tk.Frame(reference, bg=WHITE)
                anatomy.pack(fill="x")
                anatomy.columnconfigure((0, 1, 2, 3), weight=1, uniform="anatomy")
                for i, (_, _, start, width) in enumerate(FIELDS):
                    cell = tk.Frame(anatomy, bg=COLORS[i][1], padx=4, pady=6)
                    cell.grid(row=i//4, column=i%4, sticky="ew", padx=2, pady=2)
                    self.label(cell, SHORT[i], 8, COLORS[i][0], bold=True).pack(anchor="w")
                    self.label(cell, f"{start:02}–{start+width-1:02}", 8, INK, family=self.mono).pack(anchor="w")
                def fit_reference(event):
                    # The optional schema has its own complete view in Hex Viewer.
                    # Keep the live metrics and actions visible in short windows.
                    if event.height >= 550:
                        reference.pack(fill="x")
                    else:
                        reference.pack_forget()
                panel.bind("<Configure>", fit_reference)
        else:
            self.label(chart, f"{len(departments):,} departments · active students only", 9, MUTED).pack(anchor="w")
            if len(departments)>5:
                self.pager(chart, self.dept_page, len(departments), 5, self.page_departments).pack(side="bottom", fill="x")
            bars = tk.Canvas(chart, bg=WHITE, highlightthickness=0, height=160, width=100)
            bars.pack(fill="both", expand=True, pady=(8, 0))
            department_font = font.Font(root=self.root, font=self.f(10))
            count_font = font.Font(root=self.root, font=self.f(10, bold=True))
            def draw(event):
                bars.delete("all")
                entries = departments[self.dept_page*5:(self.dept_page+1)*5]
                step = min(40, max(16, (event.height-6)//len(entries)))
                thick = min(16, step-4)
                bar_start = max(department_font.measure(dept) for dept, _ in entries)+14
                count_space = max(count_font.measure(str(count)) for _, count in entries)+14
                for i, (dept, count) in enumerate(entries):
                    y = 6+i*step
                    width = max(1, (event.width-bar_start-count_space)*count/departments[0][1])
                    bars.create_text(2, y+thick/2, text=dept, anchor="w", fill=INK, font=self.f(10))
                    bars.create_rectangle(bar_start, y, bar_start+width, y+thick, fill=BLUE, outline="")
                    bars.create_text(bar_start+width+8, y+thick/2, text=str(count), anchor="w", fill=INK,
                                     font=self.f(10, bold=True))
            bars.bind("<Configure>", draw)
        right = self.card(panel, 16, 12)
        right.grid(row=1, column=1, rowspan=2, sticky="nsew", padx=(6, 0))
        self.section(right, "02", "Storage & index")
        self.label(right, "students.dat", 10, INK, family=self.mono, bold=True).pack(anchor="w")
        self.label(right, f"{self.stats['size']:,} bytes allocated · {self.stats['total']:,} × 64 B", 9, MUTED).pack(anchor="w", pady=(2, 0))
        track = tk.Canvas(right, bg=GREY, height=12, width=100, highlightthickness=0)
        track.pack(fill="x", pady=(8, 6))
        def allocation(event):
            track.delete("all")
            if self.stats["total"]:
                cut = event.width*self.stats["active"]/self.stats["total"]
                track.create_rectangle(0, 0, event.width, 13, fill=RUST, width=0)
                track.create_rectangle(0, 0, cut, 13, fill=TEAL, width=0)
            else:
                for x in range(0, event.width, 12):
                    track.create_line(x, 12, x+12, 0, fill=LINE)
        track.bind("<Configure>", allocation)
        self.key(right, ((f"{self.stats['active']:,} active", TEAL),
                         (f"{self.stats['deleted']:,} reusable", RUST))).pack(anchor="w")
        tk.Frame(right, height=1, bg=LINE).pack(fill="x", pady=10)
        self.label(right, "students.idx", 10, INK, family=self.mono, bold=True).pack(anchor="w")
        used, capacity = self.stats['active'], self.stats['buckets']
        self.wrapped(right, f"{used:,} / {capacity:,} buckets occupied ({used/capacity:.0%}) · "
                     f"{self.stats['tombstones']:,} tombstones", 9)
        buckets = tk.Canvas(right, bg=WHITE, height=48, width=100, highlightthickness=0)
        buckets.pack(fill="x", pady=(6, 0))
        buckets.bind("<Configure>", lambda e:self.draw_buckets(buckets))
        if capacity > 128:
            self.wrapped(right, "First 128 buckets shown", 8).pack_configure(pady=(4, 0))
        self.key(right, (("Occupied", TEAL), ("Tombstone", RUST), ("Empty", GREY))).pack(anchor="w", pady=(6, 0))
        next_slot = next((row['slot'] for row in self.rows if row['deleted']), self.stats['total'])
        address = tk.Frame(right, bg=PAPER, padx=10, pady=9)
        address.pack(fill="x", pady=(12, 0))
        self.label(address, "NEXT WRITE", 8, BLUE, bold=True).pack(side="left", padx=(0, 10))
        self.wrapped(address, f"Slot {next_slot:,} → byte {next_slot*SIZE:,}", 10, INK)
        self.button(right, "Inspect storage map", lambda:self.go("Storage Map")).pack(anchor="w", side="bottom", pady=(9, 0))
        activity = self.card(panel, 16, 10)
        activity.grid(row=2, column=0, sticky="ew", padx=(0, 6), pady=(12, 0))
        heading = tk.Frame(activity, bg=WHITE)
        heading.pack(fill="x", pady=(0, 4))
        self.label(heading, "Recent activity", 10, bold=True).pack(side="left")
        self.label(heading, "THIS SESSION", 8, MUTED).pack(side="right")
        for stamp, msg in list(self.activity)[:3]:
            row = tk.Frame(activity, bg=WHITE)
            row.pack(fill="x", pady=1)
            self.label(row, stamp, 8, MUTED, family=self.mono).pack(side="left", padx=(0, 10))
            self.wrapped(row, msg, 9, INK)
        tools = tk.Frame(panel, bg=PAPER)
        tools.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(10, 0))
        for label, func in (("Back up", self.backup), ("Restore backup", self.restore_backup),
                           ("Rebuild index", self.rebuild), ("About", self.about)):
            self.button(tools, label, func).pack(side="left", padx=(0, 8))

    def page_departments(self, page):
        self.dept_page = page
        self.go("Dashboard")

    def about(self):
        messagebox.showinfo("About Slotwise", "Slotwise\nFixed-Length Student Record Management System\n\n"
                            "Advanced Database Management Systems\n64-byte binary slots • linear probing\n\n"
                            f"Working files\n{self.directory}", parent=self.root)

    def pager(self, parent, page, total, limit, callback, unit="items"):
        bar = tk.Frame(parent, bg=parent.cget("bg"))
        bar.pack(fill="x", pady=(5, 0))
        pages = max(1, (total+limit-1)//limit)
        self.label(bar, f"Page {page+1:,} of {pages:,}, {total:,} {unit}", 9, MUTED).pack(side="left")
        for title, n in (("Next", page+1), ("Previous", page-1)):
            button = self.button(bar, title, lambda v=n:callback(v))
            button.configure(width=0)
            button.pack(side="right", padx=(4, 0))
            if n<0 or n>=pages:
                button.state(["disabled"])
        return bar

    def open_records(self, mode="Active"):
        self.mode, self.query, self.page_no = mode, "", 0
        self.go("Records")

    def records(self):
        panel = self.panel
        heading = tk.Frame(panel, bg=PAPER)
        heading.pack(fill="x", pady=(0, 9))
        self.label(heading, "STUDENT DIRECTORY", 8, BLUE, bold=True).pack(side="left")
        self.label(heading, f"{self.stats['active']:,} active / {self.stats['total']:,} physical slots", 9, MUTED).pack(side="right")
        search = tk.Frame(panel, bg=PAPER)
        search.pack(fill="x", pady=(0, 10))
        self.label(search, "Find ID or name", 10).pack(side="left", padx=(0, 7))
        q = tk.StringVar(value=self.query)
        entry = ttk.Entry(search, textvariable=q, width=22)
        entry.pack(side="left", fill="x", expand=True)
        show = tk.BooleanVar(value=self.mode!="Active")
        mode = tk.StringVar(value=self.mode)
        chooser = ttk.Combobox(search, textvariable=mode, values=("All", "Active", "Deleted"), state="readonly", width=7)
        def set_filter(value):
            self.mode = value
            show.set(value!="Active")
            mode.set(value)
            self.page_no = 0
            self.draw_records()
        ttk.Checkbutton(search, text="Show deleted", variable=show,
                        command=lambda:set_filter("All" if show.get() else "Active")).pack(side="left", padx=8)
        chooser.pack(side="left")
        chooser.bind("<<ComboboxSelected>>", lambda e:set_filter(mode.get()))
        def query_changed(*args):
            self.query, self.page_no = q.get(), 0
            self.draw_records()
        self.page_variables.extend((q, show, mode))
        self.page_traces.append((q, q.trace_add("write", query_changed)))
        actions = tk.Frame(panel, bg=PAPER)
        actions.pack(fill="x", pady=(0, 8))
        self.row_buttons = {}
        for name, fn in (("Add", lambda:self.open_form(None)), ("Update", self.edit_selected),
                        ("Delete", lambda:self.flag_selected(False)), ("Restore", lambda:self.flag_selected(True)),
                        ("Compact", self.compact), ("Export CSV", self.export)):
            button = self.button(actions, name, fn, name=="Add")
            if name=="Delete":
                button.configure(style="Danger.TButton")
            button.pack(side="left", padx=(0, 8))
            self.row_buttons[name] = button
        detail = tk.Frame(panel, bg=PALE, padx=14, pady=8)
        detail.pack(side="bottom", fill="x", pady=(7, 0))
        self.detail = self.wrapped(detail, "Select a row to inspect its storage address.", 10, INK)
        self.record_pager = tk.Frame(panel, bg=PAPER)
        self.record_pager.pack(side="bottom", fill="x")
        table = self.card(panel, 0, 0)
        table.pack(fill="both", expand=True)
        table.rowconfigure(0, weight=1)
        table.columnconfigure(0, weight=1)
        self.tree = ttk.Treeview(table, columns=COLS, show="headings", selectmode="browse", height=7)
        self.tree.grid(row=0, column=0, sticky="nsew")
        for key, label, width in zip(COLS, LABELS, (84, 155, 105, 63, 112, 85, 76)):
            self.tree.heading(key, text=label, anchor="w", command=lambda k=key:self.sort_records(k))
            self.tree.column(key, width=width, minwidth=55, anchor="w")
        for orient, cmd, grid in (("vertical", self.tree.yview, dict(row=0, column=1, sticky="ns")),
                                ("horizontal", self.tree.xview, dict(row=1, column=0, sticky="ew"))):
            scroll = ttk.Scrollbar(table, orient=orient, command=cmd)
            scroll.grid(**grid)
            self.tree.configure(**{("y" if orient=="vertical" else "x")+"scrollcommand":scroll.set})
        self.tree.tag_configure("stripe", background="#F3F7F7")
        self.tree.tag_configure("deleted", foreground=RUST, background="#FAEEE9")
        self.tree.bind("<<TreeviewSelect>>", lambda e:self.record_selection())
        self.tree.bind("<Double-1>", lambda e:self.edit_selected() if not self.busy else None)
        self.no_rows = self.label(table, "", 12, MUTED, justify="center", bg=WHITE, padx=18, pady=18)
        self.record_selection()
        self.draw_records()

    def sort_records(self, key):
        if self.busy:
            return
        self.reverse = not self.reverse if self.sort_key==key else False
        self.sort_key, self.page_no = key, 0
        self.draw_records()

    def draw_records(self):
        query, mode = self.query.strip().casefold(), self.mode
        rows, key, reverse = self.rows, self.sort_key, self.reverse

        def filtered_rows():
            result = [row for row in rows
                      if (mode == "All" or bool(row["deleted"]) == (mode == "Deleted"))
                      and (query in str(row["student_id"]) or query in row["name"].casefold())]
            def sort_value(row):
                value = row[key]
                return value.casefold() if isinstance(value, str) else value
            result.sort(key=sort_value, reverse=reverse)
            return result

        if len(rows) < 5000:
            self.show_records(filtered_rows())
            return
        # Search cached rows on the same worker as I/O. Coalesce rapid keystrokes
        # and discard stale results without ever disabling the search entry.
        self.filter_version += 1
        version = self.filter_version
        if self.filter_timer:
            self.root.after_cancel(self.filter_timer)
        if self.filter_running:
            self.filter_timer = None
            return
        def submit():
            self.filter_timer = None
            self.filter_running = True
            self.jobs.put((version, filtered_rows))
        self.filter_timer = self.root.after(60, submit)

    def show_records(self, filtered):
        self.page_no = min(self.page_no, max(0, (len(filtered)-1)//LIMIT))
        for key, label in zip(COLS, LABELS):
            marker = (" ↓" if self.reverse else " ↑") if self.sort_key==key else ""
            self.tree.heading(key, text=label+marker)
        self.tree.delete(*self.tree.get_children())
        for position, r in enumerate(filtered[self.page_no*LIMIT:(self.page_no+1)*LIMIT]):
            vals = [r[k] for k in COLS[:-1]] + ["Deleted" if r["deleted"] else "Active"]
            self.tree.insert("", "end", iid=str(r["slot"]), values=vals, tags=("deleted",) if r["deleted"] else ("stripe",) if position%2 else ())
        if filtered:
            self.no_rows.place_forget()
        else:
            self.no_rows.configure(text="No matching students\nTry a different name, ID or record filter." if self.rows
                                   else "Your student directory starts here\nChoose Add to store the first 64-byte record.")
            self.no_rows.place(relx=.5, rely=.5, anchor="center")
        # Fit the visible page and reserve both sort markers. Keep established
        # widths when sorting/filtering; the scrollbar handles narrower windows.
        cell_font = font.Font(root=self.root, font=self.f(10))
        heading_font = font.Font(root=self.root, font=self.f(10, bold=True))
        items = self.tree.get_children()
        for key, label in zip(COLS, LABELS):
            width = max(heading_font.measure(label+marker) for marker in (" ↑", " ↓"))
            width = max([width] + [cell_font.measure(self.tree.set(item, key)) for item in items])+22
            self.tree.column(key, minwidth=width, width=max(width, self.tree.column(key, "width")))
        for w in self.record_pager.winfo_children():
            w.destroy()
        def page(n):
            self.page_no = n
            self.draw_records()
        self.pager(self.record_pager, self.page_no, len(filtered), LIMIT, page)
        if self.reveal_slot is not None:
            iid = str(self.reveal_slot)
            self.reveal_slot = None
            if self.tree.exists(iid):
                self.tree.selection_set(iid)
                self.tree.see(iid)
        self.record_selection()

    def selected(self):
        selection = self.tree.selection()
        return self.rows[int(selection[0])] if selection else None

    def record_selection(self):
        row = self.selected()
        text = "Select a row to see its slot and byte offset."
        if row:
            self.slot = row["slot"]
            date = datetime.fromtimestamp(row["date_added"]).strftime("%Y-%m-%d")
            text = f"{row['name']} is in slot {row['slot']}.   {row['slot']} × 64 = byte {row['offset']}.   Added {date}."
        self.detail.configure(text=text)
        for label in ("Update", "Delete", "Restore", "Compact"):
            enabled = row and bool(row["deleted"]) == (label in ("Restore", "Compact")) and not self.busy
            self.row_buttons[label].state(["!disabled" if enabled else "disabled"])

    def edit_selected(self):
        row = self.selected()
        if row and not row["deleted"]:
            self.open_form(row)

    def open_form(self, row):
        self.edit = row
        self.go("Add / Edit")

    def flag_selected(self, restore):
        row = self.selected()
        if not row:
            return
        key = row["student_id"]
        verb = "Restore" if restore else "Delete"
        detail = "Return this slot to the active index?" if restore else "The slot can be restored until reuse or compaction."
        if messagebox.askyesno(f"{verb} student", f"{verb} student {key}?\n\n{detail}", parent=self.root):
            fn = self.db.restore_student if restore else self.db.delete_student
            self.change("Updating record state…", lambda:fn(key),
                        f"Student {key} {'restored' if restore else 'deleted'}.")

    def form(self):
        panel = self.panel
        panel.columnconfigure((0, 1), weight=1, uniform="form")
        panel.rowconfigure(0, weight=1)
        top = self.card(panel, 16, 12)
        top.grid(row=0, column=0, sticky="nsew", padx=(0, 6))
        top.columnconfigure(0, weight=1)
        header = tk.Frame(top, bg=WHITE)
        header.grid(row=0, column=0, sticky="ew")
        self.section(header, "01", "Student details")
        self.entries = {}
        first = None
        hints = ("Whole number · permanent", "24 UTF-8 bytes", "12 UTF-8 bytes",
                 "0.00–4.00", "12 bytes · digits, optional +")
        for i, (key, label, hint) in enumerate(zip(COLS[:5], LABELS[:5], hints)):
            box = tk.Frame(top, bg=WHITE)
            box.grid(row=i+1, column=0, sticky="ew", pady=(0, 10))
            line = tk.Frame(box, bg=WHITE)
            line.pack(fill="x", pady=(0, 4))
            tk.Frame(line, width=4, height=14, bg=COLORS[i+1][0]).pack(side="left", padx=(0, 7))
            self.label(line, label, 10, bold=True).pack(side="left")
            self.label(line, hint, 8, MUTED).pack(side="right")
            entry = ttk.Entry(box, width=17, font=self.f(11))
            entry.pack(fill="x")
            if self.edit:
                entry.insert(0, self.edit[key])
                if key=="student_id":
                    entry.state(["readonly"])
            if first is None and not entry.instate(["readonly"]):
                first = entry
            self.entries[key] = entry
            entry.bind("<Return>", lambda e:self.save_form() if not self.busy else None)
        first.focus_set()
        controls = tk.Frame(top, bg=WHITE)
        controls.grid(row=6, column=0, sticky="ew", pady=(4, 0))
        self.button(controls, "Save changes" if self.edit else "Save student", self.save_form, True).pack(side="left")
        self.button(controls, "Cancel", lambda:self.open_records()).pack(side="left", padx=8)
        self.form_error = self.label(top, "", 9, RUST, wraplength=280, justify="left")
        self.form_error.grid(row=7, column=0, sticky="ew", pady=(8, 0))
        self.form_error.bind("<Configure>", lambda e:self.form_error.configure(wraplength=max(1, e.width-4)))
        disk = self.card(panel, 16, 12)
        disk.grid(row=0, column=1, sticky="nsew", padx=(6, 0))
        self.section(disk, "02", "Record blueprint")
        self.label(disk, "64 bytes. One fixed slot.", 16, bold=True).pack(anchor="w", pady=(0, 5))
        self.wrapped(disk, "A live byte preview of your inputs. Pale cells mark padding or incomplete values.", 9)
        grid = tk.Canvas(disk, bg=WHITE, height=200, width=100, highlightthickness=0)
        grid.pack(fill="x", pady=(12, 8))
        legend = tk.Frame(disk, bg=WHITE)
        legend.pack(fill="x")
        legend.columnconfigure((0, 1), weight=1, uniform="legend")
        for i, (_, _, start, width) in enumerate(FIELDS):
            item = tk.Frame(legend, bg=WHITE)
            item.grid(row=i//2, column=i%2, sticky="ew", pady=3)
            tk.Frame(item, width=7, height=7, bg=COLORS[i][0]).pack(side="left", padx=(0, 5))
            self.label(item, f"{SHORT[i]} · {width} B", 9, MUTED).pack(side="left")
        tk.Frame(disk, bg=LINE, height=1).pack(fill="x", pady=9)
        self.wrapped(disk, "Date added is preserved." if self.edit else "Date added is assigned when you save.", 9)
        self.wrapped(disk, "Integers use little-endian byte order.", 9)
        def paint(event=None):
            grid.delete("all")
            data = self.preview_bytes()
            unit, tall = (grid.winfo_width()-1)/8, 25
            for byte in range(SIZE):
                field = field_at(byte)
                strong, tint = COLORS[field]
                x, y = byte%8*unit, byte//8*tall
                known = data[byte] is not None
                grid.create_rectangle(x+1, y+1, x+unit-1, y+tall-1, outline="",
                                      fill=strong if known else tint)
                grid.create_text(x+unit/2, y+tall/2, text=f"{data[byte]:02X}" if known else "··", 
                                 fill=WHITE if known else strong, font=self.f(9, self.mono))
        grid.bind("<Configure>", paint)
        for entry in self.entries.values():
            entry.bind("<KeyRelease>", paint, add="+")
            for event in ("<<Paste>>", "<<Cut>>"):
                entry.bind(event, lambda e:self.later(1, paint), add="+")

    def save_form(self):
        values = {k:w.get() for k, w in self.entries.items()}
        try:
            row = validate_record(values)
            if not self.edit and any(r["student_id"]==row["student_id"] for r in self.rows):
                raise ValueError("Student ID already belongs to an active or deleted record.")
        except ValueError as exc:
            self.form_error.configure(text=str(exc))
            self.notify(str(exc), True)
            return
        if self.edit:
            key = self.edit["student_id"]
            values.pop("student_id")
            action = lambda:self.db.update_student(key, values)
            verb = "updated"
        else:
            deleted = next((r for r in self.rows if r["deleted"]), None)
            if deleted and not messagebox.askyesno("Reuse deleted slot",
                    f"Slot {deleted['slot']} contains deleted ID {deleted['student_id']}. "
                    "Saving will permanently overwrite that student. Continue?", parent=self.root):
                return
            action = lambda:self.db.insert_student(values)
            verb = "saved"
        def done(result):
            self.slot = result["slot"]
            self.edit = None
            self.mode, self.query = "Active", ""
            self.sort_key, self.reverse = "offset", False
            active_before = sum(1 for row in self.rows if row["slot"] < self.slot and not row["deleted"])
            self.page_no = active_before // LIMIT
            self.reveal_slot = self.slot
            self.go("Records")
        self.change("Writing student record…", action,
                    lambda r:f"Student {r['student_id']} {verb} at byte {r['offset']}.", done)

    def hex_view(self):
        panel = self.panel
        total = len(self.rows)
        self.slot = min(self.slot, max(0, total-1))
        bar = self.card(panel, 12, 10)
        bar.pack(fill="x")
        self.label(bar, "Physical slot", 10, bold=True).pack(side="left")
        slot_text = tk.StringVar(value=str(self.slot) if total else "")
        self.page_variables.append(slot_text)
        select = ttk.Entry(bar, textvariable=slot_text, width=8)
        select.pack(side="left", padx=7)
        def jump(to=None):
            try:
                n = int(slot_text.get()) if to is None else to
                if not 0<=n<total:
                    raise ValueError
            except ValueError:
                self.notify("Enter an allocated physical slot number.", True)
                return
            self.slot = n
            self.go("Hex Viewer")
        select.bind("<Return>", lambda e:jump() if not self.busy else None)
        for title, fn, enabled in (("Inspect", jump, total), ("Previous", lambda:jump(self.slot-1), self.slot>0),
                                 ("Next", lambda:jump(self.slot+1), self.slot+1<total)):
            btn = self.button(bar, title, fn)
            btn.pack(side="left", padx=(0, 4))
            if not enabled:
                btn.state(["disabled"])
        self.label(bar, f"{total:,} allocated", 9, MUTED).pack(side="right")
        if not total:
            self.empty("No allocated bytes", "Add a student to inspect the first 64-byte record.")
            return
        heading = self.wrapped(panel, "Reading record…", 12, INK, bold=True)
        heading.pack_configure(pady=(12, 6))
        block = self.card(panel, 8, 8)
        block.pack(fill="both", expand=True)
        viewer = tk.Text(block, bg=WHITE, fg=FAINT, insertwidth=0, height=8, width=1, wrap="none",
                         font=self.f(10.5, self.mono), relief="flat", borderwidth=0, highlightthickness=0,
                         padx=8, pady=4, spacing1=2, spacing3=2, cursor="hand2", exportselection=False)
        viewer.grid(row=0, column=0, sticky="nsew")
        block.rowconfigure(0, weight=1)
        block.columnconfigure(0, weight=1)
        ys = ttk.Scrollbar(block, command=viewer.yview)
        xs = ttk.Scrollbar(block, orient="horizontal", command=viewer.xview)
        ys.grid(row=0, column=1, sticky="ns")
        xs.grid(row=1, column=0, sticky="ew")
        viewer.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
        viewer.tag_configure("record", foreground=INK)
        for i, (strong, tint) in enumerate(COLORS):
            viewer.tag_configure(f"tint{i}", background=tint, foreground=INK)
        viewer.tag_configure("legend", foreground=MUTED)
        decoder = self.card(panel, 12, 10)
        decoder.pack(fill="x", pady=(10, 0))
        field_bar = tk.Frame(decoder, bg=WHITE)
        field_bar.pack(fill="x", pady=(0, 3))
        self.label(field_bar, "Inspect field", 10, bold=True).pack(side="left")
        fields = ttk.Combobox(field_bar, values=[f[1] for f in FIELDS], state="readonly", width=17)
        fields.current(self.hex_field)
        fields.pack(side="left", padx=9)
        strip = tk.Canvas(decoder, height=30, cursor="hand2", bg=WHITE, highlightthickness=0)
        strip.pack(fill="x", pady=(3, 2))
        info = self.wrapped(decoder, "", 10, INK)
        info.pack_configure(pady=(2, 0))
        selected_slot = self.slot
        start_slot = max(0, selected_slot-1)
        def fetch():
            return [self.db.read_slot(i) for i in range(start_slot, min(total, selected_slot+2))]
        def display(records):
            row, raw = records[selected_slot-start_slot]
            heading.configure(text=f"Slot {selected_slot} holds student {row['student_id']}, {row['name']} "
                                   f"({'deleted' if row['deleted'] else 'active'})")
            line_map = {}
            strip_font = font.Font(root=self.root, font=self.f(9))
            def byte_strip(event=None):
                strip.delete("all")
                unit = strip.winfo_width()/SIZE
                for i, (_, _, begin, length) in enumerate(FIELDS):
                    strong, tint = COLORS[i]
                    selected = i == self.hex_field
                    strip.create_rectangle(begin*unit+1, 2, (begin+length)*unit-1, 28,
                                           fill=strong if selected else tint, outline="")
                    if strip_font.measure(SHORT[i]) < length*unit-4:
                        strip.create_text((begin+length/2)*unit, 15, text=SHORT[i], font=self.f(9),
                                          fill=WHITE if selected else INK)
            def strip_click(event):
                if not self.busy:
                    byte = min(SIZE-1, max(0, event.x*SIZE//max(1, strip.winfo_width())))
                    fields.current(next(i for i, (_, _, s, w) in enumerate(FIELDS) if s<=byte<s+w))
                    paint()
            strip.bind("<Configure>", byte_strip)
            strip.bind("<Button-1>", strip_click)
            def paint(*args):
                self.hex_field = fields.current()
                byte_strip()
                key, label, start, width = FIELDS[self.hex_field]
                viewer.tag_configure("field", background=COLORS[self.hex_field][0], foreground=WHITE)
                viewer.configure(state="normal")
                viewer.delete("1.0", "end")
                viewer.insert("end", "OFFSET      "+" ".join(f"{i:02X}" for i in range(16))+"   ASCII\n", "legend")
                for rec, chunk in records:
                    for n in range(0, SIZE, 16):
                        tag = "record" if rec["slot"]==selected_slot else ""
                        line = int(viewer.index("end-1c").split(".")[0])
                        line_map[line] = (rec["slot"], n)
                        viewer.insert("end", f"{rec['offset']+n:08X}    ", tag)
                        for j, b in enumerate(chunk[n:n+16]):
                            here = field_at(n+j)
                            paint_tag = "" if not tag else "field" if here==self.hex_field else f"tint{here}"
                            joined = j<15 and field_at(n+j+1)==here
                            viewer.insert("end", f"{b:02X}", paint_tag)
                            viewer.insert("end", " ", paint_tag if joined else tag)
                        ascii_part = "".join(chr(b) if 32<=b<=126 else "." for b in chunk[n:n+16])
                        viewer.insert("end", "  "+ascii_part+"\n", tag)
                    viewer.insert("end", "\n")
                viewer.configure(state="disabled")
                viewer.see(f"{2+(selected_slot-start_slot)*5+start//16}.0")
                part = raw[start:start+width]
                value = row.get(key, "00 00 00")
                extra = ""
                if key in ("name", "department", "phone"):
                    extra = f", then {width-len(part.rstrip(bytes(1)))} padding bytes of 00"
                if key=="cgpa":
                    value = f"{row[key]} (stored integer {int(row[key].replace('.', ''))})"
                info.configure(text=f"Bytes {start} to {start+width-1} of the record, {width} in total. Starts at file offset {row['offset']+start}.\n"
                                    f"{label} = {value}{extra}")
            def click(event):
                line, col = map(int, viewer.index(f"@{event.x},{event.y}").split("."))
                target = line_map.get(line)
                if not target or self.busy:
                    return
                if target[0]!=selected_slot:
                    jump(target[0])
                elif 12<=col<60:
                    byte = target[1]+(col-12)//3
                    fields.current(next(i for i, (_, _, s, w) in enumerate(FIELDS) if s<=byte<s+w))
                    paint()
            fields.bind("<<ComboboxSelected>>", paint)
            viewer.bind("<Button-1>", click)
            paint()
        self.run("Reading physical bytes…", fetch, display)

    def empty(self, title, message):
        empty = self.card(self.panel, 20, 18)
        empty.pack(fill="x", pady=14)
        self.section(empty, "00", "No physical records")
        self.label(empty, title, 20, bold=True).pack(anchor="w")
        self.wrapped(empty, message, 10)
        self.button(empty, "Register a student", lambda:self.open_form(None), True).pack(anchor="w", pady=(14, 0))
        schema = self.card(self.panel, 20, 16)
        schema.pack(fill="x")
        self.section(schema, "64 B", "Record layout reference")
        self.wrapped(schema, "Every saved student uses this layout. Byte positions are relative to the start of a slot.", 9)
        grid = tk.Frame(schema, bg=WHITE)
        grid.pack(fill="x", pady=(12, 0))
        grid.columnconfigure((0, 1, 2, 3), weight=1, uniform="schema")
        for i, (_, _, start, width) in enumerate(FIELDS):
            cell = tk.Frame(grid, bg=COLORS[i][1], padx=10, pady=8)
            cell.grid(row=i//4, column=i%4, sticky="nsew", padx=3, pady=3)
            self.label(cell, SHORT[i], 10, COLORS[i][0], bold=True).pack(anchor="w")
            self.label(cell, f"{start:02}–{start+width-1:02} · {width} B", 9, MUTED, family=self.mono).pack(anchor="w")

    def storage_map(self):
        panel = self.panel
        panel.columnconfigure(0, weight=1, uniform="map")
        panel.columnconfigure(1, weight=1, uniform="map")
        panel.rowconfigure(1, weight=1)
        summary = tk.Frame(panel, bg=PAPER)
        summary.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 10))
        self.label(summary, f"{self.stats['total']:,} ALLOCATED SLOTS  /  {self.stats['size']:,} BYTES", 9, BLUE, bold=True).pack(side="left")
        self.label(summary, "Select a slot · use ← → to move", 9, MUTED).pack(side="right")
        left = self.card(panel, 14, 12)
        left.grid(row=1, column=0, sticky="nsew", padx=(0, 6))
        right = self.card(panel, 14, 12)
        right.grid(row=1, column=1, sticky="nsew", padx=(6, 0))
        self.section(left, "01", "Physical slots")
        self.key(left, (("Active", TEAL), ("Deleted", RUST), ("Not used yet", GREY))).pack(anchor="w", pady=(3, 0))
        self.slot_info = self.wrapped(left, "", 10, INK)
        self.slot_info.pack_configure(side="bottom", pady=(8, 0))
        total = len(self.rows)
        # Always show at least one unallocated position, even at a page boundary.
        positions = (total//32+1)*32
        self.map_page = min(self.map_page, (positions-1)//32)
        paging = tk.Frame(left, bg=WHITE)
        paging.pack(side="bottom", fill="x")
        def page(n):
            self.map_page = n
            self.slot = n*32
            self.go("Storage Map")
        self.pager(paging, self.map_page, positions, 32, page, "positions")
        canvas = tk.Canvas(left, bg=WHITE, height=180, width=160, highlightthickness=0, takefocus=1, cursor="hand2")
        id_font = font.Font(root=self.root, font=self.f(8, self.mono))
        canvas.pack(fill="both", expand=True, pady=(8, 3))
        def draw(event=None):
            canvas.delete("all")
            width, height = canvas.winfo_width(), canvas.winfo_height()
            columns = 4 if width<560 else 8
            lines = 32//columns
            cell_w, cell_h = width/columns, height/lines
            for i in range(32):
                slot = self.map_page*32+i
                x, y = i%columns*cell_w, i//columns*cell_h
                row = self.rows[slot] if slot<total else None
                color = GREY if row is None else RUST if row["deleted"] else TEAL
                tag = f"slot{slot}"
                canvas.create_rectangle(x+2, y+2, x+cell_w-2, y+cell_h-2, fill=color,
                                        outline=BLUE if slot==self.slot else LINE if row is None else WHITE,
                                        width=3 if slot==self.slot else 1, tags=tag)
                name = str(row['student_id']) if row else ""
                show_id = row and cell_h>=34 and id_font.measure(name)<cell_w-6
                canvas.create_text(x+cell_w/2, y+cell_h/2-(7 if show_id else 0), text=str(slot),
                                   font=self.f(10, bold=True), fill=WHITE if row else MUTED, tags=tag)
                if show_id:
                    canvas.create_text(x+cell_w/2, y+cell_h/2+9, text=name, font=self.f(8, self.mono),
                                       fill=WHITE, tags=tag)
                canvas.tag_bind(tag, "<Button-1>", lambda e, s=slot:choose(s))
            row = self.rows[self.slot] if self.slot<total else None
            if row:
                self.slot_info.configure(text=f"Slot {self.slot} × 64 = byte {row['offset']}\n"
                                         f"{row['name']}, ID {row['student_id']}, {'deleted' if row['deleted'] else 'active'}")
            else:
                self.slot_info.configure(text=f"Slot {self.slot} × 64 = byte {self.slot*SIZE}\nUnallocated, takes no space yet")
        def choose(slot):
            if self.busy:
                return
            self.slot = max(self.map_page*32, min(slot, self.map_page*32+31))
            canvas.focus_set()
            draw()
            shapes = canvas.find_withtag(f"slot{self.slot}")
            if shapes:
                canvas.itemconfigure(shapes[0], outline=BLUE, width=4)
                self.later(200, draw)
        self.map_choose = choose
        canvas.bind("<Configure>", draw)
        for event, delta in (("<Left>", -1), ("<Right>", 1)):
            canvas.bind(event, lambda e, d=delta:choose(self.slot+d))
        self.section(right, "02", "Seek visualizer")
        self.label(right, "Student ID", 9, MUTED).pack(anchor="w", pady=(0, 4))
        seekbar = tk.Frame(right, bg=WHITE)
        seekbar.pack(fill="x")
        self.seek_entry = ttk.Entry(seekbar, width=9)
        self.seek_entry.pack(side="left", fill="x", expand=True, padx=(0, 4))
        self.seek_entry.insert(0, self.trace_key)
        self.seek_entry.bind("<Return>", lambda e:self.seek() if not self.busy else None)
        self.button(seekbar, "Seek", self.seek, True).pack(side="right")
        buckets_used = f"Hash index: start at bucket  ID % {self.stats['buckets']:,}"
        self.wrapped(right, buckets_used, 10, INK, bold=True).pack_configure(pady=(10, 0))
        self.wrapped(right, "Outlined buckets were checked by the lookup.", 9)
        self.probed = self.probe_path()
        bucket_height = min(144, max(48, ((self.stats["buckets"]+7)//8)*36))
        buckets = tk.Canvas(right, bg=WHITE, height=bucket_height, width=100,
                            highlightthickness=0)
        buckets.pack(fill="x", pady=(5, 0))
        self.show_probes = lambda:self.draw_buckets(buckets, self.probed)
        buckets.bind("<Configure>", lambda e:self.show_probes())
        if self.stats["buckets"] > 128:
            self.wrapped(right, "First 128 buckets shown; the trace includes every probe.", 8)
        tracebox = tk.Frame(right, bg=PAPER)
        tracebox.pack(fill="both", expand=True, pady=(8, 0))
        self.trace_view = tk.Text(tracebox, width=12, height=4, wrap="word", font=self.f(10, self.mono),
                                  bg=NAV, fg="#DFEAEF", relief="flat", highlightthickness=0,
                                  padx=9, pady=8, spacing3=4)
        s = ttk.Scrollbar(tracebox, command=self.trace_view.yview)
        s.pack(side="right", fill="y")
        self.trace_view.configure(yscrollcommand=s.set)
        self.trace_view.pack(fill="both", expand=True)
        self.trace_view.insert("end", "\n".join(self.trace_steps) or "READY FOR LOOKUP\n\nStudent ID\n  → hash bucket\n  → byte offset\n  → 64-byte record\n\nEnter an ID to trace the real search.")
        self.trace_view.configure(state="disabled")

    def probe_path(self):
        return {int(step.split()[1]) for step in self.trace_steps if step.startswith("Bucket ")}

    def seek(self):
        key = self.seek_entry.get().strip()
        self.trace_key = key
        def work():
            trace = []
            row = self.db.search_student(key, trace)
            return row, trace
        def done(result):
            row, steps = result
            self.trace_steps = []
            if row:
                self.map_page, self.slot = row["slot"]//32, row["slot"]
            self.go("Storage Map")
            view = self.trace_view
            view.configure(state="normal")
            view.delete("1.0", "end")
            view.configure(state="disabled")
            self.trace_steps = steps
            self.probed = self.probe_path()
            self.show_probes()
            # Replay completed I/O. Batch long collision chains to limit animation time.
            batch = max(1, (len(steps)+11)//12)
            def reveal(start):
                view.configure(state="normal")
                view.insert("end", "\n".join(steps[start:start+batch])+"\n")
                view.see("end")
                view.configure(state="disabled")
                if start+batch<len(steps):
                    self.later(110, lambda:reveal(start+batch))
                elif row:
                    self.map_choose(row["slot"])
            reveal(0)
        self.run("Looking up student ID…", work, done)

    def compact(self):
        row = self.selected()
        if not row or not row["deleted"]:
            return
        key = row["student_id"]
        if messagebox.askyesno("Compact students.dat",
                f"Permanently remove deleted student {key} and recalculate later offsets?", parent=self.root):
            self.change("Compacting and verifying records…", lambda:self.db.compact_file(key),
                        f"Compacted student {key} · reclaimed {SIZE} bytes.")

    def export(self):
        include = False
        if self.stats["deleted"]:
            include = messagebox.askyesnocancel("Export CSV", "Include deleted records in the export?",
                                                default="no", parent=self.root)
            if include is None:
                return
        path = filedialog.asksaveasfilename(parent=self.root, defaultextension=".csv",
                filetypes=[("CSV spreadsheet", "*.csv")], initialfile="students.csv", confirmoverwrite=True)
        if path:
            overwrite = Path(path).exists()
            self.run("Writing CSV…", lambda:self.db.export_csv(path, include, overwrite),
                     lambda n:self.report(f"Exported {n:,} records."))

    def report(self, message):
        self.log(message)
        self.notify(message)
        if self.page=="Dashboard":
            self.go("Dashboard")

    def backup(self):
        parent = filedialog.askdirectory(title="Select a parent folder for the new backup",
                initialdir=self.directory.parent/"backups", parent=self.root)
        if parent:
            self.run("Verifying backup files…", lambda:self.db.backup_database(parent),
                     lambda path:self.report(f"Backup created · {path.name}"))

    def restore_backup(self):
        folder = filedialog.askdirectory(title="Select a Slotwise backup folder", parent=self.root,
                                          initialdir=self.directory.parent/"backups")
        if folder and messagebox.askyesno("Replace working database",
                f"Replace current records with the validated backup from\n{folder}?", parent=self.root):
            self.change("Validating and restoring backup…", lambda:self.db.restore_database(folder),
                        lambda rebuilt:"Backup restored" + (" · index rebuilt." if rebuilt else "."))

    def rebuild(self):
        self.change("Scanning records and rebuilding index…", self.db.rebuild_index, "Active index rebuilt.")
