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

import re
from datetime import date
from pathlib import Path

from engine import jobnote, schema
from engine.tracker import STATUS_ENUM

APPLIED_OR_LATER = ("applied", "screen", "interview", "offer")
TERMINAL = ("closed", "excluded")


class OpsError(RuntimeError):
    """Refusal (dedupe hit, excluded employer, malformed note, unknown id...)."""


def jobs_dir(vault: Path) -> Path:
    return Path(vault) / "Jobs"


def _today(on_date: str | None) -> str:
    d = on_date or date.today().isoformat()
    if not schema.DATE_RE.match(d):
        raise OpsError(f"date {d!r} is not YYYY-MM-DD")
    return d


def _stage(status: str) -> str | None:
    """Ladder stage a status stands for (matrix = found)."""
    return "found" if status == "matrix" else (status if status in schema.REACHED_ENUM else None)


def next_reached(current: str | None, status: str) -> str | None:
    """Monotonic `reached`; a job that only sits in hold/closed/excluded has at least `found`."""
    out = schema.bump_reached(current, _stage(status) or "")
    return out or "found"


def _index(vault: Path) -> jobnote.Index:
    idx = jobnote.build_index(jobs_dir(vault))
    bad = idx.errors + [f"duplicate id {k}: {', '.join(p.name for p in v)}"
                        for k, v in idx.duplicate_ids.items()]
    if bad:
        raise OpsError("Jobs/ has errors; fixing is required first:\n  " + "\n  ".join(bad))
    return idx


def _find(idx: jobnote.Index, jid: str) -> jobnote.Note:
    n = idx.by_id(jid)
    if n is None:
        raise OpsError(f"{jid} not found (have {len(idx.notes)} jobs)")
    return n


def add_job(vault: Path, locks_dir: Path, company: str, role: str, comp: str, lane: str,
            url: str, status: str = "matrix", notes: str = "", next_action: str = "",
            settings=None, comp_floor_k: float | None = None, force: bool = False,
            on_date: str | None = None) -> tuple[str, list[str]]:
    """Create a job note. Returns (id, warnings). Raises OpsError on refusal."""
    from engine.settings import Settings

    if status not in STATUS_ENUM:
        raise OpsError(f"status {status!r} not in enum {STATUS_ENUM}")
    today = _today(on_date)
    jd = jobs_dir(vault)
    jd.mkdir(parents=True, exist_ok=True)
    idx = _index(vault)
    settings = settings or Settings()
    warnings: list[str] = []

    dup = idx.find_duplicate(company, role, url)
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
    comp_max = None
    m = re.search(r"\$(\d+(?:\.\d+)?)(?:\s*[–-]\s*\$?(\d+(?:\.\d+)?))?\s*K", comp or "", re.I)
    if m:
        comp_max = float(m.group(2) or m.group(1))
    if comp_max is not None and comp_floor_k is not None and comp_max < comp_floor_k:
        warnings.append(f"posted comp max ${comp_max:g}K is below the configured floor "
                        f"${comp_floor_k:g}K (job added; consider excluding)")

    new_id = "J-000"  # placeholder: validate before claiming a real id
    fields: dict = {
        "schema": schema.SCHEMA_VERSION, "id": new_id, "company": company.strip(),
        "role": role.strip(), "lane": lane, "comp": comp,
        "comp_max_k": (int(comp_max) if comp_max is not None and comp_max == int(comp_max)
                       else comp_max),
        "url": jobnote.canonical_url(url), "status": status,
        "reached": next_reached(None, status), "found": today, "updated": today,
        "next": next_action or f"liveness check same-day, then tailor; canonical apply URL: {url}",
        "source": "manual",
    }
    if status in APPLIED_OR_LATER:
        fields["applied"] = today
    if status in TERMINAL:
        fields["closed"] = today
    fields = {k: v for k, v in fields.items() if v is not None}
    problems = schema.validate(fields)
    if problems:
        raise OpsError("refusing to create an invalid job note: " + "; ".join(problems))
    new_id = jobnote.allocate_id(idx, locks_dir)
    fields["id"] = new_id
    body = f"\n## Notes\n\n{notes.strip()}\n" if notes and notes.strip() else ""
    path = jd / jobnote.note_filename(new_id, company, role)
    try:
        jobnote.create_note(path, fields, body)
    except jobnote.JobNoteError as e:
        raise OpsError(str(e)) from None
    return new_id, warnings


def _update(vault: Path, jid: str, build) -> tuple[jobnote.Note, jobnote.Note]:
    idx = _index(vault)
    before = _find(idx, jid)
    bad = [pr for pr in schema.validate(before.fields)]
    if bad:
        raise OpsError(f"{before.path.name} fails the schema; fix it first: " + "; ".join(bad))
    try:
        after = jobnote.update_note(before.path, build, expected_rev=before.rev)
    except jobnote.JobNoteError as e:
        raise OpsError(str(e)) from None
    return before, after


def set_status(vault: Path, jid: str, state: str, on_date: str | None = None) -> tuple[str, str]:
    """Move a job. Returns (old_status, new_status)."""
    if state not in STATUS_ENUM:
        raise OpsError(f"status {state!r} not in enum {STATUS_ENUM} "
                       "(user-decide is a next action, not a status)")
    today = _today(on_date)

    def build(note):
        f = note.fields
        ups = {"status": state, "reached": next_reached(f.get("reached") or None, state),
               "updated": today}
        if state in APPLIED_OR_LATER and not f.get("applied"):
            ups["applied"] = today
        if state in TERMINAL and not f.get("closed"):
            ups["closed"] = today
        elif state not in TERMINAL and f.get("closed") and not f.get("outcome"):
            ups["closed"] = None  # reopened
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
