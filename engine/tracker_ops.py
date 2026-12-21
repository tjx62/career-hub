#!/usr/bin/env python3
"""Job operations for the career-hub CLI (plan D9): `add`, `status`, `outcome`.

Jobs live as one note each under ``<vault>/Jobs/`` (engine/jobnote.py); the
legacy tracker table (engine/tracker.py) is frozen and read-only (``migrate``).

- add allocates the next ``J-###``, enforces the dedupe key
  (normalized company | normalized title | canonical ATS URL), blocks excluded
  employers (fail-closed settings), warns on below-floor comp, and creates the note.
- status validates the enum, moves ``reached`` up (never down) and stamps
  ``updated`` always and ``applied`` the first time the job reaches applied or later.
- outcome records how a job ended (validated) and closes it (status ``closed``,
  ``closed`` date) unless it is already closed/excluded.
"""
from __future__ import annotations

import json
import os
import re
from datetime import date
from pathlib import Path

from engine import jobnote, schema
from engine.tracker import STATUS_ENUM

APPLIED_OR_LATER = ("applied", "screen", "interview", "offer")
TERMINAL = ("closed", "excluded")


class OpsError(RuntimeError):
    """Refusal (dedupe hit, excluded employer, malformed note, unknown id...)."""


class Folded(OpsError):
    """``add`` met a job it already has and recorded the sighting there instead (not a failure).
    ``jid`` is the existing job; ``added`` is False when that sighting was already on the note."""

    def __init__(self, jid: str, url: str, added: bool):
        self.jid, self.url, self.added = jid, url, added
        super().__init__(f"folded into {jid}: sighting {'recorded' if added else 'already on the note'}")


_HTTP_URL = re.compile(r"^https?://\S+$", re.I)


def _seen_at(url: str | None) -> str | None:
    """A discovery URL for ``sightings``: http(s) only, redacted like all vault-bound text."""
    if not url or not url.strip():
        return None
    from engine import vault_sync
    u = jobnote.canonical_url(vault_sync.redact(url.strip()))
    if not _HTTP_URL.match(u):
        raise OpsError(f"--seen-at must be an http(s) URL, got {url!r}")
    return u


def add_sighting(vault: Path, jid: str, url: str) -> bool:
    """Record ``url`` in a job's ``sightings``. Returns False (and writes nothing) when the URL is
    already the job's url or one of its sightings."""
    u = _seen_at(url)
    added = []

    def build(note):
        have = [str(x) for x in (note.fields.get("sightings") or [])]
        known = {jobnote.canonical_url(x) for x in have} | {jobnote.canonical_url(str(note.fields.get("url") or ""))}
        if u in known:
            return {}
        added.append(u)
        return {"sightings": have + [u]}

    _update(vault, jid, build)
    return bool(added)


def jobs_dir(vault: Path) -> Path:
    """The vault's Jobs/ folder. A link there could point the notes into the public checkout."""
    jd = Path(vault) / "Jobs"
    repo = Path(os.path.realpath(Path(__file__).resolve().parent.parent))
    real = Path(os.path.realpath(jd))
    if real == repo or repo in real.parents:
        raise OpsError(f"{jd} resolves into the engine checkout (a public repo); point it somewhere private")
    return jd


def _no_dup_keys(pairs):
    """json object_pairs_hook: two copies of a key make the counter ambiguous, so refuse."""
    d = {}
    for k, v in pairs:
        if k in d:
            raise ValueError(f"duplicate key {k!r}")
        d[k] = v
    return d


def _today(on_date: str | None) -> str:
    d = on_date or date.today().isoformat()
    if not schema.valid_date(d):
        raise OpsError(f"date {d!r} is not a real YYYY-MM-DD date")
    return d


def _stage(status: str) -> str | None:
    """Ladder stage a status stands for (matrix = found)."""
    return "found" if status == "matrix" else (status if status in schema.REACHED_ENUM else None)


def next_reached(current: str | None, status: str) -> str | None:
    """Monotonic `reached`; a job that only sits in hold/closed/excluded has at least `found`."""
    out = schema.bump_reached(current, _stage(status) or "")
    return out or "found"


