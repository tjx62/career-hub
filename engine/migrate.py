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
  reached / found date a person must confirm, and every ESTIMATED found date grouped by
  day (each such note also carries ``found_estimated: true``);
* idempotent: a note records the sha256 of its source row (``migrated_from``);
  re-runs skip matches and *report* (never overwrite) anything that differs;
* reversible: ``.career/migration/<ts>/manifest.json`` lists every file created
  with its hash; ``--undo`` removes only files still matching. It also reverses a later
  ``sync-vault --write`` (see ``undo``): only what the sync ledger proves the engine wrote;
* the workspace is only ever read. Anything unrecognised is listed, never dropped.

Standard library only.
"""
from __future__ import annotations

import base64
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
from engine.paths import Home
from engine.tracker import URL_RE, Row, parse_tracker
from engine import tracker_ops, vault_sync
from engine.vault_sync import comp_max_k

MIG_DIR = Path(".career") / "migration"
REVIEW_NAME = "Review - Backfill.md"
SKIP_DIRS = {"__pycache__", ".git", ".ipynb_checkpoints"}
SKIP_SUFFIX = {".py", ".pyc"}      # legacy scripts: reported, not copied
STATE_JSON_GLOB = "*.json"
_SENSITIVE = re.compile(r"negotiat|offer|private|evidence|salary|compensation|floor|ingest|[-_.]state\b"
                        r"|(?<![a-z0-9])comp(?![a-z0-9])|\.json$|\.toml|(?<![\w])[^/\\\s@]+@(?!\d+x\b)[^/\\\s]+\.[a-z]{2,}|%40", re.I)
SHARED_CONFIG_KEYS = {"engine": ("max_pages",), "jobs": ("save_jd",)}     # the only keys the vault may hold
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
    state: str = "create"   # create | replace | same | differs
    prev: bytes | None = None   # state == "replace": the exact bytes being replaced (kept for undo)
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
    estimated: list[tuple[str, str]] = field(default_factory=list)  # (id, estimated found date)
    note_conflicts: list[str] = field(default_factory=list)         # row changed / note edited / id clash
    skipped: list[str] = field(default_factory=list)                # rows NOT converted (blocks --write)
    tracker_warnings: list[str] = field(default_factory=list)       # duplicate url / same role ...
    dest_errors: list[str] = field(default_factory=list)            # unreadable notes already in Jobs/
    unrecognised: list[str] = field(default_factory=list)

    @property
    def blockers(self) -> list[str]:
        """Everything that makes --write refuse: a half-converted tracker must never look done."""
        return ([f"tracker {e}" for e in self.tracker_errors] + [f"vault Jobs/ {e}" for e in self.dest_errors]
                + [f"not converted: {e}" for e in self.skipped])

    def root_path(self, root: str) -> Path:
        return self.vault if root == "vault" else self.state_dir

    def count(self, kind: str, state: str) -> int:
        return sum(1 for a in self.actions if a.kind == kind and a.state == state)

    @property
    def replacing(self) -> list[str]:
        return [a.rel for a in self.actions if a.state == "replace"]


def _check_state_shape(plan: "Plan", p: Path) -> None:
    """Agent state is copied byte for byte; flag a file the agents' contracts would not accept."""
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        plan.unrecognised.append(f"jobs/{p.name} (not valid JSON; copied as is, check it)")
        return
    need = {"ingest-state.json": ("processed_thread_ids", "last_run"),
            "ats-board-state.json": ("boards", "loaded_boards", "last_run")}.get(p.name)
    typed_ok = True
    if p.name == "ingest-state.json" and isinstance(data, dict):
        ids = data.get("processed_thread_ids")
        typed_ok = isinstance(ids, dict) and all(isinstance(v, str) for v in ids.values())
    if need and (not isinstance(data, dict) or any(k not in data for k in need) or not typed_ok):
        plan.unrecognised.append(f"jobs/{p.name} (missing {', '.join(need)}: copied as is, "
                                 "or has the wrong types: copied as is, the agent that owns it must accept it)")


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


_FOUND_LABEL = re.compile(
    r"\b(?:found|posted|seen|discovered|added|first\s+seen|sourced)\b(?:\s+(?:on|date))?\s*[:=\-–]?\s*"
    r"((?:\d{4}-\d{2}-\d{2})|(?:[A-Za-z]{3,9}\.?\s+\d{1,2}(?:st|nd|rd|th)?(?:,?\s+\d{4})?))", re.I)


def _found_text(text: str) -> str:
    """Only a date written DIRECTLY after a 'found/posted/seen...' label (empty when none):
    'not posted, due 2027-01-01' and 'apply by 2027-01-01' are deadlines, not discovery dates."""
    return " ".join(m.group(1) for m in _FOUND_LABEL.finditer(text or ""))


def _parse_date(text: str, ref: date, not_before: date | None = None) -> tuple[date | None, bool]:
    """First date in text -> (date, explicit_iso). 'Dec 2' gets a year relative to ref; with
    `not_before` (e.g. the found date) a yearless date that would land more than a month before it
    moves to the next year ('Jan 2' after a December discovery)."""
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
            try:
                d = d.replace(year=year - 1)
            except ValueError:      # Feb 29 in a non-leap year
                return None, False
        if not m.group(3) and not_before is not None and d < not_before - timedelta(days=31):
            try:
                d = d.replace(year=d.year + 1)
            except ValueError:
                return None, False
        return d, bool(m.group(3))
    return None, False


