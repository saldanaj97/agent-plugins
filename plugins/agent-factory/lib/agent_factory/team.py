"""The team view: every running chief and its roles, in one terminal.

Each Claude session with a chief or a team writes it to <data dir>/teams/<session>.json
(hooks/team-share.ts), again on every change and at least every 10 seconds. `agent-factory
team` reads those files and draws one heading per chief, the way the team pane in a
session does, so one view in a Rex pane or float replaces a pane per session.

A file not written for STALE_S belongs to a session that closed or hung; one marked
`ended` belongs to a session that closed. Both are left out. The chiefs folded with 1-9
are kept in <data dir>/state/team_view.json, so a float opened again keeps them.
"""
from __future__ import annotations

import json
import os
import sys
import time
from pathlib import Path

from . import paths
from .util import atomic_write

STALE_S = 30
REFRESH_S = 1.0
ACTIVE = {"pending", "running", "waiting"}


def teams_dir() -> Path:
    return paths.data_dir() / "teams"


def state_file() -> Path:
    return paths.data_dir() / "state" / "team_view.json"


# ------------------------------------------------------------------ reading

def _member(v):
    if not isinstance(v, dict):
        return None
    if not all(isinstance(v.get(k), str) for k in ("id", "name", "status")):
        return None
    if not isinstance(v.get("startTime"), (int, float)):
        return None
    parent = v.get("parentId")
    if parent is not None and not isinstance(parent, str):
        return None
    m = dict(v)
    m["label"] = v.get("label") if isinstance(v.get("label"), str) else ""
    m["rank"] = v.get("rank") if v.get("rank") in ("lead", "worker", "brain", "chief") else "worker"
    return m


def parse_chief(text: str):
    """A session's file as a chief, or None when it isn't one (half written, another shape)."""
    try:
        v = json.loads(text)
    except ValueError:
        return None
    if not isinstance(v, dict):
        return None
    if not isinstance(v.get("sessionId"), str) or not isinstance(v.get("project"), str):
        return None
    if not isinstance(v.get("updatedAt"), (int, float)) or not isinstance(v.get("members"), list):
        return None
    members = [_member(m) for m in v["members"]]
    if any(m is None for m in members):
        return None
    return {
        "sessionId": v["sessionId"],
        "project": v["project"],
        "chiefActive": v.get("chiefActive") is True,
        "members": members,
        "updatedAt": v["updatedAt"],
        "ended": v.get("ended") is True,
    }


def load(folder: Path, now: float, last_good: dict = None) -> list:
    """The live chiefs in folder: fresh, not ended, with a chief or a team, by project.

    Sessions rewrite their files in place, so a read can land mid-write. With last_good
    (path -> chief), a fresh file that doesn't parse stands at its last good copy rather
    than dropping out for a tick and renumbering the headings."""
    chiefs = []
    try:
        entries = list(os.scandir(folder))
    except OSError:
        return []
    for e in entries:
        if not e.name.endswith(".json") or not e.is_file():
            continue
        try:
            if now - e.stat().st_mtime >= STALE_S:
                continue
            with open(e.path, encoding="utf-8") as f:
                c = parse_chief(f.read())
        except OSError:
            continue
        if last_good is not None:
            c = c or last_good.get(e.path)
            if c is not None:
                last_good[e.path] = c
        if c is None or c["ended"] or now * 1000 - c["updatedAt"] >= STALE_S * 1000:
            continue
        if c["chiefActive"] or c["members"]:
            chiefs.append(c)
    chiefs.sort(key=lambda c: (c["project"], c["sessionId"]))
    return chiefs


def headings(chiefs: list) -> dict:
    """Each chief's heading: its project, and a short session id where two share one."""
    counts = {}
    for c in chiefs:
        counts[c["project"]] = counts.get(c["project"], 0) + 1
    return {
        c["sessionId"]: c["project"] + (" #" + c["sessionId"][:4] if counts[c["project"]] > 1 else "")
        for c in chiefs
    }


# ------------------------------------------------------------------ folds

def load_folded(path: Path = None) -> set:
    path = path or state_file()
    try:
        v = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return set()
    folded = v.get("folded") if isinstance(v, dict) else None
    return {s for s in folded if isinstance(s, str)} if isinstance(folded, list) else set()


