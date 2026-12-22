#!/usr/bin/env python3
"""career.py — the career-hub CLI (plan D9).

Commands: init · compose · verify · add · backfill-flags · check-live · status · outcome · check · rename-unsafe · sync-vault · report · migrate · backup.
`add`, `status` and `outcome` (and the read-only `next-id`) read/write one note per job under <vault>/Jobs/ (vault required).
`--no-sync` is accepted on them for compatibility and does nothing (no mirror to refresh).
Home resolution (engine/paths.py): --home PATH, else $CAREER_VAULT, else walk upward from CWD
for a vault (.career/ folder) or a legacy workspace (career.toml). --workspace and
$CAREER_HOME still work but are deprecated: use --home. Machine-local state lives in the state dir
($CAREER_STATE_DIR, else %LOCALAPPDATA%/career-hub). Legacy workspace: vault dir from
career.toml `vault_dir`, else --vault.
"""
from __future__ import annotations

import argparse
import contextlib
import os
import re
import hashlib
import json
import sys
import tomllib
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))

from engine import backup as backup_mod  # noqa: E402
from engine import jdflag  # noqa: E402
from engine import jobnote as jobnote_mod  # noqa: E402
from engine import migrate as migrate_mod  # noqa: E402
from engine import paths  # noqa: E402
from engine import rename_unsafe as rename_mod  # noqa: E402
from engine import report  # noqa: E402
from engine import schema as schema_mod  # noqa: E402
from engine import tracker as tracker_mod  # noqa: E402
from engine import tracker_ops  # noqa: E402
from engine import vault_sync as vs  # noqa: E402
from engine.settings import SettingsError, parse_settings  # noqa: E402

REPO = Path(__file__).resolve().parent
TEMPLATES = REPO / "templates"
EXAMPLE = REPO / "examples" / "workspace"


def find_workspace(arg: str | None) -> Path:
    """Deprecated alias kept for old callers: returns the home's root path."""
    return paths.find_home(arg).root


def get_home(args) -> paths.Home:
    return paths.find_home(getattr(args, "workspace", None), getattr(args, "home", None))


def load_config(home) -> dict:
    return paths.as_home(home).load_config()


def resolve_vault(args, cfg: dict, required: bool = True, home=None) -> Path | None:
    given = getattr(args, "vault", None)
    if given and home is not None and home.vault_dir is not None and \
            Path(given).resolve() != home.vault_dir.resolve():
        raise SystemExit(f"--vault {given} and --home {home.root} are different vaults; pass only one")
    v = (given or (home.vault_dir if home else None) or cfg.get("vault_dir"))
    if not v:
        if required:
            raise SystemExit("vault dir unknown: pass --vault or set vault_dir in career.toml")
        return None
    p = Path(v)
    if not p.exists():
        if required:
            raise SystemExit(f"vault dir does not exist: {p}")
        return None
    repo = REPO.resolve()
    rp = p.resolve()
    if rp == repo or repo in rp.parents:
        raise SystemExit(f"{p} is inside the engine checkout (a public repo); copy the vault elsewhere "
                         "before running commands that write to it")
    return p


def merge_legacy_state(home) -> None:
    """Fold old raw-path vault state dirs into the canonical one (write commands only; idempotent)."""
    for line in paths.as_home(home).merge_legacy_state():
        print(line, file=sys.stderr)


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


_JID_IN_NAME = re.compile(r"(?<![A-Za-z0-9])J-(\d{3,})(?!\d)")


def _flagged_refusal(args, ws, cfg, compose_mod) -> str | None:
    """Truthful-AI rule, enforced: a job note whose jd_flag is `flagged` is hand-written, so compose
    refuses to build for it (unless --allow-flagged). The J-id comes from --jid, else from the pick
    list's name or its `output:` stem. A lane build (no J-id) is never refused."""
    if getattr(args, "allow_flagged", False):
        return None
    jid = getattr(args, "jid", None)
    if jid is None:
        texts = [args.name]
        try:
            pick = compose_mod.parse_pick(compose_mod.resolve_lane(ws, args.name).read_text(encoding="utf-8"))
            texts.append(pick.get("output", ""))
        except (SystemExit, OSError):
            pass
        for t in texts:
            m = _JID_IN_NAME.search(t or "")
            if m:
                jid = f"J-{m.group(1)}"
                break
    if jid is None:
        return None
    vault = resolve_vault(args, cfg, required=False, home=ws)
    if vault is None or jdflag.note_flag(vault, jid) != "flagged":
        return None
    return (f"compose: refusing to build for {jid}: its note says jd_flag: flagged (the posting hid or "
            "demanded AI tell-phrases). Truthful-AI rule: hand-write this application; do not build it by "
            "machine. If you have reviewed the flag and want a build anyway, pass --allow-flagged.")


def cmd_compose(args) -> int:
    ws = get_home(args)
    cfg = load_config(ws)
    max_pages = int(cfg.get("engine", {}).get("max_pages", 2))
    from engine import compose as compose_mod  # lazy: keeps --help dependency-free
    refusal = _flagged_refusal(args, ws, cfg, compose_mod)
    if refusal:
        print(refusal, file=sys.stderr)
        return 4
    res = compose_mod.run_compose(ws, args.name, outdir=args.outdir, max_pages=max_pages,
                                  template=args.template)
    return 0 if res["ok"] else 1


