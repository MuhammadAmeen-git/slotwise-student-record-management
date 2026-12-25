import unittest
from record import bytes_to_int, int_to_bytes, pack_record, unpack_record

ROW = dict(student_id=0x1020304, name="Zoë", department="CS", cgpa="3.07",
           phone="+0123456", deleted=0, date_added=258)


class RecordTests(unittest.TestCase):
    def test_wire_image(self):
        expected = (b"\0\x04\x03\x02\x01" + "Zoë".encode().ljust(24, b"\0")
                    + b"CS".ljust(12, b"\0") + b"\x33\x01\0\0"
                    + b"+0123456".ljust(12, b"\0") + b"\x02\x01\0\0" + bytes(3))
        self.assertEqual(len(pack_record(ROW)), 64)
        self.assertEqual(pack_record(ROW), expected)
        self.assertEqual(unpack_record(expected), ROW)

    def test_unsigned(self):
        for n in (0, 255, 256, 2**32-1, 2**64-1):
            self.assertEqual(bytes_to_int(int_to_bytes(n, 8)), n)
        for n in (-1, 256, True):
            with self.assertRaises(ValueError):
                int_to_bytes(n, 1)

    def test_fields(self):
        for key, value in (("name", "界"*9), ("department", "x"*13), ("name", "a\0b"),
                           ("cgpa", "3.001"), ("cgpa", "4.01"), ("cgpa", "NaN"), ("cgpa", "-1"),
                           ("phone", "123-456"), ("phone", "1"*13), ("student_id", 0),
                           ("student_id", True), ("date_added", -1), ("name", "  ")):
            with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                pack_record(dict(ROW, **{key:value}))
        row = dict(ROW, name="界"*8, department=" CS ", cgpa="4")
        self.assertEqual(unpack_record(pack_record(row)), dict(row, cgpa="4.00"))

    def test_bad_bytes(self):
        for pos, value in [(0, 3), (6, 255), (63, 1), (25, 65)]:
            raw = bytearray(pack_record(ROW))
            raw[pos] = value
            with self.assertRaises(ValueError):
                unpack_record(raw)
        with self.assertRaises(ValueError):
            unpack_record(b"")
