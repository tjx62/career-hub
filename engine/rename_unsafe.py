"""``career rename-unsafe`` (CH-17): rename vault notes whose file names are unsafe on
Windows or phones, and repoint wikilinks to them. Dry-run unless ``write``."""
from __future__ import annotations

import os
import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

from engine import jobnote, safename

_LINK = re.compile(r"(!?\[\[)([^\[\]|#^\\\n]*?)((?:[#^|\\][^\[\]\n]*)?\]\])")


@dataclass
class Plan:
    renames: list[tuple[Path, Path]] = field(default_factory=list)     # absolute old -> new
    skipped: list[str] = field(default_factory=list)
    links: dict[Path, int] = field(default_factory=dict)               # note -> link count


def _git_tracked(vault: Path) -> list[Path] | None:
    if not (vault / ".git").exists():
        return None
    try:
        cp = subprocess.run(["git", "-C", str(vault), "-c", "core.quotepath=off", "ls-files", "-z"],
                            capture_output=True, timeout=30)
    except (OSError, subprocess.TimeoutExpired):
        return None
    if cp.returncode != 0:
        return None
    return [vault / n.decode("utf-8", "surrogateescape") for n in cp.stdout.split(b"\0") if n]


def vault_notes(vault: Path) -> list[Path]:
    """Every ``.md`` note in the vault: the git-tracked ones when it is a repo, else a walk
    that skips dot-folders (.git, .obsidian, .career, ...)."""
    tracked = _git_tracked(vault)
    if tracked is not None:
        files = [p for p in tracked if p.suffix.casefold() == ".md" and p.exists()]
    else:
        files = []
        for root, dirs, names in os.walk(vault):
            dirs[:] = sorted(d for d in dirs if not d.startswith("."))
            files += [Path(root) / n for n in sorted(names) if n.casefold().endswith(".md")]
    return sorted(files)


def unsafe_notes(vault: Path) -> list[Path]:
    return [p for p in vault_notes(vault) if not safename.is_safe_stem(p.stem)]


def rename_hint(vault: Path, path: Path) -> str:
    rel = path.relative_to(vault).as_posix()
    new = path.with_name(safename.safe_stem(path.stem) + ".md").relative_to(vault).as_posix()
    return (f"{rel}: name {safename.unsafe_reason(path.stem)}; rename to {new} "
            f"(run `career rename-unsafe --write`)")


def make_plan(vault: Path) -> Plan:
    plan = Plan()
    notes = vault_notes(vault)
    # destination clashes are judged on the file system (untracked notes count), case-insensitively
    taken = {p.relative_to(vault).as_posix().casefold() for p in notes}
    stem_count: dict[str, int] = {}
    for p in notes:
        stem_count[p.stem.casefold()] = stem_count.get(p.stem.casefold(), 0) + 1
    for p in unsafe_notes(vault):
        rel = p.relative_to(vault).as_posix()
        new = p.with_name(safename.safe_stem(p.stem) + ".md")
        key = new.relative_to(vault).as_posix().casefold()
        if key in taken or new.exists():
            plan.skipped.append(f"{rel}: {new.name} already exists; merge or rename by hand")
            continue
        if stem_count.get(p.stem.casefold(), 0) > 1:
            plan.skipped.append(f"{rel}: another note has the same name in another folder, so links to it "
                                "cannot be repointed safely; rename by hand")
            continue
        taken.add(key)
        plan.renames.append((p, new))
    mapping = _mapping(plan, vault)
    if mapping:
        for note in notes:
            n = _rewrite(note, mapping)[1]
            if n:
                plan.links[note] = n
    return plan