# ---------------------------------------------------------------- rows -> notes

def _row_hash(row: Row) -> str:
    return sha("\x1f".join(c.strip() for c in row.cells).encode("utf-8"))


def _blank(s: str) -> str:
    s = (s or "").strip()
    return "" if s in ("", "—", "-", "–") or s.casefold() in ("n/a", "na", "none", "tbd", "no", "not applied") else s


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
    # only a LABELLED date counts as the discovery date; "apply by 2027-01-01" in Next action is
    # a deadline, not when the posting was found
    found, explicit = _parse_date(_found_text(row.cells[6] + " | " + notes_cell), refd)
    if found is not None and found > date.fromisoformat(today):
        found, explicit = None, False        # a "found" date in the future is not a discovery date
    found_explicit = found is not None and explicit
    estimated = not explicit
    weak = False
    if found is None:
        found = first_seen or tracker_day
        weak = first_seen is None      # no date in the row, no git history: only the tracker file date
    applied_raw = _blank(row.cells[7])
    _neg_src = re.sub(r"\bno\s+(?:response|reply|answer|callback|update|news|feedback|word)\b"
                      r"|n['\u2019]t\s+(?:hear|heard|select|chosen|choose|respond|reply|get|got|receive|make|pick|move|proceed)"
                      r"|\bnot\s+(?:selected|hired|chosen|moving|proceeding|picked)", " ", applied_raw, flags=re.I)
    negated = bool(re.search(r"\b(?:not|never|no|n/a|deadline|due|by|before)\b|n['\u2019]t\b", _neg_src, re.I))
    # a guessed discovery date (tracker mtime) is never a lower bound for year rollover
    applied_d, _ = (None, False) if negated else _parse_date(
        applied_raw, refd, not_before=found if found_explicit else first_seen)
    applied = applied_d.isoformat() if applied_d else ""
    leftover = ""
    if applied_raw:       # remove only the ONE date that was read; a second date must stay visible
        leftover = _ISO.sub(" ", applied_raw, count=1) if _ISO.search(applied_raw) else _MD.sub(" ", applied_raw, count=1)
    # no date at all, or text/digits beyond the one date we took (two dates, "Nov 7, 25"): keep the
    # original words and ask for review rather than trusting a partial read
    _filler = {"applied", "on", "via", "sent", "submitted", "date", "at", "the", "in", "th", "st", "nd", "rd"}
    _words = [w for w in re.findall(r"[^\W\d_']+|[^\w\s()\-,.:;/']", leftover) if w.lower() not in _filler]
    # a date with words around it ("withdrew after referral") keeps the original text too
    applied_unparsed = bool(applied_raw) and (not applied or bool(re.search(r"\d", leftover)) or bool(_words))
    if applied_d and found > applied_d:
        found, estimated = applied_d, True
    reached, why = _backfill(row, applied)
    if applied_unparsed:
        # never lose a recorded date: it stays in the note body and the review list says so
        if (not negated and schema.stage_rank(reached) < schema.stage_rank("applied")
                and row.status not in ("matrix", "excluded", "hold")):
            reached = "applied"
        extra = f"applied date {vault_sync.redact(applied_raw)!r} not fully understood: check `applied` (original kept in the note body)"
        why = f"{why}; {extra}" if why else extra
    if weak and applied_d is None:
        extra = "found date unknown (guessed from the tracker file date): set it"
        why = f"{why}; {extra}" if why else extra
    comp = _blank(row.cells[3])
    fields: dict = {
        "schema": schema.SCHEMA_VERSION, "id": row.id, "company": vault_sync.redact(row.company),
        "role": vault_sync.redact(row.role),
    }
    lane = vault_sync.redact(_blank(row.cells[4]))
    if lane:
        fields["lane"] = lane
    comp = vault_sync.redact(comp)
    if comp:
        fields["comp"] = comp
        mx = comp_max_k(comp)
        if mx is not None:
            fields["comp_max_k"] = int(mx) if float(mx).is_integer() else mx
    if primary:
        fields["url"] = vault_sync.redact(primary)
    if sightings:
        fields["sightings"] = [vault_sync.redact(u) for u in sightings]
    fields["status"] = row.status
    fields["reached"] = reached
    fields["found"] = found.isoformat()
    if applied:
        fields["applied"] = applied
    fields["updated"] = today
    nxt = vault_sync.redact(_blank(row.cells[6]))
    if nxt and nxt.lower() != "none":
        fields["next"] = nxt
    fields["jd_flag"] = "flagged" if "jd:flagged" in notes_cell.casefold() else "unverified"
    if estimated:
        fields["found_estimated"] = True
    fields["migrated_from"] = _row_hash(row)
    fields["aliases"] = [row.id]
    fields["tags"] = ["job"]
    keep = _blank(notes_cell)
    if applied_unparsed:
        keep = (keep + "\n\n" if keep else "") + f"Applied date as written in the tracker: {applied_raw}"
    clean = vault_sync.redact(keep)
    if clean != keep:    # vault-bound text never carries emails, phones or local paths
        extra = "notes held an email/phone/local path: redacted here, the original is in the old tracker"
        why = f"{why}; {extra}" if why else extra
    body = "## Notes\n\n" + (clean + "\n" if clean else "")
    return fields, body, why, estimated