def cmd_render_latex(args) -> int:
    from engine import latex_render
    ws = get_home(args)
    search = [ws.resume_dir / "latex-templates",
              Path(__file__).resolve().parent / "templates" / "workspace" / "resume" / "latex-templates"]
    tpl = latex_render.resolve_template([d for d in search if d.exists()] or search, args.template)
    out = Path(args.out) if args.out else (ws.resume_dir / "latex-out")
    res = latex_render.render_md(Path(args.md), tpl, out)
    if res["ok"] is None:
        print(f"built {res['tex']} (.tex only — no LaTeX engine found)")
    elif res["ok"]:
        print(f"built {res['pdf']}")
    else:
        print(f"latex render FAILED for {res['tex']}"); return 1
    return 0


def cmd_verify(args) -> int:
    ws = get_home(args)
    cfg = load_config(ws)
    max_pages = int(cfg.get("engine", {}).get("max_pages", 2))
    golden = Path(args.golden)
    pdf = Path(args.pdf) if args.pdf else None
    from engine import compose as compose_mod
    ok = compose_mod.verify(ws, args.name, golden, pdf, max_pages=max_pages)
    return 0 if ok else 1


def _locks_dir(home, vault: Path) -> Path:
    import hashlib
    key = hashlib.sha256(str(vault.resolve()).encode()).hexdigest()[:12]
    # keyed by the DESTINATION vault under the one machine state dir, so the same vault reached
    # through --home or through a legacy --workspace --vault shares its id claims
    root = home.state_dir if home.is_vault else paths.default_state_dir()
    rr, rv = Path(root).resolve(), vault.resolve()
    if rr == rv or rv in rr.parents:
        raise SystemExit(f"the state dir {root} is inside the vault {vault}; set CAREER_STATE_DIR outside it")
    return root / "locks" / key   # machine state: stays out of the vault


def cmd_add(args) -> int:
    home = get_home(args)
    merge_legacy_state(home)
    cfg = load_config(home)
    vault = resolve_vault(args, cfg, home=home)
    settings = parse_settings(vault / "Career Settings.md")
    floor = cfg.get("filters", {}).get("comp_floor")
    if floor is not None and (isinstance(floor, bool) or not isinstance(floor, (int, float))):
        print("error: [filters] comp_floor in your career.toml must be a number of $K (e.g. 150)", file=sys.stderr)
        return 2
    legacy_max = 0
    if not home.is_vault and home.tracker_file.is_file():
        legacy_max = max((schema_mod.id_number(r.id) or 0 for r in tracker_mod.parse_tracker(home.tracker_file).rows),
                         default=0)
    if not home.is_vault and home.tracker_file.is_file():
        trep = tracker_mod.parse_tracker(home.tracker_file)
        if trep.errors or any(c == "W-OVERFLOW" for _, c, _ in trep.findings):
            print("error: the legacy tracker has errors (run `career check`); refusing to add until it is "
                  "fixed or migrated", file=sys.stderr)
            return 1
    if legacy_max and tracker_ops.counter_floor(vault) < legacy_max:
        # the legacy tracker still holds the real ids (J-001...): a first job note would collide
        print(f"error: {home.tracker_file} is a legacy tracker that has not been migrated into "
              f"{vault}; run `career migrate --from <workspace> --to <vault> --write` first "
              "(or point --home at the vault)", file=sys.stderr)
        return 1
    scan: dict = {}

    def scanned_flag(jid):     # a check-jd verdict saved before the note existed, for this posting only
        verdict, scan["rejected"] = jdflag.judge(home.evidence_dir, jid, args.url)
        scan["flag"] = jdflag.merge(jdflag.UNVERIFIED, verdict)
        return scan["flag"]

    try:
        new_id, warnings = tracker_ops.add_job(
            vault, _locks_dir(home, vault), company=args.company, role=args.role, comp=args.comp,
            lane=args.lane, url=args.url, status=args.status, notes=args.notes or "",
            next_action=args.next, settings=settings,
            comp_floor_k=(float(floor) if floor is not None else None), force=args.force,
            jd_flag_for=scanned_flag,
            source=args.source, seen_at=args.seen_at)
    except tracker_ops.Folded as f:
        if f.added:
            print(f"folded into {f.jid}: recorded sighting {f.url}")
            backup_mod.auto_commit(vault, f"career: sighting on {f.jid}")
        else:
            print(f"folded into {f.jid}: sighting already recorded")
        return 0
    except tracker_ops.OpsError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(f"added {new_id} - {args.company} / {args.role}")
    print(f"jd_flag: {scan['flag']}")
    if scan["flag"] == "flagged":
        print(f"warning: {new_id} was FLAGGED by an earlier check-jd scan: hand-write this application "
              "(Truthful-AI rule)")
    else:
        for r in scan["rejected"]:
            print(f"warning: jd_flag not taken from a saved scan: {jdflag.why_not(r)}. Scan this posting: "
                  f"python career.py check-jd <posting URL> --jid {new_id} --write")
    for w in warnings:
        print(f"warning: {w}")
    backup_mod.auto_commit(vault, f"career: add {new_id}")
    return 0


def cmd_status(args) -> int:
    home = get_home(args)
    merge_legacy_state(home)
    vault = resolve_vault(args, load_config(home), home=home)
    try:
        old, new = tracker_ops.set_status(vault, args.jid, args.state)
    except tracker_ops.OpsError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print(f"{args.jid}: {old} -> {new}")
    backup_mod.auto_commit(vault, f"career: {args.jid} status {new}")
    return 0


