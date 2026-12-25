"""Slotwise desktop interface. The worker owns the database; Tk owns all widgets."""
import queue
import threading
import tkinter as tk
from collections import deque
from datetime import datetime
from pathlib import Path
from tkinter import filedialog, font, messagebox, ttk

from record import FIELDS, SIZE, validate_record
from storage import StudentStorage

INK = "#172D3B"
TEAL = "#377F75"
RUST = "#D47B5B"
PAPER = "#F3EFE6"
WHITE = "#FFFFFF"
MUTED = "#536B70"
LINE = "#D4D7CF"
GREY = "#B9B9B2"
PALE = "#DAEBE4"
PAGES = ("Dashboard", "Records", "Add / Edit", "Hex Viewer", "Storage Map")
COLS = ("student_id", "name", "department", "cgpa", "phone", "offset", "deleted")
LABELS = ("Student ID", "Name", "Department", "CGPA", "Phone", "Offset", "Status")
LIMIT = 100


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
        self.sans = "Segoe UI" if "Segoe UI" in families else fallback
        self.serif = next((f for f in ("Georgia", "DejaVu Serif", "Times") if f in families), self.sans)
        self.mono = "Consolas" if "Consolas" in families else font.nametofont("TkFixedFont").actual("family")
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

    def styles(self):
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure(".", font=(self.sans, 10), background=PAPER, foreground=INK)
        style.configure("TButton", background=WHITE, padding=(9, 6), bordercolor=LINE, relief="flat")
        style.map("TButton", background=[("disabled", PAPER), ("pressed", LINE), ("active", PALE)],
                  foreground=[("disabled", MUTED)])
        style.configure("Accent.TButton", background=TEAL, foreground=WHITE, bordercolor=TEAL)
        style.map("Accent.TButton", background=[("disabled", GREY), ("pressed", INK), ("active", "#286B61")])
        style.configure("TEntry", fieldbackground=WHITE, bordercolor=LINE, padding=6)
        style.configure("TCombobox", padding=4, fieldbackground=WHITE, arrowsize=13)
        style.configure("Treeview", fieldbackground=WHITE, background=WHITE,
                        foreground=INK, rowheight=30, borderwidth=0)
        # Tk adds a 4 px inset to data cells before applying their style padding.
        # Both the heading and cell text therefore start 8 px into each column.
        style.configure("Treeview.Cell", padding=(4, 0))
        style.configure("Treeview.Heading", background="#E7EAE2", foreground=INK,
                        font=(self.sans, 10, "bold"), padding=(8, 6), borderwidth=0, relief="flat")
        style.map("Treeview", background=[("selected", TEAL)], foreground=[("selected", WHITE)])
        style.configure("Horizontal.TProgressbar", background=TEAL, troughcolor=PAPER)

    def label(self, parent, text, size=10, color=INK, bg=None, family=None, bold=False, **kw):
        return tk.Label(parent, text=text, fg=color, bg=bg or parent.cget("bg"),
                        font=(family or self.sans, size, "bold" if bold else "normal"),
                        anchor="w", **kw)

    def button(self, parent, text, command, accent=False):
        return ttk.Button(parent, text=text, command=command, style="Accent.TButton" if accent else "TButton")

    def shell(self):
        root = self.root
        root.columnconfigure(1, weight=1)
        root.rowconfigure(0, weight=1)
        side = tk.Frame(root, bg=INK, width=177)
        side.grid(row=0, column=0, rowspan=2, sticky="nsew")
        side.pack_propagate(False)
        logo = tk.Canvas(side, height=75, bg=INK, highlightthickness=0)
        logo.pack(fill="x", pady=(12, 3))
        for i, color in enumerate((RUST, "#95C9B8", WHITE)):
            x, y = 20+4*i, 41-8*i
            logo.create_polygon(x, y, x+22, y, x+17, y+6, x-5, y+6, fill=color)
        logo.create_text(57, 36, text="Slotwise", anchor="w", font=(self.serif, 19, "bold"), fill=WHITE)
        self.label(side, "DATABASE WORKSPACE", 8, "#AFC6C8", bold=True).pack(anchor="w", padx=17, pady=(11, 9))
        self.nav = {}
        for page in PAGES:
            line = tk.Frame(side, bg=INK)
            line.pack(fill="x", padx=(0, 8), pady=1)
            mark = tk.Frame(line, width=4, bg=INK)
            mark.pack(side="left", fill="y")
            b = tk.Button(line, text=page, anchor="w", relief="flat", bd=0, highlightthickness=0,
                          bg=INK, fg=WHITE, activeforeground=WHITE, activebackground="#2A4957",
                          font=(self.sans, 11), padx=14, pady=9, command=lambda p=page:self.go(p))
            b.pack(side="left", expand=True, fill="x")
            b.bind("<Enter>", lambda e, p=page:self.nav_color(p, True))
            b.bind("<Leave>", lambda e, p=page:self.nav_color(p, False))
            self.nav[page] = (mark, b)
        self.label(side, "Fixed-length storage", 10, "#CADEDD").pack(side="bottom", anchor="w", padx=17, pady=14)
        shell = tk.Frame(root, bg=PAPER)
        shell.grid(row=0, column=1, sticky="nsew")
        shell.columnconfigure(0, weight=1)
        shell.rowconfigure(2, weight=1)
        head = tk.Frame(shell, bg=PAPER)
        head.grid(row=0, column=0, sticky="ew", padx=22, pady=(17, 10))
        self.title = self.label(head, "Opening database", 24, family=self.serif)
        self.title.pack(side="left")
        self.file_tag = self.label(head, "students.dat  /  64 B", 10, TEAL, family=self.mono)
        self.file_tag.pack(side="right", pady=5)
        tk.Frame(shell, bg=INK, height=2).grid(row=1, column=0, sticky="ew", padx=22)
        self.body = tk.Frame(shell, bg=PAPER)
        self.body.grid(row=2, column=0, sticky="nsew", padx=22, pady=(14, 12))
        foot = tk.Frame(root, bg="#E6E7DD")
        foot.grid(row=1, column=1, sticky="ew")
        self.status = self.label(foot, "Opening storage…", 9, MUTED)
        self.status.pack(side="left", padx=14, pady=5)
        self.progress = ttk.Progressbar(foot, length=110, mode="indeterminate")
        self.toast = self.label(foot, "", 9, WHITE, bg=TEAL, padx=10, pady=4)

    def nav_color(self, page, hover=False):
        mark, button = self.nav[page]
        mark.configure(bg=RUST if page == self.page else INK)
        button.configure(bg="#284954" if page == self.page or hover else INK)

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
                elif isinstance(widget, tk.Button) and widget["state"] != "disabled":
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
        self.toast.configure(text=message, bg="#923F32" if error else TEAL, wraplength=650)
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
        return rows, self.db.get_storage_statistics(rows)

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

    def dashboard(self):
        panel = self.panel
        panel.columnconfigure(0, weight=3)
        panel.columnconfigure(1, weight=2)
        panel.rowconfigure(1, weight=1)
        band = tk.Frame(panel, bg=INK)
        band.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 12))
        for col, (label, key) in enumerate((("Physical slots", "total"), ("Active records", "active"),
                                          ("Deleted records", "deleted"), ("File bytes", "size"),
                                          ("Mean CGPA", "average"))):
            band.columnconfigure(col, weight=1, uniform="metrics")
            metric = tk.Frame(band, bg=INK)
            metric.grid(row=0, column=col, sticky="ew", padx=12, pady=10)
            caption = self.label(metric, label, 9, "#B4C9C9")
            caption.pack(anchor="w")
            value = self.stats[key]
            number = self.label(metric, f"{value:,}" if isinstance(value, int) else value, 20, WHITE,
                                family=self.mono)
            number.pack(anchor="w")
            if key in ("active", "deleted"):
                for widget in (metric, caption, number):
                    widget.configure(cursor="hand2")
                    widget.bind("<Button-1>", lambda e, k=key:self.open_records(k.title()))
                metric.configure(takefocus=1, highlightthickness=1, highlightbackground=INK)
                metric.bind("<Return>", lambda e, k=key:self.open_records(k.title()))
        chart = tk.Frame(panel, bg=WHITE, padx=12, pady=12)
        chart.grid(row=1, column=0, sticky="nsew", padx=(0, 8))
        self.label(chart, "Students by department", 15, family=self.serif).pack(anchor="w")
        self.label(chart, "Active enrollment", 9, MUTED).pack(anchor="w")
        bars = tk.Canvas(chart, bg=WHITE, highlightthickness=0, height=100)
        bars.pack(fill="both", expand=True)
        departments = sorted(self.stats["departments"].items(), key=lambda pair:(-pair[1], pair[0]))
        department_font = font.Font(root=self.root, family=self.sans, size=10)
        count_font = font.Font(root=self.root, family=self.mono, size=9)
        self.dept_page = min(self.dept_page, max(0, (len(departments)-1)//5))
        def draw(event):
            bars.delete("all")
            entries = departments[self.dept_page*5:(self.dept_page+1)*5]
            if not entries:
                bars.create_text(4, 25, text="No active students yet.", fill=MUTED, anchor="w", font=(self.sans, 10))
                return
            step = min(40, max(18, (event.height-10)//len(entries)))
            bar_start = max(department_font.measure(dept) for dept, _ in entries)+12
            count_space = max(count_font.measure(str(count)) for _, count in entries)+12
            for i, (dept, count) in enumerate(entries):
                y = 10+i*step
                width = max(1, (event.width-bar_start-count_space)*count/departments[0][1])
                bars.create_text(2, y+6, text=dept, anchor="w", fill=INK, font=(self.sans, 10))
                bars.create_rectangle(bar_start, y, bar_start+width, y+12, fill=TEAL, outline="")
                bars.create_text(bar_start+width+7, y+6, text=str(count), anchor="w", fill=INK, font=(self.mono, 9))
        bars.bind("<Configure>", draw)
        if not departments:
            self.button(chart, "Register a student", lambda:self.open_form(None), True).pack(anchor="w")
        if len(departments)>5:
            self.pager(chart, self.dept_page, len(departments), 5, self.page_departments)
        right = tk.Frame(panel, bg=PAPER, padx=8)
        right.grid(row=1, column=1, sticky="nsew")
        self.label(right, "Physical allocation", 15, family=self.serif).pack(anchor="w")
        track = tk.Canvas(right, bg=GREY, height=19, highlightthickness=0)
        track.pack(fill="x", pady=(12, 6))
        def allocation(event):
            track.delete("all")
            if self.stats["total"]:
                cut = event.width*self.stats["active"]/self.stats["total"]
                track.create_rectangle(0, 0, event.width, 17, fill=RUST, width=0)
                track.create_rectangle(0, 0, cut, 17, fill=TEAL, width=0)
        track.bind("<Configure>", allocation)
        self.label(right, f"{self.stats['active']:,} active   /   {self.stats['deleted']:,} reusable", 10,
                   family=self.mono).pack(anchor="w")
        tk.Frame(right, bg=LINE, height=1).pack(fill="x", pady=(13, 8))
        self.label(right, "Hash index", 14, family=self.serif).pack(anchor="w")
        for label, value in (("Occupied buckets", self.stats["active"]), ("Capacity", self.stats["buckets"]),
                            ("Tombstones", self.stats["tombstones"])):
            pair = tk.Frame(right, bg=PAPER)
            pair.pack(fill="x")
            self.label(pair, label, 9, MUTED).pack(side="left")
            self.label(pair, f"{value:,}", 10, family=self.mono).pack(side="right")
        self.button(right, "Inspect storage map", lambda:self.go("Storage Map")).pack(anchor="w", pady=(8, 0))
        activity = tk.Frame(panel, bg=PAPER)
        activity.grid(row=2, column=0, columnspan=2, sticky="ew", pady=(12, 0))
        self.label(activity, "Recent activity", 15, family=self.serif).pack(anchor="w")
        for stamp, msg in list(self.activity)[:3]:
            row = tk.Frame(activity, bg=PAPER)
            row.pack(fill="x", pady=1)
            self.label(row, stamp, 9, MUTED, family=self.mono).pack(side="left", padx=(0, 14))
            self.label(row, msg, 10).pack(side="left")
        tools = tk.Frame(panel, bg=PAPER)
        tools.grid(row=3, column=0, columnspan=2, sticky="ew", pady=(12, 0))
        for label, func in (("Back up", self.backup), ("Restore backup", self.restore_backup),
                           ("Rebuild index", self.rebuild), ("About", self.about)):
            self.button(tools, label, func).pack(side="left", padx=(0, 5))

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
        self.label(bar, f"Page {page+1:,} of {pages:,}   ·   {total:,} {unit}", 9, MUTED).pack(side="left")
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
        search = tk.Frame(panel, bg=PAPER)
        search.pack(fill="x", pady=(0, 8))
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
            button.pack(side="left", padx=(0, 4))
            self.row_buttons[name] = button
        detail = tk.Frame(panel, bg=INK, padx=12, pady=7)
        detail.pack(side="bottom", fill="x", pady=(7, 0))
        self.detail = self.label(detail, "", 10, WHITE, family=self.mono)
        self.detail.pack(anchor="w")
        self.record_pager = tk.Frame(panel, bg=PAPER)
        self.record_pager.pack(side="bottom", fill="x")
        table = tk.Frame(panel, bg=WHITE)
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
        self.tree.tag_configure("deleted", foreground="#924D39", background="#FBF2EB")
        self.tree.bind("<<TreeviewSelect>>", lambda e:self.record_selection())
        self.tree.bind("<Double-1>", lambda e:self.edit_selected() if not self.busy else None)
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
        for r in filtered[self.page_no*LIMIT:(self.page_no+1)*LIMIT]:
            vals = [r[k] for k in COLS[:-1]] + ["Deleted" if r["deleted"] else "Active"]
            self.tree.insert("", "end", iid=str(r["slot"]), values=vals, tags=("deleted",) if r["deleted"] else ())
        # Fit the visible page and reserve both sort markers. Keep established
        # widths when sorting/filtering; the scrollbar handles narrower windows.
        cell_font = font.Font(root=self.root, family=self.sans, size=10)
        heading_font = font.Font(root=self.root, family=self.sans, size=10, weight="bold")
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
        text = "Select a row to inspect its physical location."
        if row:
            self.slot = row["slot"]
            date = datetime.fromtimestamp(row["date_added"]).strftime("%Y-%m-%d")
            text = f"Slot {row['slot']}   ×   64 B   =   byte {row['offset']}     |     Added {date}"
        self.detail.configure(text=text)
        for label in ("Update", "Delete", "Restore"):
            enabled = row and bool(row["deleted"])==(label=="Restore") and not self.busy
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
        panel.columnconfigure(0, weight=3)
        panel.columnconfigure(1, weight=2)
        left = tk.Frame(panel, bg=WHITE, padx=18, pady=15)
        left.grid(row=0, column=0, sticky="nsew", padx=(0, 12))
        left.columnconfigure(1, weight=1)
        self.label(left, "Student details", 17, family=self.serif).grid(row=0, column=0, columnspan=2, sticky="w", pady=(0, 16))
        self.entries = {}
        first = None
        for i, (key, label, hint) in enumerate(zip(COLS[:5], LABELS[:5],
                ("1–4,294,967,295", "24 UTF-8 bytes", "12 UTF-8 bytes", "0.00–4.00", "12 bytes, optional leading +"))):
            line = 1+2*i
            self.label(left, label, 10, bold=True).grid(row=line, column=0, sticky="w", padx=(0, 10))
            entry = ttk.Entry(left, width=17)
            entry.grid(row=line, column=1, sticky="ew")
            if self.edit:
                entry.insert(0, self.edit[key])
                if key=="student_id":
                    entry.state(["readonly"])
            if first is None and not entry.instate(["readonly"]):
                first = entry
            self.entries[key] = entry
            self.label(left, hint, 8, MUTED).grid(row=line+1, column=1, sticky="w", pady=(1, 7))
            entry.bind("<Return>", lambda e:self.save_form() if not self.busy else None)
        first.focus_set()
        controls = tk.Frame(left, bg=WHITE)
        controls.grid(row=11, column=0, columnspan=2, sticky="ew", pady=(7, 0))
        self.button(controls, "Save changes" if self.edit else "Save student", self.save_form, True).pack(side="left")
        self.button(controls, "Cancel", lambda:self.open_records()).pack(side="left", padx=6)
        self.form_error = self.label(left, "", 9, "#923F32", wraplength=315)
        self.form_error.grid(row=12, column=0, columnspan=2, sticky="w", pady=5)
        right = tk.Frame(panel, bg=PAPER, padx=5)
        right.grid(row=0, column=1, sticky="new")
        self.label(right, "On disk", 16, family=self.serif).pack(anchor="w")
        for _, name, start, width in FIELDS:
            line = tk.Frame(right, bg=PAPER)
            line.pack(fill="x", pady=3)
            self.label(line, f"{start:02}–{start+width-1:02}", 9, TEAL, family=self.mono).pack(side="left")
            self.label(line, name, 10).pack(side="left", padx=(9, 0))
            self.label(line, f"{width} B", 9, MUTED, family=self.mono).pack(side="right")
        tk.Frame(right, height=1, bg=LINE).pack(fill="x", pady=7)
        self.label(right, "One physical slot · 64 bytes", 10, bold=True).pack(anchor="w")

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
        bar = tk.Frame(panel, bg=PAPER)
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
        heading = self.label(panel, "", 12, bold=True)
        heading.pack(anchor="w", pady=(12, 5))
        block = tk.Frame(panel, bg=INK, padx=8, pady=7)
        block.pack(fill="both", expand=True)
        viewer = tk.Text(block, bg=INK, fg="#DCE8E7", insertwidth=0, height=8, width=1, wrap="none",
                         font=(self.mono, 10), relief="flat", borderwidth=0, highlightthickness=0,
                         padx=6, pady=3, exportselection=False)
        viewer.grid(row=0, column=0, sticky="nsew")
        block.rowconfigure(0, weight=1)
        block.columnconfigure(0, weight=1)
        ys = ttk.Scrollbar(block, command=viewer.yview)
        xs = ttk.Scrollbar(block, orient="horizontal", command=viewer.xview)
        ys.grid(row=0, column=1, sticky="ns")
        xs.grid(row=1, column=0, sticky="ew")
        viewer.configure(yscrollcommand=ys.set, xscrollcommand=xs.set)
        viewer.tag_configure("record", background="#294854", foreground=WHITE)
        viewer.tag_configure("field", background="#9ED0BB", foreground=INK)
        viewer.tag_configure("legend", foreground="#B5D8CC")
        field_bar = tk.Frame(panel, bg=PAPER)
        field_bar.pack(fill="x", pady=(10, 3))
        self.label(field_bar, "Inspect field", 10, bold=True).pack(side="left")
        fields = ttk.Combobox(field_bar, values=[f[1] for f in FIELDS], state="readonly", width=17)
        fields.current(self.hex_field)
        fields.pack(side="left", padx=9)
        strip = tk.Canvas(panel, height=26, bg=PAPER, highlightthickness=0)
        strip.pack(fill="x", pady=(3, 2))
        info = self.label(panel, "", 10, family=self.mono, justify="left")
        info.pack(anchor="w", pady=(2, 5))
        selected_slot = self.slot
        start_slot = max(0, selected_slot-1)
        def fetch():
            return [self.db.read_slot(i) for i in range(start_slot, min(total, selected_slot+2))]
        def display(records):
            row, raw = records[selected_slot-start_slot]
            heading.configure(text=f"Student {row['student_id']}   ·   Slot {selected_slot}   ·   "
                                   f"{'Deleted' if row['deleted'] else 'Active'}")
            line_map = {}
            def byte_strip(event=None):
                strip.delete("all")
                unit = strip.winfo_width()/SIZE
                for i, (_, _, begin, length) in enumerate(FIELDS):
                    selected = i == self.hex_field
                    for byte in range(begin, begin+length):
                        x = byte*unit
                        strip.create_rectangle(x+1, 4, x+unit, 22,
                            fill=TEAL if selected else ("#B5C8BE" if i%2 else "#C9D3CD"), outline="")
                    strip.create_line(begin*unit, 2, begin*unit, 24, fill=INK)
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
                            field = tag and start<=n+j<start+width
                            viewer.insert("end", f"{b:02X}", "field" if field else tag)
                            viewer.insert("end", " ", tag)
                        ascii_part = "".join(chr(b) if 32<=b<=126 else "." for b in chunk[n:n+16])
                        viewer.insert("end", "  "+ascii_part+"\n", tag)
                    viewer.insert("end", "\n")
                viewer.configure(state="disabled")
                viewer.see(f"{2+(selected_slot-start_slot)*5+start//16}.0")
                part = raw[start:start+width]
                value = row.get(key, "00 00 00")
                extra = ""
                if key in ("name", "department", "phone"):
                    extra = f"   ·   {width-len(part.rstrip(bytes(1)))} null padding bytes"
                if key=="cgpa":
                    value = f"{row[key]} (stored integer {int(row[key].replace('.', ''))})"
                info.configure(text=f"Bytes {start}–{start+width-1}   ·   {width} B   ·   File offset {row['offset']+start}\n"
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
        empty = tk.Frame(self.panel, bg=WHITE, padx=18, pady=20)
        empty.pack(fill="x", pady=12)
        self.label(empty, title, 16, family=self.serif).pack(anchor="w")
        self.label(empty, message, 10, MUTED).pack(anchor="w", pady=(4, 0))


    def storage_map(self):
        panel = self.panel
        panel.columnconfigure(0, weight=3, uniform="map")
        panel.columnconfigure(1, weight=2, uniform="map")
        panel.rowconfigure(1, weight=1)
        top = tk.Frame(panel, bg=PAPER)
        top.grid(row=0, column=0, columnspan=2, sticky="ew", pady=(0, 9))
        for label, color in (("Active", TEAL), ("Deleted", RUST), ("Unallocated", GREY)):
            tk.Frame(top, width=12, height=12, bg=color).pack(side="left", padx=(0, 4))
            self.label(top, label, 9).pack(side="left", padx=(0, 12))
        left = tk.Frame(panel, bg=WHITE, padx=10, pady=10)
        left.grid(row=1, column=0, sticky="nsew", padx=(0, 10))
        right = tk.Frame(panel, bg=PAPER)
        right.grid(row=1, column=1, sticky="nsew")
        self.label(left, "Physical slots", 15, family=self.serif).pack(anchor="w")
        self.slot_info = self.label(left, "", 10, family=self.mono, justify="left")
        self.slot_info.pack(side="bottom", anchor="w", pady=6)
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
        canvas = tk.Canvas(left, bg=WHITE, height=180, width=160, highlightthickness=0, takefocus=1)
        canvas.pack(fill="both", expand=True, pady=(8, 3))
        def draw(event=None):
            canvas.delete("all")
            width, height = canvas.winfo_width(), canvas.winfo_height()
            columns = 4 if width<360 else 8
            lines = 32//columns
            cell_w, cell_h = width/columns, min(49, height/lines)
            for i in range(32):
                slot = self.map_page*32+i
                x, y = i%columns*cell_w, i//columns*cell_h
                row = self.rows[slot] if slot<total else None
                color = GREY if row is None else RUST if row["deleted"] else TEAL
                tag = f"slot{slot}"
                canvas.create_rectangle(x+2, y+2, x+cell_w-2, y+cell_h-2, fill=color,
                                        outline=INK if slot==self.slot else WHITE,
                                        width=3 if slot==self.slot else 1, tags=tag)
                canvas.create_text(x+cell_w/2, y+cell_h/2, text=str(slot), font=(self.mono, 9),
                                   fill=WHITE if row and not row["deleted"] else INK, tags=tag)
                canvas.tag_bind(tag, "<Button-1>", lambda e, s=slot:choose(s))
            row = self.rows[self.slot] if self.slot<total else None
            if row:
                self.slot_info.configure(text=f"Slot {self.slot} × 64 = byte {row['offset']}\n"
                                         f"ID {row['student_id']} · {'Deleted' if row['deleted'] else 'Active'} · 64 B")
            else:
                self.slot_info.configure(text=f"Slot {self.slot} · Unallocated · 0 B\nProspective offset {self.slot*SIZE}")
        def choose(slot):
            if self.busy:
                return
            self.slot = max(self.map_page*32, min(slot, self.map_page*32+31))
            canvas.focus_set()
            draw()
            shapes = canvas.find_withtag(f"slot{self.slot}")
            if shapes:
                canvas.itemconfigure(shapes[0], outline=RUST, width=4)
                self.later(200, draw)
        self.map_choose = choose
        canvas.bind("<Configure>", draw)
        for event, delta in (("<Left>", -1), ("<Right>", 1)):
            canvas.bind(event, lambda e, d=delta:choose(self.slot+d))
        self.label(right, "Seek visualizer", 15, family=self.serif).pack(anchor="w")
        self.label(right, "Find an active student by ID.", 10, MUTED).pack(anchor="w", pady=(2, 8))
        seekbar = tk.Frame(right, bg=PAPER)
        seekbar.pack(fill="x")
        self.seek_entry = ttk.Entry(seekbar, width=9)
        self.seek_entry.pack(side="left", fill="x", expand=True, padx=(0, 4))
        self.seek_entry.insert(0, self.trace_key)
        self.seek_entry.bind("<Return>", lambda e:self.seek() if not self.busy else None)
        self.button(seekbar, "Seek", self.seek, True).pack(side="right")
        tracebox = tk.Frame(right, bg=INK)
        tracebox.pack(fill="both", expand=True, pady=(8, 0))
        self.trace_view = tk.Text(tracebox, width=12, height=6, wrap="word", font=(self.mono, 10),
                                  bg=INK, fg="#D5EBE1", relief="flat", highlightthickness=0,
                                  padx=9, pady=8, spacing3=4)
        s = ttk.Scrollbar(tracebox, command=self.trace_view.yview)
        s.pack(side="right", fill="y")
        self.trace_view.configure(yscrollcommand=s.set)
        self.trace_view.pack(fill="both", expand=True)
        self.trace_view.insert("end", "\n".join(self.trace_steps) or "Waiting for an ID.")
        self.trace_view.configure(state="disabled")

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
        count = self.stats["deleted"]
        if not count:
            self.notify("No deleted slots to compact.")
            return
        if messagebox.askyesno("Compact students.dat",
                f"Permanently remove {count:,} deleted slots and recalculate active offsets?", parent=self.root):
            self.change("Compacting and verifying records…", self.db.compact_file,
                        lambda n:f"Compacted {n:,} slots · reclaimed {n*SIZE:,} bytes.")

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

