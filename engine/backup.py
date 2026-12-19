"""Vault backup (P7): the Career vault is its own private git repo.

`career backup` commits everything the vault's .gitignore allows and, when a remote is
configured, pushes the current branch to it. Engine write commands call `auto_commit` so the
history follows every write batch. Rules:

- the vault must be a git repo ROOT (its own `.git`); a parent repo is never used
- fail closed without the allowlist `.gitignore` (templates/vault/.gitignore), and refuse if a
  never-back-up file (comp floor, offers, agent/ingest state) is ever tracked
- never force-push: no `--force`, no `+refspec`; a rejected push is reported, not retried
- `auto_commit` never raises and never blocks a command; it never pushes unless
  `[backup] auto_push = true` in `.career/config.toml`
- config (`.career/config.toml`): `[backup] auto_commit = true`, `auto_push = false`,
  `remote = "origin"`; no remote configured means a local-history-only backup
"""
from __future__ import annotations

import fnmatch
import os
import re
import shutil
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

TEMPLATE_GITIGNORE = Path(__file__).resolve().parent.parent / "templates" / "vault" / ".gitignore"
# Backstop on top of .gitignore: a tracked file matching one of these aborts the backup.
FORBIDDEN_GLOBS = ("career.toml", "*-state.json", ".vault-sync.json", "Private/*", "private/*",
                   "Offers/*", "offers/*", "*/jd-evidence/*", "jd-evidence/*", "ingest-log.md",
                   "ingest-state.json", "ats-board-state.json")
GIT_TIMEOUT = 120


class BackupError(Exception):
    pass


@dataclass
class Result:
    lines: list[str] = field(default_factory=list)
    committed: bool = False
    pushed: bool = False
    ok: bool = True


def _git(vault: Path, *args: str, check: bool = True) -> subprocess.CompletedProcess:
    # a stray GIT_DIR/GIT_WORK_TREE must never redirect the backup to another repo
    redirect = {"GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE", "GIT_OBJECT_DIRECTORY",
                "GIT_COMMON_DIR", "GIT_NAMESPACE", "GIT_CEILING_DIRECTORIES"}
    env = {k: v for k, v in os.environ.items() if k not in redirect}
    env["GIT_TERMINAL_PROMPT"] = "0"
    try:
        cp = subprocess.run(["git", "-C", str(vault), *args], capture_output=True, text=True,
                            encoding="utf-8", errors="replace", env=env, timeout=GIT_TIMEOUT)
    except FileNotFoundError:
        raise BackupError("git is not installed or not on PATH") from None
    except subprocess.TimeoutExpired:
        raise BackupError(f"git {args[0]} timed out") from None
    if check and cp.returncode != 0:
        raise BackupError(f"git {args[0]} failed: {(cp.stderr or cp.stdout).strip()}")
    return cp


def is_repo_root(vault: Path) -> bool:
    return (vault / ".git").exists()


def load_settings(vault: Path) -> dict:
    import tomllib
    cfg = vault / ".career" / "config.toml"
    try:
        data = tomllib.loads(cfg.read_text(encoding="utf-8")) if cfg.exists() else {}
    except (OSError, ValueError) as e:
        # fail closed: a config we cannot read must not silently turn into defaults (a wrong remote)
        raise BackupError(f"{cfg} is not readable TOML ({e.__class__.__name__}); fix it before backing up") from None
    if "filters" in data:
        raise BackupError(f"{cfg} has a [filters] table (comp floor / excludes are private); move it to the "
                          "local config in the state dir before backing up")
    from engine.paths import shared_config_problem
    prob = shared_config_problem({k: v for k, v in data.items() if k != "filters"})
    if prob:
        raise BackupError(f"{cfg}: {prob}")
    if "backup" in data and not isinstance(data["backup"], dict):
        raise BackupError("[backup] must be a single table")
    b = data.get("backup", {})
    if "remote" in b and not (isinstance(b["remote"], str) and b["remote"].strip()):
        raise BackupError("[backup] remote must be the name of a git remote (non-empty text)")
    out = {"auto_commit": b.get("auto_commit", True), "auto_push": b.get("auto_push", False),
           "remote": b.get("remote") or None}
    for k in ("auto_commit", "auto_push"):
        if not isinstance(out[k], bool):    # "false" (a quoted string) is NOT false: refuse to guess
            raise BackupError(f"[backup] {k} must be true or false (a TOML boolean), not {b.get(k)!r}")
    if out["remote"] is not None and not isinstance(out["remote"], str):
        raise BackupError("[backup] remote must be a remote name (text)")
    return out


