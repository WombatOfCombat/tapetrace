"""The app's page and static files (app.html/css/js from ./static, the 3D viewer core from export/preview)."""
from __future__ import annotations

import json
from importlib import resources

TYPES = {".css": "text/css; charset=utf-8", ".js": "text/javascript; charset=utf-8",
         ".svg": "image/svg+xml", ".html": "text/html; charset=utf-8"}
FILES = ("app.css", "app.js", "icon.svg")


def _read(name: str) -> str:
    return resources.files(__package__).joinpath("static", name).read_text(encoding="utf-8")


def viewer_core() -> str:
    from ..export.preview import VIEWER_CORE
    return VIEWER_CORE


def static_file(name: str) -> tuple[bytes, str] | None:
    if name == "viewer_core.js":
        return viewer_core().encode(), TYPES[".js"]
    if name not in FILES:
        return None
    ext = name[name.rfind("."):]
    return _read(name).encode(), TYPES[ext]


def boot_json(boot: dict) -> str:
    """JSON that is safe inside a <script type="application/json"> element."""
    return json.dumps(boot).replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026")


def app_page(boot: dict, inline: bool = False) -> str:
    """The app page. inline=True puts CSS, JS and the viewer into the page (offline file)."""
    page = _read("app.html").replace("%BOOT%", boot_json(boot))
    if inline:
        css = _read("app.css")
        icon = _read("icon.svg")
        import base64
        page = page.replace('<link rel="icon" href="/static/icon.svg">',
                            '<link rel="icon" href="data:image/svg+xml;base64,'
                            + base64.b64encode(icon.encode()).decode() + '">')
        page = page.replace('<link rel="stylesheet" href="/static/app.css">', "<style>\n" + css + "\n</style>")
        for name, src in (("viewer_core.js", viewer_core()), ("app.js", _read("app.js"))):
            safe = src.replace("</script", "<\\/script")
            page = page.replace(f'<script src="/static/{name}"></script>', "<script>\n" + safe + "\n</script>")
    return page
