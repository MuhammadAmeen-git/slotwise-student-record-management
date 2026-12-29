"""Disk operations. One open database owner, used from one serialized task queue."""
import csv
import hashlib
import os
import shutil
import tempfile
from collections import Counter
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from index import HashIndex
from record import SIZE, bytes_to_int, int_to_bytes, pack_record, student_id, unpack_record


def _scan(path):
    with path.open("rb") as source:
        if os.fstat(source.fileno()).st_size % SIZE:
            raise ValueError("The data file ends in a partial record. Original file preserved.")
        seen = set()
        while True:
            offset = source.tell()
            raw = source.read(SIZE)
            if not raw:
                break
            try:
                row = unpack_record(raw)
                if row["student_id"] in seen:
                    raise ValueError("Duplicate physical student ID.")
            except ValueError as exc:
                raise ValueError(f"Damaged record at byte {offset}. {exc}") from exc
            seen.add(row["student_id"])
            yield dict(row, offset=offset, slot=offset // SIZE), raw


def _catalog(path):
    active, deleted = {}, {}
    for row, _ in _scan(path):
        target = deleted if row["deleted"] else active
        target[row["student_id"]] = row["offset"]
    return active, deleted


def _build(active):
    table = HashIndex()
    for key, offset in active.items():
        table.insert(key, offset)
    return table


def _sync(stream):
    stream.flush()
    os.fsync(stream.fileno())


class StudentStorage:
    def __init__(self, directory):
        self.directory = Path(directory).resolve()
        self.directory.mkdir(parents=True, exist_ok=True)
        self.data = self.directory / "students.dat"
        self.idx = self.directory / "students.idx"
        self.undo = self.directory / "pending.undo"
        self._lock = (self.directory / ".slotwise.lock").open("a+b")
        try:
            if os.name == "nt":
                import msvcrt
                self._lock.seek(0)
                msvcrt.locking(self._lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self._lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError as exc:
            self.close()
            raise OSError("Cannot lock this database. Close any other open copy of Slotwise.") from exc
        try:
            self.create_file()
            if self.undo.exists():
                self._rollback()
            active, self.deleted = _catalog(self.data)
            self.ids = set(active) | set(self.deleted)
            self.index_recovered = False
            try:
                self.index = HashIndex.load(self.idx, active)
            except (ValueError, FileNotFoundError):
                self.index = _build(active)
                self.index.save(self.idx)
                self.index_recovered = True
        except Exception:
            self.close()
            raise

    def close(self):
        self._lock.close()

    def _ready(self):
        if self._lock.closed:
            raise ValueError("Database is closed. Reopen Slotwise before continuing.")

    def create_file(self):
        self._ready()
        if not self.data.exists():
            if self.idx.exists() or self.undo.exists():
                raise ValueError("students.dat is missing from an existing database. Recover a backup.")
            self.data.touch(exist_ok=False)

    def _rollback(self):
        payload = self.undo.read_bytes()
        if len(payload) not in (48, 49, 112) or hashlib.sha256(payload[32:]).digest() != payload[:32]:
            raise ValueError("Invalid recovery journal. Preserve the database directory for recovery.")
        size, offset = bytes_to_int(payload[32:40]), bytes_to_int(payload[40:48])
        old = payload[48:]
        if size % SIZE or offset % SIZE or (offset >= size if old else offset != size):
            raise ValueError("Invalid recovery offsets.")
        current = self.data.stat().st_size
        if not size <= current <= size + (0 if old else SIZE):
            raise ValueError("Recovery journal and data size disagree.")
        with self.data.open("r+b") as file:
            file.seek(offset)
            file.write(old)
            file.truncate(size)
            _sync(file)
        self.undo.unlink()

    def _write_at(self, offset, raw, change_index=None):
        """Journal just the overwritten bytes. Removing the journal commits the write."""
        self._ready()
        with self.data.open("r+b", buffering=0) as file:
            size = os.fstat(file.fileno()).st_size
            if size % SIZE or offset > size:
                raise ValueError("Invalid file size or offset.")
            file.seek(offset)
            old = file.read(len(raw))
            payload = int_to_bytes(size, 8) + int_to_bytes(offset, 8) + old
            with tempfile.TemporaryDirectory(dir=self.directory) as staging:
                journal = Path(staging) / "undo"
                with journal.open("wb") as temp:
                    temp.write(hashlib.sha256(payload).digest() + payload)
                    _sync(temp)
                os.replace(journal, self.undo)
            try:
                file.seek(offset)
                if file.write(raw) != len(raw):
                    raise OSError("Incomplete record write.")
                _sync(file)
                if change_index:
                    change_index()
                    self.index.save(self.idx)
                self.undo.unlink()
            except Exception:
                try:
                    self._rollback()
                    self.rebuild_index()
                except Exception:
                    self.close()
                    raise OSError("Database closed after a write failure. Reopen to recover.")
                raise

    def get_all_records(self):
        self._ready()
        return [row for row, _ in _scan(self.data)]

    def read_slot(self, slot):
        self._ready()
        if type(slot) is not int or slot < 0:
            raise ValueError("Physical slot index must be a nonnegative integer.")
        with self.data.open("rb") as file:
            if slot >= os.fstat(file.fileno()).st_size // SIZE:
                raise ValueError("This physical slot is unallocated.")
            file.seek(slot * SIZE)
            offset = file.tell()
            raw = file.read(SIZE)
        return dict(unpack_record(raw), offset=offset, slot=slot), raw

    def direct_access(self, slot):
        return self.read_slot(slot)[0]

    def search_student(self, key, trace=None):
        self._ready()
        key = student_id(key)
        if trace is not None:
            trace.append(f"Look up ID {key} · hash {key} modulo {len(self.index.buckets)}.")
        offset = self.index.search(key, trace)
        if offset is None:
            if trace is not None:
                trace.append("No active index entry. No data file read.")
            return None
        row, raw = self.read_slot(offset // SIZE)
        if row["student_id"] != key or row["deleted"]:
            raise ValueError("Index disagrees with data. Rebuild the index.")
        if trace is not None:
            trace.extend([f"Index returned offset {offset}.", f"seek({offset}) → tell() = {row['offset']}.",
                          f"Read {len(raw)} bytes.", f"Decoded active ID {key} in slot {row['slot']}."])
        return row

    def insert_student(self, values):
        self._ready()
        raw = pack_record(dict(values, deleted=0))
        key = unpack_record(raw)["student_id"]
        if key in self.ids:
            raise ValueError("Student ID already belongs to an active or deleted record.")
        prior = min(self.deleted, key=self.deleted.get) if self.deleted else None
        offset = self.deleted[prior] if prior is not None else self.data.stat().st_size
        self._write_at(offset, raw, lambda: self.index.insert(key, offset))
        if prior is not None:
            del self.deleted[prior]
            self.ids.remove(prior)
        self.ids.add(key)
        return self.direct_access(offset // SIZE)

    def _active(self, key):
        row = self.search_student(key)
        if row is None:
            raise ValueError("No active student has this ID.")
        return row

    def update_student(self, key, changes):
        row = self._active(key)
        if set(changes) - {"name", "department", "cgpa", "phone"}:
            raise ValueError("Only name, department, CGPA and phone can be edited.")
        raw = pack_record(dict(row, **changes))
        self._write_at(row["offset"], raw)
        return self.direct_access(row["slot"])

    def delete_student(self, key):
        row = self._active(key)
        key = row["student_id"]
        self._write_at(row["offset"], b"\x01", lambda: self.index.remove(key))
        self.deleted[key] = row["offset"]

    def restore_student(self, key):
        self._ready()
        key = student_id(key)
        if key not in self.deleted:
            raise ValueError("This deleted record is no longer available.")
        offset = self.deleted[key]
        row = self.direct_access(offset // SIZE)
        if row["student_id"] != key or not row["deleted"]:
            raise ValueError("The selected slot no longer holds this deleted student.")
        self._write_at(offset, b"\0", lambda: self.index.insert(key, offset))
        del self.deleted[key]

    def rebuild_index(self):
        self._ready()
        active, deleted = _catalog(self.data)
        table = _build(active)
        table.save(self.idx)
        self.index, self.deleted, self.ids = table, deleted, set(active) | set(deleted)

    def get_storage_statistics(self, rows=None):
        if rows is None:
            rows = self.get_all_records()
        active = [row for row in rows if not row["deleted"]]
        average = sum((Decimal(row["cgpa"]) for row in active), Decimal(0))
        return dict(total=len(rows), active=len(active), deleted=len(rows)-len(active),
                    size=len(rows)*SIZE, average=f"{average/len(active):.2f}" if active else "—",
                    buckets=len(self.index.buckets), tombstones=self.index.tombstones,
                    departments=Counter(row["department"] for row in active))

    def _install(self, candidate, active, deleted, table):
        # Commit the authoritative file last. A crash between replacements leaves
        # only a stale, recoverable index. Keep a rollback copy for ordinary I/O failures.
        new_index = candidate.with_suffix(".idx")
        table.save(new_index)
        old_index = candidate.with_suffix(".old")
        shutil.copyfile(self.idx, old_index)
        ids = set(active) | set(deleted)
        os.replace(new_index, self.idx)
        try:
            os.replace(candidate, self.data)
        except OSError:
            os.replace(old_index, self.idx)
            raise
        self.ids, self.deleted, self.index = ids, deleted, table

    def compact_file(self, key=None):
        self._ready()
        if key is not None:
            key = student_id(key)
            if key not in self.deleted:
                raise ValueError("This deleted record is no longer available.")
        with tempfile.TemporaryDirectory(dir=self.directory) as stage:
            candidate = Path(stage) / "compact.dat"
            removed = kept = preserved = 0
            with candidate.open("wb") as output:
                for row, raw in _scan(self.data):
                    if row["deleted"] and (key is None or row["student_id"] == key):
                        removed += 1
                    else:
                        output.write(raw)
                        if row["deleted"]:
                            preserved += 1
                        else:
                            kept += 1
                _sync(output)
            active, deleted = _catalog(candidate)
            if len(active) != kept or len(deleted) != preserved or (key is not None and removed != 1):
                raise ValueError("Compaction verification failed.")
            self._install(candidate, active, deleted, _build(active))
        return removed

    def _outside_database(self, path):
        path = Path(path).resolve()
        if path == self.directory or self.directory in path.parents:
            raise ValueError("Choose a location outside the working data directory.")
        return path

    def export_csv(self, destination, include_deleted=False, overwrite=False):
        self._ready()
        dest = self._outside_database(destination)
        if dest.suffix.lower() != ".csv":
            raise ValueError("Use a .csv filename.")
        if dest.exists() and not overwrite:
            raise FileExistsError("This CSV already exists.")
        with tempfile.TemporaryDirectory(dir=dest.parent) as stage:
            candidate = Path(stage) / "export"
            count = 0
            with candidate.open("w", encoding="utf-8-sig", newline="") as output:
                writer = csv.writer(output)
                writer.writerow(["Student ID", "Name", "Department", "CGPA", "Phone",
                                 "Date added (UTC)", "Byte offset", "Status"])
                for row, _ in _scan(self.data):
                    if row["deleted"] and not include_deleted:
                        continue
                    def cell(field):
                        text = row[field]
                        return "'" + text if text.lstrip().startswith(("=", "+", "-", "@")) else text
                    date = datetime.fromtimestamp(row["date_added"], timezone.utc).isoformat()
                    writer.writerow([row["student_id"], cell("name"), cell("department"),
                                     row["cgpa"], cell("phone"), date, row["offset"],
                                     "Deleted" if row["deleted"] else "Active"])
                    count += 1
                _sync(output)
            if overwrite:
                os.replace(candidate, dest)
            else:
                # Reserve the new name exclusively, including on USB filesystems.
                with dest.open("xb"):
                    pass
                try:
                    os.replace(candidate, dest)
                except OSError:
                    dest.unlink(missing_ok=True)
                    raise
        return count

    @staticmethod
    def _digest(path):
        checksum = hashlib.sha256()
        with path.open("rb") as file:
            for block in iter(lambda: file.read(1024 * 1024), b""):
                checksum.update(block)
        return checksum.hexdigest()

    def backup_database(self, parent):
        self._ready()
        parent = self._outside_database(parent)
        parent.mkdir(parents=True, exist_ok=True)
        stamp = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        dest = parent / f"Slotwise-{stamp}"
        with tempfile.TemporaryDirectory(dir=parent) as stage:
            package = Path(stage) / "backup"
            package.mkdir()
            data = package / "students.dat"
            idx = package / "students.idx"
            shutil.copyfile(self.data, data)
            shutil.copyfile(self.idx, idx)
            active, _ = _catalog(data)
            HashIndex.load(idx, active)
            (package / "students.sha256").write_bytes(self._digest(data).encode("ascii") + b"\n")
            package.rename(dest)
        return dest

    def restore_database(self, source):
        self._ready()
        source = self._outside_database(source)
        with tempfile.TemporaryDirectory(dir=self.directory) as stage:
            candidate = Path(stage) / "restore.dat"
            shutil.copyfile(source / "students.dat", candidate)
            with (source / "students.sha256").open("rb") as manifest:
                checksum = self._digest(candidate).encode("ascii")
                if manifest.read() not in (checksum + b"\n", checksum + b"\r\n"):
                    raise ValueError("Backup checksum mismatch. Working database preserved.")
            active, deleted = _catalog(candidate)
            try:
                table = HashIndex.load(source / "students.idx", active)
                recovered = False
            except (FileNotFoundError, ValueError):
                table = _build(active)
                recovered = True
            self._install(candidate, active, deleted, table)
        return recovered
