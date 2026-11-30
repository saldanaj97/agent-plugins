#!/usr/bin/env python3
"""PreToolUse guard (Bash|Edit|Write|NotebookEdit) for factory roles.

Acts only when agent_type starts with agent-factory:, so the main session is never
touched. Exit 2 with a one-line reason on stderr blocks the call. Any other
failure lets the call through: the guard must not break a session.

Every factory role:
- may not merge a pull request (gh pr merge, gh api merge calls),
- may not force-push,
- may not run the CLI with --by-user, lesson accept, lesson forget or project remove,
- may not change a project's version control learning settings (vcs.level, vcs.third_party),
  through the CLI or by editing project.json: opting in is the user's decision,
- may not edit, write, remove or move lesson files (the brain changes them through the CLI),
- must end any GitHub comment, review or reply it posts with the marker line.
Only lead-eng may git push or open a pull request.
"""
import sys

sys.dont_write_bytecode = True  # keep the plugin folder free of __pycache__

import os
import re
import sys

from _common import factory_role, read_input

MARKER = "<!-- agent-factory -->"
PUSH_ROLES = {"lead-eng"}

SEP = re.compile(r"&&|\|\||[;|&\n()`]|\$\(")
WRITE_FLAGS = re.compile(
    r"(\s-[fF]|--field\b|--raw-field\b|--input\b|-X\s*['\"]?(POST|PATCH|PUT|DELETE)\b|--method[=\s]+['\"]?(POST|PATCH|PUT|DELETE)\b)",
    re.IGNORECASE,
)


def block(reason):
    sys.stderr.write("Blocked by agent-factory: " + reason + "\n")
    sys.exit(2)


# ---------- data dir and lesson paths ----------

def data_dir():
    try:
        from agent_factory import api

        return str(api.data_dir())
    except Exception:
        pass
    # Same order as the contract, for when the library can't load.
    for var in ("AGENT_FACTORY_DATA", "CLAUDE_PLUGIN_OPTION_DATA_DIR"):
        if os.environ.get(var, "").strip():
            return os.path.expanduser(os.environ[var].strip())
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    try:
        with open(os.path.join(base, "agent-factory", "data_dir"), encoding="utf-8") as handle:
            value = handle.read().strip()
            if value:
                return os.path.expanduser(value)
    except OSError:
        pass
    return os.path.expanduser("~/.agent-factory")


class Lessons:
    """Knows whether a path is a lesson file, a lessons dir, or a dir above one."""

    def __init__(self, root):
        self.roots = {os.path.normpath(root), os.path.realpath(root)}
        self.raw = os.path.normpath(root)

    def expand(self, path, cwd):
        for var in ("${AGENT_FACTORY_DATA}", "$AGENT_FACTORY_DATA"):
            path = path.replace(var, self.raw)
        home = os.path.expanduser("~")
        for var in ("${HOME}", "$HOME"):
            path = path.replace(var, home)
        path = os.path.expanduser(path)
        if not os.path.isabs(path):
            path = os.path.join(cwd or os.getcwd(), path)
        return os.path.normpath(path)

    def is_data_path(self, path, cwd):
        """True for a path inside the data folder."""
        full = self.expand(path, cwd)
        cands = {full}
        try:
            cands.add(os.path.realpath(full))
        except Exception:
            pass
        return any(c == r or c.startswith(r + os.sep) for c in cands for r in self.roots)

    def protected(self, path, cwd):
        """True for a path inside a lessons dir, or D, D/user, D/projects, D/projects/<k> (removing those removes lessons)."""
        if not path:
            return False
        full = self.expand(path, cwd)
        candidates = {full}
        try:
            candidates.add(os.path.realpath(full))
        except Exception:
            pass
        for cand in candidates:
            for root in self.roots:
                if cand != root and not cand.startswith(root + os.sep):
                    continue
                parts = [] if cand == root else os.path.relpath(cand, root).split(os.sep)
                if not parts:
                    return True
                if parts[0] == "user" and (len(parts) == 1 or parts[1] == "lessons"):
                    return True
                if parts[0] == "projects" and (len(parts) <= 2 or parts[2] == "lessons"):
                    return True
        return False