# ---------------------------------------------------------------- planning

def _is_link(p: Path) -> bool:
    """Symlink, or a Windows junction / any other reparse point."""
    if p.is_symlink():
        return True
    isj = getattr(os.path, "isjunction", None)
    if isj and isj(p):
        return True
    try:
        attrs = getattr(os.lstat(p), "st_file_attributes", 0)
    except OSError as e:
        raise MigrateError(f"cannot inspect {p} ({e.__class__.__name__}); refusing to run") from None
    return bool(attrs & 0x400)      # FILE_ATTRIBUTE_REPARSE_POINT


def _walk_error(e: OSError):
    raise MigrateError(f"cannot inspect {e.filename} ({e.__class__.__name__}); refusing to run")


def assert_no_links(*roots, label: str = "") -> None:
    """Fail closed: refuse if ANY symlink/junction/reparse point exists on the way to a root
    (every existing ancestor, the root itself) or anywhere underneath it. Names the path."""
    for root in roots:
        if root is None:
            continue
        if ".." in Path(root).parts:
            raise MigrateError(f"{root}: '..' in a root path hides what it points through; give a plain path")
        p = Path(os.path.abspath(root))
        for q in [p, *p.parents]:
            if os.path.lexists(q):     # lstat: sees dangling links/junctions too
                if _is_link(q):
                    raise MigrateError(f"symlink/junction at {q} (on the path to {p}); refusing to run")
        if not p.is_dir():
            continue
        for dirpath, dirnames, filenames in os.walk(p, followlinks=False, onerror=_walk_error):
            for name in [*dirnames, *filenames]:
                q = Path(dirpath) / name
                if _is_link(q):
                    raise MigrateError(f"symlink/junction at {q}; refusing to run")


def _walk(root: Path):
    for p in sorted(root.rglob("*")):
        if set(p.relative_to(root).parts[:-1]) & SKIP_DIRS:
            continue
        if p.is_file():
            yield p


def _classify(a: Action) -> None:
    """Fill sha + state by comparing with what is already at the destination."""
    a.sha = sha(a.payload())


def _toml_key(k) -> str:
    k = str(k)
    return k if re.fullmatch(r"[A-Za-z0-9_-]+", k) else json.dumps(k, ensure_ascii=False)


def _toml_val(v) -> str:
    if isinstance(v, bool):
        return "true" if v else "false"
    if isinstance(v, (int, float)):
        return repr(v)
    if isinstance(v, (list, tuple)):
        return "[" + ", ".join(_toml_val(x) for x in v) + "]"
    if isinstance(v, dict):
        return "{" + ", ".join(f"{_toml_key(k)} = {_toml_val(x)}" for k, x in v.items()) + "}"
    return json.dumps(str(v), ensure_ascii=False)


def _toml_dump(tables: dict, top: dict | None = None) -> str:
    out = []
    for k, v in (top or {}).items():
        out.append(f"{_toml_key(k)} = {_toml_val(v)}")
    for name, tbl in tables.items():
        if out:
            out.append("")
        out.append(f"[{_toml_key(name)}]")
        for k, v in tbl.items():
            out.append(f"{_toml_key(k)} = {_toml_val(v)}")
    return "\n".join(out) + "\n"


