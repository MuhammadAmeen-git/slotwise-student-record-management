import tempfile
import unittest
from pathlib import Path
from storage import StudentStorage

def student(n):
    return dict(student_id=n, name=f"Student {n}", department="CS", cgpa="3.21", phone="01234")

class StorageTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name)/"data"
        self.db = StudentStorage(self.path)
        self.addCleanup(lambda: self.db.close())

    def test_lifecycle(self):
        db = self.db
        self.assertEqual(db.get_storage_statistics()["total"], 0)
        db.insert_student(student(1))
        row = db.insert_student(student(9))
        self.assertEqual(row["offset"], 64)
        update = db.update_student(9, {"cgpa":"4"})
        self.assertEqual(update["date_added"], row["date_added"])
        self.assertEqual(update["offset"], 64)
        original = db.data.read_bytes()
        db.delete_student(1)
        self.assertEqual(db.data.read_bytes(), b"\x01"+original[1:])
        self.assertIsNone(db.search_student(1))
        self.assertEqual(db.search_student(9)["slot"], 1)
        with self.assertRaises(ValueError):
            db.insert_student(student(1))
        db.restore_student(1)
        self.assertEqual(db.data.read_bytes(), original)
        db.delete_student(1)
        self.assertEqual(db.insert_student(student(2))["offset"], 0)
        with self.assertRaises(ValueError):
            db.restore_student(1)
        self.assertEqual(db.insert_student(student(1))["offset"], 128)
        self.assertEqual(db.direct_access(1), update)

    def test_restart_and_index_recovery(self):
        self.db.insert_student(student(8))
        for mode in ("valid", "missing", "invalid"):
            self.db.close()
            idx = self.path/"students.idx"
            if mode == "missing":
                idx.unlink()
            if mode == "invalid":
                idx.write_bytes(b"bad")
            self.db = StudentStorage(self.path)
            self.assertEqual(self.db.index_recovered, mode != "valid")
            self.assertEqual(self.db.search_student(8)["offset"], 0)

    def test_refuses_duplicate_owner(self):
        with self.assertRaises(OSError):
            StudentStorage(self.path)

    def test_preserves_corrupt_file(self):
        self.db.close()
        path = self.path/"students.dat"
        for bad in (b"bad", bytes(64)):
            path.write_bytes(bad)
            with self.assertRaises(ValueError):
                StudentStorage(self.path)
            self.assertEqual(path.read_bytes(), bad)

    def test_failed_operations_preserve_bytes(self):
        db = self.db
        db.insert_student(student(12))
        raw = db.data.read_bytes()
        for action in (lambda:db.insert_student(student(12)),
                       lambda:db.update_student(12, {"student_id":99}),
                       lambda:db.update_student(12, {"date_added":0}),
                       lambda:db.update_student(12, {"cgpa":"4.2"}),
                       lambda:db.direct_access(-1), lambda:db.direct_access(1)):
            with self.assertRaises(ValueError):
                action()
            self.assertEqual(db.data.read_bytes(), raw)

    def test_missing_data_and_duplicate_physical_ids(self):
        self.db.insert_student(student(17))
        self.db.close()
        data = self.path/"students.dat"
        raw = data.read_bytes()
        data.unlink()
        with self.assertRaises(ValueError):
            StudentStorage(self.path)
        self.assertFalse(data.exists())
        duplicate = raw+b"\1"+raw[1:]
        data.write_bytes(duplicate)
        with self.assertRaises(ValueError):
            StudentStorage(self.path)
        self.assertEqual(data.read_bytes(), duplicate)

