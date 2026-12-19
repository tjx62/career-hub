#!/usr/bin/env python3
"""career.py — the career-hub CLI (plan D9).

Commands: init · compose · verify · add · status · check · sync-vault · migrate.
`add` and `status` auto-run the vault sync when `vault_dir` is set (--no-sync to skip).
Workspace resolution: --workspace PATH, else $CAREER_HOME, else walk upward from CWD
for a directory containing career.toml. Vault dir: career.toml `vault_dir`, else --vault.
"""
from __future__ import annotations

import argparse
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from engine import migrate as migrate_mod  # noqa: E402
from engine import tracker as tracker_mod  # noqa: E402
from engine import tracker_ops  # noqa: E402
from engine import vault_sync as vs  # noqa: E402
from engine.settings import parse_settings  # noqa: E402

REPO = Path(__file__).resolve().parent
TEMPLATES = REPO / "templates"
EXAMPLE = REPO / "examples" / "workspace"


def find_workspace(arg: str | None) -> Path:
    if arg:
        return Path(arg)
    import os
    env = os.environ.get("CAREER_HOME")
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


def resolve_vault(args, cfg: dict, required: bool = True) -> Path | None:
    v = getattr(args, "vault", None) or cfg.get("vault_dir")
    if not v:
        if required:
            raise SystemExit("vault dir unknown: pass --vault or set vault_dir in career.toml")
        return None
    p = Path(v)
    if not p.exists():
        if required:
            raise SystemExit(f"vault dir does not exist: {p}")
        return None
    return p


def maybe_sync(ws: Path, vault: Path | None) -> None:
    if vault is None:
        return
    ctx = vs.load_context(ws, vault)
    log = []
    vs.sync(ctx, write=True, log=log)
    vs.sync_companies(ctx, write=True, log=log)
    for line in log:
        print(f"sync: {line}")


def cmd_init(args) -> int:
    import shutil
    ws = Path(args.workspace)
    if ws.exists() and any(ws.iterdir()) and not args.force:
        raise SystemExit(f"{ws} already exists and is not empty (use --force to overwrite)")
    src = TEMPLATES / "workspace" if args.blank else EXAMPLE
    if not src.exists():
        raise SystemExit(f"source templates missing: {src}")
    ws.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src, ws, dirs_exist_ok=True)
    mode = "blank templates" if args.blank else "the example persona (fictional)"
    print(f"scaffolded workspace at {ws} (from {mode}; vault_dir is commented out - "
          "set it to enable vault sync)")
    return 0


def cmd_compose(args) -> int:
    ws = find_workspace(args.workspace)
    cfg = load_config(ws)
    max_pages = int(cfg.get("engine", {}).get("max_pages", 2))
    from engine import compose as compose_mod  # lazy: keeps --help dependency-free
    res = compose_mod.run_compose(ws, args.name, outdir=args.outdir, max_pages=max_pages,
                                  template=args.template)
    return 0 if res["ok"] else 1


def cmd_render_latex(args) -> int:
    from engine import latex_render
    ws = find_workspace(args.workspace)
    search = [ws / "resume" / "latex-templates",
              Path(__file__).resolve().parent / "templates" / "workspace" / "resume" / "latex-templates"]
    tpl = latex_render.resolve_template([d for d in search if d.exists()] or search, args.template)
    out = Path(args.out) if args.out else (ws / "resume" / "latex-out")
    res = latex_render.render_md(Path(args.md), tpl, out)
    if res["ok"] is None:
        print(f"built {res['tex']} (.tex only — no LaTeX engine found)")
    elif res["ok"]:
        print(f"built {res['pdf']}")
    else:
        print(f"latex render FAILED for {res['tex']}"); return 1
    return 0


def cmd_verify(args) -> int:
    ws = find_workspace(args.workspace)
    cfg = load_config(ws)
    max_pages = int(cfg.get("engine", {}).get("max_pages", 2))
    golden = Path(args.golden)
    pdf = Path(args.pdf) if args.pdf else None
    from engine import compose as compose_mod
    ok = compose_mod.verify(ws, args.name, golden, pdf, max_pages=max_pages)
    return 0 if ok else 1