def make_plan(workspace, vault, state_dir, today: str | None = None) -> Plan:
    assert_no_links(workspace, vault, state_dir)
    ws, vt, sd = Path(workspace).resolve(), Path(vault).resolve(), Path(state_dir).resolve()
    if not (ws / "jobs" / "tracker.md").is_file():
        raise MigrateError(f"{ws}: no jobs/tracker.md (is this a workspace?)")
    def nested(x: Path, y: Path) -> bool:
        return x == y or x in y.parents or y in x.parents
    if nested(ws, vt):
        raise MigrateError("the vault and the workspace must be separate folders (the workspace is never written)")
    if nested(ws, sd):
        raise MigrateError("the state dir and the workspace must be separate folders")
    repo = Path(__file__).resolve().parent.parent
    if nested(repo, sd) or nested(repo, vt):
        raise MigrateError("the vault and the state dir must be outside this engine checkout "
                           "(its public git repo must never hold your data)")
    if nested(sd, vt):
        raise MigrateError("the state dir must be outside the vault (floor, offers and agent state never go in the vault)")
    today = today or datetime.now(timezone.utc).date().isoformat()
    plan = Plan(ws, vt, sd)
    tracker_path = ws / "jobs" / "tracker.md"
    rep = parse_tracker(tracker_path)
    plan.tracker_errors = [f"{c}: {d}" for _, c, d in rep.errors] + [
        f"{c}: {d}" for s, c, d in rep.findings if c == "W-OVERFLOW"]
    plan.tracker_warnings = [f"{c}: {d}" for s, c, d in rep.findings if s == "warning"]
    plan.rows = len(rep.rows)
    tracker_day = datetime.fromtimestamp(tracker_path.stat().st_mtime, timezone.utc).date()
    seen = _first_seen_by_row(ws)

    # ---- rows -> notes
    jobs = vt / "Jobs"
    existing = {}
    if jobs.is_dir():
        didx = jobnote.build_index(jobs)
        # a destination we cannot read could hold one of these ids: never guess around it
        plan.dest_errors = didx.errors + didx.problems + [
            f"duplicate id {k}: {', '.join(p.name for p in v)}" for k, v in didx.duplicate_ids.items()]
        for n in didx.notes:
            existing.setdefault(n.id, n)
    ids_seen: set[str] = set()
    max_n = 0
    for row in rep.rows:
        if not schema.ID_RE.match(row.id) or row.id in ids_seen or row.status not in schema.STATUS_ENUM:
            plan.skipped.append(f"{row.id or '?'}: skipped (bad or duplicate id/status in tracker)")
            continue
        ids_seen.add(row.id)
        max_n = max(max_n, schema.id_number(row.id) or 0)
        fields, body, why, est = build_note(row, tracker_day, seen.get(row.id), today, tracker_day)
        probs = schema.validate(fields)
        if probs:
            plan.skipped.append(f"{row.id}: skipped ({'; '.join(probs)})")
            continue
        if not fields.get("url"):
            plan.no_url.append(row.id)
        if est:
            plan.found_estimated += 1
            plan.estimated.append((row.id, fields["found"]))
        if why:
            plan.review.append((row.id, why))
        have = existing.get(row.id)
        rel = "Jobs/" + jobnote.note_filename(row.id, fields["company"], fields["role"])
        if have is None:
            if (vt / rel).exists():
                plan.skipped.append(f"{row.id}: {rel} exists but is not a readable job note; left alone")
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

    def sensitive(p: Path, base: Path) -> bool:
        return any(_SENSITIVE.search(part) for part in p.relative_to(base).parts)

    res = ws / "resume"
    if res.is_dir():
        for p in _walk(res):
            if p.suffix.lower() in SKIP_SUFFIX:
                plan.unrecognised.append(p.relative_to(ws).as_posix() + " (legacy script, not copied)")
                continue
            if sensitive(p, res):
                plan.unrecognised.append(p.relative_to(ws).as_posix() +
                                         " (private by name: not copied to the vault; move it by hand)")
                known.add(p)
                continue
            add_file("resume", "vault", "Resume/" + p.relative_to(res).as_posix(), p)
    out = ws / "out"
    if out.is_dir():
        for p in _walk(out):
            if sensitive(p, out):
                plan.unrecognised.append(p.relative_to(ws).as_posix() +
                                         " (private by name: not copied to the vault; move it by hand)")
                continue
            add_file("resume", "vault", "Resume/out/" + p.relative_to(out).as_posix(), p)
    jobs_ws = ws / "jobs"
    canary = jobs_ws / "canary-phrases.txt"
    if canary.is_file():
        add_file("canary", "vault", ".career/canary-phrases.txt", canary)
    for p in sorted(jobs_ws.glob(STATE_JSON_GLOB)):
        if p.name == ".vault-sync.json":
            continue     # the sync ledger is rebuilt, never copied (it is keyed by the old vault path)
        add_file("state", "state", p.name, p)
        _check_state_shape(plan, p)
    il = jobs_ws / "ingest-log.md"
    if il.is_file():
        add_file("state", "state", "ingest-log.md", il)
    ev = Home(vt, "vault", sd).evidence_dir.relative_to(sd).as_posix()    # per-vault namespace, as the engine reads it
    for t, dest in (("jd-evidence", ev), ("evidence", ev.rsplit("/", 1)[0] + "/evidence")):
        if (jobs_ws / t).is_dir():
            for p in _walk(jobs_ws / t):
                add_file("state", "state", f"{dest}/{p.relative_to(jobs_ws / t).as_posix()}", p)
    if (ws / "offers").is_dir():
        for p in _walk(ws / "offers"):
            add_file("state", "state", "offers/" + p.relative_to(ws / "offers").as_posix(), p)
    vs_ledger = jobs_ws / ".vault-sync.json"
    if vs_ledger.exists():
        known.add(vs_ledger)   # discarded on purpose: the ledger is rebuilt

    # ---- career.toml split
    cfg_path = ws / "career.toml"
    if cfg_path.is_file():
        known.add(cfg_path)
        cfg = tomllib.loads(cfg_path.read_text(encoding="utf-8"))
        # the vault is committed: only these named, harmless keys may go there; every other key
        # (an email, a floor, anything unknown) stays in the local config
        scalar = lambda v: isinstance(v, (bool, int, float, str))     # a nested table never rides along
        shared_ok = {"save_jd": lambda v: isinstance(v, bool),
                     "max_pages": lambda v: isinstance(v, int) and not isinstance(v, bool) and 1 <= v <= 20}
        shared = {t: {k: v for k, v in cfg[t].items() if k in keys and scalar(v) and shared_ok[k](v)}
                  for t, keys in SHARED_CONFIG_KEYS.items() if isinstance(cfg.get(t), dict)}
        shared = {t: v for t, v in shared.items() if v}
        local = {k: v for k, v in cfg.items() if isinstance(v, dict) and k not in SHARED_CONFIG_KEYS}
        for t, keys in SHARED_CONFIG_KEYS.items():
            if isinstance(cfg.get(t), dict):
                rest = {k: v for k, v in cfg[t].items()
                        if k not in keys or not (scalar(v) and shared_ok[k](v))}
                if rest:
                    local[t] = rest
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
    for _n in existing.values():          # ids already in the destination are used too
        try:
            max_n = max(max_n, schema.id_number(_n.id) or 0)
        except ValueError:
            plan.dest_errors.append(f"{_n.id[:20]}...: not a usable job id")
    want = {"schema": schema.SCHEMA_VERSION, "next_id": max_n + 1}
    a = Action("schema", "vault", ".career/schema.json", data=json.dumps(want, indent=2).encode() + b"\n")
    _classify(a)
    if (vt / a.rel).exists():
        prev = (vt / a.rel).read_bytes()
        try:
            cur = json.loads(prev.decode("utf-8"), object_pairs_hook=tracker_ops._no_dup_keys)
        except ValueError:
            cur = None
        if not isinstance(cur, dict):
            a.state = "differs"
            plan.skipped.append(".career/schema.json is not a JSON object (the id counter cannot be trusted; fix it by hand)")
        elif "next_id" in cur and not (isinstance(cur["next_id"], int) and not isinstance(cur["next_id"], bool)
                                       and cur["next_id"] >= 1):
            a.state = "differs"
            plan.skipped.append(".career/schema.json: next_id is not a positive whole number (the id counter "
                                "cannot be trusted; fix it first)")
        elif cur.get("schema") not in (None, schema.SCHEMA_VERSION):
            a.state = "differs"
            plan.note_conflicts.append(".career/schema.json has an unsupported schema version; kept (the id "
                                       "counter was NOT written: resolve it before adding jobs)")
            plan.skipped.append(".career/schema.json: unsupported schema version (the id counter cannot be written)")
        elif isinstance(cur.get("next_id"), int) and not isinstance(cur["next_id"], bool) \
                and cur["next_id"] >= want["next_id"]:
            a.state = "same"       # an equal or higher counter already protects every migrated id
        else:
            # the shipped template has no counter (or a lower one): raise it, keep the other keys
            a.data = json.dumps({**cur, **want}, indent=2).encode() + b"\n"
            a.sha, a.state, a.prev = sha(a.data), "replace", prev
    plan.actions.append(a)
    if plan.review or plan.estimated:
        rv = Action("review", "vault", REVIEW_NAME, data=render_review(plan, rep.rows).encode("utf-8"))
        _classify(rv)
        if (vt / REVIEW_NAME).exists():
            rv.state = "same" if sha((vt / REVIEW_NAME).read_bytes()) == rv.sha else "differs"
        plan.actions.append(rv)
    return plan