def save_folded(folded: set, path: Path = None) -> None:
    atomic_write(path or state_file(), json.dumps({"folded": sorted(folded)}) + "\n")


# ------------------------------------------------------------------ drawing

def _live_children(m, members):
    return [o for o in members if o.get("parentId") == m["id"] and o["status"] in ACTIVE]


def _is_quiet(m, members):
    if m["status"] in ("completed", "killed", "failed"):
        return True
    return m["status"] == "idle" and not _live_children(m, members)


def summary(members: list) -> list:
    def on_child(m):
        return m["status"] == "waiting" and bool(_live_children(m, members))

    counts = [
        ("working", sum(1 for m in members if m["status"] in ("running", "pending") or on_child(m))),
        ("waiting", sum(1 for m in members if m["status"] == "waiting" and not on_child(m))),
        ("failed", sum(1 for m in members if m["status"] == "failed")),
        ("idle", sum(1 for m in members if m["status"] == "idle" and _is_quiet(m, members))),
        ("done", sum(1 for m in members if m["status"] in ("completed", "killed"))),
    ]
    return ["%d %s" % (n, word) for word, n in counts if n]


def _state(m, members, now_ms):
    mins = max(0, int((now_ms - m["startTime"]) // 60000))
    age = " %dm" % mins if mins else ""
    s = m["status"]
    if s == "running":
        return ("● " + ("background" if m["rank"] == "brain" else "working") + age, "worker")
    if s == "pending":
        return ("● starting", "worker")
    if s == "waiting":
        kids = _live_children(m, members)
        if len(kids) == 1:
            return ("● waiting on " + kids[0]["name"] + age, "worker")
        if kids:
            return ("● waiting on %d workers%s" % (len(kids), age), "worker")
        return ("● waiting" + age, "amber")
    words = {"idle": "idle", "completed": "done", "killed": "stopped", "failed": "failed"}
    return (words.get(s, s), "chief" if s == "failed" else "dim")


def _tree(members: list):
    """The members not yet hidden, depth first, each with its tree prefix. A member whose
    parent isn't drawn hangs off the chief."""
    shown = [m for m in members if not m.get("hidden")]
    ids = {m["id"] for m in shown}

    def kids(parent):
        return sorted(
            (m for m in shown if (m.get("parentId") not in ids if parent is None else m.get("parentId") == parent)),
            key=lambda m: m["startTime"],
        )

    out = []

    def walk(parent, lead):
        lst = kids(parent)
        for i, m in enumerate(lst):
            last = i == len(lst) - 1
            out.append((m, lead + ("└─ " if last else "├─ ")))
            walk(m["id"], lead + ("   " if last else "│  "))

    walk(None, "")
    return out


def render(chiefs: list, folded: set, now_ms: float) -> list:
    """The view as lines, each a list of (text, style) runs. Styles: chief, lead, worker,
    brain, dim, amber, key."""
    if not chiefs:
        return [[("No chief or factory roles running in any session.", "dim")]]
    names = headings(chiefs)
    lines = []
    for i, c in enumerate(chiefs):
        members = c["members"]
        is_folded = c["sessionId"] in folded
        key = str(i + 1) if i < 9 else " "
        head = [(key + " ", "key"), (("▸ " if is_folded else "▾ ") + "chief · " + names[c["sessionId"]], "chief")]
        counts = summary(members)
        if counts:
            head.append(("  " + " · ".join(counts), "dim"))
        lines.append(head)
        if is_folded:
            continue
        rows = _tree(members)
        if not rows:
            lines.append([("    " + ("nothing running" if members else "no leads started yet"), "dim")])
        for m, prefix in rows:
            text, style = _state(m, members, now_ms)
            line = [("  " + prefix, "dim"), (m["name"], m["rank"]), (" " + text, style)]
            if m["label"]:
                line.append((" " + m["label"], "dim"))
            lines.append(line)
    return lines


def plain(lines: list, width: int = 0) -> str:
    out = []
    for line in lines:
        text = "".join(t for t, _ in line)
        if width and len(text) > width:
            text = text[: max(1, width - 1)] + "…"
        out.append(text)
    return "\n".join(out)


def toggle(chiefs: list, folded: set, key: str) -> set:
    """Folds or unfolds the chief numbered key (1-9); `a` folds all, or unfolds all when
    all are folded."""
    ids = [c["sessionId"] for c in chiefs]
    if key == "a":
        return set() if ids and all(s in folded for s in ids) else folded | set(ids)
    if key.isdigit() and 1 <= int(key) <= min(9, len(ids)):
        sid = ids[int(key) - 1]
        return folded - {sid} if sid in folded else folded | {sid}
    return folded


# ------------------------------------------------------------------ the terminal

def watch_plain(clear: bool = True, rounds: int = 0) -> int:
    """The watch loop for a terminal without curses (Windows Python has none): clear the
    screen and print the view every REFRESH_S, until Ctrl+C. rounds > 0 stops after that
    many, for tests. Folding needs curses; here the folds kept in the state file apply."""
    last_good = {}
    n = 0
    try:
        while True:
            now = time.time()
            text = plain(render(load(teams_dir(), now, last_good), load_folded(), now * 1000))
            sys.stdout.write(("\033[2J\033[H" if clear else "") + text + "\n\nCtrl+C to close\n")
            sys.stdout.flush()
            n += 1
            if rounds and n >= rounds:
                return 0
            time.sleep(REFRESH_S)
    except KeyboardInterrupt:
        return 0


def watch() -> int:
    try:
        import curses
    except ImportError:
        return watch_plain()

    def run(scr):
        # A terminal without cursor control or colors still gets the view, in plain text.
        try:
            curses.curs_set(0)
        except curses.error:
            pass
        colors = curses.has_colors()
        if colors:
            try:
                curses.use_default_colors()
            except curses.error:
                colors = False
        palette = {"chief": 1, "lead": 4, "worker": 2, "brain": 5, "amber": 3, "dim": 8, "key": 6}
        styles = {}
        for i, (name, color) in enumerate(palette.items(), start=1):
            attr = 0
            if colors:
                try:
                    curses.init_pair(i, color if color < curses.COLORS else -1, -1)
                    attr = curses.color_pair(i)
                except curses.error:
                    pass
            if name in ("chief", "lead"):
                attr |= curses.A_BOLD
            if name == "dim":
                attr = curses.A_DIM
            styles[name] = attr
        scr.timeout(int(REFRESH_S * 1000))
        folded = load_folded()
        last_good = {}
        while True:
            now = time.time()
            chiefs = load(teams_dir(), now, last_good)
            lines = render(chiefs, folded, now * 1000)
            lines.append([])
            lines.append([("1-9 fold a chief · a fold all · q close", "dim")])
            scr.erase()
            height, width = scr.getmaxyx()
            for y, line in enumerate(lines[: height]):
                x = 0
                for text, style in line:
                    room = width - 1 - x
                    if room <= 0:
                        break
                    piece = text if len(text) <= room else text[: max(0, room - 1)] + "…"
                    try:
                        scr.addstr(y, x, piece, styles.get(style, 0))
                    except curses.error:
                        pass
                    x += len(piece)
            scr.refresh()
            ch = scr.getch()
            if ch in (ord("q"), 27):
                return
            if 0 <= ch < 256:
                changed = toggle(chiefs, folded, chr(ch))
                if changed != folded:
                    folded = changed
                    try:
                        save_folded(folded)
                    except OSError:
                        pass

    try:
        curses.wrapper(run)
    except KeyboardInterrupt:
        pass
    except curses.error:
        # No usable terminal description (TERM=dumb, say): reprint instead.
        return watch_plain()
    return 0


def once() -> str:
    now = time.time()
    return plain(render(load(teams_dir(), now), load_folded(), now * 1000))


# ------------------------------------------------------------------ launcher

def link_bin(plugin_root: str) -> Path:
    """Points <data dir>/bin/agent-factory at this plugin's CLI, so a Rex pane or float can
    start the team view from one path whichever plugin version or folder is in use. The
    session that started last wins."""
    target = Path(plugin_root) / "bin" / "agent-factory"
    link = paths.data_dir() / "bin" / "agent-factory"
    link.parent.mkdir(parents=True, exist_ok=True)
    tmp = link.with_name(".agent-factory.%d.tmp" % os.getpid())
    try:
        os.unlink(tmp)
    except OSError:
        pass
    os.symlink(str(target), str(tmp))
    os.replace(str(tmp), str(link))
    return link
