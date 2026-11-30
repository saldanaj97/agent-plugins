"""Import a legacy agent factory into the plugin's data store.

    agent-factory import-legacy <legacy factory dir> [--project K] [--dry-run]

A legacy factory is a folder with brain/ (one preference per Markdown file) and
products/ (one file per product). Its preferences become lessons with source
"imported": the user approved each of them there, so they arrive active, except a
rule that loosens a limit (skip a check, push or merge without asking), which
arrives proposed and waits for the user's accept in /agent-factory:brain.
Its products become project entries when the product's repository is a folder
beside the factory. When the folder is a core factory, the project factories at
<dir>/../*/.agents/factory are read too.

--project K limits the import to one project, matched by its legacy name, its
legacy Key or its new project key, and skips user-scope lessons.
--dry-run prints what would happen and writes nothing.
"""

import argparse
import os
import re
import sys
from pathlib import Path

# Legacy brain folders, and the roles that read them.
DOMAIN_ROLES = {
    "general": ["all"],
    "engineering": ["lead-eng", "worker-implementer", "worker-tester", "worker-reviewer", "worker-verifier"],
    "product": ["lead-product"],
    "design": ["lead-design"],
    "marketing": ["lead-marketing", "worker-writer", "worker-brand"],
    "operations": ["lead-ops"],
}

# A rule that loosens a limit is a safety lesson: only the user can make it active.
SAFETY_RE = re.compile(
    r"\b(skip|skips|skipping|bypass|without (asking|review|reviews|tests|a review)|"
    r"no (review|reviews|tests)|force[- ]push|--force|auto-?merge|merge (it |them )?(yourself|directly|on your own)|"
    r"push (it )?(directly|without)|disable|turn off)\b",
    re.IGNORECASE,
)

DATE_RE = re.compile(r"\b(\d{4}-\d{2}-\d{2})\b")


class ImportError_(Exception):
    pass


# ------------------------------------------------------------------ reading


def read_preference(path):
    """A legacy preference: '# <rule>', a 'Why:' line and a 'Source:' line."""
    rule = why = source = None
    for line in path.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if rule is None and s.startswith("#"):
            rule = s.lstrip("#").strip()
        elif s.startswith("Why:") and why is None:
            why = s[4:].strip()
        elif s.startswith("Source:") and source is None:
            source = s[7:].strip()
    return rule, why, source


def read_product(path):
    """A legacy product file: '# name', a one-paragraph description, '- Field: value' lines."""
    name = path.stem
    about_lines = []
    fields = {}
    seen_title = False
    for line in path.read_text(encoding="utf-8").splitlines():
        s = line.strip()
        if not seen_title and s.startswith("# "):
            name = s[2:].strip() or name
            seen_title = True
            continue
        m = re.match(r"^- ([A-Za-z ]+):\s*(.*)$", s)
        if m:
            fields[m.group(1).strip().lower()] = m.group(2).strip()
            continue
        if s.startswith("#"):
            break
        if s and not fields:
            about_lines.append(s)
        elif not s and about_lines:
            about_lines.append("")
    about = " ".join(p for p in " ".join(about_lines).split()) or None
    linear = fields.get("linear project")
    if linear and linear.lower() in ("none", "none yet", "-", "n/a"):
        linear = None
    return {
        "name": name,
        "file": path,
        "about": about,
        "repository": fields.get("repository"),
        "legacy_key": fields.get("key") or name,
        "linear_project": linear,
    }


def is_project_factory(d):
    return d.name == "factory" and d.parent.name == ".agents"


def factories_for(d):
    """The folder itself, then, for a core, each project factory beside it."""
    out = [d]
    if not is_project_factory(d):
        for f in sorted(d.parent.glob("*/.agents/factory")):
            f = f.resolve()
            if f != d and ((f / "products").is_dir() or (f / "brain").is_dir()):
                out.append(f)
    return out


def repo_for(factory, name, repository=None):
    """The product's repository folder, when it is on this machine."""
    candidates = []
    if repository and (repository.startswith("~") or repository.startswith("/")):
        candidates.append(Path(os.path.expanduser(repository)))
    if is_project_factory(factory):
        root = factory.parent.parent
        if root.name == name or not candidates:
            candidates.append(root)
        candidates.append(root.parent / name)
    else:
        candidates.append(factory.parent / name)
    for c in candidates:
        if (c / ".git").exists():
            return c.resolve()
    return None


