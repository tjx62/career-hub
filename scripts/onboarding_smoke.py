#!/usr/bin/env python3
"""Onboarding smoke test: run the commands docs/onboarding.md tells a newcomer to run.

Standard library only (it launches career.py with the interpreter running this script).
Everything happens in a throwaway temp dir: HOME, CAREER_VAULT, CAREER_STATE_DIR and git's
global config are all redirected there, against a copy of examples/vault. Nothing real is read
or written. Stops at the first failing step with a clear message.

Usage: python scripts/onboarding_smoke.py [--keep]

Every `python career.py ...` command shown in a fenced block of docs/onboarding.md must appear
as a `doc=` entry in STEPS below; tests/test_onboarding_smoke_docs.py enforces that.

What this cannot cover (documented, not faked):
  * OS-specific shell syntax (PowerShell `$env:...`, `Copy-Item`, venv activation scripts): the
    script sets the same environment variables and copies the same folder through Python, so it
    proves the commands work on this OS, not that the PowerShell lines are typed right.
  * The `git clone`, `python -m venv` and `pip install` steps (CI does the pip install).
  * Fetching a real posting by URL (needs the network); the offline `--file` form is used.
"""
from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent


@dataclass
class Step:
    name: str
    args: list[str]          # arguments after `python career.py` (or the git args when git=True)
    doc: str | None = None   # the exact command line as written in docs/onboarding.md
    rc: int = 0
    expect: tuple[str, ...] = ()   # substrings that must appear in stdout+stderr
    git: bool = False


# Order matters: it follows docs/onboarding.md (steps 3, 4, 4b, 5, 6, 6b, 7, 8, 6 again).
STEPS = [
    Step("compose the example cloud lane", ["compose", "cloud"],
         doc="python career.py compose cloud",
         expect=("composed Alex_Example_Cloud_Security", "pypdf round-trip: pages=1, text-layer=OK")),
    Step("add the Meridian posting",
         ["add", "--company", "Meridian Logistics", "--role", "Senior Cloud Security Engineer",
          "--comp", "$170-195K", "--lane", "security", "--url", "https://gh.example.com/meridian/sec-31"],
         doc="python career.py add --company \"Meridian Logistics\" --role \"Senior Cloud Security Engineer\" "
             "--comp '$170-195K' --lane security --url \"https://gh.example.com/meridian/sec-31\"",
         expect=("added J-025 - Meridian Logistics / Senior Cloud Security Engineer",)),
    Step("screen the posting (check-jd)",
         ["check-jd", "--file", "examples/postings/meridian-sec-31.html", "--jid", "J-025", "--write"],
         doc="python career.py check-jd --file examples/postings/meridian-sec-31.html --jid J-025 --write",
         expect=("verdict: clean",)),
    Step("move it to tailored", ["status", "J-025", "tailored"],
         doc="python career.py status J-025 tailored", expect=("J-025: matrix -> tailored",)),
    Step("record an outcome", ["outcome", "J-025", "withdrew"],
         doc="python career.py outcome J-025 withdrew",
         expect=("J-025: outcome -> withdrew (status tailored -> closed)",)),
    # Doc step 6 shows `jobs: 11 note(s)` and a not-generated mirror; exit 3 (STALE) is possible
    # only after a sync, and this runs before it.
    Step("health check", ["check"], doc="python career.py check",
         expect=("config: ok", "jobs: 11 note(s), 0 problem(s)", "vault-mirror: not generated yet")),
    Step("pipeline report (dry-run)", ["report"], doc="python career.py report",
         expect=("Last 30 days", "All time", "DRY")),
    Step("sync-vault dry-run", ["sync-vault"], doc=None),
    Step("sync-vault --write", ["sync-vault", "--write"], doc="python career.py sync-vault --write"),
    Step("check after sync", ["check"], expect=("vault-mirror: fresh",)),
    # Doc step 8. Without a git identity backup must refuse and print the one-line fix.
    Step("backup --init refuses without a git identity", ["backup", "--init"], rc=1,
         expect=("no author identity", "fix:")),
    Step("backup --init (with a local identity)", ["backup", "--init"],
         doc="python career.py backup --init"),
    Step("backup --dry-run", ["backup", "--dry-run"], doc="python career.py backup --dry-run"),
    Step("backup --no-push", ["backup", "--no-push"], doc="python career.py backup --no-push"),
    # The doc's push path: add a (here local, bare) private remote, then a plain backup.
    Step("backup (push to the remote)", ["backup"], doc="python career.py backup", expect=("push",)),
    Step("final check", ["check"], expect=("vault-mirror: fresh", "0 problem(s)")),
]