def render_review(plan: Plan, rows: list[Row]) -> str:
    by_id = {r.id: r for r in rows}

    def link(jid: str) -> tuple[str, str]:
        r = by_id.get(jid)
        co, ro = (vault_sync.redact(r.company), vault_sync.redact(r.role)) if r else ("", "")
        # Obsidian resolves links by file name, not by `aliases`: link the real (redacted) stem
        stem = jobnote.note_filename(jid, co, ro)[:-3] if r else jid
        return f"[[{stem}|{jid}]]", (f"{co} - {ro}" if r else "")

    lines = [
        "# Career Backfill Review", "",
        "Written by `career migrate`. These jobs need a judgement call the tracker could not give:",
        "fill the `outcome` (not-selected, ghosted, withdrew, accepted, declined; blank while the job is",
        "still active), confirm `reached`, and check the `found` date. Edit the job notes, tick the box here.", "",
    ]
    if plan.estimated:
        by_day: dict[str, list[str]] = {}
        for jid, day in plan.estimated:
            by_day.setdefault(day, []).append(jid)
        lines += [f"## Estimated found dates ({len(plan.estimated)} jobs on {len(by_day)} day(s))", "",
                  "The tracker did not record when these were found, so `found` was taken from the tracker's git",
                  "history or its file date. Each of these notes has `found_estimated: true`. If a whole day is",
                  "right, delete that line from its notes; if not, set the real `found` date and delete the line.",
                  "The Pipeline report leaves estimated jobs out of its 30/90-day windows until then.", ""]
        for day in sorted(by_day):
            ids = by_day[day]
            lines.append(f"- [ ] **{day}** ({len(ids)} job{'s' if len(ids) != 1 else ''}): "
                         + ", ".join(link(j)[0] for j in ids))
        lines.append("")
    if plan.review:
        if plan.estimated:
            lines += ["## Other review items", ""]
        for jid, why in plan.review:
            ln, label = link(jid)
            lines.append(f"- [ ] {ln} {label}: {why}")
    return "\n".join(lines).rstrip("\n") + "\n"


# ---------------------------------------------------------------- report

