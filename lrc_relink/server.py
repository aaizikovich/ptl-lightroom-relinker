"""Local preview page: a tiny HTTP server on 127.0.0.1 that only this Mac can reach."""

from __future__ import annotations

import json
import os
import secrets
import socketserver
import subprocess
import sys
import threading
import traceback
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from . import applier, planner
from . import __version__
from .catalog import DEMO_DIR, TESTED_VERSIONS, Catalog, CatalogError, lightroom_running, mount_point

STATIC = Path(__file__).parent / "static"
SETTINGS = (Path(DEMO_DIR) / "settings.json" if DEMO_DIR else
            Path.home() / "Library" / "Application Support" / "PTL Lightroom Relinker" / "settings.json")
TOKEN = secrets.token_urlsafe(16)
_lock = threading.Lock()  # one scan or write at a time


def load_settings() -> dict:
    try:
        return json.loads(SETTINGS.read_text())
    except Exception:
        return {}


def save_settings(**kw) -> None:
    s = load_settings()
    s.update(kw)
    SETTINGS.parent.mkdir(parents=True, exist_ok=True)
    SETTINGS.write_text(json.dumps(s, indent=2))


def find_catalogs() -> list[str]:
    base = Path(DEMO_DIR) / "Lightroom Catalogs" if DEMO_DIR else Path.home() / "Pictures" / "Lightroom Catalogs"
    out = []
    for dirpath, dirnames, filenames in os.walk(base):
        depth = len(Path(dirpath).relative_to(base).parts)
        # skip preview bundles, backups, and anything deep
        dirnames[:] = [d for d in dirnames if depth < 3 and not d.endswith(".lrdata")
                       and d not in ("Backups", "Relink Backups")]
        out += [os.path.join(dirpath, f) for f in filenames if f.endswith(".lrcat")]
    return sorted(out)


def choose(kind: str) -> str | None:
    """Native macOS file or folder picker."""
    if kind == "catalog":
        script = 'POSIX path of (choose file with prompt "Choose a Lightroom Classic catalog" of type {"lrcat", "com.adobe.lightroom.catalog"})'
    else:
        script = 'POSIX path of (choose folder with prompt "Choose an archive folder or drive")'
    r = subprocess.run(["osascript", "-e", script], capture_output=True, text=True)
    return r.stdout.strip() or None


def api_state(_: dict) -> dict:
    s = load_settings()
    return {
        "catalogs": find_catalogs(),
        "drives": planner.connected_drives(),
        "settings": s,
        "lightroom_running": lightroom_running(),
        "version": __version__,
        "demo": DEMO_DIR.rstrip("/"),
    }


def api_check(body: dict) -> dict:
    cat = Catalog(body["catalog"])
    cat.validate()
    snap = cat.snapshot()
    drives = {}
    for f in snap.folders.values():
        m = mount_point(f.full_path)
        d = drives.setdefault(m, {"drive": m, "connected": os.path.isdir(m), "folders": 0, "missing": 0})
        d["folders"] += 1
        if d["connected"] and not os.path.isdir(f.full_path):
            d["missing"] += 1
    version = cat.version()
    return {
        "catalog": str(cat.path),
        "version": version,
        "version_tested": cat.version_tested(),
        "tested_with": ", ".join(TESTED_VERSIONS.values()),
        "blockers": cat.write_blockers(),
        "drives": sorted(drives.values(), key=lambda d: d["drive"]),
        "logs": applier.list_logs(cat),
    }


def api_scan(body: dict) -> dict:
    cat = Catalog(body["catalog"])
    cat.validate()
    save_settings(catalog=str(cat.path), sources=body.get("sources") or [], destinations=body["destinations"],
                  whole_drive=bool(body.get("whole_drive")))
    res = planner.scan(cat, body.get("sources") or None, body["destinations"], whole_drive=bool(body.get("whole_drive")))
    out = res.to_dict()
    out["blockers"] = cat.write_blockers()
    return out


def api_apply(body: dict) -> dict:
    cat = Catalog(body["catalog"])
    cat.validate()
    return applier.apply(cat, body["approvals"], body.get("sources") or None, body["destinations"],
                         body["mtime"], body["size"], whole_drive=bool(body.get("whole_drive")),
                         allow_untested=bool(body.get("allow_untested")))


def api_undo(body: dict) -> dict:
    cat = Catalog(body["catalog"])
    cat.validate()
    return applier.undo(cat, body["log"])


def api_choose(body: dict) -> dict:
    return {"path": choose(body.get("kind", "folder"))}


def api_reveal(body: dict) -> dict:
    p = body["path"]
    if Path(p).exists() and ("Relink Backups" in p or p.endswith(".lrcat")):
        subprocess.run(["open", "-R", p])
    return {"ok": True}


ROUTES = {"state": api_state, "check": api_check, "scan": api_scan, "apply": api_apply,
          "undo": api_undo, "choose": api_choose, "reveal": api_reveal}
WRITES = {"apply", "undo"}


class Handler(BaseHTTPRequestHandler):
    def log_message(self, fmt, *args):  # keep the terminal quiet
        pass

    def _send(self, code: int, body: bytes, ctype: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Cache-Control", "no-store")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        u = urlparse(self.path)
        if u.path in ("/", "/index.html"):
            if parse_qs(u.query).get("t", [""])[0] != TOKEN:
                return self._send(403, b"Open the link printed in the Terminal window.", "text/plain")
            html = (STATIC / "index.html").read_text().replace("__TOKEN__", TOKEN)
            return self._send(200, html.encode(), "text/html; charset=utf-8")
        self._send(404, b"not found", "text/plain")

    def do_POST(self):
        u = urlparse(self.path)
        name = u.path.removeprefix("/api/")
        if self.headers.get("X-Token") != TOKEN or name not in ROUTES:
            return self._send(403, b'{"error":"forbidden"}', "application/json")
        try:
            body = json.loads(self.rfile.read(int(self.headers.get("Content-Length", 0))) or b"{}")
            with _lock:
                result = ROUTES[name](body)
            self._send(200, json.dumps(result).encode(), "application/json")
        except CatalogError as e:
            self._send(400, json.dumps({"error": str(e)}).encode(), "application/json")
        except Exception as e:
            traceback.print_exc()
            self._send(500, json.dumps({"error": f"{type(e).__name__}: {e}"}).encode(), "application/json")


class LocalServer(ThreadingHTTPServer):
    daemon_threads = True

    def server_bind(self):
        # Skip HTTPServer's reverse-DNS lookup (socket.getfqdn), which can stall for a long time.
        socketserver.TCPServer.server_bind(self)
        self.server_name, self.server_port = "127.0.0.1", self.server_address[1]


def _stop_when_stdin_closes() -> None:
    # The Mac app keeps a pipe open on our stdin. If the app goes away, even without quitting
    # cleanly, the pipe closes and the server stops with it. A relink in progress is one SQLite
    # transaction, so stopping halfway leaves the catalog as it was.
    try:
        while sys.stdin.buffer.read(4096):
            pass
    finally:
        os._exit(0)


def serve(port: int = 0, open_browser: bool = True, until_stdin_closes: bool = False) -> None:
    if until_stdin_closes:
        threading.Thread(target=_stop_when_stdin_closes, daemon=True).start()
    httpd = LocalServer(("127.0.0.1", port), Handler)
    url = f"http://127.0.0.1:{httpd.server_address[1]}/?t={TOKEN}"
    print("PTL Lightroom Relinker is running.")
    print(f"Open: {url}")
    print("Close this window (or press Ctrl-C) to stop it.")
    if open_browser:
        threading.Timer(0.5, lambda: webbrowser.open(url)).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