def cmd_outcome(args) -> int:
    home = get_home(args)
    merge_legacy_state(home)
    vault = resolve_vault(args, load_config(home), home=home)
    if args.clear == (args.value is not None):
        print("error: give an outcome value, or --clear (not both)", file=sys.stderr)
        return 2
    try:
        old, new = tracker_ops.set_outcome(vault, args.jid, None if args.clear else args.value)
    except tracker_ops.OpsError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    shown = "(cleared)" if args.clear else args.value
    print(f"{args.jid}: outcome -> {shown}" + (f" (status {old} -> {new})" if old != new else ""))
    backup_mod.auto_commit(vault, f"career: {args.jid} outcome {shown}")
    return 0


def cmd_next_id(args) -> int:
    """Print the id the next `add` will try (read-only; same rule as the allocator)."""
    home = get_home(args)
    vault = resolve_vault(args, load_config(home), home=home)
    try:
        print(tracker_ops.next_id(vault, _locks_dir(home, vault)))
    except tracker_ops.OpsError as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    return 0


GUIDE_NOTES = ("Apply Workflow.md", "Find Jobs.md", "Career Reference.md", "Career Hub.md", "Career Settings.md")
RETIRED_TERMS = ("tracker.md", "--workspace", "Job Pipeline")


def retired_terms_in_guides(vault: Path) -> list[tuple[str, list[str]]]:
    """Guide notes (copied once at init, never auto-updated) that still use retired vocabulary."""
    found = []
    for name in GUIDE_NOTES:
        f = vault / name
        if not f.is_file():
            continue
        text = f.read_text(encoding="utf-8", errors="replace")
        hits = [t for t in RETIRED_TERMS if t in text]
        if hits:
            found.append((name, hits))
    return found


def cmd_check(args) -> int:
    home = get_home(args)
    cfg = load_config(home)
    print(f"{'vault' if home.is_vault else 'workspace'}: {home.root}")
    cfgs = [f for f in home.config_files() if f.exists()]
    print("config: ok" if cfgs else "config: (no config found)")
    stale = False
    if home.is_vault:
        print(f"state dir: {home.state_dir}")
        vault = resolve_vault(args, cfg, home=home)
    else:
        rep = tracker_mod.parse_tracker(home.tracker_file)
        print(rep.summary())
        vault = resolve_vault(args, cfg, required=False)
        if vault is None:
            # no vault configured is fine for tracker+compose work (fresh users have none)
            print("vault: (not configured - set vault_dir in career.toml for hub sync)")
            return 0
        print(f"vault: {vault}")
    try:
        s = parse_settings(vault / "Career Settings.md")
    except SettingsError as e:
        print(f"settings: ERROR {e}")
        return 1
    print(f"settings: ok (dream={len(s.dream_companies)}, never={len(s.never_work_for)}, "
          f"overrides={len(s.tier_overrides)})")
    for name, hits in retired_terms_in_guides(vault):
        print(f"[info] {name} still mentions retired terms ({', '.join(hits)}); guide notes are copied "
              "once and never auto-updated: compare it with templates/vault/ (docs/onboarding.md, Upgrading)")
    broken = False
    if (vault / "Jobs").is_dir():
        idx = jobnote_mod.build_index(vault / "Jobs")
        problems = idx.errors + idx.problems + [
            f"duplicate id {k}: {', '.join(p.name for p in v)}" for k, v in idx.duplicate_ids.items()]
        for pr in problems:
            print(f"[ERROR] job note: {pr}")
        print(f"jobs: {len(idx.notes)} note(s), {len(problems)} problem(s)")
        broken = bool(problems)
        groups: dict = {}
        for n in idx.notes:
            groups.setdefault(n.dedupe_key(), []).append(n.id)
        for ids in sorted(g for g in groups.values() if len(g) > 1):
            print(f"[warning] duplicate postings (same company, role and url): {', '.join(ids)}")
        # generated notes are stamped with a hash of Jobs/ + Career Settings.md; an edit makes them stale
        if not (vault / "Career Dashboard.md").exists():
            print("vault-mirror: not generated yet (run sync-vault --write, then check)")
        else:
            stale = vs.staleness(vault, vs.jobs_hash(vault / "Jobs", vault / "Career Settings.md"))
            print(f"vault-mirror: {'STALE (run sync-vault --write, then check)' if stale else 'fresh'}")
            if stale:
                print("  STALE only means the generated notes are older than your job notes or Career Settings.md "
                      "(always so right after `migrate --write`); `sync-vault --write` regenerates them. Exit 3.")
        led = vs.Ledger(home.state_dir / ".vault-sync.json", vault)
        for rel, digest in sorted(led.section.get("files", {}).items()):
            f = vault / rel
            if f.is_file() and led.hand_edited(rel, f.read_bytes()):
                print(f"SKIP {rel}: hand-edited since last sync (sync-vault will not overwrite it)")
            elif not f.exists() and rel not in vs.RETIRED:
                print(f"MISSING {rel}: generated earlier, now absent (run sync-vault --write)")
                stale = True
    else:
        print("vault-mirror: no Jobs/ folder yet (add a job, or run migrate)")
    for bad in rename_mod.unsafe_notes(vault):
        print(f"[warning] unsafe note name: {rename_mod.rename_hint(vault, bad)}")
    for stray in paths.find_conflict_copies(vault, vs.is_conflict_copy):
        rel = stray.relative_to(vault)
        if rel.parts[0] == "Jobs" and re.match(r"J-\d+ ", rel.name):
            continue      # same filter as sync-vault: a hyphenated role name is not a conflict copy
        print(f"conflict-copy suspicious: {rel.as_posix()}")
    return 1 if broken else (3 if stale else 0)


