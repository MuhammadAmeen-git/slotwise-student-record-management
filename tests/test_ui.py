"""Real Tk integration tests. Run with a desktop display. All data is temporary."""
import gc
import tempfile
import threading
import time
import tkinter as tk
import unittest
from pathlib import Path
from tkinter import font, ttk
from unittest.mock import patch

from ui import COLS, LABELS, Slotwise
from test_storage import student


class InterfaceTests(unittest.TestCase):
    def setUp(self):
        # Collect previous test interpreters on their owner thread before starting
        # a new worker. Production uses one Tk interpreter for the whole process.
        gc.collect()
        try:
            self.root = tk.Tk()
        except tk.TclError as exc:
            self.skipTest(f"Tk display unavailable: {exc}")
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.folder = Path(tmp.name)
        self.errors = []
        self.root.report_callback_exception = lambda typ, exc, tb:self.errors.append(exc)
        self.app = Slotwise(self.root, self.folder/"data")
        self.addCleanup(self.shutdown)
        self.wait()
        self.assertTrue(self.app.connected)

    def shutdown(self):
        self.wait()
        self.app.close()
        del self.root.report_callback_exception
        self.assertEqual(self.errors, [])

    def wait(self):
        end = time.monotonic()+8
        while True:
            self.root.update()
            if not self.app.busy:
                return
            if time.monotonic()>end:
                self.fail("Background operation did not finish.")
            time.sleep(.005)

    def all_widgets(self, parent=None):
        parent = parent or self.app.panel
        for child in parent.winfo_children():
            yield child
            yield from self.all_widgets(child)

    def click(self, label):
        button = next(w for w in self.all_widgets() if isinstance(w, ttk.Button) and w["text"]==label)
        self.assertFalse(button.instate(["disabled"]), label)
        button.invoke()
        self.wait()

    def add(self, n):
        self.app.nav["Records"][1].invoke()
        self.click("Add")
        for k, v in student(n).items():
            self.app.entries[k].insert(0, v)
        self.click("Save student")

    def select(self, slot):
        self.app.tree.selection_set(str(slot))
        self.root.update()

    def test_full_desktop_workflow(self):
        a = self.app
        a.nav["Add / Edit"][1].invoke()
        self.click("Save student")
        self.assertIn("ID", a.form_error["text"])
        self.click("Cancel")
        self.add(7)
        self.add(15)
        self.assertEqual(a.stats["active"], 2)
        self.select(1)
        self.click("Update")
        self.assertTrue(a.entries["student_id"].instate(["readonly"]))
        a.entries["name"].delete(0, "end")
        a.entries["name"].insert(0, "Amina")
        self.click("Save changes")
        self.assertEqual(a.rows[1]["name"], "Amina")
        entry = next(w for w in self.all_widgets() if type(w) is ttk.Entry)
        entry.insert(0, "ami")
        self.assertEqual(a.tree.get_children(), ("1",))
        entry.delete(0, "end")
        a.sort_records("student_id")
        a.sort_records("student_id")
        self.assertEqual(a.tree.get_children(), ("1", "0"))
        self.select(0)
        with patch("ui.messagebox.askyesno", return_value=True):
            self.click("Delete")
        a.open_records("Deleted")
        self.assertEqual(a.tree.get_children(), ("0",))
        self.select(0)
        with patch("ui.messagebox.askyesno", return_value=True):
            self.click("Restore")
        a.open_records()
        self.select(1)
        a.nav["Hex Viewer"][1].invoke()
        self.wait()
        text = next(w for w in self.all_widgets() if isinstance(w, tk.Text))
        self.assertIn("00000040", text.get("1.0", "end"))
        self.assertIn("Amina", text.get("1.0", "end"))
        fields = next(w for w in self.all_widgets() if isinstance(w, ttk.Combobox))
        fields.current(2)
        fields.event_generate("<<ComboboxSelected>>")
        self.root.update()
        self.assertEqual(a.hex_field, 2)
        self.assertTrue(text.tag_ranges("field"))
        a.nav["Storage Map"][1].invoke()
        a.seek_entry.insert(0, "15")
        self.click("Seek")
        self.assertIn("seek(64) → tell() = 64.", a.trace_steps)
        self.assertEqual(a.slot, 1)
        a.map_choose(2)
        self.assertIn("Unallocated", a.slot_info["text"])
        a.seek_entry.delete(0, "end")
        a.seek_entry.insert(0, "42")
        self.click("Seek")
        self.assertIn("No data file read", a.trace_steps[-1])

    def test_maintenance_buttons_and_cancel(self):
        a = self.app
        self.add(7)
        self.select(0)
        with patch("ui.messagebox.askyesno", return_value=False):
            self.click("Delete")
        self.assertEqual(a.stats["active"], 1)
        dest = self.folder/"out.csv"
        with patch("ui.filedialog.asksaveasfilename", return_value=str(dest)):
            self.click("Export CSV")
        self.assertTrue(dest.exists())
        a.go("Dashboard")
        backup = self.folder/"backups"
        with patch("ui.filedialog.askdirectory", return_value=str(backup)):
            self.click("Back up")
        self.click("Rebuild index")
        a.open_records()
        self.select(0)
        with patch("ui.messagebox.askyesno", return_value=True):
            self.click("Delete")
            a.open_records("Deleted")
            self.select(0)
            self.click("Compact")
        self.assertEqual(a.stats["total"], 0)
        a.go("Dashboard")
        with patch("ui.filedialog.askdirectory", return_value=str(next(backup.iterdir()))), \
             patch("ui.messagebox.askyesno", return_value=True):
            self.click("Restore backup")
        self.assertEqual(a.stats["active"], 1)

    def test_compact_selected_deleted_student_only(self):
        a = self.app
        for key in (7, 15, 23):
            self.add(key)
        with patch("ui.messagebox.askyesno", return_value=True):
            a.open_records()
            self.select(0)
            self.click("Delete")
            a.open_records()
            self.select(1)
            self.click("Delete")
            a.open_records("Deleted")
            self.select(1)
            self.click("Compact")
        self.assertEqual([row["student_id"] for row in a.rows], [7, 23])
        self.assertEqual(a.stats["deleted"], 1)
        a.open_records("Deleted")
        self.select(0)
        with patch("ui.messagebox.askyesno", return_value=True):
            self.click("Restore")
        self.assertEqual(a.db.search_student(7)["offset"], 0)

    def test_resize_all_pages(self):
        self.add(1)
        for geometry in ("1150x750", "940x640", "1440x900"):
            self.root.geometry(geometry)
            for page in self.app.nav:
                self.app.go(page)
                self.wait()
                w, h = self.root.winfo_width(), self.root.winfo_height()
                for widget in self.all_widgets():
                    if not widget.winfo_ismapped():
                        continue
                    if isinstance(widget, (ttk.Button, ttk.Entry, ttk.Combobox, ttk.Treeview, tk.Canvas)):
                        x = widget.winfo_rootx()-self.root.winfo_rootx()
                        y = widget.winfo_rooty()-self.root.winfo_rooty()
                        self.assertLessEqual(x+widget.winfo_width(), w, (page, geometry))
                        self.assertLessEqual(y+widget.winfo_height(), h, (page, geometry))

    def test_record_alignment_and_long_values_when_sorted_and_resized(self):
        self.add(1)
        a = self.app
        a.open_form(None)
        values = dict(student_id="4294967295", name="W"*24, department="W"*12,
                      cgpa="3.75", phone="+92300123456")
        for key, value in values.items():
            a.entries[key].insert(0, value)
        self.click("Save student")
        style = ttk.Style(self.root)
        heading_padding = tuple(map(int, self.root.tk.splitlist(style.lookup("Treeview.Heading", "padding"))))
        cell_padding = tuple(map(int, self.root.tk.splitlist(style.lookup("Treeview.Cell", "padding"))))
        # Tk's built-in data-cell inset must be included in the text origin.
        self.assertEqual(heading_padding[0], cell_padding[0]+4)
        self.assertEqual(int(style.lookup("Treeview.Heading", "borderwidth")), 0)
        cell_font = font.Font(root=self.root, font=style.lookup("Treeview", "font"))
        heading_font = font.Font(root=self.root, font=style.lookup("Treeview.Heading", "font"))
        for geometry in ("1150x750", "940x640", "1440x900"):
            self.root.geometry(geometry)
            for key in COLS:
                for _ in range(2):
                    a.sort_records(key)
                    self.root.update()
                    self.assertTrue(a.tree.heading(key, "text").endswith(" ↓" if a.reverse else " ↑"))
                    for column, label in zip(COLS, LABELS):
                        self.assertEqual(str(a.tree.heading(column, "anchor")), "w")
                        self.assertEqual(str(a.tree.column(column, "anchor")), "w")
                        required = max(heading_font.measure(label+arrow) for arrow in (" ↑", " ↓"))
                        for item in a.tree.get_children():
                            required = max(required, cell_font.measure(a.tree.set(item, column)))
                        self.assertGreaterEqual(a.tree.column(column, "minwidth"), required+16)
                        self.assertGreaterEqual(a.tree.column(column, "width"), required+16)
            # The complete last column stays reachable when the table overflows.
            a.tree.xview_moveto(1)
            self.root.update()
            x, _, width, _ = a.tree.bbox("1", "deleted")
            self.assertGreaterEqual(x, 0)
            self.assertLessEqual(x+width, a.tree.winfo_width())
            a.tree.xview_moveto(0)
        for key, value in values.items():
            self.assertEqual(a.tree.set("1", key), value)

    def test_dashboard_long_department_labels_and_pager_fit(self):
        a = self.app
        self.add(1)
        # Presentation-only fixture: exercise a second department page and the
        # three activity rows without modifying the application's database.
        a.stats["departments"] = {"W"*12: 5, **{f"Department{i}": 1 for i in range(6)}}
        a.log("Active index rebuilt.")
        a.log("Exported 1 records.")
        for geometry in ("1150x750", "940x640"):
            self.root.geometry(geometry)
            for page in (0, 1):
                a.dept_page = page
                a.go("Dashboard")
                self.root.update()
                chart = next(w for w in self.all_widgets() if isinstance(w, tk.Canvas)
                             and any(w.type(item)=="text" for item in w.find_all()))
                items = chart.find_all()
                for index in range(0, len(items), 3):
                    label, bar, count = items[index:index+3]
                    self.assertLess(chart.bbox(label)[2], chart.bbox(bar)[0])
                    self.assertLess(chart.bbox(bar)[2], chart.bbox(count)[0])
                    self.assertLessEqual(chart.bbox(count)[2], chart.winfo_width())
                for widget in self.all_widgets():
                    if isinstance(widget, ttk.Button):
                        self.assertGreaterEqual(widget.winfo_width(), widget.winfo_reqwidth(), widget["text"])

    def test_event_loop_during_slow_task(self):
        release = threading.Event()
        ticks = []
        def pulse():
            ticks.append(threading.get_ident())
            if len(ticks)<5:
                self.root.after(15, pulse)
            else:
                release.set()
        results = []
        self.app.run("Working…", lambda:release.wait(3), results.append)
        self.assertEqual(self.app.nav["Records"][1]["state"], "disabled")
        self.root.after(1, pulse)
        self.wait()
        self.assertEqual(results, [True])
        self.assertEqual(ticks, [threading.get_ident()]*5)

    def test_minimum_size_keeps_actions_and_labels_readable_in_each_state(self):
        a = self.app
        self.root.geometry("940x640")
        for state in ("empty", "populated", "deleted"):
            if state == "populated":
                self.add(7)
            elif state == "deleted":
                a.change("Delete fixture", lambda:a.db.delete_student(7), "Student 7 deleted.")
                self.wait()
            for page in a.nav:
                a.go(page)
                self.wait()
                for widget in self.all_widgets():
                    if isinstance(widget, ttk.Button):
                        self.assertTrue(widget.winfo_ismapped(), (state, page, widget["text"]))
                        self.assertGreaterEqual(widget.winfo_width(), widget.winfo_reqwidth(),
                                                (state, page, widget["text"]))
                        self.assertGreaterEqual(widget.winfo_height(), widget.winfo_reqheight(),
                                                (state, page, widget["text"]))
                    if isinstance(widget, (ttk.Button, tk.Label)) and widget.winfo_ismapped():
                        context = (state, page, widget["text"])
                        self.assertGreaterEqual(widget.winfo_height(), widget.winfo_reqheight(), context)
                        parent = widget.master
                        self.assertLessEqual(widget.winfo_x()+widget.winfo_width(), parent.winfo_width(), context)
                        self.assertLessEqual(widget.winfo_y()+widget.winfo_height(), parent.winfo_height(), context)

    def test_large_cached_search_and_page_changes(self):
        from record import pack_record
        from storage import StudentStorage
        source = self.folder/"other"
        source.mkdir()
        with (source/"students.dat").open("wb") as file:
            for n in range(1, 10001):
                file.write(pack_record(student(n)))
        other = StudentStorage(source)
        try:
            backup = other.backup_database(self.folder/"backups")
        finally:
            other.close()
        a = self.app
        with patch("ui.filedialog.askdirectory", return_value=str(backup)), \
             patch("ui.messagebox.askyesno", return_value=True):
            self.click("Restore backup")
        a.open_records()
        search = next(w for w in self.all_widgets() if type(w) is ttk.Entry)
        with patch.object(a.db, "get_all_records", side_effect=AssertionError("Search reread disk")):
            search.insert(0, "999")
            search.insert("end", "9")
            end = time.monotonic()+4
            while a.tree.get_children()!=("9998",):
                self.root.update()
                if time.monotonic()>end:
                    self.fail("Cached search did not converge on latest query.")
            search.delete(0, "end")
            a.go("Storage Map")
            a.go("Records")
            end = time.monotonic()+4
            while len(a.tree.get_children())!=100:
                self.root.update()
                if time.monotonic()>end:
                    self.fail("Expected one page of records.")