def collect(legacy):
    """Products and preferences of every factory, as plain records."""
    products = {}  # name -> product record (first one wins)
    prefs = []
    for factory in factories_for(legacy):
        pdir = factory / "products"
        if pdir.is_dir():
            for f in sorted(pdir.glob("*.md")):
                if f.name == "README.md" or f.name.endswith(".voice.md"):
                    continue
                p = read_product(f)
                p["factory"] = factory
                p["root"] = repo_for(factory, p["name"], p["repository"])
                products.setdefault(p["name"], p)
        bdir = factory / "brain"
        if not bdir.is_dir():
            continue
        for f in sorted(bdir.rglob("*.md")):
            rel = f.relative_to(bdir)
            parts = rel.parts
            if f.name == "README.md" or len(parts) < 2:
                continue
            rule, why, source = read_preference(f)
            rec = {"file": f, "rel": "brain/" + "/".join(parts), "rule": rule, "why": why,
                   "source": source, "factory": factory}
            if parts[0] == "projects":
                if len(parts) != 3:
                    rec["skip"] = "not at brain/projects/<name>/<file>.md"
                rec["scope"] = "project"
                rec["project_name"] = parts[1]
                rec["roles"] = ["all"]
            else:
                if len(parts) != 2:
                    rec["skip"] = "not at brain/<folder>/<file>.md"
                rec["scope"] = "user"
                rec["domain"] = parts[0]
                rec["roles"] = DOMAIN_ROLES.get(parts[0], ["all"])
                if parts[0] not in DOMAIN_ROLES:
                    rec["note"] = "unknown folder %s, read by every role" % parts[0]
            prefs.append(rec)
    return products, prefs


# ------------------------------------------------------------------ importing


def norm(s):
    return re.sub(r"[^a-z0-9]+", " ", (s or "").lower()).strip()


def why_text(why, source, rel):
    text = why or ""
    source = (source or "").rstrip(" .")
    tail = "Imported from the legacy factory (%s%s)." % (rel, "; source: " + source if source else "")
    return (text + " " + tail).strip()


def created_from(source):
    m = DATE_RE.search(source or "")
    return m.group(1) + "T00:00:00Z" if m else None


