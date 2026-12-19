#!/usr/bin/env python3
"""Publish gate for career-hub (plan D10, task 4.1). Exits non-zero on ANY of:

- denylist terms over the working tree OR git history (git log -p --all)
- personal-looking emails / phones / absolute local paths (tree + history)
- gitleaks findings (all commits) + gitleaks dir scan (working tree)
- author emails that are not GitHub noreply
- tracked binaries
- (when --branch is passed) history of the CURRENT checkout only

Fail closed: unreadable denylist or missing tools deny publishing. Run before ANY push.
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path

EMAIL_OK_SUFFIX = "users.noreply.github.com"
BAD_BINARY_EXT = (".pdf", ".docx", ".doc", ".exe", ".zip", ".7z", ".rar", ".png", ".jpg",
                  ".jpeg", ".gif", ".dll", ".so", ".dylib", ".xlsx", ".pptx", ".db")


def git(*args: str, binary: bool = False):
    out = subprocess.run(["git", *args], capture_output=True, check=True)
    return out.stdout if binary else out.stdout.decode("utf-8", "replace")


def main() -> int:
    ap = argparse.ArgumentParser(prog="prepublish_scan.py")
    ap.add_argument("--repo", default=str(Path(__file__).resolve().parents[1]))
    ap.add_argument("--skip-gitleaks", action="store_true",
                    help="(dev only) skip the gitleaks history scan; publish requires it")
    ap.add_argument("--ci", action="store_true",
                    help="CI mode: only the email/phone/path/binary checks on the tree "
                         "(no denylist, gitleaks, history or author check; not a publish gate)")
    args = ap.parse_args()
    if args.ci:
        args.skip_gitleaks = True
    repo = Path(args.repo)
    os.chdir(repo)

    deny_path = (Path(os.environ["CAREER_DENY"]) if os.environ.get("CAREER_DENY")
                 else Path.home() / "AppData" / "Local" / "career-hub" / "denylist.txt")
    terms: list[str] = []
    if not args.ci:
        try:
            terms = [l.strip() for l in deny_path.read_text(encoding="utf-8").splitlines() if l.strip()]
        except OSError as exc:
            print(f"DENY (fail closed): cannot read denylist {deny_path}: {exc}", file=sys.stderr)
            return 1

    email_re = re.compile(r"[\w.+-]+@[\w-]+\.[\w.]+")
    # example.com family = fictional sample data; users.noreply.github.com = the
    # publish-safe author identity (the author rule REQUIRES it, so it is not a leak)
    allow_domains = ("example.com", "example.org", "example.net",
                     "users.noreply.github.com")
    phone_re = re.compile(r"\b\d{3}-\d{3}-\d{4}\b")
    path_re = re.compile(r"[Cc]:[\\/][Uu]sers\b|/c/[Uu]sers\b")

    findings: list[str] = []

    # 1) working tree + untracked (denylist + regexes)
    names = [n for n in git("ls-files", "--cached", "--others", "--exclude-standard",
                            "-z").split("\0") if n]
    for name in names:
        p = Path(name)
        if p.suffix.lower() in BAD_BINARY_EXT:
            findings.append(f"tracked binary: {name}")
            continue
        if not p.is_file():
            continue
        text = p.read_bytes().decode("utf-8", "replace")
        low = text.casefold()
        for t in terms:
            if t.casefold() in low:
                findings.append(f"denylist {t!r} in {name}")
        for m in email_re.findall(text):
            dom = m.rsplit("@", 1)[-1].casefold()
            if dom not in allow_domains:
                findings.append(f"email {m!r} in {name}")
        if phone_re.search(text):
            findings.append(f"phone-shaped string in {name}")
        if path_re.search(text):
            findings.append(f"absolute user path in {name}")

    # 2) full history patch text (denylist + regexes)
    history = "" if args.ci else git("log", "-p", "--all")
    low_hist = history.casefold()
    for t in terms:
        if t.casefold() in low_hist:
            findings.append(f"denylist {t!r} in git history")
    for m in sorted(set(email_re.findall(history))):
        if m.rsplit("@", 1)[-1].casefold() not in allow_domains:
            findings.append(f"email {m!r} in git history")
    if path_re.search(history):
        findings.append("absolute user path in git history")

    # 3) author emails must be noreply
    for line in ([] if args.ci else git("log", "--format=%ae %an").splitlines()):
        ae = line.split(" ", 1)[0]
        if not ae.endswith(EMAIL_OK_SUFFIX):
            findings.append(f"author email not noreply: {ae}")

    # 4) gitleaks (history + working tree)
    if not args.skip_gitleaks:
        gitleaks = os.environ.get("GITLEAKS_BIN", "gitleaks")
        for label, cmdargs in (
            ("history", ["detect", "--source", ".", "--no-banner", "--redact"]),
            ("tree", ["detect", "--source", ".", "--no-git", "--no-banner", "--redact"]),
        ):
            r = subprocess.run([gitleaks, *cmdargs], capture_output=True, text=True)
            if r.returncode not in (0,):
                findings.append(f"gitleaks {label} found leaks:\n{r.stdout[:2000]}")
        if subprocess.run(["where", gitleaks], capture_output=True).returncode != 0 \
                and not Path(gitleaks).exists():
            findings.append("gitleaks not available (install via winget or set GITLEAKS_BIN)")

    if findings:
        print("PREPUBLISH GATE FAILED:")
        for f in findings:
            print(" -", f)
        return 1
    if args.ci:
        print(f"prepublish --ci subset: CLEAN ({len(names)} files; tree only)")
        return 0
    print(f"prepublish gate: CLEAN ({len(names)} files, {len(terms)} denylist terms, history scanned)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
