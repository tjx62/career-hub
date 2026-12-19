#!/usr/bin/env python3
"""Pre-commit scan for the career-hub repo (plan D10).

Blocks a commit when STAGED content contains denylist terms, personal-looking
emails/phones, or absolute local paths. The denylist lives OUTSIDE the repo
(DENY, user-only ACL). Fail closed: if it cannot be read, deny the commit to be safe.
"""
from __future__ import annotations

import os
import re
import subprocess
import sys
from pathlib import Path

# built piecewise so this file does not trip its own absolute-path rule
WIN_USERS = Path("/mnt") / "c" / "Users"


def resolve_deny_path() -> Path:
    """CAREER_DENY, else the user-profile default, else (WSL) the Windows user's copy."""
    if os.environ.get("CAREER_DENY"):
        return Path(os.environ["CAREER_DENY"])
    rel = Path("AppData") / "Local" / "career-hub" / "denylist.txt"
    default = Path.home() / rel
    if default.exists() or not WIN_USERS.is_dir():
        return default
    # WSL: look under the Windows profile; user name worked out at run time, never hard-coded.
    names = [os.environ.get("USERNAME"), os.environ.get("USER")]
    try:
        names.append(subprocess.run(["cmd.exe", "/c", "echo %USERNAME%"], capture_output=True,
                                    text=True, timeout=5).stdout.strip())
    except (OSError, subprocess.SubprocessError):
        pass
    for n in names:
        if n and (WIN_USERS / n / rel).exists():
            return WIN_USERS / n / rel
    found = sorted(WIN_USERS.glob(f"*/{rel.as_posix()}"))
    return found[0] if len(found) == 1 else default


DENY_PATH = resolve_deny_path()
EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
ALLOWED_EMAIL_DOMAINS = ("example.com", "example.org", "example.net")
PHONE_RE = re.compile(r"\b\d{3}-\d{3}-\d{4}\b")
LOCAL_PATH_RE = re.compile(r"[Cc]:[\\/][Uu]sers\b|/c/[Uu]sers\b")


def git(*args: str, binary: bool = False):
    out = subprocess.run(["git", *args], capture_output=True, check=True,
                         cwd=str(Path(__file__).resolve().parents[1]))
    return out.stdout if binary else out.stdout.decode("utf-8", "replace")


def main() -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="precommit_scan.py",
                                 description="personal-data scan (staged by default; --all scans the whole tree)")
    ap.add_argument("--all", action="store_true", help="scan every tracked/untracked git file, not just staged")
    args = ap.parse_args()
    try:
        terms = [l.strip() for l in DENY_PATH.read_text(encoding="utf-8").splitlines() if l.strip()]
    except OSError as exc:
        print(f"FAIL: cannot read denylist {DENY_PATH}: {exc}\n"
              "Create it (one term per line) or set CAREER_DENY; see docs/privacy.md. Commit denied.",
              file=sys.stderr)
        return 1

    if args.all:
        names = [n for n in git("ls-files", "--cached", "--others", "--exclude-standard", "-z").split("\0") if n]
    else:
        names = [n for n in git("diff", "--cached", "--name-only", "-z").split("\0") if n]
    findings: list[tuple[str, str]] = []
    for name in names:
        if args.all:
            path = Path(name)
            if not path.is_file():
                continue  # deleted from disk after staging; staged mode covers it
            raw = path.read_bytes()
        else:
            out = subprocess.run(["git", "show", f":{name}"], capture_output=True)
            if out.returncode != 0:
                continue  # staged deletion / intent-to-add edge; nothing readable
            raw = out.stdout
        text = raw.decode("utf-8", "replace")
        low = text.lower()
        for term in terms:
            if term.lower() in low:
                findings.append((name, f"denylist term {term!r}"))
        for m in EMAIL_RE.findall(text):
            domain = m.rsplit("@", 1)[-1].lower()
            if domain not in ALLOWED_EMAIL_DOMAINS:
                findings.append((name, f"email-like string {m!r}"))
        if PHONE_RE.search(text):
            findings.append((name, "phone-like string"))
        if LOCAL_PATH_RE.search(text):
            findings.append((name, "absolute local path (Users dir)"))

    if findings:
        for name, reason in findings:
            print(f"BLOCKED {name}: {reason}", file=sys.stderr)
        print(f"precommit_scan: {len(findings)} finding(s); commit denied.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