def cmd_add(args) -> int:
    ws = find_workspace(args.workspace)
    cfg = load_config(ws)
    vault = resolve_vault(args, cfg, required=False)
    settings = parse_settings(vault / "Career Settings.md") if vault else None
    floor = cfg.get("filters", {}).get("comp_floor")
    new_id, warnings = tracker_ops.add_row(
        ws, company=args.company, role=args.role, comp=args.comp, lane=args.lane,
        url=args.url, status=args.status, notes=args.notes or "", next_action=args.next,
        settings=settings,
        comp_floor_k=(float(floor) if floor is not None else None),
        force=args.force)
    print(f"added {new_id} - {args.company} / {args.role}")
    for w in warnings:
        print(f"warning: {w}")
    if vault and not args.no_sync:
        maybe_sync(ws, vault)
    else:
        print("sync skipped (no vault_dir set" + (" or --no-sync" if args.no_sync and vault else "") + ")")
    return 0


def cmd_status(args) -> int:
    ws = find_workspace(args.workspace)
    cfg = load_config(ws)
    vault = resolve_vault(args, cfg, required=False)
    old, new = tracker_ops.set_status(ws, args.jid, args.state)
    print(f"{args.jid}: {old} -> {new}")
    if vault and not args.no_sync:
        maybe_sync(ws, vault)
    return 0


def cmd_check(args) -> int:
    ws = find_workspace(args.workspace)
    cfg = load_config(ws)
    print(f"workspace: {ws}")
    print("config: ok" if (ws / "career.toml").exists() else "config: (no career.toml)")
    rep = tracker_mod.parse_tracker(ws / "jobs" / "tracker.md")
    print(rep.summary())
    vault = resolve_vault(args, cfg, required=False)
    if vault is None:
        # no vault configured is fine for tracker+compose work (fresh users have none)
        print("vault: (not configured - set vault_dir in career.toml for hub sync)")
        return 0
    print(f"vault: {vault}")
    s = parse_settings(vault / "Career Settings.md")
    print(f"settings: ok (dream={len(s.dream_companies)}, never={len(s.never_work_for)}, "
          f"overrides={len(s.tier_overrides)})")
    import hashlib
    th = hashlib.sha256((ws / "jobs" / "tracker.md").read_bytes()).hexdigest()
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
    log = []
    skipped_notes = vs.sync(ctx, write=args.write, log=log)
    skipped_blocks = vs.sync_companies(ctx, write=args.write, log=log)
    for line in log:
        print(line)
    print(f"{'written' if args.write else 'dry-run'}: "
          f"{skipped_notes + skipped_blocks} hand-edit/conflict skip(s)")
    return 0