def format_plan(plan: Plan, write: bool) -> str:
    def c(kind, st="create"):
        return plan.count(kind, st)
    L = [f"career migrate: {'WRITE' if write else 'dry-run (nothing written; pass --write to apply)'}",
         f"  from   : {plan.workspace}", f"  vault  : {plan.vault}", f"  state  : {plan.state_dir}", "",
         f"tracker rows: {plan.rows}"]
    for e in plan.tracker_errors:
        L.append(f"  [ERROR] tracker {e}")
    for e in plan.dest_errors:
        L.append(f"  [ERROR] vault Jobs/ {e}")
    for e in plan.skipped:
        L.append(f"  [ERROR] not converted: {e}")
    for w in plan.tracker_warnings:
        L.append(f"  [warning] tracker {w}")
    L += [f"job notes  : create {c('note')}, already migrated {c('note', 'same')}, kept (differs) {c('note', 'differs')}",
          f"  rows without a url : {len(plan.no_url)}" + (f" ({', '.join(plan.no_url)})" if plan.no_url else ""),
          f"  found date estimated: {plan.found_estimated}"]
    for k, label in (("resume", "resume files -> vault Resume/"), ("canary", "canary file -> vault .career/"),
                     ("config", "config files"), ("state", "state files -> local state dir (never the vault)")):
        L.append(f"{label}: create {c(k)}, same {c(k, 'same')}, differs (kept) {c(k, 'differs')}")
    for rel in plan.replacing:
        L.append(f"  will update {rel} (the id counter; the previous content is kept in the manifest for --undo)")
    if plan.estimated:
        days: dict[str, int] = {}
        for _, d in plan.estimated:
            days[d] = days.get(d, 0) + 1
        L.append(f"estimated found dates, by day ({REVIEW_NAME} lists them to confirm a day at once):")
        L += [f"  {d}: {n} job(s)" for d, n in sorted(days.items())]
    L.append(f"backfill review rows: {len(plan.review)}" + (f" ({REVIEW_NAME})" if plan.review or plan.estimated else ""))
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

def _mode_for(a: "Action") -> int | None:
    """Private data keeps (at most) its source's permissions; anything going to the state dir is 0600."""
    if a.root == "state":
        return 0o600
    try:
        return (a.src.stat().st_mode & 0o777) if a.src is not None else None
    except OSError:
        return None


def _install(dest: Path, data: bytes, mode: int | None = None) -> None:
    """Create dest atomically; never overwrite. A failed fallback write leaves no stub behind."""
    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_name(f"{dest.name}.tmp-{os.getpid()}-{uuid.uuid4().hex[:8]}")
    try:
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
            f.write(data)
            f.flush()
            os.fsync(f.fileno())
        if mode is not None:
            try:
                os.chmod(tmp, mode)
            except OSError:
                pass
        try:
            os.link(tmp, dest)
        except FileExistsError:
            raise MigrateError(f"{dest}: appeared while migrating; left alone") from None
        except OSError:
            fd = os.open(dest, os.O_CREAT | os.O_EXCL | os.O_WRONLY, mode if mode is not None else 0o600)   # no hard links here
            try:
                with os.fdopen(fd, "wb") as f:
                    f.write(data)
                    f.flush()
                    os.fsync(f.fileno())
            except BaseException:
                try:
                    dest.unlink()      # we created it a moment ago: never leave a truncated file
                except OSError:
                    pass
                raise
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


def apply_plan(plan: Plan, stamp: str | None = None) -> str | None:
    """Create everything marked ``create``; returns the run timestamp (None if nothing to do).

    The manifest is written BEFORE each file is installed (and rewritten after), so a crash or
    kill at any point still leaves a journal --undo can replay (a listed file that never
    appeared is simply "already gone"; one that differs from its recorded hash is kept)."""
    todo = [a for a in plan.actions if a.state in ("create", "replace")]
    if not todo:
        return None
    assert_no_links(plan.workspace, plan.vault, plan.state_dir)     # again right before the first write
    base = plan.vault / MIG_DIR
    pre_dirs = _new_dirs(plan.vault, base / "x")     # .career/ and .career/migration/ if we are the ones making them
    base.mkdir(parents=True, exist_ok=True)
    if stamp is None:
        t = datetime.now(timezone.utc)
        while True:        # mkdir is the exclusive reservation: two runs in one second cannot share it
            stamp = t.strftime("%Y%m%dT%H%M%SZ")
            try:
                (base / stamp).mkdir()
                break
            except FileExistsError:
                t += timedelta(seconds=1)
    else:
        try:
            (base / stamp).mkdir()
        except FileExistsError:
            raise MigrateError(f"migration {stamp} already exists") from None
    mdir = base / stamp
    created, dirs = [], list(pre_dirs)
    man = {"schema": 2, "created": stamp, "workspace": str(plan.workspace),
           "vault": str(plan.vault), "state_dir": str(plan.state_dir), "files": created, "dirs": dirs,
           "sync_baseline": _sync_baseline(plan.state_dir, plan.vault)}

    def flush():
        _atomic_json(mdir / "manifest.json", man)

    flush()
    try:
        for a in todo:
            dest = plan.root_path(a.root) / a.rel
            for d in _new_dirs(plan.root_path(a.root), dest):
                if d not in dirs:
                    dirs.append(d)
            data = a.payload()
            entry = {"root": a.root, "rel": a.rel, "sha256": sha(data), "kind": a.kind}
            if a.state == "replace":
                entry["replaced_sha256"] = sha(a.prev)
                entry["prev_b64"] = base64.b64encode(a.prev).decode("ascii")
            created.append(entry)
            flush()                      # journal first ...
            if a.state == "replace":
                try:
                    jobnote.atomic_write(dest, data, expect=a.prev)
                except jobnote.ConflictError:
                    raise MigrateError(f"{a.rel}: changed while migrating; left alone") from None
            else:
                _install(dest, data, mode=_mode_for(a))     # ... then the file
            entry["installed"] = True    # only now is the file ours to remove on --undo
            flush()
        flush()
    except BaseException:
        flush()    # leave a manifest of what did get created, so --undo still works
        raise
    return stamp