def _refuse_workspace(vault: Path) -> None:
    """A legacy workspace (raw tracker, career.toml) is not a vault: never put it under backup."""
    if (vault / "jobs" / "tracker.md").exists():
        raise BackupError(f"{vault} looks like a legacy workspace (jobs/tracker.md), not a "
                          "migrated vault; run `career migrate` first and back up the vault")


def check_identity(vault: Path) -> str | None:
    """None when git can author a commit here (name + email from any config or env), else
    a one-line fix. Asked of git itself, so it matches what `git commit` will do."""
    # before the repo exists, ask from a neutral folder: a parent repo's local config would answer
    # for the vault now, and stop applying once the vault has its own .git
    probe = vault
    if not is_repo_root(vault):
        import tempfile
        probe = Path(tempfile.mkdtemp(prefix="career-ident-"))
    try:
        missing = any(_git(probe, "var", who, check=False).returncode != 0
                      for who in ("GIT_AUTHOR_IDENT", "GIT_COMMITTER_IDENT"))
    finally:
        if probe != vault:
            shutil.rmtree(probe, ignore_errors=True)
    if not missing:
        return None
    repo = f'git -C "{vault}" '
    init = "" if is_repo_root(vault) else f'{repo}init -q; '
    # `;` not `&&`: the line must paste into Windows PowerShell 5.1 as well as bash
    return ("git has no author identity, so no backup commit can be made; fix: "
            f'{init}{repo}config user.name "Your Name"; {repo}config user.email "you@example.com"'
            "   # repo-local, use your own name and email; then re-run the same command")


def init_repo(vault: Path, write: bool = True) -> list[str]:
    """git init inside the vault + install the allowlist .gitignore. Never adds a remote.

    Safe to re-run: an existing repo and .gitignore are kept. Without a git author identity it
    fails BEFORE touching anything (a repo with no possible first commit is a half-set-up repo)."""
    _refuse_workspace(vault)
    out = []
    problem = check_identity(vault)
    if problem and write:
        raise BackupError(problem)
    if problem:
        out.append("WARNING: " + problem)
    if is_repo_root(vault):
        out.append("already a git repo (nothing to init)")
    else:
        out.append("git init" + ("" if write else " (dry-run)"))
        if write:
            _git(vault, "init", "-q")
    gi = vault / ".gitignore"
    if gi.exists():
        out.append(".gitignore: kept as is")
    else:
        if not TEMPLATE_GITIGNORE.exists():
            raise BackupError("template .gitignore missing from the engine")
        out.append(".gitignore: install allowlist template" + ("" if write else " (dry-run)"))
        if write:
            shutil.copyfile(TEMPLATE_GITIGNORE, gi)
    out.append("remote: none added; add your PRIVATE remote yourself "
               "(git remote add origin <url>)")
    return out


PROBE_IGNORED = ("career.toml", "nested/career.toml", "Offers/o.md", "nested/Offers/o.md",
                 "Private/p.md", ".career/ingest-state.json", ".career/ats-board-state.json",
                 "jd-evidence/J-001/flags.json", "Resume/out/r.md", "Resume/out/r.pdf",
                 ".obsidian/workspace.json", ".career/migration/x/manifest.json",
                 "unlisted.json", "secrets.txt", "x.docx")
PROBE_KEPT = ("Jobs/J-001 Acme - Role.md", "Resume/resume-source.md", ".career/schema.json",
              "Reports/pipeline-all.svg")


