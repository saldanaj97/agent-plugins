"""Find gated gh calls in a Bash command line.

Words are read the way a POSIX shell reads them: quotes join, a backslash escapes, and
`;`, `&&`, `||`, `|`, `&`, `(`, `)`, backticks, `$(` and newlines end a command. `cd` and
`pushd` change the directory later commands run in. `sh -c`, `bash -c`, `eval` and shell
heredocs are parsed recursively. Leading `VAR=x`, `env`, `command`, `exec`, `sudo`, `time`,
`nohup` and `timeout` are skipped.

Results:
  Call(kind, dir, selector, repo, head, base)  a gh call the gate must check
  Mention(kind, dir)                           gated text it cannot attribute to a checkable call
                                               (python -c "...", a pipe into sh, $(command -v gh))
Not caught: gh aliases, `gh api`, shell functions and aliases, scripts in files.
"""

import os
import re
from dataclasses import dataclass, field
from typing import Optional

KINDS = {("pr", "merge"): "gh-pr-merge", ("pr", "create"): "gh-pr-create",
         ("pr", "new"): "gh-pr-create", ("stack", "merge"): "gh-stack-merge"}

_MENTION = re.compile(
    r"(?<![\w.-])gh(?:\s+-{1,2}[\w-]+(?:[= ]\S+)?)*\s+(pr\s+(merge|create|new)|stack\s+merge)\b")
_INDIRECT = re.compile(r"gh[^\s;&|]*[)}`'\"]\s+(pr\s+(merge|create|new)|stack\s+merge)\b")

SHELLS = {"sh", "bash", "zsh", "dash", "ksh", "fish"}
WRAPPERS = {"command", "exec", "nohup", "time", "sudo", "builtin", "nice", "caffeinate", "doas"}
# Programs whose arguments are data, never executed: mentions in them are ignored unless the
# command line also feeds text to a shell (a pipe into sh, xargs, source).
DATA_PROGRAMS = {"git", "gh", "grep", "egrep", "fgrep", "rg", "ag", "ack", "echo", "printf", "cat",
                 "less", "more", "head", "tail", "wc", "rkb", "jq", "true", ":", "sed", "tee", "ls", "diff"}

VALUE_FLAGS = {
    "gh-pr-merge": {"-R", "--repo", "-A", "--author-email", "-b", "--body", "-F", "--body-file",
                    "-t", "--subject", "--match-head-commit"},
    "gh-pr-create": {"-R", "--repo", "-a", "--assignee", "-B", "--base", "-b", "--body", "-F",
                     "--body-file", "-H", "--head", "-l", "--label", "-m", "--milestone", "-p",
                     "--project", "--recover", "-r", "--reviewer", "-T", "--template", "-t", "--title"},
    "gh-stack-merge": {"--merge-method"},
}


def mention_kind(text):
    m = _MENTION.search(text or "")
    if not m:
        return None
    words = m.group(1).split()
    return KINDS.get((words[0], words[1]))


@dataclass
class Call:
    kind: str
    dir: Optional[str]
    selector: Optional[str] = None
    repo: Optional[str] = None
    head: Optional[str] = None
    base: Optional[str] = None


@dataclass
class Mention:
    kind: str
    dir: Optional[str]
    why: str = ""


@dataclass
class Result:
    calls: list = field(default_factory=list)
    mentions: list = field(default_factory=list)


# ---- tokenizer -----------------------------------------------------------------------------

def _close_paren(s, i):
    """Index just past the ')' matching the '(' before i, skipping quoted text."""
    depth, n = 1, len(s)
    while i < n and depth:
        c = s[i]
        if c == "\\":
            i += 2
            continue
        if c in "'\"":
            j = s.find(c, i + 1)
            i = n if j < 0 else j + 1
            continue
        depth += c == "("
        depth -= c == ")"
        i += 1
    return i


