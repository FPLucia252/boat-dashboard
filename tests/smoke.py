#!/usr/bin/env python3
"""Fast smoke test for the Boat dashboard web app (~/boat-dashboard-app).

Pure Python stdlib, no external dependencies.

  python3 tests/smoke.py                 offline checks (syntax, tags, assets, fast unit tests)
  python3 tests/smoke.py --live          offline checks + live HTTP checks
  python3 tests/smoke.py --live --url http://127.0.0.1:8088

Exit status 0 = all checks passed, 1 = at least one failure.
"""
import argparse
import json
import os
import py_compile
import re
import shutil
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Directories that are runtime data, vendored libs, virtualenvs or backups.
SKIP_DIRS = {
    ".git", "state", "backups", "blink-venv", "amvendor_libs", "bin",
    "stage_dummy", "node_modules", "__pycache__", "data",
}

# Live routes: (path, expect_json)
LIVE_ROUTES = [
    ("/", False),
    ("/api/data", True),
    ("/api/reports", True),
    ("/api/power", True),
    ("/api/weather", True),
    ("/api/tides", True),
    ("/api/wm", True),
    ("/manifest.json", True),
]

failures = []
notes = []


def fail(msg):
    failures.append(msg)
    print("FAIL  " + msg)


def ok(msg):
    print("ok    " + msg)


def walk_files(start, suffix):
    for dp, dns, fns in os.walk(start):
        dns[:] = [d for d in dns if d not in SKIP_DIRS]
        for fn in fns:
            if fn.endswith(suffix) and ".bak" not in fn:
                yield os.path.join(dp, fn)


def rel(p):
    return os.path.relpath(p, ROOT)


def check_python():
    n = 0
    bad = 0
    with tempfile.TemporaryDirectory(prefix="boat-smoke-") as td:
        for i, p in enumerate(sorted(walk_files(ROOT, ".py"))):
            n += 1
            try:
                py_compile.compile(p, cfile=os.path.join(td, f"{i}.pyc"), doraise=True)
            except py_compile.PyCompileError as e:
                bad += 1
                fail(f"python syntax: {rel(p)}: {e.msg.strip().splitlines()[-1] if e.msg else e}")
    if not bad:
        ok(f"python: {n} .py files compile")


SCRIPT_OPEN = re.compile(r"<script\b", re.I)
SCRIPT_CLOSE = re.compile(r"<\/script\s*>", re.I)
ESCAPED_CLOSE = re.compile(r"<\\/script|&lt;/script", re.I)


def check_html():
    static = os.path.join(ROOT, "static")
    n = 0
    bad = 0
    for p in sorted(walk_files(static, ".html")):
        n += 1
        with open(p, encoding="utf-8", errors="replace") as fh:
            txt = fh.read()
        esc = ESCAPED_CLOSE.findall(txt)
        if esc:
            bad += 1
            fail(rf"html: {rel(p)} contains escaped <\/script> ({len(esc)}x, e.g. {esc[0]!r})")
        opens = len(SCRIPT_OPEN.findall(txt))
        closes = len(SCRIPT_CLOSE.findall(txt))
        if opens != closes:
            bad += 1
            fail(rf"html: {rel(p)} unbalanced script tags: {opens} <script vs {closes} <\/script>")
    if not bad:
        ok(f"html: {n} .html files in static/ have balanced, unescaped script tags")


def check_js():
    jsdir = os.path.join(ROOT, "static", "js")
    if not os.path.isdir(jsdir):
        notes.append("static/js missing")
        print("skip  js: static/js not found")
        return
    node = shutil.which("node")
    files = sorted(walk_files(jsdir, ".js"))
    if not node:
        print(f"skip  js: node not available ({len(files)} files not syntax-checked)")
        return
    bad = 0
    for p in files:
        r = subprocess.run([node, "--check", p], capture_output=True, text=True, timeout=20)
        if r.returncode != 0:
            bad += 1
            err = (r.stderr or r.stdout).strip().splitlines()
            fail(f"js syntax: {rel(p)}: " + (err[0] if err else "node --check failed"))
    if not bad:
        ok(f"js: {len(files)} files in static/js pass node --check")


ATTR_REF = re.compile(r"""(?:src|href)\s*=\s*["']([^"']+)["']""", re.I)
MODS_REF = re.compile(r"""["'](/(?:js|css|leaflet|static)/[^"']+)["']""")


