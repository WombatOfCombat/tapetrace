"""Local app server: `tapetrace gui`.

Standard library only. Binds 127.0.0.1 on a free port; every launch has a random token.
- GET / needs ?token=…; it sets a per-port cookie so later GETs (files, downloads) work.
- Every POST also needs the token in the X-Tapetrace-Token header (a cross-site page cannot set it).
- The Host header must be 127.0.0.1:<port> or localhost:<port> (blocks DNS rebinding).

A run is `python -m tapetrace.cli convert … --progress` in its own process group, so cancel is
a clean kill. The server never imports the router: it reads the CLI's output files like any user.
"""
from __future__ import annotations

import io
import json
import mimetypes
import os
import re
import secrets
import shutil
import signal
import subprocess
import sys
import threading
import time
import tomllib
import traceback
import zipfile
from dataclasses import dataclass, field
from http.cookies import SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, unquote, urlparse

from pydantic import ValidationError

from ..config import Config, Gui
from .assets import app_page, static_file

SAFE_NAME = re.compile(r"[^A-Za-z0-9._-]+")


def cache_dir() -> Path:
    base = os.environ.get("XDG_CACHE_HOME") or os.path.join(os.path.expanduser("~"), ".cache")
    return Path(base) / "tapetrace" / "gui"


def safe_name(name: str, fallback: str = "board") -> str:
    stem = SAFE_NAME.sub("_", Path(name).name).strip("._")
    return stem or fallback


def validation_errors(e: ValidationError) -> list[dict]:
    return [{"loc": ".".join(str(x) for x in err["loc"]), "msg": err["msg"]} for err in e.errors()]


# ---- boards -------------------------------------------------------------------------------------
def board_summary(path: Path) -> dict:
    """What the app shows about a board before any run: refs, nets, layers, size, drawing."""
    from ..export.designed import designed_svg
    from ..ingest.kicad import load_kicad
    b = load_kicad(path)
    svg, stats = designed_svg(b)
    refs = sorted((c.ref for c in b.components if not c.virtual), key=_natural)
    nets = sorted({p.net for _, p in b.pads() if p.net}, key=_natural)
    return {"name": path.name, "kicad_version": b.version, "refs": refs, "nets": nets, "stats": stats, "svg": svg,
            "warnings": list(b.warnings)}


def _natural(s: str):
    return [int(t) if t.isdigit() else t for t in re.split(r"(\d+)", s)]


# ---- runs ---------------------------------------------------------------------------------------
@dataclass
class Job:
    id: str
    board: Path
    out: Path
    proc: subprocess.Popen | None = None
    status: str = "running"            # running | done | failed | cancelled
    returncode: int | None = None
    started: float = field(default_factory=time.monotonic)
    ended: float | None = None
    events: list[dict] = field(default_factory=list)
    log: list[str] = field(default_factory=list)
    lock: threading.Lock = field(default_factory=threading.Lock)

    def elapsed(self) -> float:
        return round((self.ended or time.monotonic()) - self.started, 1)

    def view(self, since_ev: int = 0, since_log: int = 0) -> dict:
        with self.lock:
            d = {"id": self.id, "status": self.status, "returncode": self.returncode, "elapsed": self.elapsed(),
                 "events": self.events[since_ev:], "n_events": len(self.events),
                 "log": self.log[since_log:], "n_log": len(self.log), "out_dir": str(self.out)}
        if self.status != "running":
            d["files"] = sorted(str(p.relative_to(self.out)) for p in self.out.rglob("*")
                                if p.is_file() and p.name not in ("settings.json",))
            rp = self.out / "report.json"
            d["report"] = json.loads(rp.read_text()) if rp.exists() else None
        return d