class Mapping:
    """Link target -> new target for the planned renames. A link with a folder must name that
    note's own path (or a trailing part of it); a bare link must name a stem that is unique."""

    def __init__(self, plan: Plan, vault: Path):
        self.paths: dict[str, tuple[str, str]] = {}      # rel path without .md, casefolded -> (old, new rel)
        self.bare: dict[str, str] = {}
        for old, new in plan.renames:
            ro = old.relative_to(vault).with_suffix("").as_posix()
            rn = new.relative_to(vault).with_suffix("").as_posix()
            self.paths[ro.casefold()] = (ro, rn)
            self.bare[old.stem.casefold()] = new.stem

    def __bool__(self) -> bool:
        return bool(self.paths)

    def lookup(self, folder: str, stem: str) -> str | None:
        """New bare stem for a link to ``folder/stem``, or None when it names no planned rename."""
        variants = {stem.casefold(), safename.safe_stem(stem).casefold()}
        if not folder:
            for v in variants:
                if v in self.bare:
                    return self.bare[v]
            return None
        hits = set()
        for ro, rn in self.paths.values():
            for v in variants:
                full = f"{folder}/{v}".casefold()
                if ro.casefold() == full or ro.casefold().endswith("/" + full):
                    hits.add(rn.rsplit("/", 1)[-1])
        return hits.pop() if len(hits) == 1 else None


def _mapping(plan: Plan, vault: Path) -> Mapping:
    return Mapping(plan, vault)


def _target(raw: str, mapping: Mapping) -> str | None:
    """New link target for ``raw`` (may carry a folder and ``.md``), or None when untouched."""
    folder, sep, name = raw.rpartition("/")
    ext = ""
    stem = name
    if stem.casefold().endswith(".md"):
        stem, ext = stem[:-3], stem[-3:]
    new = mapping.lookup(folder, stem)
    if new is None or new == stem:
        return None
    return f"{folder}{sep}{new}{ext}"


def _rewrite(note: Path, mapping: Mapping) -> tuple[str | None, int]:
    try:
        text = note.read_bytes().decode("utf-8")
    except (OSError, UnicodeDecodeError):
        return None, 0
    count = 0

    def sub(m: re.Match) -> str:
        nonlocal count
        new = _target(m.group(2).strip(), mapping)
        if new is None:
            return m.group(0)
        count += 1
        return f"{m.group(1)}{new}{m.group(3)}"

    out = _LINK.sub(sub, text)
    return (out if count else None), count


def apply(plan: Plan, vault: Path) -> tuple[bool, list[str]]:
    """Rewrite the links, then rename. Returns (ok, log lines). When a link cannot be written
    nothing is renamed, so a re-run still finds the unsafe names and finishes the job."""
    log: list[str] = []
    mapping = _mapping(plan, vault)
    for note in sorted(plan.links):
        raw = note.read_bytes()
        out, n = _rewrite(note, mapping)
        if out is None:
            continue
        try:
            jobnote.atomic_write(note, out.encode("utf-8"), expect=raw)
        except jobnote.ConflictError:
            log.append(f"ABORT {note.relative_to(vault).as_posix()} changed while writing; nothing renamed, run again")
            return False, log
        log.append(f"LINKS {note.relative_to(vault).as_posix()}: {n} link(s) updated")
    for old, new in plan.renames:
        if new.exists():                           # os.rename would silently replace it
            log.append(f"SKIP {old.relative_to(vault).as_posix()}: {new.name} appeared meanwhile; run again")
            continue
        os.rename(old, new)
        log.append(f"RENAMED {old.relative_to(vault).as_posix()} -> {new.relative_to(vault).as_posix()}")
    return True, log


def format_plan(plan: Plan, vault: Path) -> list[str]:
    lines = [f"RENAME {o.relative_to(vault).as_posix()} -> {n.relative_to(vault).as_posix()}"
             f"  ({safename.unsafe_reason(o.stem)})" for o, n in plan.renames]
    lines += [f"NOTE   {o.relative_to(vault).as_posix()}: a name with | or \\ cannot be a wikilink target, "
              "so no links change" for o, _ in plan.renames if "|" in o.stem or "\\" in o.stem]
    lines += [f"LINKS  {p.relative_to(vault).as_posix()}: {n} link(s) to update"
              for p, n in sorted(plan.links.items())]
    lines += [f"SKIP   {s}" for s in plan.skipped]
    return lines