# ---------- Bash parsing ----------

def segments(command):
    return [s.strip() for s in SEP.split(command) if s and s.strip()]


def tokens(segment):
    return [t.strip("\"'") for t in segment.split() if t.strip("\"'")]


ERASE_VERBS = {"rm", "rmdir", "unlink", "shred", "mv", "touch", "truncate", "ln", "chmod", "tee"}
COPY_VERBS = {"cp", "rsync", "install", "ditto"}


def bash_touches_lessons(command, cwd, lessons):
    command = command.replace(">|", ">")  # clobber redirect; SEP would split it at the pipe
    cur = cwd
    for seg in segments(command):
        words = tokens(seg)
        if not words:
            continue
        if words[0] == "cd" and len(words) > 1:
            cur = lessons.expand(words[1], cur)
            continue
        # Redirection targets: > file, >> file, >file.
        for target in re.findall(r"(?<![0-9&<-])>>?\s*(['\"]?[^\s;|&'\"]+)", seg):
            if lessons.protected(target.strip("\"'"), cur):
                return True
        names = {os.path.basename(w) for w in words}
        paths = [w for w in words[1:] if not w.startswith("-")]
        inplace = re.search(r"\b(sed|perl|gsed)\s+(-\w*i|--in-place)", seg) or "-delete" in words
        if names & ERASE_VERBS or inplace or ("find" in names and re.search(r"-exec\s+(rm|mv)\b", seg)):
            if any(lessons.protected(p, cur) for p in paths):
                return True
        if names & COPY_VERBS and paths and lessons.protected(paths[-1], cur):
            return True
    return False


# ---------- quoted text in commands that only print, search or record it ----------

# Commands that never run their arguments. The subcommand must come right after git:
# global options such as -c alias.x='!cmd' or -c core.pager=cmd make git run text.
INERT = {"echo", "grep", "egrep", "fgrep"}
INERT_GIT = {"log", "commit"}


class _Raw(Exception):
    """The command uses shell syntax the masker doesn't model; check it as written."""


def mask_quoted_text(command):
    """Blank quoted text in segments led by an inert command, so `echo "gh pr merge"` reads as `echo ""`.

    Everything else is returned byte for byte. Any construct where this simple lexer could
    disagree with the shell returns the command unchanged, so the checks see it as before.
    """
    try:
        return _mask(command)
    except Exception:
        return command


def _mask(command):
    if "<<" in command:
        raise _Raw()
    out = []
    pieces, words = [], []  # current segment: (text, masked text or None); (word, had quotes)
    state = {"word": "", "quoted": False, "redirect": False}

    def end_word():
        if state["word"]:
            words.append((state["word"], state["quoted"]))
        state["word"], state["quoted"] = "", False

    def end_segment(piped):
        end_word()
        inert = bool(words) and not words[0][1] and not piped and not state["redirect"] and (
            words[0][0] in INERT
            or (words[0][0] == "git" and len(words) > 1 and not words[1][1] and words[1][0] in INERT_GIT)
        )
        out.extend(alt if inert and alt is not None else text for text, alt in pieces)
        pieces.clear()
        words.clear()
        state["redirect"] = False

    i, n = 0, len(command)
    while i < n:
        c = command[i]
        if c == "'":
            j = command.find("'", i + 1)
            if j < 0:
                raise _Raw()
            span = command[i:j + 1]
            pieces.append((span, "''"))
            state["word"] += span
            state["quoted"] = True
            i = j + 1
        elif c == '"':
            j = command.find('"', i + 1)
            if j < 0:
                raise _Raw()
            span = command[i:j + 1]
            if "\\" in span:
                raise _Raw()
            # $( and backticks run inside double quotes; ${ can too (${x@P}). Leave those as written.
            runs = "$(" in span or "`" in span or "${" in span
            pieces.append((span, None if runs else '""'))
            state["word"] += span
            state["quoted"] = True
            i = j + 1
        elif c in "\\#()`" or (c == "$" and command[i + 1:i + 2] in ("'", '"')):
            raise _Raw()
        elif c in ";&|\n":
            j = i
            while j < n and command[j] in ";&|\n":
                j += 1
            sep = command[i:j]
            end_segment(piped="|" in sep.replace("||", ""))
            out.append(sep)
            i = j
        elif c in " \t":
            end_word()
            pieces.append((c, None))
            i += 1
        else:
            if c in "<>":
                state["redirect"] = True
            pieces.append((c, None))
            state["word"] += c
            i += 1
    end_segment(piped=False)
    return "".join(out)


