"""Small shared helpers: errors, time, atomic writes, fcntl locks and the frontmatter format."""
from __future__ import annotations

import contextlib
import datetime
import fcntl
import json
import os
import re
import tempfile
import time
from pathlib import Path


class AFError(Exception):
    """An error the CLI reports on stderr with exit code 1."""


def now_iso() -> str:
    return datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def parse_iso(value):
    """An aware datetime for an ISO string, or None."""
    if not value or not isinstance(value, str):
        return None
    s = value.strip()
    if s.endswith("Z"):
        s = s[:-1] + "+00:00"
    try:
        dt = datetime.datetime.fromisoformat(s)
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=datetime.timezone.utc)
    return dt


def iso_after(a, b) -> bool:
    """True when ISO time a is later than ISO time b (a missing b counts as the beginning)."""
    da = parse_iso(a)
    if da is None:
        return False
    db = parse_iso(b)
    return db is None or da > db


def atomic_write(path, text: str) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=str(path.parent), prefix="." + path.name + ".", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
            f.flush()
            os.fsync(f.fileno())
        os.replace(tmp, str(path))
    except BaseException:
        with contextlib.suppress(OSError):
            os.unlink(tmp)
        raise


def write_json(path, data) -> None:
    atomic_write(path, json.dumps(data, indent=2, ensure_ascii=False) + "\n")


def read_json(path, default=None):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return default
    except (OSError, ValueError):
        return default


@contextlib.contextmanager
def locked(lock_path, timeout=None):
    """Hold an exclusive fcntl lock on lock_path. Yields True when the lock was taken.

    With a timeout, gives up after that many seconds and yields False, so a caller that
    must not hang (a hook) can carry on without the write it wanted to make."""
    lock_path = Path(lock_path)
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(str(lock_path), os.O_RDWR | os.O_CREAT, 0o644)
    acquired = False
    try:
        if timeout is None:
            fcntl.flock(fd, fcntl.LOCK_EX)
            acquired = True
        else:
            deadline = time.monotonic() + timeout
            while True:
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    acquired = True
                    break
                except (BlockingIOError, PermissionError):
                    if time.monotonic() >= deadline:
                        break
                    time.sleep(0.05)
        yield acquired
    finally:
        if acquired:
            with contextlib.suppress(OSError):
                fcntl.flock(fd, fcntl.LOCK_UN)
        os.close(fd)


# ---------------------------------------------------------------- frontmatter
# A simple YAML subset: one "key: value" per line, values are scalars or flow lists [a, b].

_PLAIN = re.compile(r"^[A-Za-z0-9_./@][A-Za-z0-9_./@+: -]*$")
_RESERVED = {"null", "~", "true", "false", "yes", "no", "on", "off"}


def _dump_scalar(v) -> str:
    if v is None:
        return "null"
    if v is True:
        return "true"
    if v is False:
        return "false"
    if isinstance(v, int):
        return str(v)
    s = str(v)
    if (
        s == ""
        or s != s.strip()
        or s.lower() in _RESERVED
        or re.fullmatch(r"[-+]?\d+(\.\d+)?", s)
        or not _PLAIN.match(s)
        or ": " in s
        or s.endswith(":")
    ):
        return json.dumps(s, ensure_ascii=False)
    return s


def _dump_value(v) -> str:
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(_dump_scalar(x) for x in v) + "]"
    return _dump_scalar(v)


def _parse_scalar(s: str):
    s = s.strip()
    if s.startswith('"'):
        try:
            return json.loads(s)
        except ValueError:
            return s.strip('"')
    if s.startswith("'") and s.endswith("'") and len(s) >= 2:
        return s[1:-1].replace("''", "'")
    if " #" in s:
        s = s.split(" #", 1)[0].rstrip()
    if s in ("", "null", "~", "Null", "NULL"):
        return None
    if s in ("true", "True"):
        return True
    if s in ("false", "False"):
        return False
    if re.fullmatch(r"-?\d+", s):
        return int(s)
    return s


def _split_flow(s: str):
    items, cur, quote, i = [], [], None, 0
    while i < len(s):
        ch = s[i]
        if quote:
            cur.append(ch)
            if ch == "\\" and quote == '"' and i + 1 < len(s):
                cur.append(s[i + 1])
                i += 1
            elif ch == quote:
                quote = None
        elif ch in ('"', "'"):
            quote = ch
            cur.append(ch)
        elif ch == ",":
            items.append("".join(cur))
            cur = []
        else:
            cur.append(ch)
        i += 1
    items.append("".join(cur))
    return [x for x in (it.strip() for it in items) if x != ""]


def _parse_value(s: str):
    s = s.strip()
    if s.startswith("[") and s.endswith("]"):
        return [_parse_scalar(x) for x in _split_flow(s[1:-1])]
    return _parse_scalar(s)


def parse_doc(text: str):
    """(meta, body) for a file with --- frontmatter ---; meta is {} when there is none."""
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return {}, text
    meta = {}
    for idx in range(1, len(lines)):
        line = lines[idx]
        if line.strip() == "---":
            body = "\n".join(lines[idx + 1:])
            return meta, body.lstrip("\n")
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if ":" not in line:
            continue
        key, _, value = line.partition(":")
        meta[key.strip()] = _parse_value(value)
    return {}, text


def dump_doc(meta: dict, body: str) -> str:
    out = ["---"]
    for k, v in meta.items():
        out.append(f"{k}: {_dump_value(v)}")
    out.append("---")
    text = "\n".join(out) + "\n"
    body = (body or "").strip("\n")
    if body:
        text += body + "\n"
    return text


def read_doc(path):
    with open(path, encoding="utf-8") as f:
        return parse_doc(f.read())


def write_doc(path, meta: dict, body: str) -> None:
    atomic_write(path, dump_doc(meta, body))
