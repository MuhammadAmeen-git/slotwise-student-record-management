# Slotwise

**Fixed-Length Student Record Management System**  
An Advanced Database Management Systems desktop project built with Python, Tkinter and ttk. Every physical slot in `students.dat` occupies exactly 64 bytes. The interface lets you follow a student ID through its hash bucket to the bytes that store the record.

## Run

1. Extract the ZIP into a writable local folder.
2. Open the extracted `StudentRecordManagement` folder in VS Code or a terminal.
3. Launch the desktop application.

```bash
python main.py
```

Use Python 3.9 or newer with Tkinter and a graphical desktop. All application imports come from the Python standard library or the five project modules. The first launch creates an empty database in `data/` beside `main.py`. Subsequent launches reopen the same files. Opening the app from another working directory still uses the same database.

## Try the storage model

1. In **Add / Edit**, register students 7 and 15. Use any valid names, departments, CGPAs and phone numbers. With the initial eight buckets, both IDs hash to bucket 7.
2. In **Storage Map**, seek ID 15. The trace shows a collision, a probe into bucket 0, the returned offset of 64, and the read of physical slot 1.
3. In **Hex Viewer**, inspect slot 1. Select **Name** or click a byte in the record strip. Compare the UTF-8 data with its trailing null bytes.
4. In **Records**, delete ID 7 and turn on **Show deleted**. Seeking ID 15 still works because a tombstone preserves its probe chain. Restore ID 7 to reverse the deletion.
5. Delete ID 7 again. Adding another student now offers to reuse slot 0. Alternatively, select deleted ID 7 and choose **Compact**; ID 15 moves to slot 0, byte offset 0. Either operation permanently releases the overwritten or removed ID.

## Project structure

| Path | Responsibility |
|---|---|
| `main.py` | Opens the main window and locates the working data folder. |
| `ui.py` | Implements the five pages, Canvas graphics, notifications, background task queue and timed animations. |
| `record.py` | Defines field boundaries, validates input and converts between student values and their 64-byte representation. |
| `index.py` | Implements the open-addressed hash table, collision probing, tombstones, resizing and binary index persistence. |
| `storage.py` | Owns data access, record changes, recovery, compaction, CSV export, backups and restoration. |
| `data/` | Holds the generated `students.dat` and `students.idx`, an ownership lock and, during a record write, a recovery journal. |
| `backups/` | Suggested parent directory for timestamped backup folders. |
| `tests/` | Contains standard-library unit and desktop integration tests. Tests create disposable databases. |

## Record and index formats

Offsets are zero-based. **File offset = physical slot × 64.** The ID is a lookup key. IDs can have gaps and can be much larger than the number of records.

| Slot bytes | Field | Encoding |
|---|---|---|
| 0 | Delete flag | 0 active, 1 deleted |
| 1–4 | Student ID | Positive unsigned 32-bit integer |
| 5–28 | Name | 24 UTF-8 bytes |
| 29–40 | Department | 12 UTF-8 bytes |
| 41–44 | CGPA | Unsigned integer in hundredths, 0–400 |
| 45–56 | Phone | 12 UTF-8 bytes, digits with optional leading + |
| 57–60 | Date added | Unsigned Unix timestamp in seconds |
| 61–63 | Reserved | Three zero bytes |

Integers use little-endian base-256 conversion. Text uses trailing null padding. Text fields accept printable characters and are checked after UTF-8 encoding. The phone field preserves leading zeroes. CGPA accepts up to two decimal places. Updates preserve the student ID, date added and physical slot.

The index header contains `SWIX`, version 1, a four-byte capacity and a four-byte active count. Each 13-byte bucket stores a state byte, four-byte key and eight-byte offset. Probes start at `key % capacity` and wrap at the end. Insertions reuse tombstones. Rehashing clears accumulated tombstones or grows the table when needed.

At startup the storage engine verifies every physical record, including deleted records. It checks the persisted index against the active IDs and offsets and verifies that probing reaches every entry. It rebuilds a missing, stale or malformed index from the data file. Duplicate IDs across active and deleted records are rejected.

## Desktop features

| Page | What you can do |
|---|---|
| Dashboard | Inspect counts, file bytes, average active CGPA, department distribution, physical allocation, index occupancy and recent session activity. Click the active or deleted metric to open its records. Backup, restore and index rebuilding are available here. |
| Records | Search cached records by ID or name, sort columns, filter by status and inspect offsets. Add, edit, soft-delete, restore, compact and export. The table displays up to 100 rows per page. |
| Add / Edit | Validate student fields, see their byte allocations and confirm before reusing a deleted slot. |
| Hex Viewer | Read real bytes for the selected slot and its immediate neighbors. Inspect hex and ASCII, select a field or byte, and see its relative range, absolute offset, stored value and padding. |
| Storage Map | Inspect 32 positions per page. Teal marks active records, terracotta marks deleted records, and grey marks unallocated positions with zero allocated bytes. Seek by ID to replay the actual hash probes and file access. |

Disk operations use one serialized background worker. Tk updates widgets on the main thread. A progress indicator remains active during long operations. Large cached lists are filtered and sorted on the worker, and stale query results are discarded.

## Persistence, exports and recovery

- **Individual writes.** A local journal records the old bytes and file length before an append, overwrite or flag change. A completed delete writes one byte to the data file. Opening the database rolls back an interrupted record write before validating the index.
- **Compaction.** In Records, select a deleted student and choose **Compact** to remove that student while preserving other deleted records. Records are copied in physical order to a temporary file, which is scanned and validated. Replacing the authoritative data file commits the new layout. If the application stops between index and data replacements, startup reconciles the index.
- **CSV.** Export defaults to active records, supports deleted records on request and writes UTF-8 with a byte-order mark. Formula-like text receives an apostrophe in the exported cell. Student data in the database retains its original value.
- **Backup.** Each backup folder holds both binary files and a SHA-256 checksum of the data. Restore verifies the checksum and record layout before replacing the working database. A missing or invalid backup index is rebuilt. Keep the checksum with its data file so an accidentally shortened backup, even by an exact multiple of 64 bytes, can be detected.
- **Damaged working data.** If startup reports corruption, close the application and retain the entire damaged data folder. To recover through the interface, move that folder to a separate location, start Slotwise with a new empty data folder, and choose **Dashboard → Restore backup**. The original folder remains available for investigation.

## Verification

```bash
python -m unittest discover -s tests -v
```

The suite covers byte positions, UTF-8 limits, malformed records, collision chains, randomized hash operations, persistence, duplicate IDs, update invariants, single-byte deletion, restoration, slot reuse, offsets, journal rollback, failed compaction, stale index recovery, backup verification and CSV escaping. It also covers a 10,000-record database, all five desktop pages, action buttons, live filtering, seek traces, field highlighting, resizing and event-loop responsiveness. GUI tests use a real Tk display and skip when no display is available.

## Scope and limitations

- Slotwise supports one open application instance per working database. The lock is released when the process exits. Use a writable local filesystem and close the application before moving its working files.
- The records view keeps a validated snapshot in memory. A data change refreshes this snapshot, and an index-changing write persists the complete index. These choices keep the design straightforward and make very large, write-heavy workloads more expensive.
- Recent activity lasts for the current session. Student data and backups are ordinary unencrypted local files. Access follows the operating system's file permissions.
- Linux desktop tests used Python 3.12 with Tk 9.0 and Python 3.13 with Tk 8.6. Native Windows and macOS desktop testing remains outstanding.