def git_push_segments(command):
    pat = re.compile(r"\bgit\b(?:\s+(?:-C\s+\S+|-c\s+\S+|--[\w-]+(?:=\S+)?))*\s+push\b(.*)")
    out = []
    for seg in segments(command):
        match = pat.search(seg)
        if match:
            out.append(match.group(1))
    return out


def is_force_push(rest):
    """Also true for a push that deletes remote branches: --delete, -d, --prune, or a :ref refspec."""
    for word in tokens(rest):
        if word in ("--force", "--force-if-includes", "--mirror", "--delete", "--prune") or word.startswith("--force-with-lease"):
            return True
        if word.startswith(":") and len(word) > 1:
            return True
        if re.fullmatch(r"-[a-zA-Z]*d[a-zA-Z]*", word):
            return True
        if re.fullmatch(r"-[a-zA-Z]*f[a-zA-Z]*", word):
            return True
        if word.startswith("+") and len(word) > 1:
            return True
    return False


def gh_api_segments(command):
    return [s for s in segments(command) if re.search(r"\bgh\s+api\b", s)]


def gh_sub(command, sub):
    return any(re.search(r"\bgh\b.*\bpr\s+" + sub + r"\b", s) for s in segments(command))


def graphql_mutation(command, names):
    return re.search(r"\bgh\s+api\s+graphql\b", command) and re.search(
        r"mutation[\s\S]*\b(" + names + r")\b", command
    )


def is_merge(command):
    if gh_sub(command, "merge"):
        return True
    for seg in gh_api_segments(command):
        if re.search(r"/(pulls/\d+/merge|merges|merge-upstream)\b", seg) and WRITE_FLAGS.search(seg):
            return True
    return bool(graphql_mutation(command, r"mergePullRequest|enablePullRequestAutoMerge|mergeBranch"))


def is_pr_create(command):
    if gh_sub(command, "create"):
        return True
    for seg in gh_api_segments(command):
        if re.search(r"repos/[^/\s]+/[^/\s]+/pulls/?(?=[\s'\"?]|$)", seg) and WRITE_FLAGS.search(seg):
            return True
    return bool(graphql_mutation(command, r"createPullRequest"))


def posts_without_marker(command, cwd):
    """Ported from the legacy require-factory-marker hook."""
    if "gh " not in command:
        return False
    subcommand = re.search(r"\bgh\s+(pr|issue)\s+(comment|review)\b", command)
    rest_write = re.search(r"\bgh\s+api\b[^|;&]*/(comments|reviews|replies)\b", command) and re.search(
        r"(\s-f\s|\s-F\s|--field\b|--raw-field\b|--input\b|-X\s*(POST|PATCH|PUT)\b|--method\s+(POST|PATCH|PUT)\b)",
        command,
    )
    graphql_write = re.search(r"\bgh\s+api\s+graphql\b", command) and re.search(
        r"mutation[\s\S]*\b(add\w*Comment|addPullRequestReview\w*|add\w*Reply|submitPullRequestReview|update\w*Comment)\b",
        command,
    )
    if not (subcommand or rest_write or graphql_write):
        return False
    if MARKER in command:
        return False
    # The body may come from a file: --body-file F, -F body=@F, --input F.
    files = re.findall(r"--body-file[=\s]+(\S+)", command)
    files += re.findall(r"-F\s+\w+=@(\S+)", command)
    files += re.findall(r"--input[=\s]+(\S+)", command)
    for name in files:
        name = name.strip("\"'")
        if name == "-":
            continue
        path = name if os.path.isabs(name) else os.path.join(cwd or os.getcwd(), name)
        try:
            with open(os.path.expanduser(path), encoding="utf-8") as handle:
                if MARKER in handle.read():
                    return False
        except OSError:
            pass
    return True