def tokenize(s, subs=None):
    """[('w', word) | ('op', op) | ('doc', heredoc or here-string text)]

    Command substitutions inside double quotes ("$(...)", "`...`") are appended to subs.
    """
    subs = [] if subs is None else subs
    toks = []
    word = None
    herestring = False
    i, n = 0, len(s)
    pending_docs = []  # heredoc delimiters waiting for the next newline
    drop_next = False  # the next word is a redirect target

    def flush():
        nonlocal word, drop_next, herestring
        if word is not None:
            if herestring:
                toks.append(("doc", word))
                herestring = False
            elif drop_next:
                drop_next = False
            else:
                toks.append(("w", word))
            word = None

    while i < n:
        c = s[i]
        if c == "\\":
            if i + 1 < n and s[i + 1] == "\n":
                i += 2
                continue
            word = (word or "") + (s[i + 1] if i + 1 < n else "")
            i += 2
            continue
        if c == "'":
            j = s.find("'", i + 1)
            j = n if j < 0 else j
            word = (word or "") + s[i + 1:j]
            i = j + 1
            continue
        if c == '"':
            j, buf = i + 1, []
            while j < n and s[j] != '"':
                if s.startswith("$(", j):
                    end = _close_paren(s, j + 2)
                    subs.append(s[j + 2:end - 1])
                    buf.append(s[j:end])
                    j = end
                    continue
                if s[j] == "`":
                    end = s.find("`", j + 1)
                    end = n if end < 0 else end
                    subs.append(s[j + 1:end])
                    buf.append(s[j:end + 1])
                    j = end + 1
                    continue
                if s[j] == "\\" and j + 1 < n and s[j + 1] in '"\\$`\n':
                    if s[j + 1] != "\n":
                        buf.append(s[j + 1])
                    j += 2
                    continue
                buf.append(s[j])
                j += 1
            word = (word or "") + "".join(buf)
            i = j + 1
            continue
        if c in " \t\r":
            flush()
            i += 1
            continue
        if c == "#" and word is None:
            j = s.find("\n", i)
            i = n if j < 0 else j
            continue
        if c == "\n":
            flush()
            toks.append(("op", "\n"))
            i += 1
            for delim in pending_docs:
                body = []
                while i < n:
                    j = s.find("\n", i)
                    line = s[i:] if j < 0 else s[i:j]
                    i = n if j < 0 else j + 1
                    if line.strip() == delim:
                        break
                    body.append(line)
                toks.append(("doc", "\n".join(body)))
            pending_docs = []
            continue
        if s.startswith("$(", i):
            flush()
            toks.append(("op", "$("))
            i += 2
            continue
        if s.startswith("<<<", i):
            flush()
            i += 3
            herestring = True
            continue
        if s.startswith("<<", i):
            flush()
            i += 2
            if i < n and s[i] == "-":
                i += 1
            while i < n and s[i] in " \t":
                i += 1
            m = re.match(r"""(['"]?)([A-Za-z0-9_.-]+)\1""", s[i:])
            if m:
                pending_docs.append(m.group(2))
                i += m.end()
            continue
        if s.startswith("&&", i) or s.startswith("||", i) or s.startswith(";;", i):
            flush()
            toks.append(("op", s[i:i + 2]))
            i += 2
            continue
        if c in "<>":
            if word is not None and word.isdigit():
                word = None  # fd number before a redirect
            flush()
            j = i
            while j < n and s[j] in "<>&|":
                j += 1
            rest = s[j:]
            if re.match(r"^\d+", rest) and "&" in s[i:j]:
                j += len(re.match(r"^\d+", rest).group(0))  # >&2
            else:
                drop_next = True
            i = j
            continue
        if c in ";|&()`":
            flush()
            toks.append(("op", c))
            i += 1
            continue
        word = (word or "") + c
        i += 1
    flush()
    return toks


