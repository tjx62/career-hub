"""``career migrate``: legacy workspace -> job-note vault (proposal section 8).

    career migrate --from <workspace> --to <vault>            # dry-run (default)
    career migrate --from <workspace> --to <vault> --write    # apply
    career migrate --to <vault> --undo <timestamp>            # reverse one run

* tracker rows become ``Jobs/J-###*.md`` notes (engine.jobnote); ids are kept;
* resume sources/outputs move into the vault (``Resume/``); the canary file and
  the non-sensitive config go to the vault's ``.career/``;
* comp floor, exclude keywords, offers and ingest/agent state go to the local
  *state dir*, never into the vault;
* a backfill review list (``Review - Backfill.md``) lists rows whose outcome /
  reached / found date a person must confirm;
* idempotent: a note records the sha256 of its source row (``migrated_from``);
  re-runs skip matches and *report* (never overwrite) anything that differs;
* reversible: ``.career/migration/<ts>/manifest.json`` lists every file created
  with its hash; ``--undo`` removes only files still matching;
* the workspace is only ever read. Anything unrecognised is listed, never dropped.

Standard library only.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import subprocess
import tomllib
import uuid
from dataclasses import dataclass, field
from datetime import date, datetime, timedelta, timezone
from pathlib import Path

from engine import jobnote, schema
from engine.tracker import URL_RE, Row, parse_tracker
from engine.vault_sync import comp_max_k

MIG_DIR = Path(".career") / "migration"
REVIEW_NAME = "Review - Backfill.md"
SKIP_DIRS = {"__pycache__", ".git", ".ipynb_checkpoints"}
SKIP_SUFFIX = {".py", ".pyc"}      # legacy scripts: reported, not copied
STATE_JSON_GLOB = "*.json"
STATE_TREES = ("jd-evidence", "evidence")
MONTHS = {m: i for i, m in enumerate(
    ["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"], 1)}
_ISO = re.compile(r"\b(\d{4})-(\d{2})-(\d{2})\b")
_MD = re.compile(r"\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)[a-z]*\.?\s+(\d{1,2})(?:st|nd|rd|th)?(?:,?\s+(\d{4}))?\b", re.I)


class MigrateError(Exception):
    pass


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


# ---------------------------------------------------------------- plan model

@dataclass
class Action:
    kind: str            # note | resume | canary | config | state | review | schema
    root: str            # vault | state
    rel: str             # posix path relative to the root
    src: Path | None = None
    data: bytes | None = None
    state: str = "create"   # create | same | differs
    note: str = ""
    sha: str = ""

    def payload(self) -> bytes:
        if self.data is not None:
            return self.data
        return self.src.read_bytes()


@dataclass
class Plan:
    workspace: Path
    vault: Path
    state_dir: Path
    actions: list[Action] = field(default_factory=list)
    rows: int = 0
    tracker_errors: list[str] = field(default_factory=list)
    no_url: list[str] = field(default_factory=list)
    review: list[tuple[str, str]] = field(default_factory=list)     # (id, why)
    found_estimated: int = 0
    note_conflicts: list[str] = field(default_factory=list)         # row changed / note edited / id clash
    unrecognised: list[str] = field(default_factory=list)

    def root_path(self, root: str) -> Path:
        return self.vault if root == "vault" else self.state_dir

    def count(self, kind: str, state: str) -> int:
        return sum(1 for a in self.actions if a.kind == kind and a.state == state)


# ---------------------------------------------------------------- date helpers

def _first_seen_by_row(ws: Path) -> dict[str, date]:
    """Row id -> date the row first appeared in the workspace git history (best effort)."""
    out: dict[str, date] = {}
    if not (ws / ".git").exists():
        return out
    try:
        r = subprocess.run(
            ["git", "-C", str(ws), "log", "--reverse", "--format=\x01%as", "-p", "--unified=0",
             "--", "jobs/tracker.md"],
            capture_output=True, text=True, timeout=120, encoding="utf-8", errors="replace")
    except (OSError, subprocess.SubprocessError):
        return out
    if r.returncode != 0:
        return out
    cur: date | None = None
    for line in r.stdout.splitlines():
        if line.startswith("\x01"):
            try:
                cur = date.fromisoformat(line[1:].strip())
            except ValueError:
                cur = None
        elif line.startswith("+|") and cur:
            m = re.match(r"\+\|\s*(J-\d+)\s*\|", line)
            if m:
                out.setdefault(m.group(1), cur)
    return out


def _parse_date(text: str, ref: date) -> tuple[date | None, bool]:
    """First date in text -> (date, explicit_iso). 'Dec 2' gets a year relative to ref."""
    m = _ISO.search(text or "")
    if m:
        try:
            return date(int(m.group(1)), int(m.group(2)), int(m.group(3))), True
        except ValueError:
            pass
    m = _MD.search(text or "")
    if m:
        mon, day = MONTHS[m.group(1)[:3].lower()], int(m.group(2))
        year = int(m.group(3)) if m.group(3) else ref.year
        try:
            d = date(year, mon, day)
        except ValueError:
            return None, False
        if not m.group(3) and d > ref + timedelta(days=31):
            d = d.replace(year=year - 1)
        return d, bool(m.group(3))
    return None, False


# ---------------------------------------------------------------- rows -> notes

def _row_hash(row: Row) -> str:
    return sha("\x1f".join(c.strip() for c in row.cells).encode("utf-8"))


def _blank(s: str) -> str:
    s = (s or "").strip()
    return "" if s in ("", "—", "-", "–") else s


def _backfill(row: Row, applied: str) -> tuple[str, str]:
    """(reached, why-review or '')."""
    st = row.status
    if st in ("matrix", "excluded"):
        reached = "found"
    elif st == "hold":
        reached = "found"
    elif st == "closed":
        reached = "applied" if applied else "found"
    else:
        reached = schema.bump_reached(None, st) or "found"
    if applied and schema.stage_rank(reached) < schema.stage_rank("applied"):
        reached = "applied"
    why = ""
    if st == "matrix" and applied:
        why = "has an applied date but status is still matrix: confirm reached/outcome"
    elif st == "closed":
        why = "closed: set outcome (and confirm reached)"
    elif st == "hold":
        why = "on hold: confirm reached; outcome blank while active"
    elif st not in ("matrix", "excluded"):
        why = f"status {st}: confirm reached; outcome stays blank while active"
    return reached, why


def build_note(row: Row, ref: date, first_seen: date | None, today: str, tracker_day: date) -> tuple[dict, str, str, bool]:
    """-> (fields, body, review_reason, found_estimated)."""
    notes_cell = row.cells[8].strip()
    text = row.action_notes
    urls = []
    for m in URL_RE.finditer(text):
        u = jobnote.canonical_url(m.group(0).rstrip(") ,.;"))
        if u and u not in urls:
            urls.append(u)
    primary = jobnote.canonical_url(row.url)
    sightings = [u for u in urls if u != primary]
    for li in row.linkedin_ids:
        u = f"https://www.linkedin.com/jobs/view/{li}"
        if u not in sightings and u != primary:
            sightings.append(u)
    refd = first_seen or tracker_day
    found, explicit = _parse_date(row.cells[6] + " | " + notes_cell, refd)
    estimated = not explicit
    weak = False
    if found is None:
        found = first_seen or tracker_day
        weak = first_seen is None      # no date in the row, no git history: only the tracker file date
    applied_d, _ = _parse_date(_blank(row.cells[7]), refd)
    applied = applied_d.isoformat() if applied_d else ""
    if applied_d and found > applied_d:
        found, estimated = applied_d, True
    reached, why = _backfill(row, applied)
    if weak and applied_d is None:
        extra = "found date unknown (guessed from the tracker file date): set it"
        why = f"{why}; {extra}" if why else extra
    comp = _blank(row.cells[3])
    fields: dict = {
        "schema": schema.SCHEMA_VERSION, "id": row.id, "company": row.company, "role": row.role,
    }
    lane = _blank(row.cells[4])
    if lane:
        fields["lane"] = lane
    if comp:
        fields["comp"] = comp
        mx = comp_max_k(comp)
        if mx is not None:
            fields["comp_max_k"] = int(mx) if float(mx).is_integer() else mx
    if primary:
        fields["url"] = primary
    if sightings:
        fields["sightings"] = sightings
    fields["status"] = row.status
    fields["reached"] = reached
    fields["found"] = found.isoformat()
    if applied:
        fields["applied"] = applied
    fields["updated"] = today
    nxt = _blank(row.cells[6])
    if nxt and nxt.lower() != "none":
        fields["next"] = nxt
    fields["jd_flag"] = "flagged" if "jd:flagged" in notes_cell.casefold() else "unverified"
    if estimated:
        fields["found_estimated"] = True
    fields["migrated_from"] = _row_hash(row)
    fields["aliases"] = [row.id]
    fields["tags"] = ["job"]
    body = "## Notes\n\n" + (_blank(notes_cell) + "\n" if _blank(notes_cell) else "")
    return fields, body, why, estimated


# ---------------------------------------------------------------- planning

def _walk(root: Path, skipped: list[str] | None = None):
    """Regular files under root. Symlinks are never followed (they could point at local-only
    data such as the comp floor); they are reported instead."""
    if root.is_symlink():
        if skipped is not None:
            skipped.append(f"{root.name} (symlink, not followed)")
        return
    for p in sorted(root.rglob("*")):
        if set(p.relative_to(root).parts[:-1]) & SKIP_DIRS:
            continue
        if p.is_symlink():
            if skipped is not None:
                skipped.append(f"{p.relative_to(root.parent).as_posix()} (symlink, not followed)")
        elif p.is_file():
            yield p


def _classify(a: Action) -> None:
    """Fill sha + state by comparing with what is already at the destination."""
    a.sha = sha(a.payload())


def _toml_val(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, list):
        return "[" + ", ".join(_toml_val(x) for x in v) + "]"
    return json.dumps(str(v), ensure_ascii=False)


def _toml_dump(tables: dict, top: dict | None = None) -> str:
    out = []
    for k, v in (top or {}).items():
        out.append(f"{k} = {_toml_val(v)}")
    for name, tbl in tables.items():
        if out:
            out.append("")
        out.append(f"[{name}]")
        for k, v in tbl.items():
            out.append(f"{k} = {_toml_val(v)}")
    return "\n".join(out) + "\n"


def make_plan(workspace, vault, state_dir, today: str | None = None) -> Plan:
    ws, vt, sd = Path(workspace).resolve(), Path(vault).resolve(), Path(state_dir).resolve()
    def inside(p: Path) -> bool:
        return p.resolve() == ws or ws in p.resolve().parents
    for sub in ("jobs", "jobs/tracker.md", "career.toml", "resume", "out", "offers"):
        if (ws / sub).exists() and not inside(ws / sub):
            raise MigrateError(f"{sub} is a symlink leading outside the workspace; refusing")
    if not (ws / "jobs" / "tracker.md").is_file():
        raise MigrateError(f"{ws}: no jobs/tracker.md (is this a workspace?)")
    def nested(x: Path, y: Path) -> bool:
        return x == y or x in y.parents or y in x.parents
    if nested(ws, vt):
        raise MigrateError("the vault and the workspace must be separate folders (the workspace is never written)")
    if nested(ws, sd):
        raise MigrateError("the state dir and the workspace must be separate folders")
    if nested(sd, vt):
        raise MigrateError("the state dir must be outside the vault (floor, offers and agent state never go in the vault)")
    today = today or datetime.now(timezone.utc).date().isoformat()
    plan = Plan(ws, vt, sd)
    tracker_path = ws / "jobs" / "tracker.md"
    rep = parse_tracker(tracker_path)
    plan.tracker_errors = [f"{c}: {d}" for _, c, d in rep.errors]
    plan.rows = len(rep.rows)
    tracker_day = datetime.fromtimestamp(tracker_path.stat().st_mtime, timezone.utc).date()
    seen = _first_seen_by_row(ws)

    # ---- rows -> notes
    jobs = vt / "Jobs"
    existing = {}
    if jobs.is_dir():
        for n in jobnote.build_index(jobs).notes:
            existing.setdefault(n.id, n)
    ids_seen: set[str] = set()
    max_n = 0
    for row in rep.rows:
        if not schema.ID_RE.match(row.id) or row.id in ids_seen or row.status not in schema.STATUS_ENUM:
            plan.note_conflicts.append(f"{row.id or '?'}: skipped (bad or duplicate id/status in tracker)")
            continue
        ids_seen.add(row.id)
        max_n = max(max_n, schema.id_number(row.id) or 0)
        fields, body, why, est = build_note(row, tracker_day, seen.get(row.id), today, tracker_day)
        probs = schema.validate(fields)
        if probs:
            plan.note_conflicts.append(f"{row.id}: skipped ({'; '.join(probs)})")
            continue
        if not fields.get("url"):
            plan.no_url.append(row.id)
        if est:
            plan.found_estimated += 1
        if why:
            plan.review.append((row.id, why))
        have = existing.get(row.id)
        rel = "Jobs/" + jobnote.note_filename(row.id, row.company, row.role)
        if have is None:
            if (vt / rel).exists():
                plan.note_conflicts.append(f"{row.id}: {rel} exists but is not a readable job note; left alone")
                continue
            a = Action("note", "vault", rel, data=jobnote.render_new(fields, body).encode("utf-8"))
            _classify(a)
            plan.actions.append(a)
        elif have.fields.get("migrated_from") == fields["migrated_from"]:
            plan.actions.append(Action("note", "vault", have.path.relative_to(vt).as_posix(), state="same",
                                       data=b"", sha=""))
        elif have.fields.get("migrated_from"):
            plan.note_conflicts.append(f"{row.id}: the source row changed since it was migrated; note kept as is")
            plan.actions.append(Action("note", "vault", have.path.relative_to(vt).as_posix(), state="differs",
                                       data=b""))
        else:
            plan.note_conflicts.append(f"{row.id}: a note with this id already exists and was not made by migrate; kept")
            plan.actions.append(Action("note", "vault", have.path.relative_to(vt).as_posix(), state="differs",
                                       data=b""))
    row_ids_for_review = {i for i, _ in plan.review}

    # ---- files
    known: set[Path] = {tracker_path}

    def add_file(kind, root, rel, src: Path):
        known.add(src)
        if src.is_symlink() or not (ws in src.resolve().parents):
            plan.unrecognised.append(f"{src.relative_to(ws).as_posix()} (symlink, not followed)")
            return
        a = Action(kind, root, rel, src=src)
        _classify(a)
        twin = next((x for x in plan.actions if x.root == root and x.rel == rel), None)
        if twin is not None:     # two sources map to one destination (e.g. resume/out + out)
            if twin.sha != a.sha:
                plan.note_conflicts.append(f"{root}:{rel}: two different sources map here; kept the first")
            return
        dest = plan.root_path(root) / rel
        if dest.exists():
            a.state = "same" if dest.is_file() and sha(dest.read_bytes()) == a.sha else "differs"
        plan.actions.append(a)

    res = ws / "resume"
    if res.is_dir():
        for p in _walk(res, plan.unrecognised):
            if p.suffix.lower() in SKIP_SUFFIX:
                plan.unrecognised.append(p.relative_to(ws).as_posix() + " (legacy script, not copied)")
                continue
            add_file("resume", "vault", "Resume/" + p.relative_to(res).as_posix(), p)
    out = ws / "out"
    if out.is_dir():
        for p in _walk(out, plan.unrecognised):
            add_file("resume", "vault", "Resume/out/" + p.relative_to(out).as_posix(), p)
    jobs_ws = ws / "jobs"
    canary = jobs_ws / "canary-phrases.txt"
    if canary.is_file():
        add_file("canary", "vault", ".career/canary-phrases.txt", canary)
    for p in sorted(jobs_ws.glob(STATE_JSON_GLOB)):
        add_file("state", "state", p.name, p)
    il = jobs_ws / "ingest-log.md"
    if il.is_file():
        add_file("state", "state", "ingest-log.md", il)
    for t in STATE_TREES:
        if (jobs_ws / t).is_dir():
            for p in _walk(jobs_ws / t, plan.unrecognised):
                add_file("state", "state", f"{t}/{p.relative_to(jobs_ws / t).as_posix()}", p)
    if (ws / "offers").is_dir():
        for p in _walk(ws / "offers", plan.unrecognised):
            add_file("state", "state", "offers/" + p.relative_to(ws / "offers").as_posix(), p)
    vs_ledger = jobs_ws / ".vault-sync.json"
    if vs_ledger.exists():
        known.add(vs_ledger)   # discarded on purpose: the ledger is rebuilt

    # ---- career.toml split
    cfg_path = ws / "career.toml"
    if cfg_path.is_file():
        known.add(cfg_path)
        cfg = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
        shared = {k: cfg[k] for k in ("engine", "jobs") if isinstance(cfg.get(k), dict)}
        local = {k: v for k, v in cfg.items() if isinstance(v, dict) and k not in ("engine", "jobs")}
        for k, v in cfg.items():
            if not isinstance(v, dict) and k != "vault_dir":
                plan.unrecognised.append(f"career.toml: top-level key {k!r} (kept local)")
        topl = {k: v for k, v in cfg.items() if not isinstance(v, dict) and k != "vault_dir"}
        topl["vault_dir"] = str(vt)
        for rel_root, rel, data, kind in (
                ("vault", ".career/config.toml", _toml_dump(shared).encode(), "config"),
                ("state", "career.toml", _toml_dump(local, topl).encode(), "config")):
            if rel_root == "vault" and not shared:
                continue
            a = Action(kind, rel_root, rel, data=data)
            _classify(a)
            dest = plan.root_path(rel_root) / rel
            if dest.exists():
                a.state = "same" if sha(dest.read_bytes()) == a.sha else "differs"
            plan.actions.append(a)

    # ---- unrecognised top-level / jobs entries
    for p in sorted(ws.iterdir()):
        if p.name in SKIP_DIRS or p.name in (".gitignore", ".gitattributes") or p.name in ("jobs", "resume", "out", "offers", "career.toml"):
            continue
        plan.unrecognised.append(p.name + ("/" if p.is_dir() else ""))
    for p in sorted(jobs_ws.iterdir()):
        if p not in known and not (p.is_file() and p.suffix == ".json") and p.name not in STATE_TREES:
            plan.unrecognised.append("jobs/" + p.name + ("/" if p.is_dir() else ""))

    # ---- id counter, review list
    sj = json.dumps({"schema": schema.SCHEMA_VERSION, "next_id": max_n + 1}, indent=2).encode() + b"\n"
    a = Action("schema", "vault", ".career/schema.json", data=sj)
    _classify(a)
    if (vt / a.rel).exists():
        a.state = "same" if sha((vt / a.rel).read_bytes()) == a.sha else "differs"
        if a.state == "differs":
            plan.note_conflicts.append(".career/schema.json exists with another counter; kept")
    plan.actions.append(a)
    if plan.review:
        rv = Action("review", "vault", REVIEW_NAME, data=render_review(plan, rep.rows).encode("utf-8"))
        _classify(rv)
        if (vt / REVIEW_NAME).exists():
            rv.state = "same" if sha((vt / REVIEW_NAME).read_bytes()) == rv.sha else "differs"
        plan.actions.append(rv)
    return plan


def render_review(plan: Plan, rows: list[Row]) -> str:
    by_id = {r.id: r for r in rows}
    lines = [
        "# Career Backfill Review", "",
        "Written by `career migrate`. These jobs need a judgement call the tracker could not give:",
        "fill the `outcome` (not-selected, ghosted, withdrew, accepted, declined; blank while the job is",
        "still active), confirm `reached`, and check the `found` date. Edit the job notes, tick the box here.", "",
    ]
    for jid, why in plan.review:
        r = by_id.get(jid)
        label = f"{r.company} - {r.role}" if r else ""
        lines.append(f"- [ ] [[{jid}]] {label}: {why}")
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------- report

def format_plan(plan: Plan, write: bool) -> str:
    def c(kind, st="create"):
        return plan.count(kind, st)
    L = [f"career migrate: {'WRITE' if write else 'dry-run (nothing written; pass --write to apply)'}",
         f"  from   : {plan.workspace}", f"  vault  : {plan.vault}", f"  state  : {plan.state_dir}", "",
         f"tracker rows: {plan.rows}"]
    for e in plan.tracker_errors:
        L.append(f"  [ERROR] tracker {e}")
    L += [f"job notes  : create {c('note')}, already migrated {c('note', 'same')}, kept (differs) {c('note', 'differs')}",
          f"  rows without a url : {len(plan.no_url)}" + (f" ({', '.join(plan.no_url)})" if plan.no_url else ""),
          f"  found date estimated: {plan.found_estimated}"]
    for k, label in (("resume", "resume files -> vault Resume/"), ("canary", "canary file -> vault .career/"),
                     ("config", "config files"), ("state", "state files -> local state dir (never the vault)")):
        L.append(f"{label}: create {c(k)}, same {c(k, 'same')}, differs (kept) {c(k, 'differs')}")
    L.append(f"backfill review rows: {len(plan.review)}" + (f" ({REVIEW_NAME})" if plan.review else ""))
    for jid, why in plan.review:
        L.append(f"  {jid}: {why}")
    if plan.note_conflicts:
        L.append(f"clashes / skipped ({len(plan.note_conflicts)}):")
        L += [f"  {x}" for x in plan.note_conflicts]
    diff = [a for a in plan.actions if a.kind != "note" and a.state == "differs"]
    for a in diff:
        L.append(f"  differs, kept destination: {a.root}:{a.rel}")
    if plan.unrecognised:
        L.append(f"not migrated, left in the workspace ({len(plan.unrecognised)}):")
        L += [f"  {x}" for x in plan.unrecognised]
    return "\n".join(L)


# ---------------------------------------------------------------- apply / undo

def _install(dest: Path, data: bytes) -> None:
    """Create dest atomically; never overwrite."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f"{dest.name}.tmp-{os.getpid()}-{uuid.uuid4().hex[:8]}")
    try:
        with open(tmp, "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        try:
            os.link(tmp, dest)
        except FileExistsError:
            raise MigrateError(f"{dest}: appeared while migrating; left alone") from None
        except OSError:
            fd = os.open(dest, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
            with os.fdopen(fd, "wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
    finally:
        try:
            tmp.unlink()
        except OSError:
            pass


def _new_dirs(base: Path, dest: Path) -> list[str]:
    out, p = [], dest.parent
    while p != base and base in p.parents and not p.exists():
        out.append(str(p))
        p = p.parent
    return out


def _check_dest(plan: Plan, a: Action) -> None:
    """Refuse a destination that resolves (via symlinks) outside its root, into the workspace,
    or into the other root: floor/offers/state must never reach the vault, the workspace is never written."""
    base = plan.root_path(a.root).resolve()
    other = (plan.state_dir if a.root == "vault" else plan.vault).resolve()
    real = (plan.root_path(a.root) / a.rel).parent.resolve()
    for bad, what in ((plan.workspace, "the workspace"), (other, "the other root")):
        if real == bad or bad in real.parents:
            raise MigrateError(f"{a.root}:{a.rel} resolves into {what} through a symlink; refusing")
    if real != base and base not in real.parents:
        raise MigrateError(f"{a.root}:{a.rel} resolves outside its root through a symlink; refusing")


def apply_plan(plan: Plan, stamp: str | None = None) -> str | None:
    """Create everything marked ``create``; returns the run timestamp (None if nothing to do)."""
    todo = [a for a in plan.actions if a.state == "create"]
    if not todo:
        return None
    for a in todo:
        _check_dest(plan, a)     # all-or-nothing: check before the first write
    if stamp is None:
        t = datetime.now(timezone.utc)
        while (plan.vault / MIG_DIR / t.strftime("%Y%m%dT%H%M%SZ")).exists():
            t += timedelta(seconds=1)     # two runs in one second
        stamp = t.strftime("%Y%m%dT%H%M%SZ")
    mdir = plan.vault / MIG_DIR / stamp
    if mdir.exists():
        raise MigrateError(f"migration {stamp} already exists")
    _check_dest(plan, Action("manifest", "vault", (MIG_DIR / stamp / "manifest.json").as_posix()))
    created, dirs = [], []
    man = {"schema": 1, "created": stamp, "workspace": str(plan.workspace),
           "vault": str(plan.vault), "state_dir": str(plan.state_dir), "files": created, "dirs": dirs}

    def flush():
        mdir.mkdir(parents=True, exist_ok=True)
        _atomic_json(mdir / "manifest.json", man)

    try:
        for a in todo:
            dest = plan.root_path(a.root) / a.rel
            for d in _new_dirs(plan.root_path(a.root), dest):
                if d not in dirs:
                    dirs.append(d)
            data = a.payload()
            _install(dest, data)
            created.append({"root": a.root, "rel": a.rel, "sha256": sha(data), "kind": a.kind})
        flush()
    except BaseException:
        flush()    # leave a manifest of what did get created, so --undo still works
        raise
    return stamp


def _atomic_json(path: Path, obj) -> None:
    tmp = path.with_name(path.name + f".tmp-{os.getpid()}")
    tmp.write_text(json.dumps(obj, indent=2) + "\n", encoding="utf-8")
    os.replace(tmp, path)


def undo(vault, stamp: str) -> list[str]:
    vt = Path(vault).resolve()
    if not re.fullmatch(r"[0-9TZ]+", stamp or ""):
        raise MigrateError(f"bad timestamp {stamp!r}")
    mfile = vt / MIG_DIR / stamp / "manifest.json"
    if not mfile.is_file():
        raise MigrateError(f"no migration {stamp} in {vt}")
    man = json.loads(mfile.read_text(encoding="utf-8"))
    if man.get("undone"):
        return [f"migration {stamp} was already undone"]
    sd = Path(man["state_dir"])
    if sd.resolve() != sd or str(vt.resolve()) != man["vault"]:
        raise MigrateError("the state dir or vault was redirected (symlink) since the migration; nothing undone")
    ws_real = Path(man["workspace"]).resolve() if man.get("workspace") else None
    for r in (vt.resolve(), sd):
        if ws_real and (r == ws_real or ws_real in r.parents or r in ws_real.parents):
            raise MigrateError("the vault or state dir now overlaps the workspace; nothing undone")
    # validate every path first (symlinks must not lead out of the vault/state dir): all-or-nothing
    for f in man["files"]:
        if f["root"] not in ("vault", "state"):
            raise MigrateError(f"bad manifest entry {f.get('rel')!r}")
        base = (vt if f["root"] == "vault" else sd).resolve()
        p = (vt if f["root"] == "vault" else sd) / f["rel"]
        real = p.parent.resolve()
        if (real != base and base not in real.parents) or p.is_symlink() or ".." in Path(f["rel"]).parts:
            raise MigrateError(f"{f['root']}:{f['rel']} resolves outside its root through a symlink; nothing undone")
    mreal = mfile.parent.resolve()
    if vt.resolve() not in mreal.parents:
        raise MigrateError("the migration folder resolves outside the vault; nothing undone")
    log, kept = [], 0
    for f in reversed(man["files"]):
        base = vt if f["root"] == "vault" else sd
        p = base / f["rel"]
        if not p.exists():
            log.append(f"already gone: {f['root']}:{f['rel']}")
        elif sha(p.read_bytes()) != f["sha256"]:
            log.append(f"KEPT (edited since): {f['root']}:{f['rel']}")
            kept += 1
        else:
            p.unlink()
            log.append(f"removed: {f['root']}:{f['rel']}")
    for d in man.get("dirs", []):
        dp = Path(d)
        if dp.is_symlink() or not any(r == dp.parent.resolve() or r in dp.parent.resolve().parents for r in (vt.resolve(), sd.resolve())):
            continue
        try:
            dp.rmdir()      # only if empty
        except OSError:
            pass
    man["undone"] = True
    man["kept_edited"] = kept
    _atomic_json(mfile, man)
    log.append(f"undo {stamp}: {kept} edited file(s) kept")
    return log