def _index(vault: Path, strict: bool = False) -> jobnote.Index:
    """``strict`` (used by add) also refuses schema violations anywhere in Jobs/, so a job is
    never added to a vault that `sync-vault` would refuse to read."""
    idx = jobnote.build_index(jobs_dir(vault))
    bad = idx.errors + [f"duplicate id {k}: {', '.join(p.name for p in v)}"
                        for k, v in idx.duplicate_ids.items()]
    if strict:
        bad += idx.problems
    if bad:
        raise OpsError("Jobs/ has errors; fixing is required first:\n  " + "\n  ".join(bad))
    return idx


def _find(idx: jobnote.Index, jid: str) -> jobnote.Note:
    n = idx.by_id(jid)
    if n is None:
        raise OpsError(f"{jid} not found (have {len(idx.notes)} jobs)")
    return n


def has_counter(vault: Path) -> bool:
    """True once `.career/schema.json` carries a next_id (written by migrate, or set by hand)."""
    try:
        data = json.loads((Path(vault) / ".career" / "schema.json").read_text(encoding="utf-8"), object_pairs_hook=_no_dup_keys)
        return isinstance(data.get("next_id"), int) and not isinstance(data.get("next_id"), bool)
    except (OSError, ValueError, AttributeError):
        return False


def counter_floor(vault: Path) -> int:
    """The id counter in .career/schema.json (next_id - 1), left by `career migrate` and raised by
    every `add`: ids below it were used once and must never be reissued, even if their notes are
    gone or the vault moved to another machine. A counter file that cannot be read is an error."""
    f = Path(vault) / ".career" / "schema.json"
    if not f.exists():
        return 0
    try:
        data = json.loads(f.read_text(encoding="utf-8"), object_pairs_hook=_no_dup_keys)
    except (OSError, ValueError):
        raise OpsError(f"{f} is not readable JSON; fix or restore it (it holds the id counter)") from None
    if not isinstance(data, dict):
        raise OpsError(f"{f} is not a JSON object; fix or restore it (it holds the id counter)")
    if data.get("schema") not in (None, schema.SCHEMA_VERSION):
        raise OpsError(f"{f}: unsupported schema {data.get('schema')!r}")
    if "next_id" not in data:
        return 0
    n = data["next_id"]
    if isinstance(n, bool) or not isinstance(n, int) or n < 1:
        raise OpsError(f"{f}: next_id must be a positive whole number, not {n!r}")
    return n - 1


def _bump_counter(vault: Path, number: int) -> None:
    """Record that `number` was issued: next_id only ever goes up (travels with the vault)."""
    f = Path(vault) / ".career" / "schema.json"
    try:
        f.parent.mkdir(parents=True, exist_ok=True)
        with jobnote._process_lock(f):        # re-read under the lock: the counter only ever goes up
            data = json.loads(f.read_text(encoding="utf-8"), object_pairs_hook=_no_dup_keys) if f.exists() else {}
            if not isinstance(data, dict):
                return
            cur = data.get("next_id")
            if isinstance(cur, int) and not isinstance(cur, bool) and cur > number:
                return
            data = {"schema": schema.SCHEMA_VERSION, **data, "next_id": number + 1}
            jobnote.atomic_write(f, (json.dumps(data, indent=2) + "\n").encode("utf-8"))
    except (OSError, ValueError, jobnote.JobNoteError):
        print("warning: could not update the id counter in .career/schema.json "
              "(the id is still protected by the note and this machine's claim)", file=__import__("sys").stderr)


def next_id(vault: Path, locks_dir: Path) -> str:
    """Read-only preview of the id the next `add` will try (the same rule as the allocator)."""
    idx = _index(vault, strict=True)
    return schema.format_id(jobnote.next_number(idx, locks_dir, counter_floor(vault)))