def cmd_check_jd(args) -> int:
    """check-jd: hygiene-check a job posting (canary + injection firewall). dry-run default."""
    from engine import posting_hygiene as ph

    ws = find_workspace(args.workspace)
    try:
        if args.file:
            f = Path(args.file)
            if not f.exists():
                raise SystemExit(f"file not found: {f}")
            data = f.read_bytes()
            sha = __import__("hashlib").sha256(data).hexdigest()
            if f.suffix.lower() == ".pdf":
                rep = ph.scan_pdf(f, source=str(f.name))
            else:
                rep = ph.scan_html(data.decode("utf-8", "replace"),
                                   board=getattr(args, "board", None), source=str(f.name))
        else:
            if not args.url:
                raise SystemExit("check-jd needs a URL or --file")
            kind, url, data = ph.fetch_posting(args.url)
            sha = __import__("hashlib").sha256(data).hexdigest()
            rep = ph.scan_html(data.decode("utf-8", "replace"), board=kind, source=url)
    except ph.Unverified as exc:
        print(f"UNVERIFIED: {exc}", file=sys.stderr)
        return 1

    if args.json:
        import json
        print(json.dumps({
            "source": rep.source, "kind": rep.kind, "sha256": rep.sha256[:12],
            "verdict": rep.verdict, "scope": rep.scope_note,
            "ai_policy": rep.ai_policy,
            "findings": [f.__dict__ | {"directives": list(f.directives), "phrases": list(f.phrases)}
                         for f in rep.findings]}, indent=2))
    else:
        print(f"source: {rep.source} ({rep.kind}) sha256:{rep.sha256[:12]}")
        print(f"scope: {rep.scope_note or 'employer content block'}")
        print(f"verdict: {rep.verdict}")
        for f in rep.findings:
            print(f"  [{f.severity.upper():6}] {f.fid} {f.technique} @ {f.locator}: {f.detail}"
                  + (f" | directives: {','.join(f.directives)}" if f.directives else "")
                  + (f" | phrases: {'; '.join(f.phrases)}" if f.phrases else ""))
            print(f"           text: {f.text[:140]}")
        for pol in rep.ai_policy:
            print(f"  [  POLICY] {pol}")
        print("policy: flagged verdicts trigger the Truthful-AI rule (hand-write that application)")

    if args.write:
        ev = ws / "jobs" / "jd-evidence" / (args.jid or rep.sha256[:12])
        (ev / ".").mkdir(parents=True, exist_ok=True)
        (ev / "raw.html" if args.file and not str(f).lower().endswith(".pdf") else ev / "raw.html"
         ).write_bytes(Path(args.file).read_bytes() if args.file else (args.url and data) or b"")
        (ev / "visible.txt").write_text(rep.visible_text + "\n", encoding="utf-8", newline="\n")
        (ev / "hidden.txt").write_text(rep.hidden_text + "\n", encoding="utf-8", newline="\n")
        import json
        (ev / "flags.json").write_text(json.dumps({
            "source": rep.source, "kind": rep.kind, "sha256": rep.sha256,
            "captured": rep.fetched_at, "verdict": rep.verdict, "scope": rep.scope_note,
            "ai_policy": rep.ai_policy,
            "findings": [f.__dict__ | {"directives": list(f.directives), "phrases": list(f.phrases)}
                         for f in rep.findings]}, indent=2) + "\n", encoding="utf-8", newline="\n")
        (ev / "flags.md").write_text(ph.render_flags_md(rep, args.jid), encoding="utf-8", newline="\n")
        cp = ws / "jobs" / "canary-phrases.txt"
        phrases = sorted({q for f in rep.findings for q in f.phrases})
        with cp.open("a", encoding="utf-8", newline="\n") as fh:
            for q in phrases:
                fh.write(f"# {args.jid or rep.sha256[:12]} sha256:{rep.sha256[:12]}\n{q}\n")
        print(f"evidence: {ev}")

    return {"clean": 0, "flagged": 4}.get(rep.verdict, 1)


def default_state_dir() -> Path:
    import os
    env = os.environ.get("CAREER_STATE_DIR")
    if env:
        return Path(env)
    if os.environ.get("LOCALAPPDATA"):
        return Path(os.environ["LOCALAPPDATA"]) / "career-hub"
    return Path.home() / ".local" / "share" / "career-hub"