class App:
    def __init__(self, gui: Gui | None = None, work: Path | None = None):
        self.gui = gui or Gui()
        self.work = work or cache_dir()
        (self.work / "boards").mkdir(parents=True, exist_ok=True)
        (self.work / "runs").mkdir(parents=True, exist_ok=True)
        self.token = secrets.token_urlsafe(24)
        self.boards: dict[str, dict] = {}      # id -> {"path": Path, "summary": dict}
        self.jobs: dict[str, Job] = {}
        self.current: Job | None = None
        self.last_seen = time.monotonic()
        self.lock = threading.Lock()
        self.port = 0
        self.preload: str | None = None

    # boards
    def add_board(self, name: str, data: bytes) -> dict:
        if len(data) > self.gui.max_upload_mb * 1e6:
            raise ValueError(f"board file is larger than gui.max_upload_mb ({self.gui.max_upload_mb:g} MB)")
        bid = secrets.token_hex(6)
        d = self.work / "boards" / bid
        d.mkdir(parents=True)
        path = d / (safe_name(name) if name.endswith(".kicad_pcb") else safe_name(name) + ".kicad_pcb")
        path.write_bytes(data)
        try:
            summary = board_summary(path)
        except Exception as e:     # any parse error goes back to the user as a message
            shutil.rmtree(d, ignore_errors=True)
            raise ValueError(f"could not read {name}: {e}") from e
        summary["id"] = bid
        self.boards[bid] = {"path": path, "summary": summary}
        return summary

    def add_board_path(self, path: str) -> dict:
        p = Path(path)
        return self.add_board(p.name, p.read_bytes())

    # runs
    def start_run(self, board_id: str, settings: dict) -> Job:
        with self.lock:
            if self.current is not None and self.current.status == "running":
                raise RuntimeError("a run is already going")
            if board_id not in self.boards:
                raise KeyError("open a board first")
            Config.model_validate(settings)        # raises ValidationError
            board = self.boards[board_id]["path"]
            stamp = time.strftime("%Y%m%d-%H%M%S")
            jid = f"{board.stem}-{stamp}-{secrets.token_hex(2)}"
            out = self.work / "runs" / jid
            out.mkdir(parents=True)
            (out / "settings.json").write_text(json.dumps(settings, indent=2, sort_keys=True))
            self._prune_runs(keep=self.gui.keep_runs - 1)
            job = Job(jid, board, out)
            cmd = [sys.executable, "-m", "tapetrace.cli", "convert", str(board), "-o", str(out),
                   "-c", str(out / "settings.json"), "--progress"]
            job.log.append("$ tapetrace convert " + board.name + " -c settings.json --progress")
            job.proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                        bufsize=1, start_new_session=True)
            self.jobs[jid] = job
            self.current = job
        threading.Thread(target=self._pump, args=(job, job.proc.stdout, False), daemon=True).start()
        threading.Thread(target=self._pump, args=(job, job.proc.stderr, True), daemon=True).start()
        threading.Thread(target=self._wait, args=(job,), daemon=True).start()
        return job

    def _pump(self, job: Job, stream, is_err: bool) -> None:
        for line in stream:
            line = line.rstrip("\n")
            ev = None
            if is_err and line.startswith("{"):
                try:
                    ev = json.loads(line)
                except json.JSONDecodeError:
                    ev = None
            with job.lock:
                if isinstance(ev, dict) and "stage" in ev:
                    job.events.append(ev)
                else:
                    job.log.append(line)

    def _wait(self, job: Job) -> None:
        rc = job.proc.wait()
        time.sleep(0.05)       # let the pump threads drain
        with job.lock:
            job.returncode = rc
            job.ended = time.monotonic()
            if job.status == "cancelled":
                return
            # the CLI exits 2 when the rule check fails; the files are still all there
            job.status = "done" if rc in (0, 2) and (job.out / "report.json").exists() else "failed"

    def cancel(self, jid: str) -> Job:
        job = self.jobs[jid]
        with job.lock:
            if job.status != "running":
                return job
            job.status = "cancelled"
            job.log.append("cancelled")
        try:
            os.killpg(job.proc.pid, signal.SIGTERM)
        except ProcessLookupError:
            pass
        return job

    def _prune_runs(self, keep: int) -> None:
        runs = sorted((p for p in (self.work / "runs").iterdir() if p.is_dir()), key=lambda p: p.stat().st_mtime)
        active = {j.out for j in self.jobs.values() if j.status == "running"}
        for p in runs[:max(0, len(runs) - keep)]:
            if p not in active:
                shutil.rmtree(p, ignore_errors=True)
                self.jobs.pop(p.name, None)

    def idle(self) -> bool:
        running = self.current is not None and self.current.status == "running"
        return not running and time.monotonic() - self.last_seen > self.gui.idle_timeout_s

    def state(self) -> dict:
        from ..config import Config as C
        return {"schema": C.model_json_schema(), "defaults": json.loads(C().model_dump_json()),
                "gui": json.loads(self.gui.model_dump_json()), "static": False,
                "boards": [b["summary"] for b in self.boards.values()],
                "preload": self.preload,
                "job": self.current.view() if self.current else None}


