#!/usr/bin/env python3
"""Install the career-hub pre-commit hook (idempotent, portable).

Usage: python scripts/install_hooks.py

Writes a POSIX-sh hook into the repo's hooks directory. The hook finds a working
Python (python3, python, then `py -3`) and runs scripts/precommit_scan.py relative
to the repo root. No absolute paths are baked in. The scan itself locates the
private denylist (see precommit_scan.py) and fails closed when it is missing.
"""
from __future__ import annotations

import os
import stat
import subprocess
import sys
from pathlib import Path

MARKER = "# career-hub managed pre-commit hook"

HOOK = f"""#!/bin/sh
{MARKER} (installed by scripts/install_hooks.py; safe to re-run)
root=$(git rev-parse --show-toplevel) || exit 1
scan="$root/scripts/precommit_scan.py"
for py in python3 python; do
  if command -v "$py" >/dev/null 2>&1 && "$py" -c "import sys; sys.exit(sys.version_info < (3, 8))" >/dev/null 2>&1; then
    exec "$py" "$scan" "$@"
  fi
done
if command -v py >/dev/null 2>&1 && py -3 -c "import sys; sys.exit(sys.version_info < (3, 8))" >/dev/null 2>&1; then
  exec py -3 "$scan" "$@"
fi
echo "pre-commit: no working Python found (tried python3, python, py -3); commit denied." >&2
exit 1
"""


def git(*args: str) -> str:
    return subprocess.run(["git", *args], capture_output=True, check=True, text=True,
                          cwd=str(Path(__file__).resolve().parents[1])).stdout.strip()


def hooks_dir() -> Path:
    configured = subprocess.run(["git", "config", "--get", "core.hooksPath"], capture_output=True,
                                text=True, cwd=str(Path(__file__).resolve().parents[1])).stdout.strip()
    if configured:
        p = Path(configured)
        return p if p.is_absolute() else Path(git("rev-parse", "--show-toplevel")) / p
    p = Path(git("rev-parse", "--git-path", "hooks"))
    return p if p.is_absolute() else Path(git("rev-parse", "--show-toplevel")) / p


def main() -> int:
    d = hooks_dir()
    d.mkdir(parents=True, exist_ok=True)
    target = d / "pre-commit"
    if target.exists():
        current = target.read_text(encoding="utf-8", errors="replace")
        if current == HOOK:
            print("pre-commit hook already up to date.")
            return 0
        if MARKER not in current:
            backup = d / "pre-commit.bak"
            target.replace(backup)
            print(f"existing unmanaged hook saved as {backup.name}")
    with open(target, "w", encoding="utf-8", newline="\n") as f:
        f.write(HOOK)
    target.chmod(target.stat().st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)
    print(f"installed {target}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