def _commands(toks):
    """Split tokens into simple commands: [(words, docs, op_after)]"""
    cmds, words, docs = [], [], []
    for t in toks:
        if t[0] == "w":
            words.append(t[1])
        elif t[0] == "doc":
            if cmds and not words and not docs:
                cmds[-1][1].append(t[1])  # body of the command on the line just ended
            else:
                docs.append(t[1])
        else:
            if words or docs:
                cmds.append((words, docs, t[1]))
            words, docs = [], []
    if words or docs:
        cmds.append((words, docs, None))
    return cmds


_ASSIGN = re.compile(r"^[A-Za-z_][A-Za-z0-9_]*=")


def _gh_repo_env(words):
    for w in words:
        if w.startswith("GH_REPO="):
            return w.split("=", 1)[1]
    return None


# Option flags that take a value, per wrapper, so the value is not taken for the program.
WRAPPER_VALUE_FLAGS = {
    "sudo": {"-u", "-g", "-h", "-p", "-C", "-U", "-r", "-t", "-D", "-R", "-T"},
    "doas": {"-u", "-C"},
    "env": {"-u", "-C", "-S", "--unset", "--chdir", "--split-string"},
    "timeout": {"-s", "-k", "--signal", "--kill-after"},
    "nice": {"-n", "--adjustment"},
    "time": {"-o", "-f"},
}
KEYWORDS = {"{", "}", "!", "if", "then", "do", "else", "elif", "while", "until", "time"}


def _strip_prefix(words):
    i = 0
    while i < len(words):
        w = words[i]
        b = os.path.basename(w)
        if _ASSIGN.match(w) or w in KEYWORDS:
            i += 1
        elif b in WRAPPERS or b in ("env", "timeout"):
            vflags = WRAPPER_VALUE_FLAGS.get(b, set())
            i += 1
            while i < len(words):
                x = words[i]
                if x == "--":
                    i += 1
                    break
                if x in vflags:
                    i += 2
                elif x.startswith("-") or (b == "env" and _ASSIGN.match(x)):
                    i += 1
                else:
                    break
            if b == "timeout":
                i += 1  # duration
        else:
            break
    return words[i:]


def _parse_gh(words, kind_hint=None):
    """(kind, selector, repo, head, base) from gh's argv after `gh`, or None."""
    pos, i = [], 0
    while i < len(words) and len(pos) < 2:
        w = words[i]
        if w.startswith("-"):
            i += 1
            continue
        pos.append(w)
        i += 1
    kind = KINDS.get(tuple(pos)) if len(pos) == 2 else None
    if not kind or "-h" in words or "--help" in words:
        return None
    vf = VALUE_FLAGS[kind]
    selector = repo = head = base = None
    rest = words[i:]
    j = 0
    while j < len(rest):
        t = rest[j]
        if t == "--":
            if kind != "gh-pr-create" and selector is None and j + 1 < len(rest):
                selector = rest[j + 1]
            break
        if t.startswith("--") and "=" in t:
            f, v = t.split("=", 1)
            if f == "--repo":
                repo = v
            elif f == "--head":
                head = v
            elif f == "--base":
                base = v
            j += 1
            continue
        if t.startswith("-"):
            if t in vf and j + 1 < len(rest):
                v = rest[j + 1]
                if t in ("-R", "--repo"):
                    repo = v
                elif t in ("-H", "--head"):
                    head = v
                elif t in ("-B", "--base"):
                    base = v
                j += 2
                continue
            j += 1
            continue
        if kind != "gh-pr-create" and selector is None:
            selector = t
        j += 1
    return kind, selector, repo, head, base


UNKNOWN = "<unknown dir>"


def _join(d, p):
    if p is None:
        return d
    if p == "~" or p.startswith("~/"):
        return os.path.expanduser(p)
    if os.path.isabs(p) or d is None:
        return p
    return os.path.normpath(os.path.join(d, p))


def _cd_target(w):
    """The operand of cd/pushd after its options; '-' (previous dir) is unknown."""
    args = w[1:]
    k = 0
    while k < len(args) and args[k].startswith("-") and args[k] != "-":
        if args[k] == "--":
            k += 1
            break
        k += 1
    return args[k] if k < len(args) else "~"