# ---- HTTP ---------------------------------------------------------------------------------------
class Handler(BaseHTTPRequestHandler):
    app: App
    server_version = "tapetrace"
    protocol_version = "HTTP/1.1"

    def log_message(self, fmt, *args):     # quiet
        if os.environ.get("TAPETRACE_GUI_LOG"):
            super().log_message(fmt, *args)

    # helpers
    def _send(self, code: int, body: bytes, ctype: str, extra: dict | None = None) -> None:
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "no-referrer")
        for k, v in (extra or {}).items():
            self.send_header(k, v)
        self.end_headers()
        if self.command != "HEAD":
            self.wfile.write(body)

    def _json(self, obj, code: int = 200) -> None:
        self._send(code, json.dumps(obj).encode(), "application/json")

    def _err(self, code: int, msg: str, **more) -> None:
        self._json({"error": msg, **more}, code)

    def _cookie_name(self) -> str:
        return f"tapetrace_{self.app.port}"

    def _host_ok(self) -> bool:
        host = self.headers.get("Host", "")
        return host in (f"127.0.0.1:{self.app.port}", f"localhost:{self.app.port}")

    def _token_ok(self, header_required: bool) -> bool:
        t = self.app.token
        if secrets.compare_digest(self.headers.get("X-Tapetrace-Token", ""), t):
            return True
        if header_required:
            return False
        c = SimpleCookie(self.headers.get("Cookie", ""))
        m = c.get(self._cookie_name())
        return m is not None and secrets.compare_digest(m.value, t)

    def _body(self) -> bytes:
        n = int(self.headers.get("Content-Length") or 0)
        if n > self.app.gui.max_upload_mb * 1e6 + 1e6:
            raise ValueError("request too large")
        return self.rfile.read(n) if n else b""

    # routes
    def do_HEAD(self):
        self.do_GET()

    def do_GET(self):
        if not self._host_ok():
            return self._send(403, b"forbidden host", "text/plain")
        u = urlparse(self.path)
        path = unquote(u.path)
        if path.startswith("/static/"):
            f = static_file(path[len("/static/"):])
            if f is None:
                return self._send(404, b"not found", "text/plain")
            return self._send(200, f[0], f[1])
        if path == "/":
            q = parse_qs(u.query)
            tok = (q.get("token") or [""])[0]
            if not secrets.compare_digest(tok, self.app.token) and not self._token_ok(False):
                return self._send(403, b"open the link printed by `tapetrace gui` (it carries the access token)",
                                  "text/plain")
            cookie = f"{self._cookie_name()}={self.app.token}; Path=/; HttpOnly; SameSite=Strict"
            page = app_page({"token": self.app.token, "static": False})
            return self._send(200, page.encode(), "text/html; charset=utf-8",
                              {"Set-Cookie": cookie, "Content-Security-Policy": CSP})
        if not self._token_ok(False):
            return self._send(403, b"forbidden", "text/plain")
        if path == "/api/state":
            return self._json(self.app.state())
        m = re.fullmatch(r"/api/run/([A-Za-z0-9._-]+)", path)
        if m:
            job = self.app.jobs.get(m.group(1))
            if job is None:
                return self._err(404, "no such run")
            q = parse_qs(u.query)
            return self._json(job.view(int((q.get("ev") or ["0"])[0]), int((q.get("log") or ["0"])[0])))
        m = re.fullmatch(r"/runs/([A-Za-z0-9._-]+)\.zip", path)
        if m:
            return self._zip(m.group(1))
        m = re.fullmatch(r"/runs/([A-Za-z0-9._-]+)/(.+)", path)
        if m:
            return self._file(m.group(1), m.group(2))
        return self._send(404, b"not found", "text/plain")

    def do_POST(self):
        if not self._host_ok():
            return self._send(403, b"forbidden host", "text/plain")
        if not self._token_ok(True):
            return self._err(403, "missing or wrong X-Tapetrace-Token")
        u = urlparse(self.path)
        path = unquote(u.path)
        self.app.last_seen = time.monotonic()
        try:
            body = self._body()
            if path == "/api/heartbeat":
                return self._json({"ok": True})
            if path == "/api/validate":
                try:
                    Config.model_validate(json.loads(body or b"{}"))
                except ValidationError as e:
                    return self._json({"ok": False, "errors": validation_errors(e)})
                return self._json({"ok": True, "errors": []})
            if path == "/api/profile/parse":
                try:
                    data = tomllib.loads(body.decode("utf-8"))
                except (tomllib.TOMLDecodeError, UnicodeDecodeError) as e:
                    return self._err(400, f"not a valid TOML profile: {e}")
                return self._json({"settings": data})
            if path == "/api/board":
                name = (parse_qs(u.query).get("name") or ["board.kicad_pcb"])[0]
                try:
                    return self._json(self.app.add_board(name, body))
                except ValueError as e:
                    return self._err(400, str(e))
            if path == "/api/run":
                req = json.loads(body or b"{}")
                try:
                    job = self.app.start_run(str(req.get("board", "")), req.get("settings") or {})
                except ValidationError as e:
                    return self._err(400, "settings are not valid", errors=validation_errors(e))
                except (KeyError, RuntimeError) as e:
                    return self._err(409, str(e).strip("'\""))
                return self._json(job.view())
            m = re.fullmatch(r"/api/run/([A-Za-z0-9._-]+)/(cancel|open)", path)
            if m:
                job = self.app.jobs.get(m.group(1))
                if job is None:
                    return self._err(404, "no such run")
                if m.group(2) == "cancel":
                    return self._json(self.app.cancel(job.id).view())
                opener = shutil.which("xdg-open")
                if opener is None:
                    return self._err(501, "xdg-open is not installed", path=str(job.out))
                subprocess.Popen([opener, str(job.out)], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                 start_new_session=True)
                return self._json({"ok": True, "path": str(job.out)})
            return self._err(404, "not found")
        except ValueError as e:
            return self._err(400, str(e))
        except Exception:      # noqa: BLE001 - report, don't kill the server
            return self._err(500, "internal error", trace=traceback.format_exc(limit=5))

    # files
    def _run_dir(self, jid: str) -> Path | None:
        d = (self.app.work / "runs" / jid).resolve()
        root = (self.app.work / "runs").resolve()
        return d if d.parent == root and d.is_dir() else None

    def _file(self, jid: str, rel: str) -> None:
        d = self._run_dir(jid)
        if d is None:
            return self._send(404, b"no such run", "text/plain")
        p = (d / rel).resolve()
        if not p.is_relative_to(d) or not p.is_file():
            return self._send(404, b"not found", "text/plain")
        ctype = mimetypes.guess_type(p.name)[0] or "application/octet-stream"
        if p.suffix == ".md":
            ctype = "text/plain; charset=utf-8"
        extra = {"Content-Disposition": f'attachment; filename="{p.name}"'} if "dl" in parse_qs(
            urlparse(self.path).query) else {}
        return self._send(200, p.read_bytes(), ctype, extra)

    def _zip(self, jid: str) -> None:
        d = self._run_dir(jid)
        if d is None:
            return self._send(404, b"no such run", "text/plain")
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
            for p in sorted(d.rglob("*")):
                if p.is_file():
                    z.write(p, f"{jid}/{p.relative_to(d)}")
        return self._send(200, buf.getvalue(), "application/zip",
                          {"Content-Disposition": f'attachment; filename="{jid}.zip"'})