def add_job(vault: Path, locks_dir: Path, company: str, role: str, comp: str, lane: str,
            url: str, status: str = "matrix", notes: str = "", next_action: str = "",
            settings=None, comp_floor_k: float | None = None, force: bool = False,
            on_date: str | None = None, jd_flag_for=None, source: str = "manual",
            seen_at: str | None = None) -> tuple[str, list[str]]:
    """Create a job note. Returns (id, warnings). Raises OpsError on refusal.
    ``source``: how the posting entered (schema.SOURCE_ENUM). ``seen_at``: where it was found (an
    aggregator or alert link), kept in ``sightings``; when the job already exists, the sighting is
    recorded on it and ``Folded`` is raised instead of the dedupe refusal.
    ``jd_flag_for``: callable(new_id) -> clean|flagged|unverified, the posting-hygiene verdict of a
    scan made before the note existed; without it the note starts as an explicit ``unverified``."""
    from engine.settings import Settings

    if status not in STATUS_ENUM:
        raise OpsError(f"status {status!r} not in enum {STATUS_ENUM}")
    if source not in schema.SOURCE_ENUM:
        raise OpsError(f"source {source!r} not in enum {schema.SOURCE_ENUM}")
    seen = _seen_at(seen_at)
    today = _today(on_date)
    jd = jobs_dir(vault)
    jd.mkdir(parents=True, exist_ok=True)
    if not isinstance(settings, Settings):
        # fail closed: exclusions live in Career Settings.md; an add without them is refused
        raise OpsError("add needs the parsed Career Settings (never_work_for must apply); "
                       "none was given")
    idx = _index(vault, strict=True)
    warnings: list[str] = []

    from engine import vault_sync     # vault-bound text never carries e-mails, phones or local paths
    company, role, url = (vault_sync.redact(x or "") for x in (company, role, url))
    next_action = vault_sync.redact(next_action or "")
    comp, lane, notes = (vault_sync.redact(x or "") for x in (comp, lane, notes))
    dup = idx.find_duplicate(company, role, url)
    if dup and seen:
        raise Folded(dup.id, seen, add_sighting(vault, dup.id, seen))
    if dup:
        raise OpsError(f"dedupe: {dup.id} already covers {company!r} / {role!r} / {url} — "
                       "fold the new sighting into that job's notes instead (do not add)")
    for s in idx.similar(company, role):
        warnings.append(f"{s.id} has the same company and role at a different URL "
                        "(added anyway; check it is not the same posting)")
    tier = settings.tier(company)
    if tier == "never" and not force:
        raise OpsError(f"{company!r} matches never_work_for (tier=never); refusing to add "
                       "unless --force")
    if tier in ("hold", "avoid"):
        warnings.append(f"tier={tier} per settings — deprioritized (added anyway)")
    comp_max = schema.comp_max_k(comp or "")
    if comp_max is not None and comp_floor_k is not None and comp_max < comp_floor_k:
        # the floor itself is private and this text reaches agent logs / chat: never print it
        warnings.append(f"posted comp max ${comp_max:g}K is below the configured floor "
                        "(job added; consider excluding)")

    new_id = "J-000"  # placeholder: validate before claiming a real id
    fields: dict = {
        "schema": schema.SCHEMA_VERSION, "id": new_id, "company": company.strip(),
        "role": role.strip(), "lane": lane, "comp": comp,
        "comp_max_k": (int(comp_max) if comp_max is not None and comp_max == int(comp_max)
                       else comp_max),
        "url": jobnote.canonical_url(url), "status": status,
        "reached": next_reached(None, status), "found": today, "updated": today,
        "next": next_action or f"liveness check same-day, then tailor; canonical apply URL: {url}",
        "source": source,
    }
    if seen and seen != jobnote.canonical_url(url):
        fields["sightings"] = [seen]
    if status in APPLIED_OR_LATER:
        fields["applied"] = today
    if status in TERMINAL:
        fields["closed"] = today
    fields = {k: v for k, v in fields.items() if v is not None}
    problems = schema.validate(fields)
    if problems:
        raise OpsError("refusing to create an invalid job note: " + "; ".join(problems))
    new_id = jobnote.allocate_id(idx, locks_dir, floor=counter_floor(vault))
    fields["id"] = new_id
    flag = jd_flag_for(new_id) if jd_flag_for else "unverified"
    fields["jd_flag"] = flag if flag in schema.JD_FLAG_ENUM else "unverified"
    body = f"\n## Notes\n\n{notes.strip()}\n" if notes and notes.strip() else ""
    path = jd / jobnote.note_filename(new_id, company, role)
    try:
        jobnote.create_note(path, fields, body)
    except jobnote.JobNoteError as e:
        raise OpsError(str(e)) from None
    _bump_counter(vault, schema.id_number(new_id) or 0)
    return new_id, warnings


