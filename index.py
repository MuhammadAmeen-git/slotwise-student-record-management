"""Persistent open-addressed index. An empty bucket ends a probe; a tombstone does not."""
import os
from pathlib import Path
from tempfile import NamedTemporaryFile

from record import SIZE, bytes_to_int, int_to_bytes, student_id

EMPTY, OCCUPIED, TOMBSTONE = 0, 1, 2
MAGIC = b"SWIX\x01"
BLANK = (EMPTY, 0, 0)


class HashIndex:
    def __init__(self, capacity=8):
        if capacity < 4:
            raise ValueError("Index capacity must be at least four.")
        self.buckets = [BLANK] * capacity
        self.count = 0
        self.tombstones = 0

    def _probe(self, key, trace=None):
        capacity = len(self.buckets)
        first_dead = None
        for step in range(capacity):
            pos = (key % capacity + step) % capacity
            state, stored, _ = self.buckets[pos]
            if trace is not None:
                trace.append(f"Bucket {pos} · " + ("empty", "occupied", "tombstone")[state])
            if state == OCCUPIED and stored == key:
                return pos, True
            if state == TOMBSTONE and first_dead is None:
                first_dead = pos
            if state == EMPTY:
                return first_dead if first_dead is not None else pos, False
        return first_dead, False

    def search(self, key, trace=None):
        pos, found = self._probe(student_id(key), trace)
        return self.buckets[pos][2] if found else None

    def insert(self, key, offset):
        key = student_id(key)
        if type(offset) is not int or not 0 <= offset < 2**64 or offset % SIZE:
            raise ValueError("Invalid record offset.")
        pos, found = self._probe(key)
        if found:
            self.buckets[pos] = (OCCUPIED, key, offset)
            return
        if (self.count + self.tombstones + 1) * 10 > len(self.buckets) * 7:
            capacity = len(self.buckets)
            if (self.count + 1) * 10 > capacity * 7:
                capacity *= 2
            old = self.buckets
            self.__init__(capacity)
            for state, saved_key, saved_offset in old:
                if state == OCCUPIED:
                    self.insert(saved_key, saved_offset)
            pos, _ = self._probe(key)
        if self.buckets[pos][0] == TOMBSTONE:
            self.tombstones -= 1
        self.buckets[pos] = (OCCUPIED, key, offset)
        self.count += 1

    def remove(self, key):
        pos, found = self._probe(student_id(key))
        if found:
            self.buckets[pos] = (TOMBSTONE, 0, 0)
            self.count -= 1
            self.tombstones += 1
        return found

    def save(self, path):
        path = Path(path)
        tmp = NamedTemporaryFile(dir=path.parent, prefix=".index-", delete=False)
        try:
            with tmp:
                tmp.write(MAGIC + int_to_bytes(len(self.buckets), 4) + int_to_bytes(self.count, 4))
                for state, key, offset in self.buckets:
                    tmp.write(bytes([state]) + int_to_bytes(key, 4) + int_to_bytes(offset, 8))
                tmp.flush()
                os.fsync(tmp.fileno())
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)

    @classmethod
    def load(cls, path, active):
        """active is the expected ID → offset mapping from a verified data scan."""
        with open(path, "rb") as file:
            header = file.read(13)
            capacity = bytes_to_int(header[5:9])
            count = bytes_to_int(header[9:])
            if (len(header) != 13 or header[:5] != MAGIC or capacity < 4
                    or os.fstat(file.fileno()).st_size != 13 + capacity * 13
                    or count != len(active) or count >= capacity):
                raise ValueError("Invalid index header or size.")
            table = cls(capacity)
            for pos in range(capacity):
                part = file.read(13)
                state = part[0]
                key, offset = bytes_to_int(part[1:5]), bytes_to_int(part[5:])
                if state == OCCUPIED:
                    if active.get(key) != offset:
                        raise ValueError("Index references the wrong record.")
                    table.count += 1
                elif state in (EMPTY, TOMBSTONE) and key == offset == 0:
                    table.tombstones += int(state == TOMBSTONE)
                else:
                    raise ValueError("Invalid index bucket.")
                table.buckets[pos] = (state, key, offset)
        if table.count != count or any(table.search(k) != off for k, off in active.items()):
            raise ValueError("Index entries are missing or unreachable.")
        return table