def _sync_baseline(sd: Path, vt: Path) -> dict:
    """What the sync ledger already said about this vault BEFORE the migration: `--undo` must
    never reverse a sync that predates it. {} = no ledger; {"unreadable": true} = cannot tell."""
    lp = sd / ".vault-sync.json"
    if not lp.is_file():
        return {}
    try:
        sec = vault_sync.Ledger(lp, vt).section
        base = json.loads(json.dumps({k: sec.get(k, {}) for k in ("files", "created", "companies")}))
        for rel, e in base["companies"].items():      # the note as it is now: a later sync can be reversed to it
            p = vt / rel
            if p.is_file() and sha(p.read_bytes()) == e.get("after"):
                e["snapshot_b64"] = base64.b64encode(p.read_bytes()).decode("ascii")
        return base
    except (OSError, ValueError, AttributeError, TypeError):
        return {"unreadable": True}


def _atomic_json(path: Path, obj) -> None:
    tmp = path.with_name(path.name + f".tmp-{os.getpid()}")
    with open(tmp, "wb") as f:
        f.write((json.dumps(obj, indent=2) + "\n").encode("utf-8"))
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)


def undo(vault, stamp: str) -> list[str]:
    assert_no_links(vault)        # the argument as given, before any '..' is collapsed
    vt = Path(os.path.abspath(vault))
    if not re.fullmatch(r"[0-9TZ]+", stamp or ""):
        raise MigrateError(f"bad timestamp {stamp!r}")
    mfile = vt / MIG_DIR / stamp / "manifest.json"
    if not mfile.is_file():
        raise MigrateError(f"no migration {stamp} in {vt}")
    assert_no_links(vt)
    man = json.loads(mfile.read_text(encoding="utf-8"))
    sd = Path(man["state_dir"])
    assert_no_links(vt, sd, man.get("workspace"))
    if man.get("undone"):
        return [f"migration {stamp} was already undone"]
    if str(vt.resolve()) != man["vault"]:
        raise MigrateError("this is not the vault that was migrated; nothing undone")
    assert_no_links(vt, sd, man.get("workspace"))
    ws_real = Path(man["workspace"]).resolve() if man.get("workspace") else None
    for r in (vt.resolve(), sd):
        if ws_real and (r == ws_real or ws_real in r.parents or r in ws_real.parents):
            raise MigrateError("the vault or state dir now overlaps the workspace; nothing undone")
    for f in man["files"]:
        if f["root"] not in ("vault", "state") or ".." in Path(f["rel"]).parts or Path(f["rel"]).is_absolute():
            raise MigrateError(f"bad manifest entry {f.get('rel')!r}; nothing undone")
    log, kept = [], 0
    for f in reversed(man["files"]):
        base = vt if f["root"] == "vault" else sd
        p = base / f["rel"]
        if f.get("undone"):
            log.append(f"already undone: {f['root']}:{f['rel']}")
        elif f.get("installed") is False or (man.get("schema", 1) >= 2 and not f.get("installed")):
            log.append(f"never installed (interrupted run), left alone: {f['root']}:{f['rel']}")
        elif not p.exists():
            log.append(f"already gone: {f['root']}:{f['rel']}")
        else:
            with jobnote._process_lock(p):         # same per-file lock the writers take
                data = p.read_bytes() if p.exists() else None
                if data is None:
                    log.append(f"already gone: {f['root']}:{f['rel']}")
                elif sha(data) != f["sha256"]:
                    log.append(f"KEPT (edited since): {f['root']}:{f['rel']}")
                    kept += 1
                elif f.get("prev_b64") is not None:      # a file we replaced: put back what was there
                    jobnote.atomic_write(p, base64.b64decode(f["prev_b64"]), expect=data)
                    f["undone"] = True       # journalled below if anything is kept, so a retry skips it
                    log.append(f"restored: {f['root']}:{f['rel']}")
                else:
                    p.unlink()
                    f["undone"] = True
                    log.append(f"removed: {f['root']}:{f['rel']}")
    kept += _undo_sync(vt, sd, log, man.get("sync_baseline"))
    # the manifest has done its job: remove it (and its timestamp folder) unless something was
    # kept, in which case it stays so `--undo` can be run again once you have dealt with that file
    if kept == 0:
        try:
            mfile.unlink()
            log.append(f"removed: vault:{MIG_DIR.as_posix()}/{stamp}/manifest.json")
        except OSError:
            pass
        for d in (mfile.parent, mfile.parent.parent):
            try:
                d.rmdir()      # only if empty
            except OSError:
                break
    dirs = sorted({Path(d) for d in man.get("dirs", [])}, key=lambda q: len(q.parts), reverse=True)
    for dp in dirs:
        if not any(r in dp.parents for r in (vt, sd)):
            continue
        try:
            dp.rmdir()      # only if empty
        except OSError:
            pass
    if kept:
        man["kept_edited"] = kept
        _atomic_json(mfile, man)
        log.append(f"undo {stamp}: {kept} edited file(s) kept; the manifest stays so --undo can be re-run")
    else:
        log.append(f"undo {stamp}: complete")
    return log


def _rmdirs_up(start: Path, stop: Path) -> None:
    """Remove now-empty folders from `start` up to (never including) `stop`."""
    p = start
    while p != stop and stop in p.parents:
        try:
            p.rmdir()
        except OSError:
            return
        p = p.parent