def _update(vault: Path, jid: str, build) -> tuple[jobnote.Note, jobnote.Note]:
    idx = _index(vault)
    before = _find(idx, jid)
    if not (before.path.name.startswith(f"{jid} ") or before.path.name == f"{jid}.md"):
        raise OpsError(f"{before.path.name}: file name does not start with its id {jid}; "
                       "rename the file or fix `id` first")
    bad = [pr for pr in schema.validate(before.fields)]
    if bad:
        raise OpsError(f"{before.path.name} fails the schema; fix it first: " + "; ".join(bad))
    try:
        after = jobnote.update_note(before.path, build, expected_rev=before.rev)
    except jobnote.JobNoteError as e:
        raise OpsError(str(e)) from None
    return before, after


def set_status(vault: Path, jid: str, state: str, on_date: str | None = None,
               next_action: str | None = None, precheck=None) -> tuple[str, str]:
    """Move a job. Returns (old_status, new_status). ``next_action`` also replaces `next`;
    ``precheck(note)`` may raise OpsError to refuse (re-checked on the fresh note, under the lock)."""
    if state not in STATUS_ENUM:
        raise OpsError(f"status {state!r} not in enum {STATUS_ENUM} "
                       "(user-decide is a next action, not a status)")
    today = _today(on_date)

    def build(note):
        f = note.fields
        if precheck:
            precheck(note)
        # furthest stage ever seen: what was recorded, what the old status stood for, the new one
        seen = next_reached(f.get("reached") or None, str(f.get("status") or ""))
        ups = {"status": state, "reached": next_reached(seen, state), "updated": today}
        if state in APPLIED_OR_LATER and not f.get("applied"):
            ups["applied"] = today
        if state in TERMINAL and not f.get("closed"):
            ups["closed"] = today
        elif state not in TERMINAL and (f.get("closed") or f.get("outcome")):
            # reopened: a finished outcome no longer describes the job
            ups["closed"] = None
            ups["outcome"] = None
        if next_action is not None:
            ups["next"] = next_action
        return ups

    before, _ = _update(vault, jid, build)
    return str(before.fields.get("status") or ""), state


def set_outcome(vault: Path, jid: str, outcome: str | None, on_date: str | None = None
                ) -> tuple[str, str]:
    """Record how a job ended and close it. ``outcome=None`` blanks the outcome only (status and
    closed date stay; use `status` to move the job on). Returns (old_status, new_status)."""
    if outcome is not None and outcome not in schema.OUTCOME_ENUM:
        raise OpsError(f"outcome {outcome!r} not in {schema.OUTCOME_ENUM}")
    today = _today(on_date)

    def build(note):
        f = note.fields
        status = f.get("status") or ""
        if outcome in ("accepted", "declined") and "offer" not in (f.get("reached"), status):
            raise OpsError(f"outcome {outcome!r} needs an offer first: {jid} never reached offer "
                           f"(reached={f.get('reached') or 'unset'}); set `status {jid} offer` first")
        ups = {"outcome": outcome, "updated": today,
               "reached": next_reached(f.get("reached") or None, status)}
        if outcome is not None:
            if status not in TERMINAL:
                ups["status"] = "closed"
            if not f.get("closed"):
                ups["closed"] = today
        return ups

    before, after = _update(vault, jid, build)
    return str(before.fields.get("status") or ""), str(after.fields.get("status") or "")