def fail(msg: str) -> "None":
    print(f"\nSMOKE TEST FAILED: {msg}", file=sys.stderr)
    sys.exit(1)


def run(cmd: list[str], env: dict[str, str], cwd: Path) -> subprocess.CompletedProcess:
    return subprocess.run(cmd, env=env, cwd=cwd, capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=300)


def main() -> int:
    keep = "--keep" in sys.argv
    tmp = Path(tempfile.mkdtemp(prefix="career-smoke-"))
    try:
        home = tmp / "home"
        vault = home / "Career"
        state = home / ".career-state"
        remote = tmp / "private-remote.git"
        home.mkdir()
        gitcfg = tmp / "gitconfig"
        # no identity until the step that sets one; useConfigOnly stops git (macOS, Windows) deriving one from the account
        gitcfg.write_text("[user]\n\tuseConfigOnly = true\n")
        shutil.copytree(REPO / "examples" / "vault", vault)   # doc: cp -r examples/vault "$HOME/Career"
        env = dict(os.environ)
        # Drop anything that could redirect git or the engine to a real repo or vault.
        for k in [k for k in env if k.startswith("GIT_")] + ["CAREER_HOME", "CAREER_WORKSPACE"]:
            env.pop(k, None)
        env.update({
            "HOME": str(home), "USERPROFILE": str(home), "LOCALAPPDATA": str(home / "AppData" / "Local"),
            "CAREER_VAULT": str(vault), "CAREER_STATE_DIR": str(state),
            "GIT_CONFIG_GLOBAL": str(gitcfg), "GIT_CONFIG_NOSYSTEM": "1",
            "GIT_TERMINAL_PROMPT": "0", "PYTHONIOENCODING": "utf-8",
        })
        env.pop("EMAIL", None)
        print(f"smoke: python {sys.version.split()[0]} on {sys.platform}; temp dir {tmp}")

        total = len(STEPS)
        for i, st in enumerate(STEPS, 1):
            if st.name.startswith("backup --init (with"):
                # What the printed fix line does: repo-local git identity (fictional, example.com).
                for g in (["init", "-q"], ["config", "user.name", "Smoke Test"],
                          ["config", "user.email", "smoke@example.com"]):
                    r = run(["git", "-C", str(vault), *g], env, REPO)
                    if r.returncode != 0:
                        fail(f"step {i}/{total}: setting the local git identity failed: git {' '.join(g)}\n{r.stdout}{r.stderr}")
            if st.name.startswith("backup (push"):
                for g in (["init", "-q", "--bare", str(remote)],):
                    r = run(["git", *g], env, REPO)
                    if r.returncode != 0:
                        fail(f"step {i}/{total}: could not make the local bare remote\n{r.stdout}{r.stderr}")
                r = run(["git", "-C", str(vault), "remote", "add", "origin", str(remote)], env, REPO)
                if r.returncode != 0:
                    fail(f"step {i}/{total}: git remote add failed\n{r.stdout}{r.stderr}")
            args = list(st.args)
            cmd = [sys.executable, str(REPO / "career.py"), *args]
            shown = "python career.py " + " ".join(shlex.quote(a) for a in st.args)
            print(f"[{i}/{total}] {st.name}: {shown}")
            r = run(cmd, env, REPO)
            out = (r.stdout or "") + (r.stderr or "")
            problems = []
            if r.returncode != st.rc:
                problems.append(f"exit code {r.returncode}, expected {st.rc}")
            problems += [f"output is missing: {e!r}" for e in st.expect if e not in out]
            if problems:
                fail(f"step {i}/{total} \"{st.name}\"\n  command: {shown}\n  " + "\n  ".join(problems)
                     + f"\n--- output ---\n{out}")
        print(f"\nsmoke: all {total} steps passed")
        return 0
    finally:
        if keep:
            print(f"smoke: kept {tmp}")
        else:
            shutil.rmtree(tmp, ignore_errors=True)


if __name__ == "__main__":
    sys.exit(main())
