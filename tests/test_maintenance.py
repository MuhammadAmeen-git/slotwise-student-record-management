import csv
import hashlib
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from index import HashIndex
from record import int_to_bytes, pack_record
from storage import StudentStorage
from test_storage import student


class MaintenanceTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.db = StudentStorage(self.root/"data")
        self.addCleanup(lambda: self.db.close())
        for key in (7, 15, 23):
            self.db.insert_student(student(key))
        self.db.delete_student(15)

    def test_compaction(self):
        raw = self.db.data.read_bytes()
        self.assertEqual(self.db.compact_file(), 1)
        self.assertEqual(self.db.data.read_bytes(), raw[:64]+raw[128:])
        self.assertEqual(self.db.search_student(23)["offset"], 64)
        self.db.insert_student(student(15))
        self.assertEqual(self.db.get_storage_statistics()["active"], 3)

    def test_compact_one_deleted_record_preserves_other_deleted_records(self):
        self.db.delete_student(7)
        raw = self.db.data.read_bytes()
        self.assertEqual(self.db.compact_file(15), 1)
        self.assertEqual(self.db.data.read_bytes(), raw[:64]+raw[128:])
        self.assertEqual(self.db.deleted, {7: 0})
        self.assertEqual(self.db.search_student(23)["offset"], 64)
        self.db.restore_student(7)
        self.assertEqual(self.db.search_student(7)["offset"], 0)
        with self.assertRaises(ValueError):
            self.db.compact_file(15)

    def test_backup_restore(self):
        backup = self.db.backup_database(self.root/"backups")
        manifest = backup/"students.sha256"
        self.assertEqual(manifest.read_bytes(), self.db._digest(backup/"students.dat").encode("ascii") + b"\n")
        raw = self.db.data.read_bytes()
        self.db.compact_file()
        for mode in ("valid", "bad", "missing"):
            idx = backup/"students.idx"
            if mode == "bad":
                manifest.write_bytes(manifest.read_bytes().replace(b"\n", b"\r\n"))
                idx.write_bytes(b"damaged")
            elif mode == "missing":
                idx.unlink()
            self.assertEqual(self.db.restore_database(backup), mode != "valid")
            self.assertEqual(self.db.data.read_bytes(), raw)
            self.assertIsNone(self.db.search_student(15))
        (backup/"students.dat").write_bytes(raw[:64])
        with self.assertRaises(ValueError):
            self.db.restore_database(backup)
        self.assertEqual(self.db.data.read_bytes(), raw)

    def test_csv(self):
        self.db.update_student(7, {"name":" =cmd", "phone":"+123"})
        dest = self.root/"out.csv"
        self.assertEqual(self.db.export_csv(dest), 2)
        with dest.open(encoding="utf-8-sig", newline="") as stream:
            row = next(csv.DictReader(stream))
        self.assertEqual(row["Name"], "' =cmd")
        self.assertEqual(row["Phone"], "'+123")
        self.assertEqual(self.db.search_student(7)["name"], " =cmd")
        self.assertEqual(self.db.export_csv(dest, True, True), 3)
        with self.assertRaises(ValueError):
            self.db.export_csv(self.db.directory/"out.csv")

    def test_failed_index_save_rolls_back(self):
        original = self.db.data.read_bytes()
        with patch.object(self.db.index, "save", side_effect=OSError("Disk full")):
            with self.assertRaises(OSError):
                self.db.insert_student(student(99))
        self.assertEqual(self.db.data.read_bytes(), original)
        self.assertIsNone(self.db.search_student(99))
        self.assertEqual(self.db.deleted, {15:64})

    def test_recover_interrupted_append(self):
        size = self.db.data.stat().st_size
        payload = int_to_bytes(size, 8)*2
        self.db.undo.write_bytes(hashlib.sha256(payload).digest()+payload)
        with self.db.data.open("ab") as stream:
            stream.write(b"incomplete")
        self.db.close()
        self.db = StudentStorage(self.root/"data")
        self.assertEqual(self.db.data.stat().st_size, size)

    def test_large_rebuild(self):
        self.db.close()
        data = self.root/"data"/"students.dat"
        with data.open("wb") as file:
            for n in range(1, 10001):
                file.write(pack_record(student(n)))
        self.db = StudentStorage(self.root/"data")
        self.assertEqual(self.db.search_student(9999)["offset"], 9998*64)
        self.assertEqual(self.db.get_storage_statistics()["total"], 10000)

    def test_failed_compaction_preserves_original(self):
        import os
        original = self.db.data.read_bytes()
        idx = self.db.idx.read_bytes()
        replace = os.replace
        def fail(src, dest):
            if dest == self.db.data:
                raise OSError("Blocked replacement")
            replace(src, dest)
        with patch("storage.os.replace", side_effect=fail), self.assertRaises(OSError):
            self.db.compact_file()
        self.assertEqual(self.db.data.read_bytes(), original)
        self.assertEqual(self.db.idx.read_bytes(), idx)