def cmd_migrate(args) -> int:
    try:
        if args.undo:
            if not args.to:
                raise SystemExit("--undo needs --to <vault>")
            for line in migrate_mod.undo(args.to, args.undo):
                print(line)
            return 0
        if not (args.src and args.to):
            raise SystemExit("migrate needs --from <workspace> and --to <vault> (or --to <vault> --undo <timestamp>)")
        sd = Path(args.state_dir) if args.state_dir else default_state_dir()
        plan = migrate_mod.make_plan(args.src, args.to, sd)
        print(migrate_mod.format_plan(plan, args.write))
        if not args.write:
            return 0
        if plan.tracker_errors:
            print("refusing to write: fix the tracker errors above first", file=sys.stderr)
            return 2
        stamp = migrate_mod.apply_plan(plan)
        print(f"\nmigration {stamp}: written (undo with --undo {stamp})" if stamp else "\nnothing to do (already migrated)")
        return 0
    except migrate_mod.MigrateError as e:
        print(f"migrate: {e}", file=sys.stderr)
        return 2


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="career.py", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("init", help="scaffold a new workspace (example persona by default; --blank for empty templates)")
    p.add_argument("workspace")
    p.add_argument("--blank", action="store_true", help="scaffold blank templates instead")
    p.add_argument("--force", action="store_true")
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("compose", help="cherry-pick compose: tailored pick list -> markdown + docx/pdf + pypdf gate")
    p.add_argument("name", help="lane/job name: tailored/_<name>.md then <name>.md")
    p.add_argument("--workspace")
    p.add_argument("--outdir", help="override output dir (default <WS>/out)")
    p.add_argument("--template", help="LaTeX template id under resume/latex-templates — additionally renders a styled .tex/.pdf (pypdf-gated)")
    p.set_defaults(func=cmd_compose)

    p = sub.add_parser("render-latex", help="render any markdown resume through a LaTeX template (.tex + PDF)")
    p.add_argument("--md", required=True, help="path to a composed resume markdown file")
    p.add_argument("--template", required=True, help="template id under resume/latex-templates")
    p.add_argument("--out", help="output dir (default <WS>/resume/latex-out)")
    p.add_argument("--workspace")
    p.set_defaults(func=cmd_render_latex)

    p = sub.add_parser("verify", help="byte-identical regression gate vs a golden md (composes into a temp dir)")
    p.add_argument("name")
    p.add_argument("--golden", required=True)
    p.add_argument("--pdf", help="approved PDF whose extracted text must match")
    p.add_argument("--workspace")
    p.set_defaults(func=cmd_verify)

    p = sub.add_parser("add", help="append a posting (allocates J-###, enforces dedupe, warns on floor/exclusions)")
    p.add_argument("--company", required=True)
    p.add_argument("--role", required=True)
    p.add_argument("--comp", required=True, help='as posted, e.g. "$160-210K"')
    p.add_argument("--lane", required=True)
    p.add_argument("--url", required=True, help="canonical EMPLOYER ATS URL")
    p.add_argument("--status", default="matrix")
    p.add_argument("--next", help="override the default next action")
    p.add_argument("--notes", default="")
    p.add_argument("--force", action="store_true", help="override a never_work_for block")
    p.add_argument("--workspace")
    p.add_argument("--vault")
    p.add_argument("--no-sync", action="store_true")
    p.set_defaults(func=cmd_add)

    p = sub.add_parser("status", help="move a posting through the pipeline")
    p.add_argument("jid")
    p.add_argument("state", choices=sorted(tracker_mod.STATUS_ENUM))
    p.add_argument("--workspace")
    p.add_argument("--vault")
    p.add_argument("--no-sync", action="store_true")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("check-jd", help="canary & injection firewall: hygiene-check a posting (dry-run default)")
    p.add_argument("url", nargs="?", help="posting URL (https, ATS allowlist)")
    p.add_argument("--file", help="local posting HTML/PDF (offline path)")
    p.add_argument("--jid", help="tracker id for the evidence folder name")
    p.add_argument("--board", help="force board kind: greenhouse|ashby|lever")
    p.add_argument("--json", action="store_true")
    p.add_argument("--write", action="store_true", help="save raw + flags evidence into jobs/jd-evidence/")
    p.add_argument("--workspace")
    p.set_defaults(func=cmd_check_jd)

    p = sub.add_parser("check", help="validate tracker + settings + vault mirror staleness (read-only)")
    p.add_argument("--workspace")
    p.add_argument("--vault")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("sync-vault", help="render generated vault notes + Companies managed blocks (dry-run by default)")
    p.add_argument("--workspace")
    p.add_argument("--vault")
    p.add_argument("--write", action="store_true", help="apply changes (default: dry-run)")
    p.set_defaults(func=cmd_sync_vault)

    p = sub.add_parser("migrate", help="legacy workspace -> job-note vault (dry-run by default; --write applies; --undo <ts> reverses)")
    p.add_argument("--from", dest="src", help="legacy workspace folder (read only)")
    p.add_argument("--to", help="target vault (Career) folder")
    p.add_argument("--state-dir", help="local-only state dir (default: $CAREER_STATE_DIR, else the per-user data dir)")
    p.add_argument("--write", action="store_true", help="apply the plan (default: dry-run)")
    p.add_argument("--undo", metavar="TIMESTAMP", help="reverse the run with this timestamp (needs --to)")
    p.set_defaults(func=cmd_migrate)

    args = ap.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    sys.exit(main())
