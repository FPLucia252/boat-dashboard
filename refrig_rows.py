"""Shared per-file cache of parsed ~/power daily CSV rows for the Refrigeration charts (Dec 19, 2026).

The Refrigeration chart endpoints (24 h sparklines in /api/data and /api/fridge-span) re-parsed
5-12 daily power CSVs (~6.6 MB, ~17k rows each) with csv.reader on every cache miss, which took
1.5-8 s on the Pi. Past days' files do not change, so their parsed rows are kept in memory and
reused while the file's mtime and size are unchanged; only today's file is re-read.

Rows are read exactly as before (text mode, newline="", csv.reader), so NUL bytes and quoting are
handled the same way. If reading fails, the rows read so far are returned together with the
exception, and nothing is cached, so each caller keeps its own original error behaviour. Read only."""
import csv, gzip, os, threading

_lock = threading.Lock()
_files = {}   # path -> (mtime_ns, size, header, rows)
MAX_FILES = 20
KEEP_COLS = ("time_utc", "soc_pct", "fridge_f", "freezer_f", "chest_f", "inside_f", "inside_age_s")


def _open(p):
    if p.endswith(".gz"):
        return gzip.open(p, "rt", newline="")
    return open(p, newline="")


def read(p):
    """Return (header, rows, error) for a power CSV, from cache when the file is unchanged."""
    try:
        st = os.stat(p)
        key = (st.st_mtime_ns, st.st_size)
    except OSError:
        key = None
    if key is not None:
        with _lock:
            c = _files.get(p)
        if c is not None and (c[0], c[1]) == key:
            return c[2], c[3], None
    hdr, rows, err = None, [], None
    try:
        with _open(p) as f:
            rd = csv.reader(f)
            hdr = next(rd, None)
            if hdr:
                # keep only the columns the Refrigeration charts use (74 columns -> 7), to bound memory
                keep = [i for i, c in enumerate(hdr) if c in KEEP_COLS]
                # first occurrence wins, as list.index() does on the full header
                seen, keep2 = set(), []
                for i in keep:
                    if hdr[i] not in seen:
                        seen.add(hdr[i]); keep2.append(i)
                keep = keep2
                hdr = [hdr[i] for i in keep]
                for r in rd:
                    # short rows: a missing kept field becomes None; callers treat None like a missing/blank
                    # field (parse fails -> row skipped, fnum/_f(None) -> None), same as the length checks before
                    rows.append(tuple([r[i] if i < len(r) else None for i in keep]) if r else ())
    except Exception as ex:
        err = ex
    if err is None and hdr and key is not None:
        try:
            st2 = os.stat(p)
            if (st2.st_mtime_ns, st2.st_size) == key:   # unchanged while reading
                with _lock:
                    _files[p] = (key[0], key[1], hdr, rows)
                    if len(_files) > MAX_FILES:
                        for old in sorted(_files)[:len(_files) - MAX_FILES]:
                            _files.pop(old, None)
        except OSError:
            pass
    return hdr, rows, err