# ---------- checks ----------

def check_bash(role, command, cwd, lessons):
    if re.search(r"agent[-_]factory", command, re.IGNORECASE):
        if re.search(r"--by-user\b", command):
            block("--by-user is only for the main session acting on the user's own words.")
        if re.search(r"\blesson\s+(accept|forget)\b", command):
            block("lesson accept and lesson forget are the user's decisions; ask the main session.")
        if re.search(r"\bproject\s+remove\b", command):
            block("removing a project is the user's decision; ask the main session.")
        bare = re.sub(r"[\"'\\]", "", command)
        if re.search(r"\bproject\s+(set\s+(vcs\.|level\s*=|third_party\s*=)|init\b.*--vcs-)", bare):
            block("turning version control learning on or off is the user's decision; ask the main session.")
    if bash_touches_lessons(command, cwd, lessons):
        block(lesson_reason(role))
    # Merge, push and PR checks skip quoted text that only gets printed, searched or recorded.
    # The lesson, CLI and marker checks above and below need the quoted paths and bodies.
    runnable = mask_quoted_text(command)
    if is_merge(runnable):
        block("factory roles never merge pull requests; the user merges.")
    pushes = git_push_segments(runnable)
    if any(is_force_push(rest) for rest in pushes):
        block("force-pushing and deleting remote branches are not allowed for factory roles.")
    if role not in PUSH_ROLES:
        if pushes:
            block("only lead-eng pushes; report your commits in your receipt instead.")
        if is_pr_create(runnable):
            block("only lead-eng opens pull requests; report back instead.")
    if posts_without_marker(command, cwd):
        block(
            "this posts to GitHub as the user without the marker line %s. Add it as the last line "
            "of the comment so the factory knows the comment is its own, then run the command again." % MARKER
        )


def lesson_reason(role):
    if role == "brain":
        return "change lessons through the agent-factory lesson commands, not by editing or moving files."
    return "lesson files belong to the brain and the user; only the agent-factory CLI changes them."


def main():
    data = read_input()
    role = factory_role(data)
    if not role:
        return
    tool = data.get("tool_name") or ""
    tool_input = data.get("tool_input") if isinstance(data.get("tool_input"), dict) else {}
    cwd = data.get("cwd") or os.getcwd()
    lessons = Lessons(data_dir())
    if tool in ("Bash", "Monitor"):
        command = tool_input.get("command")
        if isinstance(command, str) and command.strip():
            check_bash(role, command, cwd, lessons)
    elif tool in ("Edit", "Write", "NotebookEdit", "MultiEdit"):
        path = tool_input.get("file_path") or tool_input.get("notebook_path")
        if isinstance(path, str) and lessons.protected(path, cwd):
            block(lesson_reason(role))
        if isinstance(path, str) and os.path.basename(path) == "project.json" and lessons.is_data_path(path, cwd):
            block("project settings, such as version control learning, are the user's decision; ask the main session.")


if __name__ == "__main__":
    try:
        main()
    except SystemExit:
        raise
    except BaseException as exc:  # a broken guard must not break the session
        try:
            sys.stderr.write("agent-factory guard error: %s\n" % (exc,))
        except Exception:
            pass
    sys.exit(0)
