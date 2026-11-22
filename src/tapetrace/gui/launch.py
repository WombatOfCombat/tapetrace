"""Start the app: server on 127.0.0.1, then an app window.

Window: the first Chromium-family browser found opens the page with --app (its own frameless
window). Without one, the default browser (xdg-open via webbrowser) opens it in a tab.
TAPETRACE_BROWSER overrides the choice: a command, with %s for the URL (or the URL is appended).
"""
from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
import webbrowser

from ..config import load_config
from .server import App, make_server, serve

APP_BROWSERS = ("chromium", "chromium-browser", "google-chrome-stable", "google-chrome", "brave", "brave-browser",
                "vivaldi-stable", "vivaldi", "microsoft-edge-stable", "microsoft-edge", "thorium-browser")


def open_window(url: str) -> str:
    """Open the app window; returns a short description of what was used."""
    custom = os.environ.get("TAPETRACE_BROWSER")
    if custom:
        cmd = shlex.split(custom)
        cmd = [c.replace("%s", url) for c in cmd] if any("%s" in c for c in cmd) else cmd + [url]
        subprocess.Popen(cmd, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        return cmd[0]
    for name in APP_BROWSERS:
        exe = shutil.which(name)
        if exe:
            subprocess.Popen([exe, f"--app={url}", "--new-window"], stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
            return f"{name} --app"
    webbrowser.open(url)
    return "default browser"


def main(board: str | None, config: str | None, overrides: list[str], port: int, no_browser: bool) -> int:
    cfg = load_config(config, overrides)
    app = App(cfg.gui)
    srv = make_server(app, port)
    url = f"http://127.0.0.1:{app.port}/?token={app.token}"
    if board:
        try:
            s = app.add_board_path(board)
            app.preload = s["id"]
        except (OSError, ValueError) as e:
            print(f"tapetrace gui: {e}", file=sys.stderr)
            return 1

    def ready():
        print(f"tapetrace gui: {url}", flush=True)
        if not no_browser:
            print(f"tapetrace gui: opened with {open_window(url)}; closing the window quits the app "
                  f"(after {cfg.gui.idle_timeout_s:g} s), Ctrl-C quits now", flush=True)

    serve(app, srv, ready)
    return 0
