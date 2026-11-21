"""Small lossless S-expression reader/writer for KiCad files.

Lists are Python lists. Bare atoms are `Sym` (a str subclass), quoted strings are `Str`, so a
parse -> dump round trip keeps every token exactly as written (numbers stay text).
"""
from __future__ import annotations

import re
from typing import Iterator


class Sym(str):
    __slots__ = ()

    def __repr__(self) -> str:
        return f"Sym({str.__repr__(self)})"


class Str(str):
    __slots__ = ()

    def __repr__(self) -> str:
        return f"Str({str.__repr__(self)})"


_TOKEN = re.compile(r'\s*(?:(\()|(\))|"((?:[^"\\]|\\.)*)"|([^\s()"]+))', re.S)
_UNESC = re.compile(r"\\(.)", re.S)
_ESC_MAP = {"n": "\n", "t": "\t", "r": "\r"}


def _unescape(s: str) -> str:
    return _UNESC.sub(lambda m: _ESC_MAP.get(m.group(1), m.group(1)), s)


def _escape(s: str) -> str:
    return (s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", "\\n")
            .replace("\t", "\\t").replace("\r", "\\r"))


def parse(text: str) -> list:
    """Parse one top-level expression (a KiCad file)."""
    stack: list[list] = [[]]
    pos, n = 0, len(text)
    while pos < n:
        m = _TOKEN.match(text, pos)
        if not m:
            if text[pos:].strip() == "":
                break
            raise ValueError(f"bad S-expression near offset {pos}: {text[pos:pos + 40]!r}")
        pos = m.end()
        if m.group(1):
            stack.append([])
        elif m.group(2):
            if len(stack) < 2:
                raise ValueError(f"unbalanced ')' at offset {pos}")
            done = stack.pop()
            stack[-1].append(done)
        elif m.group(3) is not None:
            stack[-1].append(Str(_unescape(m.group(3))))
        elif m.group(4) is not None:
            stack[-1].append(Sym(m.group(4)))
    if len(stack) != 1:
        raise ValueError("unbalanced '(' at end of file")
    top = stack[0]
    if len(top) != 1 or not isinstance(top[0], list):
        raise ValueError("expected exactly one top-level list")
    return top[0]


def dump(node, indent: int = 0) -> str:
    """Serialise; nested lists go on their own lines (KiCad accepts any whitespace)."""
    if isinstance(node, Str):
        return f'"{_escape(node)}"'
    if isinstance(node, str):
        return str(node)
    out = "("
    for i, c in enumerate(node):
        s = dump(c, indent + 1)
        deep = isinstance(c, list) and any(isinstance(g, list) for g in c)
        if i == 0:
            out += s
        elif deep:
            out += "\n" + "  " * (indent + 1) + s
        else:
            out += " " + s
    return out + ")"


# ---- navigation helpers ------------------------------------------------------------------------
def head(node) -> str | None:
    return str(node[0]) if isinstance(node, list) and node and isinstance(node[0], str) else None


def children(node, name: str) -> Iterator[list]:
    for c in node:
        if isinstance(c, list) and c and c[0] == name:
            yield c


def child(node, name: str):
    return next(children(node, name), None)


def atoms(node) -> list[str]:
    """Non-list items after the head."""
    return [c for c in node[1:] if not isinstance(c, list)]


def num(node, i: int = 1, default: float | None = None) -> float | None:
    if node is None or len(node) <= i or isinstance(node[i], list):
        return default
    try:
        return float(node[i])
    except ValueError:
        return default


def xy(node) -> tuple[float, float]:
    return float(node[1]), float(node[2])


def flag(node, name: str) -> bool:
    """True for a bare `name` atom or a `(name yes)` / `(name)` child (KiCad 6..10 forms)."""
    for c in node[1:]:
        if isinstance(c, list):
            if c and c[0] == name:
                return len(c) == 1 or str(c[1]) in ("yes", "true")
        elif c == name and isinstance(c, Sym):
            return True
    return False


def text_of(node, name: str) -> str | None:
    c = child(node, name)
    return str(c[1]) if c is not None and len(c) > 1 else None