def resolve_asset(url):
    """Map a URL path served by server.py to a file under static/, or None if external/dynamic."""
    url = url.strip()
    if not url or url.startswith(("http://", "https://", "//", "data:", "mailto:", "#", "javascript:", "blob:")):
        return None
    path = url.split("#", 1)[0].split("?", 1)[0]
    if not path.startswith("/"):
        path = "/" + path
    static = os.path.join(ROOT, "static")
    if path in ("/", "/index.html"):
        return os.path.join(static, "index.html")
    if path.startswith("/api/"):
        return None  # dynamic endpoint
    if path.startswith("/static/"):
        return os.path.join(static, path[len("/static/"):])
    # Everything else served from static/ by name or subdir (/css/, /js/, /leaflet/, /qr.js, ...)
    return os.path.join(static, path.lstrip("/"))


def check_assets():
    idx = os.path.join(ROOT, "static", "index.html")
    if not os.path.isfile(idx):
        fail("assets: static/index.html missing")
        return
    with open(idx, encoding="utf-8", errors="replace") as fh:
        txt = fh.read()
    refs = set(ATTR_REF.findall(txt)) | set(MODS_REF.findall(txt))
    checked = 0
    bad = 0
    for url in sorted(refs):
        fp = resolve_asset(url)
        if fp is None:
            continue
        checked += 1
        if not os.path.isfile(fp):
            bad += 1
            fail(f"assets: static/index.html references {url} -> missing {rel(fp)}")
    if not bad:
        ok(f"assets: {checked} local assets referenced by static/index.html exist")


def _run_test(path, label, timeout):
    if not os.path.isfile(path):
        fail("%s: %s missing" % (label, os.path.relpath(path, ROOT)))
        return False
    r = subprocess.run([sys.executable, path], capture_output=True, text=True, timeout=timeout)
    if r.returncode != 0:
        err = (r.stderr or r.stdout or "").strip().splitlines()
        fail("%s: tests failed" % label + (": " + err[-1] if err else ""))
        if r.stdout:
            print(r.stdout)
        if r.stderr:
            print(r.stderr)
        return False
    return True


def check_anchor_mode():
    if not _run_test(os.path.join(ROOT, "tests", "test_anchor_mode.py"), "anchor mode", 60):
        return
    if not _run_test(os.path.join(ROOT, "tests", "test_live_isolation.py"), "live isolation", 60):
        return
    if not _run_test(os.path.join(ROOT, "tests", "test_anchor_circle.py"), "anchor circle", 60):
        return
    if not _run_test(os.path.join(ROOT, "tests", "test_anchor_chain_reach.py"), "anchor chain reach", 60):
        return
    ok("anchor mode: promotion, reset, and live-path isolation tests passed")


def check_live(base):
    base = base.rstrip("/")
    bad = 0
    for path, want_json in LIVE_ROUTES:
        url = base + path
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "boat-dashboard-smoke/1"})
            with urllib.request.urlopen(req, timeout=15) as r:
                status = r.status
                body = r.read()
        except urllib.error.HTTPError as e:
            bad += 1
            fail(f"live: {path} HTTP {e.code}")
            continue
        except Exception as e:
            bad += 1
            fail(f"live: {path} error {type(e).__name__}: {e}")
            continue
        if status != 200:
            bad += 1
            fail(f"live: {path} HTTP {status}")
            continue
        if want_json:
            try:
                json.loads(body.decode("utf-8"))
            except Exception as e:
                bad += 1
                fail(f"live: {path} invalid JSON ({e})")
                continue
        print(f"ok    live: {path} 200{' JSON' if want_json else ''} ({len(body)} bytes)")
    if not bad:
        ok(f"live: {len(LIVE_ROUTES)} routes on {base} healthy")


def main():
    ap = argparse.ArgumentParser(description="Boat dashboard app smoke test")
    ap.add_argument("--live", action="store_true", help="also check live HTTP endpoints")
    ap.add_argument("--url", default="http://127.0.0.1:8088", help="base URL for --live")
    a = ap.parse_args()
    t0 = time.time()
    check_python()
    check_html()
    check_js()
    check_assets()
    check_anchor_mode()
    if not _run_test(os.path.join(ROOT, "tests", "test_alerts_logbook.py"), "alerts and logbook", 90):
        fail("alerts and logbook: unit tests failed")
    else:
        ok("alerts and logbook: thresholds, barometer, logbook, and access tests passed")
    if a.live:
        check_live(a.url)
    dt = time.time() - t0
    if failures:
        print(f"SMOKE FAILED: {len(failures)} failure(s) in {dt:.2f}s")
        return 1
    print(f"SMOKE PASSED in {dt:.2f}s")
    return 0


if __name__ == "__main__":
    sys.exit(main())
