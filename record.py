"""The 64-byte disk format. Offsets in FIELDS are relative to a slot."""
import re
import time
from decimal import Decimal

SIZE = 64
MAX_UINT = 2**32 - 1
FIELDS = (
    ("deleted", "Delete flag", 0, 1),
    ("student_id", "Student ID", 1, 4),
    ("name", "Name", 5, 24),
    ("department", "Department", 29, 12),
    ("cgpa", "CGPA × 100", 41, 4),
    ("phone", "Phone", 45, 12),
    ("date_added", "Date added", 57, 4),
    ("padding", "Reserved", 61, 3),
)


def int_to_bytes(value, width):
    if type(width) is not int or width < 1 or type(value) is not int or not 0 <= value < 256**width:
        raise ValueError("Unsigned integer does not fit the allocated width.")
    data = bytearray()
    for _ in range(width):
        value, digit = divmod(value, 256)
        data.append(digit)
    return bytes(data)


def bytes_to_int(data):
    value = 0
    for digit in reversed(data):
        value = 256 * value + digit
    return value


def student_id(value):
    if isinstance(value, str) and re.fullmatch(r"[0-9]{1,10}", value):
        value = int(value)
    if type(value) is not int or not 1 <= value <= MAX_UINT:
        raise ValueError("Student ID must be a whole number from 1 to 4294967295.")
    return value


def validate_record(record):
    """Validate and return a canonical copy. No trimming/truncation of text."""
    row = dict(record)
    row["student_id"] = student_id(row.get("student_id"))
    for key, limit in (("name", 24), ("department", 12), ("phone", 12)):
        value = row.get(key)
        if not isinstance(value, str) or not value.strip() or not value.isprintable():
            raise ValueError(f"{key.title()} requires printable text.")
        if len(value.encode("utf-8")) > limit:
            raise ValueError(f"{key.title()} exceeds its {limit} UTF-8 bytes.")
    if not re.fullmatch(r"\+?[0-9]{1,12}", row["phone"]):
        raise ValueError("Phone must contain digits, optionally preceded by +.")
    value = str(row.get("cgpa", ""))
    if not re.fullmatch(r"[0-9]+(?:\.[0-9]{1,2})?", value) or Decimal(value) > 4:
        raise ValueError("CGPA must be 0.00–4.00 with at most two decimal places.")
    row["cgpa"] = format(Decimal(value), ".2f")
    row.setdefault("date_added", int(time.time()))
    if type(row["date_added"]) is not int or not 0 <= row["date_added"] <= MAX_UINT:
        raise ValueError("Date added must fit an unsigned 32-bit timestamp.")
    row.setdefault("deleted", 0)
    if type(row["deleted"]) is not int or row["deleted"] not in (0, 1):
        raise ValueError("Invalid delete flag.")
    return row


def pack_record(record):
    row = validate_record(record)
    data = bytearray(SIZE)
    for key, _, start, width in FIELDS[:-1]:
        value = row[key]
        if key == "cgpa":
            value = int(Decimal(value) * 100)
        part = value.encode().ljust(width, b"\0") if isinstance(value, str) else int_to_bytes(value, width)
        data[start:start + width] = part
    return bytes(data)


def unpack_record(data):
    if len(data) != SIZE or data[61:] != bytes(3):
        raise ValueError("Invalid record length or reserved bytes.")
    row = {}
    for key, label, start, width in FIELDS[:-1]:
        part = data[start:start + width]
        if key in ("name", "department", "phone"):
            try:
                row[key] = part.rstrip(b"\0").decode("utf-8")
            except UnicodeDecodeError as exc:
                raise ValueError(f"Invalid UTF-8 in {label}.") from exc
        else:
            number = bytes_to_int(part)
            row[key] = f"{number // 100}.{number % 100:02}" if key == "cgpa" else number
    return validate_record(row)
