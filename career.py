#!/usr/bin/env python3
"""career.py — the career-hub CLI (plan D9).

Phase 1 commands: check, sync-vault. (compose/verify/init/add/status arrive in Phase 2.)

Workspace resolution: --workspace PATH, else $CAREER_HOME, else walk upward from CWD
for a directory containing career.toml. Vault dir: career.toml `vault_dir`, else --vault.
"""
from __future__ import annotations

import argparse
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from engine import tracker as tracker_mod  # noqa: E402
from engine import vault_sync as vs  # noqa: E402
from engine.settings import parse_settings  # noqa: E402


def find_workspace(arg: str | None) -> Path:
    if arg:
        p = Path(arg)
        return p if (p / "career.toml").exists() else p
    env = __import__("os").environ.get("CAREER_HOME")
    if env:
        return Path(env)
    for base in [Path.cwd(), *Path.cwd().parents]:
        if (base / "career.toml").exists():
            return base
    raise SystemExit("no workspace found (pass --workspace or set CAREER_HOME, "
                     "or run inside a directory that contains career.toml)")


def load_config(ws: Path) -> dict:
    f = ws / "career.toml"
    if not f.exists():
        return {}
    return tomllib.loads(f.read_text(encoding="utf-8"))


def resolve_vault(args, cfg: dict) -> Path:
    v = getattr(args, "vault", None) or cfg.get("vault_dir")
    if not v:
        raise SystemExit("vault dir unknown: pass --vault or set vault_dir in career.toml")
    p = Path(v)
    if not p.exists():
        raise SystemExit(f"vault dir does not exist: {p}")
    return p


def cmd_check(args) -> int:
    ws = find_workspace(args.workspace)
    cfg = load_config(ws)
    print(f"workspace: {ws}")
    rep = tracker_mod.parse_tracker(ws / "jobs" / "tracker.md")
    print(rep.summary())
    vault = resolve_vault(args, cfg)
    print(f"vault: {vault}")
    s = parse_settings(vault / "Career Settings.md")
    print(f"settings: ok (dream={len(s.dream_companies)}, never={len(s.never_work_for)}, "
          f"overrides={len(s.tier_overrides)})")
    th = __import__("hashlib").sha256((ws / "jobs" / "tracker.md").read_bytes()).hexdigest()
    state = "fresh" if not vs.staleness(vault, th) else "STALE (run sync-vault)"
    print(f"vault-mirror: {state}")
    for stray in sorted(vault.glob("*.md")):
        if vs.is_conflict_copy(stray):
            print(f"conflict-copy suspicious: {stray.name}")
    return 0 if "STALE" not in state else 3


def cmd_sync_vault(args) -> int:
    ws = find_workspace(args.workspace)
    cfg = load_config(ws)
    vault = resolve_vault(args, cfg)
    ctx = vs.load_context(ws, vault)
    log: list[str] = []
    skipped_notes = vs.sync(ctx, write=args.write, log=log)
    skipped_blocks = vs.sync_companies(ctx, write=args.write, log=log)
    for line in log:
        print(line)
    print(f"{'written' if args.write else 'dry-run'}: "
          f"{skipped_notes + skipped_blocks} hand-edit/conflict skip(s)")
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="career.py", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p_check = sub.add_parser("check", help="validate tracker + settings + vault mirror staleness (read-only)")
    p_check.add_argument("--workspace")
    p_check.add_argument("--vault")
    p_check.set_defaults(func=cmd_check)

    p_sync = sub.add_parser("sync-vault", help="render generated vault notes + Companies managed blocks (dry-run by default)")
    p_sync.add_argument("--workspace")
    p_sync.add_argument("--vault")
    p_sync.add_argument("--write", action="store_true", help="apply changes (default: dry-run)")
    p_sync.set_defaults(func=cmd_sync_vault)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
