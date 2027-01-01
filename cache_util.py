"""Shared stale-while-revalidate (SWR) and static-file caching helpers for Boat dashboard app.

Standard library only. Replaces duplicated snapshot/background-refresh boilerplate across
Refrigeration and API modules, and pre-gzips static assets once per file mtime.
"""
import gzip, hashlib, json, os, threading, time


class SwrCache:
    """Thread-safe stale-while-revalidate cache with optional disk snapshot & JSON serialization."""

    def __init__(self, ttl_s, compute_fn, name="swr", snapshot_path=None, valid_fn=None,
                 serialize=False, refresh_s=None):
        self.ttl_s = float(ttl_s)
        self.refresh_s = float(refresh_s) if refresh_s is not None else max(1.0, self.ttl_s * 0.8)
        self.compute_fn = compute_fn
        self.name = name
        self.snapshot_path = snapshot_path
        self.valid_fn = valid_fn
        self.serialize = serialize
        self._lock = threading.Lock()
        self._run_lock = threading.Lock()
        self._data = None
        self._body = None
        self._t = 0.0
        self._busy = False
        self._gen = 0
        self._snap_loaded = False

    def _encode(self, d):
        if isinstance(d, (bytes, bytearray)):
            return bytes(d)
        return json.dumps(d, separators=(",", ":"), default=str).encode()

    def _is_valid(self, d):
        if d is None:
            return False
        if self.valid_fn is not None:
            try:
                return bool(self.valid_fn(d))
            except Exception:
                return False
        return True

    def _load_snapshot_locked(self):
        if self._snap_loaded or not self.snapshot_path:
            return
        self._snap_loaded = True
        try:
            with open(self.snapshot_path, "r") as fh:
                j = json.load(fh)
            d = j.get("data")
            if self._is_valid(d):
                self._data = d
                if self.serialize:
                    self._body = self._encode(d)
                self._t = 0.0  # stale: served immediately, refreshed in background
        except Exception:
            pass

    def _save_snapshot(self, d, t):
        if not self.snapshot_path or not self._is_valid(d):
            return
        try:
            os.makedirs(os.path.dirname(self.snapshot_path), exist_ok=True)
            tmp = self.snapshot_path + ".tmp"
            with open(tmp, "w") as fh:
                json.dump({"t": t, "data": d}, fh, separators=(",", ":"), default=str)
            os.replace(tmp, self.snapshot_path)
        except Exception:
            pass

    def _refresh(self, gen=None):
        with self._run_lock:
            if gen is None:
                with self._lock:
                    gen = self._gen
            d = self.compute_fn()
            t = time.time()
            body = self._encode(d) if self.serialize else None
            with self._lock:
                # Keep last good value if a background refresh produced an invalid/error payload
                if not self._is_valid(d) and self._is_valid(self._data):
                    return self._body if self.serialize else self._data
                if gen != self._gen:
                    return self._body if self.serialize else self._data
                self._data = d
                self._body = body
                self._t = t
            self._save_snapshot(d, t)
            return body if self.serialize else d

    def _refresh_bg(self):
        try:
            self._refresh()
        finally:
            with self._lock:
                self._busy = False

    def kick(self):
        with self._lock:
            if self._busy:
                return
            self._busy = True
        threading.Thread(target=self._refresh_bg, daemon=True, name=self.name + "-refresh").start()

    def invalidate(self):
        with self._lock:
            self._gen += 1
            self._t = 0.0

    def get(self, force=False):
        now = time.time()
        with self._lock:
            self._load_snapshot_locked()
            cur = self._body if self.serialize else self._data
            if not force and cur is not None:
                if now - self._t >= self.ttl_s and not self._busy:
                    self._busy = True
                    threading.Thread(target=self._refresh_bg, daemon=True, name=self.name + "-refresh").start()
                return cur
            if force:
                self._gen += 1
                gen = self._gen
            else:
                gen = self._gen
        return self._refresh(gen=gen)

    def start_background(self, period=30):
        def loop():
            while True:
                try:
                    due = False
                    with self._lock:
                        self._load_snapshot_locked()
                        if (self._data is None or time.time() - self._t >= self.refresh_s) and not self._busy:
                            self._busy = True
                            due = True
                    if due:
                        self._refresh_bg()
                except Exception:
                    pass
                time.sleep(period)
        threading.Thread(target=loop, daemon=True, name=self.name + "-warm").start()


class StaticFileCache:
    """In-memory static asset cache keyed by (mtime_ns, size), with pre-computed gzip and weak ETag."""

    def __init__(self, gzip_min_bytes=1024):
        self._lock = threading.Lock()
        self._items = {}
        self._gzip_min = gzip_min_bytes

    def get(self, path, compressible=True):
        st = os.stat(path)
        sig = (st.st_mtime_ns, st.st_size)
        with self._lock:
            item = self._items.get(path)
            if item is not None and item["sig"] == sig:
                return item
        with open(path, "rb") as fh:
            raw = fh.read()
        gz = gzip.compress(raw, 6) if (compressible and len(raw) >= self._gzip_min) else None
        etag = 'W/"%s"' % hashlib.md5(raw).hexdigest()
        item = {"sig": sig, "raw": raw, "gz": gz, "etag": etag}
        with self._lock:
            self._items[path] = item
        return item