# Inline scripts are not used; data comes from JSON. The 3D viewer needs WebGL only.
CSP = ("default-src 'self'; script-src 'self'; style-src 'self'; img-src 'self' data: blob:; "
       "connect-src 'self'; object-src 'none'; base-uri 'none'; frame-ancestors 'none'; form-action 'none'")


def make_server(app: App, port: int = 0) -> ThreadingHTTPServer:
    handler = type("BoundHandler", (Handler,), {"app": app})
    srv = ThreadingHTTPServer(("127.0.0.1", port), handler)
    srv.daemon_threads = True
    app.port = srv.server_address[1]
    return srv


def serve(app: App, srv: ThreadingHTTPServer, on_ready=None) -> None:
    """Serve until the window has been gone for gui.idle_timeout_s (and no run is going), or Ctrl-C."""
    stop = threading.Event()

    def watchdog():
        while not stop.wait(1.0):
            if app.idle():
                srv.shutdown()
                return

    threading.Thread(target=watchdog, daemon=True).start()
    if on_ready:
        on_ready()
    try:
        srv.serve_forever(poll_interval=0.25)
    except KeyboardInterrupt:
        pass
    finally:
        stop.set()
        if app.current is not None and app.current.status == "running":
            app.cancel(app.current.id)
        srv.server_close()
