#!/usr/bin/env python3
"""Tracker row operations for the career-hub CLI (plan D9): `add` and `status`.

- add allocates the next `J-###`, enforces the dedupe key
  (normalized company | normalized title | ATS URL), blocks excluded employers
  (fail-closed settings), warns on below-floor comp, and appends INSIDE the first
  table block (never across a blank line — that strands rows, task 0.5's bug).
- status validates the D9 enum and updates the row in place (Applied date stamped
  when the row first reaches `applied` or later).
"""
from __future__ import annotations

import re
import unicodedata
from datetime import date
from pathlib import Path

from engine.tracker import STATUS_ENUM, normalize, parse_tracker


class OpsError(RuntimeError):
    """Refusal (dedupe hit, excluded employer, malformed tracker, unknown id...)."""


def _norm(s: str) -> str:
    return normalize(s)


def _esc(cell: str) -> str:
    return cell.replace("|", "\\|").strip()


def allocate_next_id(rows) -> str:
    nums = [int(r.id.replace("J-", "")) for r in rows if re.match(r"^J-\d{3}$", r.id)]
    return f"J-{max(nums) + 1:03d}" if nums else "J-001"


def _first_table_span(lines: list[str]) -> tuple[int, int]:
    start = next((i for i, l in enumerate(lines, 1) if l.strip().upper().startswith("| ID")),
                 None)
    if start is None:
        raise OpsError("no tracker table found")
    i = start + 1
    if i <= len(lines) and set(lines[i - 1].replace("|", "").strip()) <= {"-"}:
        i += 1
    end = None
    for j in range(i, len(lines) + 1):
        s = lines[j - 1].strip()
        if s.startswith("|"):
            end = j
        elif s == "":
            if end:
                break
        else:
            if end:
                break
    if end is None:
        raise OpsError("tracker table has no rows")
    return start, end


def add_row(workspace: Path, company: str, role: str, comp: str, lane: str, url: str,
            status: str = "matrix", notes: str = "", next_action: str = "",
            settings=None, comp_floor_k: float | None = None,
            force: bool = False) -> tuple[str, list[str]]:
    """Append a new posting row. Returns (id, warnings). Raises OpsError on refusal."""
    from engine.settings import Settings

    tracker = workspace / "jobs" / "tracker.md"
    rep = parse_tracker(tracker)
    if rep.errors:
        raise OpsError("tracker has hard errors; fixing is required before add:\n  " +
                       "\n  ".join(f"{c}: {d}" for s, c, d in rep.findings if s == "error"))
    settings = settings or Settings()
    warnings: list[str] = []

    key = (_norm(company), _norm(role), url.rstrip("/"))
    for row in rep.rows:
        if row.dedupe_key == key:
            raise OpsError(f"dedupe: {row.id} already covers {company!r} / {role!r} / {url} — "
                           "fold the new sighting into that row's notes instead (do not append)")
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
                        f"${comp_floor_k:g}K (row added; consider excluding)")

    lines = tracker.read_text(encoding="utf-8").splitlines()
    start, end = _first_table_span(lines)
    new_id = allocate_next_id(rep.rows)
    next_cell = next_action or f"liveness check same-day, then tailor; canonical apply URL: {url}"
    row_line = (f"| {new_id} | {_esc(company)} | {_esc(role)} | {_esc(comp)} | {_esc(lane)} | "
                f"{status} | {_esc(next_cell)} | — | {_esc(notes or '-')} |")
    lines.insert(end, row_line)
    tracker.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return new_id, warnings


def set_status(workspace: Path, jid: str, state: str, on_date: str | None = None) -> tuple[str, str]:
    """Move a posting. Returns (old_status, new_status)."""
    if state not in STATUS_ENUM:
        raise OpsError(f"status {state!r} not in enum {STATUS_ENUM} "
                       "(user-decide is a next action, not a status)")
    tracker = workspace / "jobs" / "tracker.md"
    rep = parse_tracker(tracker)
    if rep.errors:
        raise OpsError("tracker has hard errors; fixing is required before status changes")
    rows = {r.id: r for r in rep.rows}
    if jid not in rows:
        raise OpsError(f"{jid} not found (have {len(rep.rows)} rows)")
    row = rows[jid]
    if re.match(r"^J-\d{3}$", row.id) is None:
        raise OpsError(f"bad id {row.id!r}")
    lines = tracker.read_text(encoding="utf-8").splitlines()
    old = lines[row.line_no - 1]
    cells = [c.strip() for c in re.split(r"(?<!\\)\|", old.strip().strip("|"))]
    cells = [_esc(c.replace("\\|", "|")) for c in cells]
    if len(cells) < 9:
        raise OpsError(f"row {jid} has {len(cells)} cells; expected 9")
    old_status = cells[5]
    cells[5] = state
    if state in ("applied", "screen", "interview", "offer") and cells[7].lower() in ("—", "-", ""):
        cells[7] = on_date or date.today().isoformat()
    lines[row.line_no - 1] = "| " + " | ".join(cells) + " |"
    tracker.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")
    return old_status, state
