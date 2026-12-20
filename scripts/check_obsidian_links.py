#!/usr/bin/env python3
"""Obsidian-style link check for a vault folder.

Usage: python scripts/check_obsidian_links.py VAULT_DIR

Checks, the way Obsidian resolves them:
  * every [[wikilink]] and ![[embed]] in every .md resolves to a file, by name, path or name
    without extension (".md" is implied); `|alias`, `#heading`, `^block` and a table-escaped `\\|`
    are understood, code spans and fenced code are ignored; a `#heading` must exist in a .md target;
  * no bare `<placeholder>` outside code: Obsidian parses it as an HTML tag, so Live Preview shows
    the rest of the block as raw markdown and Reading view drops the text. Write [placeholder] or put it
    in backticks. Real HTML the notes intend goes in ALLOWED_HTML_TAGS. `<https://...>` autolinks are fine;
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
CODE_SPAN_RE = re.compile(r"(`+)(?!`).+?(?<!`)\1(?!`)", re.S)
HEADING_RE = re.compile(r"^#{1,6}[ \t]+(.+?)[ \t]*#*[ \t]*$", re.M)
# HTML tags notes may use on purpose (lower case); anything else in <...> is a placeholder.
ALLOWED_HTML_TAGS: frozenset[str] = frozenset()
TAG_RE = re.compile(r"(?<!\\)<(/?)([A-Za-z][^<>\n]*)>")
FRONT_MATTER_RE = re.compile(r"\A---\r?\n.*?\r?\n---[ \t]*(?:\r?\n|\Z)", re.S)
SANKEYS = ("pipeline-30d.svg", "pipeline-90d.svg", "pipeline-all.svg")


OPEN_FENCE_RE = re.compile(r"^[ ]{0,3}(`{3,}|~{3,})")


def strip_fences(text: str) -> str:
    """Drop fenced code: a fence closes only on the same character, at least as long."""
    out, fence = [], None
    for line in text.splitlines():
        m = OPEN_FENCE_RE.match(line)
        if fence is None:
            if m:
                fence = m.group(1)
            else:
                out.append(line)
        elif m and m.group(1)[0] == fence[0] and len(m.group(1)) >= len(fence) \
                and not line.strip().strip(fence[0]):
            fence = None
    return "\n".join(out)


def strip_code(text: str) -> str:
    return CODE_SPAN_RE.sub("", strip_fences(text))


def strip_indented_code(text: str) -> str:
    """Drop indented code blocks (4+ spaces or a tab after a blank line, and their continuation)."""
    out, in_code, prev_blank = [], False, True
    for line in text.splitlines():
        indented = line.startswith(("    ", "\t"))
        if indented and (in_code or prev_blank):
            in_code = True
        elif line.strip():
            in_code = False
        if not in_code:
            out.append(line)
        prev_blank = not line.strip()
    return "\n".join(out)


def find_placeholders(text: str) -> list[str]:
    """Bare <...> outside code spans/fences/front matter that Obsidian would read as an HTML tag."""
    body = strip_indented_code(strip_code(FRONT_MATTER_RE.sub("", text, count=1)))
    out = []
    for m in TAG_RE.finditer(body):
        name = re.split(r"[\s/>]", m.group(2), maxsplit=1)[0].lower()
        if re.match(r"[a-z][a-z0-9+.-]*:", m.group(2).lower()) \
                or re.fullmatch(r"[^\s@]+@[^\s@]+", m.group(2)):          # URL and email autolinks
            continue
        if name in ALLOWED_HTML_TAGS:
            continue
        out.append(m.group(0))
    return out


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
    cands = [target] if target.lower().endswith(".md") else [target + ".md", target]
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
            body = strip_fences((vault / rel).read_text(encoding="utf-8", errors="replace"))
            headings_cache[rel] = {_norm_heading(h) for h in HEADING_RE.findall(body)}
        return headings_cache[rel]

    def blocks(rel: str) -> set[str]:
        body = strip_fences((vault / rel).read_text(encoding="utf-8", errors="replace"))
        return set(re.findall(r"(?:^|\s)\^([A-Za-z0-9-]+)[ \t]*$", body, re.M))

    for rel in sorted(f for f in files if f.endswith(".md")):
        raw = (vault / rel).read_text(encoding="utf-8", errors="replace")
        for ph in find_placeholders(raw):
            problems.append(f"{rel}: bare {ph} reads as an HTML tag in Obsidian; use [..] or backticks")
        text = strip_code(raw)
        for m in LINK_RE.finditer(text):
            name, frag = parse_target(m.group(2))
            if not name:                                  # [[#heading]]: same note
                hit = rel
            else:
                hit = resolve(name, files)
                if hit is None:
                    problems.append(f"{rel}: broken {'embed' if m.group(1) else 'link'} [[{m.group(2)}]]")
                    continue
            if hit.endswith(".md") and frag:
                if frag.startswith("#^"):
                    ok = frag[2:] in blocks(hit)
                elif frag.startswith("#"):
                    want = _norm_heading(frag[1:].split("#")[-1])
                    ok = not want or want in headings(hit)
                else:
                    ok = frag[1:] in blocks(hit)
                if not ok:
                    problems.append(f"{rel}: missing heading/block in [[{m.group(2)}]]")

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
    if not vault.is_dir():
        print(f"not a directory: {vault}")
        return 2
    problems = check_vault(vault)
    for p in problems:
        print("  ", p)
    print(f"obsidian links: {'FAIL' if problems else 'ok'} ({vault})")
    return 1 if problems else 0


if __name__ == "__main__":
    sys.exit(main())
