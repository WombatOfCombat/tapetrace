"""The local app server and the offline page."""
from __future__ import annotations

import hashlib
import json
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request

import pytest

from tapetrace.config import Gui
from tapetrace.gui.server import App, make_server


@pytest.fixture
def app(tmp_path):
    a = App(Gui(idle_timeout_s=3600), work=tmp_path / "work")
    srv = make_server(a)
    t = threading.Thread(target=srv.serve_forever, kwargs={"poll_interval": 0.05}, daemon=True)
    t.start()
    yield a
    for j in a.jobs.values():
        if j.status == "running":
            a.cancel(j.id)
    srv.shutdown()
    srv.server_close()


def call(app, path, data=None, token=True, host=None, method=None, raw=False):
    url = f"http://127.0.0.1:{app.port}{path}"
    body = data if raw or data is None else json.dumps(data).encode()
    req = urllib.request.Request(url, data=body, method=method or ("POST" if data is not None else "GET"))
    if token:
        req.add_header("X-Tapetrace-Token", app.token)
    if host:
        req.add_header("Host", host)
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return r.status, r.read(), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read(), dict(e.headers)


def jcall(app, path, data=None, **kw):
    code, body, _ = call(app, path, data, **kw)
    return code, json.loads(body)


def wait_done(app, jid, timeout=120):
    t0 = time.time()
    while time.time() - t0 < timeout:
        _, v = jcall(app, f"/api/run/{jid}")
        if v["status"] != "running":
            return v
        time.sleep(0.2)
    raise AssertionError("run did not finish")


def test_access_needs_the_token_and_a_local_host(app):
    assert call(app, "/api/state", token=False)[0] == 403
    assert call(app, "/", token=False)[0] == 403
    code, body, headers = call(app, f"/?token={app.token}", token=False)
    assert code == 200 and b'id="boot"' in body
    assert f"tapetrace_{app.port}={app.token}" in headers["Set-Cookie"] and "SameSite=Strict" in headers["Set-Cookie"]
    assert "script-src 'self'" in headers["Content-Security-Policy"]
    # DNS rebinding: a foreign Host is refused even with the token
    assert call(app, "/api/state", host=f"evil.example:{app.port}")[0] == 403
    # POST needs the header; the cookie alone is not enough
    req = urllib.request.Request(f"http://127.0.0.1:{app.port}/api/heartbeat", data=b"{}", method="POST")
    req.add_header("Cookie", f"tapetrace_{app.port}={app.token}")
    with pytest.raises(urllib.error.HTTPError) as e:
        urllib.request.urlopen(req, timeout=10)
    assert e.value.code == 403
    # GET with the cookie works (downloads)
    req = urllib.request.Request(f"http://127.0.0.1:{app.port}/api/state")
    req.add_header("Cookie", f"tapetrace_{app.port}={app.token}")
    with urllib.request.urlopen(req, timeout=10) as r:
        assert r.status == 200


def test_state_validate_and_profile(app):
    code, st = jcall(app, "/api/state")
    assert code == 200 and st["static"] is False
    assert st["defaults"]["copper"]["trace_width"] == 1.7
    assert st["schema"]["$defs"]["Copper"]["properties"]["trace_width"]["unit"] == "mm"
    code, v = jcall(app, "/api/validate", {"copper": {"trace_width": 99}})
    assert code == 200 and not v["ok"] and v["errors"][0]["loc"] == "copper.trace_width"
    assert jcall(app, "/api/validate", {"route": {"grid": 0.5}})[1]["ok"]
    code, p = jcall(app, "/api/profile/parse", b"[route]\ngrid = 0.5\n", raw=True)
    assert code == 200 and p["settings"] == {"route": {"grid": 0.5}}
    assert call(app, "/api/profile/parse", b"[route\n", raw=True)[0] == 400


def test_static_files(app):
    for name in ("app.js", "app.css", "viewer_core.js", "icon.svg"):
        code, body, _ = call(app, f"/static/{name}", token=False)
        assert code == 200 and len(body) > 100
    assert call(app, "/static/../server.py", token=False)[0] == 404