def _was_private(path: str) -> bool:
    """History entries that are not forbidden by name today but were never meant to be pushed."""
    p = path.replace("\\", "/").lower()
    return (p.endswith("jobs/tracker.md") or p.rsplit("/", 1)[-1].startswith("career.toml")
            or bool(re.search(r"[^/@]+@(?!\d+x\b)[^/]+\.[a-z]{2,}", p.rsplit("/", 1)[-1])))


def _unfinished_op(vault: Path) -> str | None:
    for n in ("MERGE_HEAD", "CHERRY_PICK_HEAD", "REVERT_HEAD", "rebase-merge", "rebase-apply"):
        loc = _git(vault, "rev-parse", "--git-path", n, check=False).stdout.strip()
        if loc and (vault / loc).exists():   # works for worktrees / gitfile layouts too
            return n
    if _git(vault, "ls-files", "-u").stdout.strip():
        return "unmerged paths"
    return None


FORBIDDEN_DIRS = {"offers", "private", "jd-evidence", "evidence", "locks", "vaults", "out", "latex-out",
                  ".obsidian", ".trash"}
FORBIDDEN_SUFFIXES = (".pdf", ".docx")


def _forbidden(path: str) -> bool:
    """Backstop on top of .gitignore, at any nesting depth."""
    parts = Path(path).parts
    if any(p.lower() in FORBIDDEN_DIRS for p in parts[:-1]):
        return True
    if path.startswith(".career/migration/") or parts[-1].lower().endswith(FORBIDDEN_SUFFIXES):
        return True
    return any(fnmatch.fnmatch(path, g) or fnmatch.fnmatch(parts[-1], g) for g in FORBIDDEN_GLOBS)


def _preflight(vault: Path) -> None:
    if not is_repo_root(vault):
        raise BackupError("the vault is not its own git repo (no .git in it); "
                          "run `career backup --init` first")
    if not (vault / ".gitignore").exists():
        raise BackupError("the vault has no .gitignore allowlist; refusing to back up "
                          "(run `career backup --init`)")
    op = _unfinished_op(vault)
    if op:
        raise BackupError(f"unfinished git operation ({op}); resolve it first, then back up")
    # the existing .gitignore must really be the allowlist, not just any file
    for rel in PROBE_IGNORED:
        if _git(vault, "check-ignore", "-q", "--no-index", rel, check=False).returncode != 0:
            raise BackupError(f".gitignore does not ignore '{rel}'; it is not the allowlist "
                              "template (templates/vault/.gitignore); fix it before backing up")
    for rel in PROBE_KEPT:
        if _git(vault, "check-ignore", "-q", "--no-index", rel, check=False).returncode == 0:
            raise BackupError(f".gitignore would ignore '{rel}'; it is not the allowlist template")
    # what is tracked now AND everything already in history (it would be pushed)
    seen = _git(vault, "ls-files", "-z").stdout.split("\0")
    hist = _git(vault, "log", "--format=", "--name-only", "-z", "HEAD", check=False)
    if hist.returncode == 0:
        seen += hist.stdout.split("\0")
    elif _git(vault, "rev-parse", "--verify", "-q", "HEAD", check=False).returncode == 0:
        # there IS history but it could not be listed: never treat that as "nothing to check"
        raise BackupError(f"git could not list the history ({(hist.stderr or '').strip()[:120]}); refusing to back up")
    # a floor / private key removed from the shared config LATER is still in the pushed history
    old = _git(vault, "log", "-p", "--format=", "HEAD", "--", ".career/config.toml", check=False)
    if old.returncode == 0 and re.search(r"(?mi)^[+-](?!\s*#).*(\[filters|filters\s*[.=]|comp_?floor|ingest_email|\bfloor\s*=|exclude)", old.stdout):
        raise BackupError(".career/config.toml held private keys (a [filters] table, floor or email) earlier in "
                          "this repo's history, and history is pushed; start a fresh repo or rewrite history")
    for f in sorted({f.strip("\n") for f in seen if f.strip("\n")}):
        if _forbidden(f) or _was_private(f):
            raise BackupError(f"'{f}' is in this repo's tracked files or history but must never "
                              "be backed up; removing it from the index is not enough, because "
                              "history is pushed. Rewrite history or start a fresh repo")


