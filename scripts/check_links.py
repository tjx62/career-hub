#!/usr/bin/env python3
"""Check every relative link in the repo's *.md files resolves to an existing file.

Usage: python scripts/check_links.py [repo-root]
Exits non-zero on any broken relative link. Skips http(s)/mailto/anchors and wikilinks.
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

LINK_RE = re.compile(r"\[(?:[^\]]*)\]\(([^)]+)\)")


def main() -> int:
    root = Path(sys.argv[1] if len(sys.argv) > 1 else Path(__file__).resolve().parents[1])
    broken = []
    for md in sorted(root.rglob("*.md")):
        if ".git" in md.parts or "node_modules" in md.parts:
            continue
        text = md.read_text(encoding="utf-8")
        # strip fenced code blocks: example command blocks contain doc-filename mentions
        text = re.sub(r"```.*?```", "", text, flags=re.S)
        for m in LINK_RE.finditer(text):
            target = m.group(1).strip()
            if target.startswith(("http://", "https://", "mailto:", "#")):
                continue
            path_part = target.split("#", 1)[0]
            if not path_part:
                continue
            resolved = (md.parent / path_part).resolve()
            if not resolved.exists():
                broken.append(f"{md.relative_to(root)} -> {target}")
    if broken:
        print("BROKEN LINKS:")
        for b in broken:
            print(" ", b)
        return 1
    print(f"links ok (scanned {sum(1 for _ in root.rglob('*.md'))} markdown files)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
