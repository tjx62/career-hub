#!/usr/bin/env python3
"""Obsidian-style link check for a vault folder.

Usage: python scripts/check_obsidian_links.py VAULT_DIR

Checks, the way Obsidian resolves them:
  * every [[wikilink]] and ![[embed]] in every .md resolves to a file, by name, path or name
    without extension (".md" is implied); `|alias`, `#heading`, `^block` and a table-escaped `\\|`
    are understood, code spans and fenced code are ignored; a `#heading` must exist in a .md target;
  * every *.base file parses as YAML and has `views`;
  * the dashboard's Sankey embeds (Reports/pipeline-30d/90d/all.svg) exist, when a dashboard exists.
Needs PyYAML (in requirements.txt).
Exits non-zero on any problem.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

LINK_RE = re.compile(r"(!?)\[\[((?:[^\]\\]|\\.|\](?!\]))+?)\]\]")
FENCE_RE = re.compile(r"^[ \t]*(`{3,}|~{3,}).*?^[ \t]*\1[`~]*[ \t]*$|^[ \t]*(`{3,}|~{3,}).*\Z",
                      re.S | re.M)
CODE_SPAN_RE = re.compile(r"(`+)(?!`).+?(?<!`)\1(?!`)", re.S)
HEADING_RE = re.compile(r"^#{1,6}[ \t]+(.+?)[ \t]*#*[ \t]*$", re.M)
SANKEYS = ("pipeline-30d.svg", "pipeline-90d.svg", "pipeline-all.svg")


def strip_code(text: str) -> str:
    return CODE_SPAN_RE.sub("", FENCE_RE.sub("", text))


def parse_target(raw: str) -> tuple[str, str]:
    """-> (file part, #heading or ^block part) with alias and table escapes removed."""
    raw = raw.replace("\\|", "|").split("|", 1)[0].strip()
    m = re.search(r"[#^]", raw)
    if not m:
        return raw, ""
    return raw[:m.start()].strip(), raw[m.start():]


def _norm_heading(h: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[`*_\[\]]", "", h)).strip().lower()


def collect_files(vault: Path) -> list[str]:
    return [p.relative_to(vault).as_posix() for p in vault.rglob("*")
            if p.is_file() and not any(part.startswith(".") for part in p.relative_to(vault).parts)]


def resolve(target: str, files: list[str]) -> str | None:
    """Obsidian resolution: exact path, path without .md, or a name (a path suffix) anywhere."""
    target = target.strip().strip("/")
    cands = [target] if Path(target).suffix and not target.lower().endswith(".md") else [target + ".md", target]
    if target.lower().endswith(".md"):
        cands = [target]
    for c in cands:
        cl = c.lower()
        for f in files:
            if f.lower() == cl or f.lower().endswith("/" + cl):
                return f
    return None


def check_vault(vault: Path) -> list[str]:
    problems: list[str] = []
    files = collect_files(vault)
    headings_cache: dict[str, set[str]] = {}

    def headings(rel: str) -> set[str]:
        if rel not in headings_cache:
            body = strip_code((vault / rel).read_text(encoding="utf-8", errors="replace"))
            headings_cache[rel] = {_norm_heading(h) for h in HEADING_RE.findall(body)}
        return headings_cache[rel]

    for rel in sorted(f for f in files if f.endswith(".md")):
        text = strip_code((vault / rel).read_text(encoding="utf-8", errors="replace"))
        for m in LINK_RE.finditer(text):
            name, frag = parse_target(m.group(2))
            if not name:                                  # [[#heading]]: same note
                hit = rel
            else:
                hit = resolve(name, files)
                if hit is None:
                    problems.append(f"{rel}: broken {'embed' if m.group(1) else 'link'} [[{m.group(2)}]]")
                    continue
            if frag.startswith("#") and hit.endswith(".md"):
                want = _norm_heading(frag[1:].split("#")[-1])
                if want and want not in headings(hit):
                    problems.append(f"{rel}: missing heading in [[{m.group(2)}]]")

    for rel in sorted(f for f in files if f.endswith(".base")):
        import yaml
        try:
            data = yaml.safe_load((vault / rel).read_text(encoding="utf-8"))
        except yaml.YAMLError as e:
            problems.append(f"{rel}: not valid YAML ({str(e).splitlines()[0]})")
            continue
        if not isinstance(data, dict) or not data.get("views"):
            problems.append(f"{rel}: no `views`")

    if "Career Dashboard.md" in files:
        for svg in SANKEYS:
            if not (vault / "Reports" / svg).is_file():
                problems.append(f"Reports/{svg}: missing (the dashboard embeds it)")
    return problems


def main() -> int:
    if len(sys.argv) != 2:
        print(__doc__)
        return 2
    vault = Path(sys.argv[1])
    problems = check_vault(vault)
    for p in problems:
        print("  ", p)
    print(f"obsidian links: {'FAIL' if problems else 'ok'} ({vault})")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
