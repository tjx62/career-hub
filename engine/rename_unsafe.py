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
    taken = {p.relative_to(vault).as_posix().casefold() for p in vault_notes(vault)}
    for p in unsafe_notes(vault):
        new = p.with_name(safename.safe_stem(p.stem) + ".md")
        key = new.relative_to(vault).as_posix().casefold()
        if key in taken:
            plan.skipped.append(f"{p.relative_to(vault).as_posix()}: {new.name} already exists; "
                                "merge or rename by hand")
            continue
        taken.add(key)
        plan.renames.append((p, new))
    mapping = _mapping(plan)
    if mapping:
        for note in vault_notes(vault):
            n = _rewrite(note, mapping)[1]
            if n:
                plan.links[note] = n
    return plan


def _mapping(plan: Plan) -> dict[str, str]:
    m: dict[str, str] = {}
    for old, new in plan.renames:
        m[old.stem.casefold()] = new.stem
        m[new.stem.casefold()] = new.stem
    return m


def _target(raw: str, mapping: dict[str, str]) -> str | None:
    """New link target for ``raw`` (may carry a folder and ``.md``), or None when untouched."""
    folder, sep, name = raw.rpartition("/")
    ext = ""
    stem = name
    if stem.casefold().endswith(".md"):
        stem, ext = stem[:-3], stem[-3:]
    new = mapping.get(stem.casefold()) or mapping.get(safename.safe_stem(stem).casefold())
    if new is None or new == stem:
        return None
    return f"{folder}{sep}{new}{ext}"


def _rewrite(note: Path, mapping: dict[str, str]) -> tuple[str | None, int]:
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


def apply(plan: Plan, vault: Path) -> list[str]:
    """Rewrite the links, then rename. Returns log lines."""
    log: list[str] = []
    mapping = _mapping(plan)
    for note in sorted(plan.links):
        raw = note.read_bytes()
        out, n = _rewrite(note, mapping)
        if out is None:
            continue
        try:
            jobnote.atomic_write(note, out.encode("utf-8"), expect=raw)
        except jobnote.ConflictError:
            log.append(f"SKIP links in {note.relative_to(vault).as_posix()}: changed while writing; run again")
            continue
        log.append(f"LINKS {note.relative_to(vault).as_posix()}: {n} link(s) updated")
    for old, new in plan.renames:
        os.rename(old, new)
        log.append(f"RENAMED {old.relative_to(vault).as_posix()} -> {new.relative_to(vault).as_posix()}")
    return log


def format_plan(plan: Plan, vault: Path) -> list[str]:
    lines = [f"RENAME {o.relative_to(vault).as_posix()} -> {n.relative_to(vault).as_posix()}"
             f"  ({safename.unsafe_reason(o.stem)})" for o, n in plan.renames]
    lines += [f"LINKS  {p.relative_to(vault).as_posix()}: {n} link(s) to update"
              for p, n in sorted(plan.links.items())]
    lines += [f"SKIP   {s}" for s in plan.skipped]
    return lines