def _undo_sync(vt: Path, sd: Path, log: list[str], baseline: dict | None) -> int:
    """Reverse what a later ``sync-vault --write`` did, using ONLY the sync ledger as proof:

    * generated files (dashboard, Jobs.base, Ingest Log mirror, Reports/*.svg): removed when the
      ledger says sync created them and they still hash to what it wrote; an edited one is KEPT;
      one that existed before sync (e.g. the vault skeleton's Jobs.base) is left alone;
    * Companies notes' managed blocks: the note as it was before sync is restored, when the note
      still hashes to what sync wrote (else KEPT);
    * the ledger itself (state dir ``.vault-sync.json``): the entries undone are dropped; the
      vault's section, and the file, go only when nothing else is left in them.
    Only syncs AFTER the migration are reversed: the manifest records what the ledger held
    before it (``sync_baseline``); an entry already there (or a manifest from before this was
    recorded) is left alone and reported.
    A ledger entry never proves a file we cannot hash-match, so nothing else is touched.
    Left behind on purpose: git history of the vault (backup commits), and the removed
    ``Job Pipeline.md`` (retired by sync; it is in git history)."""
    lp = sd / ".vault-sync.json"
    if not lp.is_file():
        return 0
    if baseline is None or baseline.get("unreadable"):
        log.append("left alone: state:.vault-sync.json and generated files (this manifest does not record the "
                   "sync state before the migration, so a sync that predates it cannot be told apart)")
        return 0
    try:
        led = vault_sync.Ledger(lp, vt)
    except (OSError, ValueError, AttributeError):
        log.append(f"left alone: state:.vault-sync.json (unreadable, cannot prove what sync wrote)")
        return 0
    sec, kept = led.section, 0

    def safe(rel: str) -> bool:
        return not (".." in Path(rel).parts or Path(rel).is_absolute())

    created, emptied = sec.get("created", {}), []
    for rel in sorted(sec.get("files", {})):
        digest, p = sec["files"][rel], vt / rel
        if not safe(rel):
            continue
        if rel in baseline.get("files", {}):
            if baseline["files"][rel] == digest:
                log.append(f"left (synced before the migration): vault:{rel}")
            elif p.is_file() and sha(p.read_bytes()) == digest:
                log.append(f"left (regenerated by a later sync-vault from the migrated notes): vault:{rel}; "
                           "run sync-vault --write to refresh it")
            else:
                log.append(f"KEPT (edited since sync-vault): vault:{rel}")
                kept += 1
            continue
        if not p.is_file():
            led.forget(rel)
            continue
        if not created.get(rel):
            log.append(f"left (sync-vault did not create it): vault:{rel}")
            led.forget(rel)
            continue
        with jobnote._process_lock(p):
            data = p.read_bytes() if p.exists() else None
            if data is None:
                led.forget(rel)
            elif sha(data) != digest:
                log.append(f"KEPT (edited since sync-vault): vault:{rel}")
                kept += 1
            else:
                p.unlink()
                led.forget(rel)
                log.append(f"removed: vault:{rel}")
                emptied.append(p.parent)
    for d in sorted(set(emptied), key=lambda q: len(q.parts), reverse=True):
        _rmdirs_up(d, vt)      # folders sync made, now empty (the file lock may leave a lock file: not ours to keep)
    comps = sec.get("companies", {})
    for rel in sorted(comps):
        e, p = comps[rel], vt / rel
        if rel in baseline.get("companies", {}):
            b = baseline["companies"][rel]
            if b.get("after") == e.get("after"):
                log.append(f"left (synced before the migration): vault:{rel}")
            elif b.get("after") not in e.get("inputs", []):
                # the note was changed by someone else between the migration and a later sync (which kept
                # those changes): restoring the migration-time copy would drop them
                log.append(f"KEPT (changed outside sync-vault after the migration): vault:{rel}")
                kept += 1
            elif b.get("snapshot_b64") and p.is_file():
                with jobnote._process_lock(p):      # a later sync changed it: back to the note as migrated
                    data = p.read_bytes()
                    if sha(data) != e.get("after"):
                        log.append(f"KEPT (edited since sync-vault): vault:{rel}")
                        kept += 1
                    else:
                        jobnote.atomic_write(p, base64.b64decode(b["snapshot_b64"]), expect=data)
                        comps[rel] = {k: b[k] for k in ("after", "prev_b64") if k in b}
                        log.append(f"restored (as it was when migrated): vault:{rel}")
            else:
                log.append(f"left (changed by a later sync-vault, no snapshot): vault:{rel}")
            continue
        if not safe(rel) or not p.is_file():
            comps.pop(rel)
            continue
        with jobnote._process_lock(p):
            data = p.read_bytes()
            if sha(data) != e.get("after"):
                log.append(f"KEPT (edited since sync-vault): vault:{rel}")
                kept += 1
            else:
                jobnote.atomic_write(p, base64.b64decode(e["prev_b64"]), expect=data)
                comps.pop(rel)
                log.append(f"restored (managed block as before sync-vault): vault:{rel}")
    if not sec.get("files") and not comps:
        led.data["vaults"].pop(led.vault_key, None)
    elif sec.get("files") or comps:
        led.section["created"] = {k: v for k, v in sec.get("created", {}).items() if k in sec.get("files", {})}
    if not led.data["vaults"]:
        try:
            lp.unlink()
            log.append("removed: state:.vault-sync.json")
        except OSError:
            pass
    else:
        led.save()
    return kept