def test_board_run_results_and_files(app, write_board):
    src = write_board("interleaved_board")
    code, b = jcall(app, "/api/board?name=interleaved.kicad_pcb", src.read_bytes(), raw=True)
    assert code == 200 and "J1" in b["refs"] and b["svg"].startswith("<svg")
    assert call(app, "/api/board?name=x.kicad_pcb", b"(not_a_board)", raw=True)[0] == 400
    code, err = jcall(app, "/api/run", {"board": b["id"], "settings": {"copper": {"trace_width": 99}}})
    assert code == 400 and err["errors"][0]["loc"] == "copper.trace_width"
    code, job = jcall(app, "/api/run", {"board": b["id"], "settings": {"process": {"sides": 1}}})
    assert code == 200 and job["status"] == "running"
    v = wait_done(app, job["id"])
    assert v["status"] == "done", v["log"]
    assert v["report"]["drc"]["ok"] and v["report"]["config"]["process"]["sides"] == 1
    assert "board.stl" in v["files"] and "preview/viewer_data.js" in v["files"]
    stages = [e["stage"] for e in v["events"]]
    assert stages[0] == "load" and stages[-1] == "done" and "pass" in stages
    code, stl, _ = call(app, f"/runs/{job['id']}/board.stl")
    assert code == 200 and len(stl) > 1000
    assert call(app, f"/runs/{job['id']}/../../boards", )[0] == 404
    assert call(app, f"/runs/{job['id']}/%2e%2e/%2e%2e/x")[0] == 404
    code, z, headers = call(app, f"/runs/{job['id']}.zip")
    assert code == 200 and z[:2] == b"PK" and "attachment" in headers["Content-Disposition"]


def test_cancel_kills_the_run(app, write_board):
    src = write_board("nano_carrier")
    _, b = jcall(app, "/api/board?name=nano.kicad_pcb", src.read_bytes(), raw=True)
    # many passes keep it busy long enough to cancel
    _, job = jcall(app, "/api/run", {"board": b["id"], "settings": {"route": {"passes": 100, "ripup_rounds": 50},
                                                                   "placement": {"try_original_first": False}}})
    assert jcall(app, "/api/run", {"board": b["id"], "settings": {}})[0] == 409     # one at a time
    time.sleep(0.5)
    code, v = jcall(app, f"/api/run/{job['id']}/cancel", {})
    assert code == 200 and v["status"] == "cancelled"
    proc = app.jobs[job["id"]].proc
    proc.wait(timeout=10)
    assert proc.returncode != 0


def test_progress_flag_does_not_change_outputs(tmp_path, write_board):
    src = write_board("interleaved_board")
    outs = []
    for flag in ([], ["--progress"]):
        out = tmp_path / ("p" if flag else "n")
        r = subprocess.run([sys.executable, "-m", "tapetrace.cli", "convert", str(src), "-o", str(out), *flag],
                           capture_output=True, text=True, check=False)
        assert r.returncode == 0, r.stderr
        outs.append((out, r))
    (a, ra), (b, rb) = outs
    assert ra.stderr == "" and rb.stderr.count('"stage"') >= 3 and ra.stdout.replace(str(a), "") == rb.stdout.replace(str(b), "")
    for f in ("plate_top.stl", "plate_bottom.stl", "plates_bed.stl"):
        assert hashlib.sha1((a / f).read_bytes()).digest() == hashlib.sha1((b / f).read_bytes()).digest()
    assert (a / "report.json").read_text().replace(str(a), "") == (b / "report.json").read_text().replace(str(b), "")
    assert "gui" not in json.loads((a / "report.json").read_text())["config"]    # app settings change no output


def test_json_config(tmp_path):
    from tapetrace.config import load_config
    p = tmp_path / "s.json"
    p.write_text(json.dumps({"route": {"grid": 0.5}, "gui": {"keep_runs": 3}}))
    cfg = load_config(p)
    assert cfg.route.grid == 0.5 and cfg.gui.keep_runs == 3


def test_offline_page_is_self_contained(tmp_path):
    from tapetrace.gui.static_export import build
    page = build(tmp_path / "offline.html").read_text()
    assert '"static": true' in page and "tapetraceViewer" in page and "trace_width" in page
    for ref in ('src="/static', 'href="/static', "http://", "https://"):
        assert ref not in page, ref
    boot = page.split('id="boot">', 1)[1].split("</script>", 1)[0]
    assert json.loads(boot)["state"]["defaults"]["copper"]["trace_width"] == 1.7


def test_gui_does_not_import_the_router():
    import ast
    from pathlib import Path
    gui = Path(__file__).resolve().parent.parent / "src" / "tapetrace" / "gui"
    for f in sorted(gui.glob("*.py")):
        for node in ast.walk(ast.parse(f.read_text())):
            if isinstance(node, ast.ImportFrom) and node.module:
                assert not any(node.module.lstrip(".").startswith(m) for m in ("route", "adapt", "pipeline")), \
                    f"{f.name} imports {node.module}"