def _remote(vault: Path, settings: dict) -> str | None:
    remotes = _git(vault, "remote").stdout.split()
    want = settings["remote"]
    if want:
        if want not in remotes:
            # an explicitly named remote that does not exist must not turn into "no push, all fine"
            raise BackupError(f"[backup] remote = {want!r} is not a remote of this repo "
                              f"(have: {', '.join(remotes) or 'none'}); fix .career/config.toml")
        return want
    return "origin" if "origin" in remotes else (remotes[0] if len(remotes) == 1 else None)


def _commit(vault: Path, message: str, write: bool, res: Result) -> None:
    if not write:
        # every candidate path (not the folder git collapses them into), with the same privacy check
        out = _git(vault, "status", "--porcelain", "-z", "--untracked-files=all").stdout
        paths, entries = [], iter(out.split("\0"))
        for e in entries:
            if len(e) > 3:
                paths.append(e[3:])
                if e[0] in "RC":
                    next(entries, None)      # rename/copy: the next record is the old name
        bad = [p for p in paths if _forbidden(p)]
        if bad:
            raise BackupError(f"'{bad[0]}' is changed in the vault but must never be backed up")
        res.lines.append(f"{len(paths)} changed file(s) would be committed (dry-run)")
        res.lines += [f"  {p}" for p in paths]
        return
    _git(vault, "add", "-A")
    staged = _git(vault, "diff", "--cached", "--name-only", "-z").stdout.split("\0")
    for f in filter(None, staged):   # re-check what is about to enter history
        if _forbidden(f):
            _git(vault, "reset", "-q")
            raise BackupError(f"'{f}' was staged but must never be backed up")
    if not any(staged):
        res.lines.append("nothing to commit (vault matches the last backup)")
        return
    _git(vault, "commit", "-q", "-m", message)
    res.committed = True
    res.lines.append(f"committed {len([s for s in staged if s])} file(s): {message}")


def _push(vault: Path, settings: dict, write: bool, res: Result) -> None:
    remote = _remote(vault, settings)
    if remote is None:
        res.lines.append("push: skipped (no remote configured; history is local only)")
        return
    if not write:
        res.lines.append(f"push: would push the current branch to '{remote}' (dry-run)")
        return
    # plain push of HEAD: git itself rejects a non-fast-forward; we never force
    cp = _git(vault, "push", "-u", remote, "HEAD", check=False)
    if cp.returncode == 0:
        res.pushed = True
        res.lines.append(f"pushed to '{remote}'")
    else:
        res.ok = False
        res.lines.append(f"push to '{remote}' FAILED (not forced): {(cp.stderr or cp.stdout).strip()}")
        res.lines.append("if the remote has newer commits (e.g. from the phone), pull them "
                         "first (git pull, or Obsidian Git: Pull), then run backup again")


def run_backup(vault: Path, write: bool = True, push: bool = True,
               message: str = "career: backup") -> Result:
    res = Result()
    _refuse_workspace(vault)
    _preflight(vault)
    settings = load_settings(vault)      # a broken [backup] config stops us BEFORE anything is committed
    if write:
        problem = check_identity(vault)  # before `git add`: never leave staged files behind a failed commit
        if problem:
            raise BackupError(problem)
    _commit(vault, message, write, res)
    if push:
        _push(vault, settings, write, res)
    return res


def auto_commit(vault: Path | None, message: str) -> None:
    """Commit after an engine write batch. Silent no-op unless the vault is a repo; never raises."""
    try:
        if vault is None or not is_repo_root(Path(vault)):
            return
        vault = Path(vault)
        s = load_settings(vault)
        if not s["auto_commit"]:
            return
        res = run_backup(vault, write=True, push=s["auto_push"], message=message)
        for line in res.lines:
            if res.committed or not res.ok:
                print(f"backup: {line}")
    except BackupError as e:
        print(f"backup: skipped ({e})")
    except Exception as e:  # a backup problem must never fail the command that already wrote
        print(f"backup: skipped ({type(e).__name__}: {e})")