def cmd_sync_vault(args) -> int:
    home = get_home(args)
    if args.write:
        merge_legacy_state(home)
    cfg = load_config(home)
    vault = resolve_vault(args, cfg, home=home)
    try:
        ctx = vs.load_context(home, vault)
    except (ValueError, FileNotFoundError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    log = []
    skipped_notes = vs.sync(ctx, write=args.write, log=log)
    skipped_blocks = vs.sync_companies(ctx, write=args.write, log=log)
    for line in log:
        print(line)
    print(f"{'written' if args.write else 'dry-run'}: "
          f"{skipped_notes + skipped_blocks} hand-edit/conflict skip(s)")
    if args.write:
        backup_mod.auto_commit(vault, "career: sync-vault")
    return 0


def cmd_report(args) -> int:
    """Pipeline KPIs + Sankey SVGs (Reports/pipeline-*.svg); dry-run unless --write."""
    home = get_home(args)
    if args.write:
        merge_legacy_state(home)
    vault = resolve_vault(args, load_config(home), home=home)
    try:
        ctx = vs.load_context(home, vault)
    except (ValueError, FileNotFoundError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    today = vs.today_local()
    for key, title, days in report.WINDOWS:
        k = report.kpis(report.select(ctx.rows, today, days))
        cells = "  ".join(f"{label}: {value}" for label, value, _ in report.kpi_cells(k))
        print(f"{title} ({k.found} found, {k.applied} applied)  {cells}")
    groups = report.by_source(ctx.rows)
    if groups:
        print("All time by source:")
        for src, k in groups:
            cells = "  ".join(f"{label}: {value}" for label, value, _ in report.kpi_cells(k))
            print(f"  {src} ({k.found} found, {k.applied} applied)  {cells}")
    n_est = report.estimated_count(ctx.rows)
    if n_est:
        print(f"note: {n_est} job(s) with an estimated found date are left out of the 30/90-day windows "
              "(confirm them via Review - Backfill.md)")
    log = []
    skipped = vs.sync(ctx, write=args.write, log=log, only=(report.REPORT_DIR + "/",))
    for line in log:
        print(line)
    print(f"{'written' if args.write else 'dry-run'}: {skipped} hand-edit skip(s); "
          "run sync-vault to refresh the dashboard card")
    if args.write:
        backup_mod.auto_commit(vault, "career: report")
    return 0


def _record_flag(args, ws, jid: str, scan: "jdflag.Scan", vault) -> None:
    """check-jd --write: put the verdict on the job note (prints one line; never fails the scan).
    No note yet: the saved evidence is the pending verdict, and `add` applies it."""
    if vault is None:
        return
    url = jdflag.note_url(vault, jid)
    if url is not None and not jdflag.matches(scan, url):
        if scan.verdict != "flagged":
            print(f"warning: jd_flag not recorded on {jid}: the scanned URL is not the note's url ({url}). "
                  "Check the --jid", file=sys.stderr)
            return
        print(f"warning: the scanned URL is not the url on {jid} ({url}); recording flagged anyway. "
              "Check the --jid", file=sys.stderr)
    verdict = scan.verdict
    try:
        old, new = jdflag.set_flag(vault, jid, verdict, touch=True)
    except tracker_ops.OpsError as e:
        if "not found" in str(e):
            if scan.url or verdict == "flagged":
                print(f"jd_flag: {jid} has no note yet; the verdict ({verdict}) is saved and `add` will apply it")
            else:
                print(f"warning: jd_flag: {jid} has no note yet and this offline scan has no posting URL, so "
                      "`add` will NOT apply the clean verdict. Re-run with the URL: "
                      f"python career.py check-jd <posting URL> --file <page> --jid {jid} --write",
                      file=sys.stderr)
        else:
            print(f"warning: jd_flag not recorded on {jid}: {e}", file=sys.stderr)
        return
    if new == old:
        kept = " (flagged is never downgraded; clear it by hand after review)" if old == "flagged" and verdict != "flagged" else ""
        print(f"jd_flag: {jid} stays {new}{kept}")
    else:
        print(f"jd_flag: {jid} {old} -> {new}")


def cmd_backfill_flags(args) -> int:
    """Set jd_flag on every note from saved check-jd evidence (idempotent; dry-run unless --write)."""
    home = get_home(args)
    if args.write:
        merge_legacy_state(home)
    vault = resolve_vault(args, load_config(home), home=home)
    try:
        for line in jdflag.backfill(vault, home.evidence_dir, args.write):
            print(line)
    except (tracker_ops.OpsError, jobnote_mod.JobNoteError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    if args.write:
        backup_mod.auto_commit(vault, "career: backfill-flags")
    return 0


def _tally(decisions) -> dict:
    out: dict = {}
    for d in decisions:
        out[d.guardrail] = out.get(d.guardrail, 0) + 1
    return out


def cmd_check_live(args) -> int:
    """check-live: is each open job's posting still up? Reports; closes only with --write --close-gone
    (every guardrail in live_check.decide_closes). dry-run default."""
    from engine import live_check

    if args.jid is not None and not schema_mod.ID_RE.match(args.jid):
        print(f"error: --jid must look like J-042, not {args.jid!r}", file=sys.stderr)
        return 2
    if args.close_gone and args.jid is not None:
        print("error: --close-gone checks a whole board at once (mass-event guardrail); drop --jid", file=sys.stderr)
        return 2
    home = get_home(args)
    if args.write:
        merge_legacy_state(home)
    vault = resolve_vault(args, load_config(home), home=home)
    try:
        rows, skipped = live_check.run(vault, args.jid)
    except (tracker_ops.OpsError, jobnote_mod.JobNoteError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    counts = {k: sum(1 for r in rows if r.live == k) for k in ("open", "gone", "unknown")}
    gone = [r for r in rows if r.live == "gone"]
    decisions = (live_check.decide_closes(rows, live_check.load_state(home.evidence_dir))
                 if args.close_gone else {})
    problems = live_check.record(vault, home.evidence_dir, rows) if args.write else []
    closed, close_problems = [], []
    if args.write and args.close_gone:
        closed, close_problems = live_check.close_gone(vault, home.evidence_dir, rows, decisions, home.root)
        problems += close_problems
    would = [d for d in decisions.values() if d.close]
    held = [d for d in decisions.values() if not d.close]
    if args.json:
        print(json.dumps({"written": bool(args.write), "counts": counts, "skipped": skipped,
                          "unknown_hosts": live_check.unknown_hosts(rows),
                          "jobs": [{"id": r.jid, "company": r.company, "role": r.role, "ats": r.ats,
                                    "live": r.live, "reason": r.reason} for r in rows],
                          "close_commands": [live_check.outcome_command(r.jid, home.root) for r in gone
                                             if not any(c[0] == r.jid for c in closed)],
                          **({"close_gone": {"closed": [{"id": j, "was": st, "reopen": cmd} for j, st, cmd in closed],
                                             "would_close": [] if args.write else [d.jid for d in would],
                                             "held_back": [{"id": d.jid, "guardrail": d.guardrail, "why": d.why}
                                                           for d in held]}} if args.close_gone else {})},
                         indent=2))
    else:
        for r in rows:
            print(f"{r.jid}  {r.company} - {r.role}  [{r.ats}]  {r.live.upper()}: {r.reason}")
        print(f"open {counts['open']}, gone {counts['gone']}, unknown {counts['unknown']} "
              f"({skipped} skipped: closed/excluded or no URL) - "
              f"{'recorded on the notes' if args.write else 'dry-run: nothing written (use --write)'}")
        left = [r for r in gone if not any(c[0] == r.jid for c in closed)]
        if args.hosts:
            uh = live_check.unknown_hosts(rows)
            print("unknown by ATS family (host names only):")
            for fam, hosts in sorted(uh.items(), key=lambda kv: (-sum(kv[1].values()), kv[0])):
                print(f"  {fam}: {sum(hosts.values())}"
                      + (f" ({', '.join(f'{h} {n}' for h, n in sorted(hosts.items()))})"
                         if fam in ("custom", "invalid") else ""))
        if args.close_gone:
            if args.write:
                for j, st, cmd in closed:
                    print(f"closed {j} (was {st}); reopen: {cmd}")
            else:
                for d in would:
                    print(f"would close {d.jid}: {d.why}")
            for d in held:
                print(f"held back {d.jid} [{d.guardrail}]: {d.why}")
            print(f"close-gone: open {counts['open']}, gone {counts['gone']}, "
                  f"{'closed now' if args.write else 'would close'} {len(closed) if args.write else len(would)}, "
                  f"gone but held back {len(held)}"
                  + (f" ({', '.join(f'{k} {n}' for k, n in sorted(_tally(held).items()))})" if held else ""))
            if left:
                print("still possibly closed: close one yourself with the command (pick the outcome that fits):")
        elif left:
            print("gone: nothing was closed. To close one, run the matching command "
                  "(pick the outcome that fits), or use --write --close-gone for the guarded auto-close:")
        for r in left:
            print("  " + live_check.outcome_command(r.jid, home.root))
    for pr in problems:
        print(f"warning: {pr}", file=sys.stderr)
    if args.write and rows:
        with contextlib.redirect_stdout(sys.stderr if args.json else sys.stdout):
            backup_mod.auto_commit(vault, "career: check-live")
    return 1 if problems else 0


def cmd_check_jd(args) -> int:
    """check-jd: hygiene-check a job posting (canary + injection firewall). dry-run default."""
    from engine import posting_hygiene as ph

    ws = get_home(args)
    if args.jid is not None and not schema_mod.ID_RE.match(args.jid):
        print(f"error: --jid must look like J-042, not {args.jid!r}", file=sys.stderr)
        return 2
    try:
        if args.file:
            f = Path(args.file)
            if not f.exists():
                raise ph.Unverified(f"file not found: {f}")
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
    except (ph.Unverified, OSError) as exc:
        print(f"UNVERIFIED: {exc}", file=sys.stderr)
        if args.write and args.jid:
            merge_legacy_state(ws)
            if jdflag.void_clean(ws.evidence_dir, args.jid):
                print(f"jd_flag: the earlier clean scan saved for {args.jid} no longer counts for `add`",
                      file=sys.stderr)
        if args.json:
            import json
            print(json.dumps({"verdict": "unverified", "error": str(exc)}))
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
        merge_legacy_state(ws)
        for d in (ws.evidence_dir / (args.jid or rep.sha256[:12]), ws.canary_file.parent):
            rd, repo = Path(os.path.realpath(d)), Path(os.path.realpath(REPO))
            if rd == repo or repo in rd.parents:
                print(f"error: {d} is inside the engine checkout (a public repo); evidence is private. "
                      "Use a workspace or vault outside it", file=sys.stderr)
                return 2
        ev = ws.evidence_dir / (args.jid or rep.sha256[:12])
        prior = jdflag.scans(ws.evidence_dir, args.jid) if args.jid else []
        vault = resolve_vault(args, load_config(ws), required=False, home=ws) if args.jid else None
        pre_add = vault is None or jdflag.note_url(vault, args.jid) is None
        scan = jdflag.Scan(rep.verdict, args.url or "", pre_add)
        (ev / ".").mkdir(parents=True, exist_ok=True)
        (ev / ("raw.pdf" if args.file and str(args.file).lower().endswith(".pdf") else "raw.html")
         ).write_bytes(Path(args.file).read_bytes() if args.file else (args.url and data) or b"")
        (ev / "visible.txt").write_text(rep.visible_text + "\n", encoding="utf-8", newline="\n")
        (ev / "hidden.txt").write_text(rep.hidden_text + "\n", encoding="utf-8", newline="\n")
        import json
        (ev / "flags.json").write_text(json.dumps({
            "source": rep.source, "kind": rep.kind, "sha256": rep.sha256,
            "url": scan.url, "pre_add": scan.pre_add,
            "captured": rep.fetched_at, "verdict": rep.verdict, "scope": rep.scope_note,
            "ai_policy": rep.ai_policy,
            "findings": [f.__dict__ | {"directives": list(f.directives), "phrases": list(f.phrases)}
                         for f in rep.findings]}, indent=2) + "\n", encoding="utf-8", newline="\n")
        (ev / "flags.md").write_text(ph.render_flags_md(rep, args.jid), encoding="utf-8", newline="\n")
        cp = ws.canary_file
        cp.parent.mkdir(parents=True, exist_ok=True)
        phrases = sorted({q for f in rep.findings for q in f.phrases})
        with cp.open("a", encoding="utf-8", newline="\n") as fh:
            for q in phrases:
                fh.write(f"# {args.jid or rep.sha256[:12]} sha256:{rep.sha256[:12]}\n{q}\n")
        print(f"evidence: {ev}", file=sys.stderr if args.json else sys.stdout)
        with contextlib.redirect_stdout(sys.stderr if args.json else sys.stdout):
            if args.jid:
                jdflag.save_sticky(ws.evidence_dir, args.jid, scan, prior)
                _record_flag(args, ws, args.jid, scan, vault)
            backup_mod.auto_commit(ws.root if ws.is_vault else None, f"career: check-jd {args.jid or rep.sha256[:12]}")
    elif args.jid:
        print(f"dry-run: verdict not recorded; add --write to record it for {args.jid}", file=sys.stderr)

    return {"clean": 0, "flagged": 4}.get(rep.verdict, 1)


def cmd_migrate(args) -> int:
    try:
        if args.undo:
            if not args.to:
                raise SystemExit("--undo needs --to <vault>")
            for line in migrate_mod.undo(args.to, args.undo):
                print(line)
            backup_mod.auto_commit(Path(args.to), f"career: migrate undo {args.undo}")
            return 0
        if not (args.src and args.to):
            raise SystemExit("migrate needs --from <workspace> and --to <vault> (or --to <vault> --undo <timestamp>)")
        sd = Path(args.state_dir) if args.state_dir else paths.default_state_dir()
        plan = migrate_mod.make_plan(args.src, args.to, sd)
        print(migrate_mod.format_plan(plan, args.write))
        if not args.write:
            return 0
        if plan.blockers:
            print("refusing to write: fix the [ERROR] lines above first (nothing was written)", file=sys.stderr)
            return 2
        stamp = migrate_mod.apply_plan(plan)
        # the destination only becomes a vault (has .career/) once the plan is applied
        merge_legacy_state(paths.Home(Path(args.to), "vault", sd))
        print(f"\nmigration {stamp}: written (undo with --undo {stamp})" if stamp else "\nnothing to do (already migrated)")
        if stamp:
            env = ""
            if sd.resolve() != paths.default_state_dir().resolve():
                env = f'CAREER_STATE_DIR="{sd}" '
            print(f'\nnext: {env}python career.py sync-vault --home "{args.to}" --write   (generates the dashboard)\n'
                  f'      {env}python career.py check --home "{args.to}"   (says STALE, exit 3, until sync-vault has run: expected)')
            if sd.resolve() != paths.default_state_dir().resolve():
                print(f"note: export CAREER_STATE_DIR={sd} for every later command (this is not the default state dir)")
            if not (Path(args.to) / "Career Settings.md").is_file():
                print("note: copy your Career Settings.md into the vault; add/check/sync-vault refuse to run without it")
        if stamp:
            backup_mod.auto_commit(Path(args.to), f"career: migrate {stamp}")
        return 0
    except migrate_mod.MigrateError as e:
        print(f"migrate: {e}", file=sys.stderr)
        return 2


def cmd_rename_unsafe(args) -> int:
    """Rename notes whose names break on Windows/phones and fix wikilinks to them (dry-run default)."""
    home = get_home(args)
    if args.write:
        merge_legacy_state(home)
    vault = resolve_vault(args, load_config(home), home=home)
    plan = rename_mod.make_plan(vault)
    for line in rename_mod.format_plan(plan, vault):
        print(line)
    if not plan.renames:
        print("nothing to rename: every note name is portable")
        return 0
    if not args.write:
        print(f"dry-run: {len(plan.renames)} note(s) would be renamed (--write applies)")
        return 0
    ok, log = rename_mod.apply(plan, vault)
    for line in log:
        print(line)
    if not ok:
        return 1
    print(f"written: {len(plan.renames)} note(s) renamed; run sync-vault --write to refresh generated notes")
    backup_mod.auto_commit(vault, "career: rename-unsafe")
    return 0


def cmd_backup(args) -> int:
    """Commit the vault's git repo and push to its private remote (never forced)."""
    home = get_home(args)
    if not args.dry_run:
        merge_legacy_state(home)
    vault = resolve_vault(args, load_config(home), home=home)
    write = not args.dry_run
    try:
        if args.init:
            for line in backup_mod.init_repo(vault, write=write):
                print(line)
        if args.init and not write:
            print("(dry-run: the commit/push preview needs the repo; run without --dry-run)")
            return 0
        res = backup_mod.run_backup(vault, write=write, push=not args.no_push,
                                    message=args.message or "career: backup")
    except backup_mod.BackupError as e:
        print(f"backup: {e}", file=sys.stderr)
        return 1
    for line in res.lines:
        print(line)
    return 0 if res.ok else 1


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="career.py", description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("init", help="legacy: scaffold an old-style workspace folder (new users: copy examples/vault, see docs/onboarding.md)")
    p.add_argument("workspace")
    p.add_argument("--blank", action="store_true", help="scaffold blank templates instead")
    p.add_argument("--force", action="store_true")
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("compose", help="cherry-pick compose: tailored pick list -> markdown + docx/pdf + pypdf gate")
    p.add_argument("name", help="lane/job name: tailored/_<name>.md then <name>.md")
    p.add_argument("--workspace", help="deprecated; use --home")
    p.add_argument("--home", help="career home: the vault root (or an old-style workspace)")
    p.add_argument("--outdir", help="override output dir (default <vault>/Resume/out)")
    p.add_argument("--template", help="LaTeX template id under Resume/latex-templates — additionally renders a styled .tex/.pdf (pypdf-gated)")
    p.add_argument("--jid", help="the job this build is for (default: the J-id in the pick list's name or output:)")
    p.add_argument("--allow-flagged", action="store_true",
                   help="build even though the job note says jd_flag: flagged (you reviewed the flag)")
    p.add_argument("--vault")
    p.set_defaults(func=cmd_compose)

    p = sub.add_parser("render-latex", help="render any markdown resume through a LaTeX template (.tex + PDF)")
    p.add_argument("--md", required=True, help="path to a composed resume markdown file")
    p.add_argument("--template", required=True, help="template id under Resume/latex-templates")
    p.add_argument("--out", help="output dir (default <vault>/Resume/latex-out)")
    p.add_argument("--workspace", help="deprecated; use --home")
    p.add_argument("--home", help="career home: the vault root (or an old-style workspace)")
    p.set_defaults(func=cmd_render_latex)

    p = sub.add_parser("verify", help="byte-identical regression gate vs a golden md (composes into a temp dir)")
    p.add_argument("name")
    p.add_argument("--golden", required=True)
    p.add_argument("--pdf", help="approved PDF whose extracted text must match")
    p.add_argument("--workspace", help="deprecated; use --home")
    p.add_argument("--home", help="career home: the vault root (or an old-style workspace)")
    p.set_defaults(func=cmd_verify)

    p = sub.add_parser("add", help="create a job note (allocates J-###, enforces dedupe, warns on floor/exclusions)")
    p.add_argument("--company", required=True)
    p.add_argument("--role", required=True)
    p.add_argument("--comp", required=True, help='as posted, e.g. "$160-210K"')
    p.add_argument("--lane", required=True)
    p.add_argument("--url", required=True, help="canonical EMPLOYER ATS URL")
    p.add_argument("--status", default="matrix")
    p.add_argument("--next", help="override the default next action")
    p.add_argument("--notes", default="")
    p.add_argument("--force", action="store_true", help="override a never_work_for block")
    p.add_argument("--source", default="manual", choices=schema_mod.SOURCE_ENUM,
                   help="how the posting entered: ingest (an agent or script), manual (default), referral")
    p.add_argument("--seen-at", metavar="URL",
                   help="where you found it (aggregator / alert link), kept in sightings; if the job "
                        "already exists, the sighting is recorded there and add exits 0 (folded)")
    p.add_argument("--workspace", help="deprecated; use --home")
    p.add_argument("--home", help="career home: the vault root (or an old-style workspace)")
    p.add_argument("--vault")
    p.add_argument("--no-sync", action="store_true", help="accepted, does nothing")
    p.set_defaults(func=cmd_add)

    p = sub.add_parser("next-id", help="print the J-### the next `add` will use (read-only)")
    p.add_argument("--workspace", help="deprecated; use --home")
    p.add_argument("--home", help="career home: the vault root (or an old-style workspace)")
    p.add_argument("--vault")
    p.set_defaults(func=cmd_next_id)

    p = sub.add_parser("status", help="move a posting through the pipeline")
    p.add_argument("jid")
    p.add_argument("state", choices=sorted(tracker_mod.STATUS_ENUM))
    p.add_argument("--workspace", help="deprecated; use --home")
    p.add_argument("--home", help="career home: the vault root (or an old-style workspace)")
    p.add_argument("--vault")
    p.add_argument("--no-sync", action="store_true", help="accepted, does nothing")
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("outcome", help="record how a job ended (closes it); blank outcome = still active")
    p.add_argument("jid")
    p.add_argument("value", nargs="?", choices=schema_mod.OUTCOME_ENUM)
    p.add_argument("--clear", action="store_true", help="blank the outcome instead")
    p.add_argument("--workspace", help="deprecated; use --home")
    p.add_argument("--home", help="career home: the vault root (or an old-style workspace)")
    p.add_argument("--vault")
    p.add_argument("--no-sync", action="store_true", help="accepted, does nothing")
    p.set_defaults(func=cmd_outcome)

    p = sub.add_parser("check-jd", help="canary & injection firewall: hygiene-check a posting (dry-run default)")
    p.add_argument("url", nargs="?", help="posting URL (https, ATS allowlist; with --file: the URL the "
                                           "page was saved from, so `add` can match the verdict)")
    p.add_argument("--file", help="local posting HTML/PDF (offline path)")
    p.add_argument("--jid", help="tracker id for the evidence folder name")
    p.add_argument("--board", help="force board kind: greenhouse|ashby|lever")
    p.add_argument("--json", action="store_true")
    p.add_argument("--write", action="store_true", help="save raw + flags evidence into <state dir>/vaults/<vault id>/jd-evidence/<jid>/ and set jd_flag on that job note")
    p.add_argument("--workspace", help="deprecated; use --home")
    p.add_argument("--home", help="career home: the vault root (or an old-style workspace)")
    p.add_argument("--vault")
    p.set_defaults(func=cmd_check_jd)

    p = sub.add_parser("check-live", help="verify open jobs' postings are still up; closes only with --write --close-gone, behind guardrails (dry-run by default)")
    p.add_argument("--jid", help="check just this job, e.g. J-042")
    p.add_argument("--json", action="store_true")
    p.add_argument("--write", action="store_true", help="set live / live_checked on the job notes (default: dry-run)")
    p.add_argument("--hosts", action="store_true",
                   help="also count the unknown jobs by ATS family / host name (the JSON output always has it)")
    p.add_argument("--close-gone", action="store_true",
                   help="also close pre-apply jobs confirmed gone twice (404 + live board + not a mass event); "
                        "without --write it only shows what it would close")
    p.add_argument("--workspace", help="deprecated; use --home")
    p.add_argument("--home", help="career home: the vault root (or an old-style workspace)")
    p.add_argument("--vault")
    p.set_defaults(func=cmd_check_live)

    p = sub.add_parser("backfill-flags", help="set jd_flag on job notes from saved check-jd evidence (dry-run by default)")
    p.add_argument("--workspace", help="deprecated; use --home")
    p.add_argument("--home", help="career home: the vault root (or an old-style workspace)")
    p.add_argument("--vault")
    p.add_argument("--write", action="store_true", help="apply (default: dry-run)")
    p.set_defaults(func=cmd_backfill_flags)

    p = sub.add_parser("check", help="validate tracker + settings + vault mirror staleness (read-only)")
    p.add_argument("--workspace", help="deprecated; use --home")
    p.add_argument("--home", help="career home: the vault root (or an old-style workspace)")
    p.add_argument("--vault")
    p.set_defaults(func=cmd_check)

    p = sub.add_parser("sync-vault", help="render generated vault notes + Companies managed blocks (dry-run by default)")
    p.add_argument("--workspace", help="deprecated; use --home")
    p.add_argument("--home", help="career home: the vault root (or an old-style workspace)")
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

    p = sub.add_parser("rename-unsafe", help="rename notes with Windows/phone-unsafe names and fix wikilinks (dry-run by default)")
    p.add_argument("--workspace", help="deprecated; use --home")
    p.add_argument("--home", help="career home: the vault root (or an old-style workspace)")
    p.add_argument("--vault")
    p.add_argument("--write", action="store_true", help="apply the renames (default: dry-run)")
    p.set_defaults(func=cmd_rename_unsafe)

    p = sub.add_parser("report", help="pipeline KPIs + Sankey SVGs for 30d/90d/all time (dry-run by default)")
    p.add_argument("--workspace", help="deprecated; use --home")
    p.add_argument("--home", help="career home: the vault root (or an old-style workspace)")
    p.add_argument("--vault")
    p.add_argument("--write", action="store_true", help="write Reports/pipeline-*.svg (default: dry-run)")
    p.set_defaults(func=cmd_report)

    p = sub.add_parser("backup", help="commit the vault git repo and push to its private remote (never forced)")
    p.add_argument("--home", help="career home: the vault root")
    p.add_argument("--workspace", help="deprecated; use --home")
    p.add_argument("--vault")
    p.add_argument("--init", action="store_true", help="git init the vault and install the allowlist .gitignore (no remote is added)")
    p.add_argument("--no-push", action="store_true", help="commit only")
    p.add_argument("--dry-run", action="store_true", help="show what would be committed/pushed, change nothing")
    p.add_argument("-m", "--message", help="commit message (default: 'career: backup')")
    p.set_defaults(func=cmd_backup)
    return ap


def main(argv=None) -> int:
    for stream in (sys.stdout, sys.stderr):    # a redirected Windows console (cp1252) must not crash on a name
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError, OSError):
            pass
    ap = build_parser()
    args = ap.parse_args(argv)
    try:
        return args.func(args)
    except SettingsError as e:      # a bad Career Settings.md is a message, never a traceback (fail closed)
        print(f"error: Career Settings.md: {e}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
