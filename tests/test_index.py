import tempfile
import unittest
from pathlib import Path

from index import HashIndex, TOMBSTONE


class IndexTests(unittest.TestCase):
    def test_collisions_and_tombstones(self):
        idx = HashIndex()
        for key, offset in [(7, 0), (15, 64), (23, 128)]:
            idx.insert(key, offset)
        self.assertTrue(idx.remove(7))
        self.assertEqual(idx.buckets[7][0], TOMBSTONE)
        self.assertEqual(idx.search(23), 128)
        idx.insert(23, 192)
        self.assertEqual(idx.count, 2)
        idx.insert(31, 0)
        self.assertEqual(idx.tombstones, 0)
        self.assertIsNone(idx.search(7))

    def test_resize_persist_and_validate(self):
        active = {n:n*64 for n in range(1, 601)}
        idx = HashIndex()
        for k, off in active.items():
            idx.insert(k, off)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/"students.idx"
            idx.save(path)
            self.assertEqual(idx.buckets, HashIndex.load(path, active).buckets)
            with self.assertRaises(ValueError):
                HashIndex.load(path, {**active, 1:0})
            path.write_bytes(path.read_bytes()[:-1])
            with self.assertRaises(ValueError):
                HashIndex.load(path, active)

    def test_probes_against_reference_mapping(self):
        import random
        rng = random.Random(178)
        expected = {}
        table = HashIndex()
        for _ in range(3000):
            key = rng.randrange(1, 250)
            if rng.randrange(3):
                offset = rng.randrange(150)*64
                expected[key] = offset
                table.insert(key, offset)
            else:
                self.assertEqual(table.remove(key), key in expected)
                expected.pop(key, None)
            self.assertEqual(table.count, len(expected))
        for key in range(1, 250):
            self.assertEqual(table.search(key), expected.get(key))