def run(legacy, project_filter, dry_run, out):
    from . import lessons, projects, paths  # noqa: imported late so --help works without them

    legacy = legacy.resolve()
    if not legacy.is_dir():
        raise ImportError_("no such folder: %s" % legacy)
    if not (legacy / "brain").is_dir() and not (legacy / "products").is_dir():
        raise ImportError_("%s has neither brain/ nor products/; is it a legacy factory?" % legacy)

    products, prefs = collect(legacy)

    # Project names that lessons refer to, so a project with lessons but no product file is found too.
    names = list(products)
    for p in prefs:
        if p.get("project_name") and p["project_name"] not in products:
            root = repo_for(p["factory"], p["project_name"])
            products[p["project_name"]] = {"name": p["project_name"], "about": None, "repository": None,
                                           "legacy_key": p["project_name"], "linear_project": None,
                                           "root": root, "factory": p["factory"], "file": None}
            names.append(p["project_name"])

    keys = {}  # legacy name -> new key, for projects on this machine
    for name in names:
        prod = products[name]
        prod["key"] = projects.project_key_for_root(str(prod["root"])) if prod["root"] else None
        if prod["key"]:
            keys[name] = prod["key"]

    def wanted(name):
        if not project_filter:
            return True
        prod = products.get(name) or {}
        return project_filter in (name, prod.get("legacy_key"), prod.get("key"))

    if project_filter and not any(wanted(n) for n in names):
        raise ImportError_("no project in %s matches %s (by name, Key or project key)" % (legacy, project_filter))

    say = out.write
    verb = "would " if dry_run else ""
    say("Legacy factory: %s%s\n" % (legacy, " (project factory)" if is_project_factory(legacy) else ""))
    others = [f for f in factories_for(legacy) if f != legacy]
    if others:
        say("Also reading project factories: %s\n" % ", ".join(str(f) for f in others))
    say("Data folder: %s%s\n\n" % (paths.data_dir(), " (dry run: nothing is written)" if dry_run else ""))

    counts = {"projects": 0, "lessons": 0, "proposed": 0, "skipped": 0}

    def skip(what, why):
        counts["skipped"] += 1
        say("skip     %s: %s\n" % (what, why))

    # Projects.
    for name in names:
        if not wanted(name):
            continue
        prod = products[name]
        if not prod["root"]:
            skip("project %s" % name, "its repository is not a folder beside the factory")
            continue
        if not prod["key"]:
            skip("project %s" % name, "could not work out a project key for %s" % prod["root"])
            continue
        tracker = None
        if prod.get("linear_project"):
            tracker = {"kind": "linear", "linear_team": None, "linear_project": prod["linear_project"]}
        if projects.registered(prod["key"]):
            skip("project %s" % name, "already registered as %s; left as it is" % prod["key"])
            continue
        say("project  %s %s as %s (%s)%s\n" % (
            "would register" if dry_run else "registered", name, prod["key"], prod["root"],
            ", tracker linear: " + prod["linear_project"] if tracker else ""))
        if not dry_run:
            projects.init_project(str(prod["root"]), name=name, about=prod.get("about"), tracker=tracker, key=prod["key"])
        counts["projects"] += 1

    # Lessons.
    try:
        existing = lessons.list_lessons(all_projects=True)
    except Exception:
        existing = []
    have = {(l.get("scope"), l.get("project") or None, norm(l.get("rule"))) for l in existing}

    for p in prefs:
        what = p["rel"]
        if p.get("skip"):
            skip(what, p["skip"])
            continue
        if not p["rule"]:
            skip(what, "no '# <rule>' heading")
            continue
        project = None
        if p["scope"] == "project":
            if not wanted(p["project_name"]):
                continue
            project = keys.get(p["project_name"])
            if not project:
                skip(what, "project %s is not on this machine" % p["project_name"])
                continue
        elif project_filter:
            continue
        sig = (p["scope"], project, norm(p["rule"]))
        if sig in have:
            skip(what, "already imported")
            continue
        have.add(sig)
        safety = bool(SAFETY_RE.search(p["rule"]))
        status = "proposed" if safety else "active"
        roles = p["roles"]
        say("lesson   %s%s %s%s [%s] %s: %s\n" % (
            verb, "add" if dry_run else "added", p["scope"], " " + project if project else "",
            ", ".join(roles), status, p["rule"]))
        if safety:
            say("         loosens a limit, so it waits for the user's accept in /agent-factory:brain\n")
        if p.get("note"):
            say("         %s\n" % p["note"])
        if not dry_run:
            lid = lessons.add_lesson(
                p["rule"],
                why=why_text(p["why"], p["source"], p["rel"]),
                scope=p["scope"],
                project=project,
                roles=tuple(roles),
                source="imported",
                status=status,
                safety=safety,
                created=created_from(p["source"]),
            )
            say("         id %s\n" % lid)
        counts["lessons"] += 1
        counts["proposed"] += 1 if safety else 0

    say("\n%s%d project(s), %d lesson(s) (%d proposed), %d skipped.\n" % (
        "Dry run: would import " if dry_run else "Imported ", counts["projects"], counts["lessons"],
        counts["proposed"], counts["skipped"]))
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(
        prog="agent-factory import-legacy",
        description="Import a legacy factory's preferences and products.",
    )
    ap.add_argument("dir", help="the legacy factory folder")
    ap.add_argument("--project", metavar="K", help="import only this project (legacy name, Key or project key)")
    ap.add_argument("--dry-run", action="store_true", help="print what would happen and write nothing")
    try:
        args = ap.parse_args(argv)
    except SystemExit as e:
        return 0 if e.code == 0 else 2
    from .util import AFError

    try:
        return run(Path(os.path.expanduser(args.dir)), args.project, args.dry_run, sys.stdout)
    except (ImportError_, AFError) as e:
        sys.stderr.write("agent-factory: %s\n" % e)
        return 1