def _feeds_shell(w):
    """A shell, xargs or source that runs text from stdin, a here-doc or its arguments."""
    prog = os.path.basename(w[0]) if w else ""
    if prog in ("xargs", "source", ".", "parallel"):
        return True
    if prog in SHELLS:
        args = w[1:]
        if any(x.startswith("-") and not x.startswith("--") and "c" in x for x in args):
            return False
        return all(x.startswith("-") for x in args)  # no script file: reads stdin
    return False


def _dynamic_exec(cmds):
    """eval, source, or `sh -c "$VAR"`: text from a variable may run as a command."""
    for words, docs, op in cmds:
        w = _strip_prefix(words)
        prog = os.path.basename(w[0]) if w else ""
        if prog in ("eval", "source", "."):
            return True
        if prog in SHELLS and any("$" in x for x in w[1:]):
            return True
    return False


def parse(command, cwd=None, _depth=0):
    res = Result()
    if _depth > 4:
        k = mention_kind(command)
        if k:
            res.mentions.append(Mention(k, cwd, "nested too deeply"))
        return res
    m = _INDIRECT.search(command)
    if m:
        w = m.group(1).split()
        res.mentions.append(Mention(KINDS[(w[0], w[1])], cwd, "gh reached through a substitution or variable"))
    subs = []
    cmds = _commands(tokenize(command, subs))
    for sub_text in subs:  # "$(...)" and "`...`" inside double quotes
        sub = parse(sub_text, cwd, _depth + 1)
        res.calls += sub.calls
        res.mentions += sub.mentions
    feeds_shell = any(_feeds_shell(_strip_prefix(words)) for words, _, _ in cmds)
    if _dynamic_exec(cmds):
        k = mention_kind(command)
        if k:
            res.mentions.append(Mention(k, cwd, "it may run from a variable (eval, source or sh -c \"$VAR\")"))
    d = cwd
    for words, docs, op in cmds:
        w = _strip_prefix(words)
        prog = os.path.basename(w[0]) if w else ""
        handled_text = []
        if prog in ("cd", "pushd"):
            target = _cd_target(w)
            if "$" in target or "`" in target or target == "-" or d == UNKNOWN:
                d = UNKNOWN  # a directory the hook cannot follow, from here on
            else:
                d = _join(d, target)
            continue
        if prog in SHELLS:
            for k, x in enumerate(w[1:], 1):
                if x.startswith("-") and not x.startswith("--") and "c" in x and k + 1 < len(w):
                    sub = parse(w[k + 1], d, _depth + 1)
                    res.calls += sub.calls
                    res.mentions += sub.mentions
                    handled_text.append(w[k + 1])
                    break
            for doc in docs:
                sub = parse(doc, d, _depth + 1)
                res.calls += sub.calls
                res.mentions += sub.mentions
            docs = []
        elif prog == "eval":
            sub = parse(" ".join(w[1:]), d, _depth + 1)
            res.calls += sub.calls
            res.mentions += sub.mentions
            continue
        elif prog == "gh":
            g = _parse_gh(w[1:])
            if g:
                kind, selector, repo, head, base = g
                repo = repo or _gh_repo_env(words)
                res.calls.append(Call(kind, d, selector, repo, head, base))
                continue
        elif w and "$" in w[0]:
            g = _parse_gh(w[1:])
            if g:
                res.mentions.append(Mention(g[0], d, "gh reached through a substitution or variable"))
                continue
        texts = [x for x in w if x not in handled_text] + list(docs)
        if prog in DATA_PROGRAMS and not feeds_shell:
            continue
        for t in texts + [" ".join(texts)]:
            k = mention_kind(t)
            if k:
                res.mentions.append(Mention(k, d, "the command text names it but it cannot be checked"))
                break
    return res
