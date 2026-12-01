"""Gitignore-style glob matching for repo-relative paths.

A pattern with no slash (other than a trailing one) matches the file name at any depth
(`*.md`, `README*`). A pattern with a slash is anchored at the repo root (`docs/**`).
`**` matches any number of directories, `*` and `?` never cross a slash, and a trailing
slash means "everything under this folder".
"""

import re
from functools import lru_cache


@lru_cache(maxsize=1024)
def _compile(pattern):
    anchored = "/" in pattern.rstrip("/")
    p = pattern.lstrip("/")
    if p.endswith("/"):
        p += "**"
    out = []
    i = 0
    while i < len(p):
        if p.startswith("**/", i):
            out.append("(?:.*/)?")
            i += 3
            continue
        if p.startswith("**", i):
            out.append(".*")
            i += 2
            continue
        c = p[i]
        if c == "*":
            out.append("[^/]*")
        elif c == "?":
            out.append("[^/]")
        else:
            out.append(re.escape(c))
        i += 1
    body = "".join(out)
    if not anchored:
        body = "(?:.*/)?" + body
    return re.compile("^" + body + "$")


def match(path, pattern):
    return bool(_compile(pattern).match(path))


def match_any(path, patterns):
    return any(match(path, p) for p in patterns)
