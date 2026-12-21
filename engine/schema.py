"""Job-note schema (v1): field names, enums, and validation.

One note per job, ``Jobs/J-042 <Company> - <Role>.md``, with YAML front matter
(see engine/jobnote.py for the strict parser). Standard library only.
"""
from __future__ import annotations

import re
from datetime import date

from engine.tracker import STATUS_ENUM  # the nine statuses, unchanged

SCHEMA_VERSION = 1

# furthest-stage ladder; `reached` is monotonic along it
REACHED_ENUM = ["found", "tailored", "applied", "screen", "interview", "offer"]
OUTCOME_ENUM = ["not-selected", "ghosted", "withdrew", "accepted", "declined"]
SOURCE_ENUM = ["ingest", "manual", "referral"]
JD_FLAG_ENUM = ["clean", "flagged", "unverified"]
LIVE_ENUM = ["open", "gone", "unknown"]     # check-live verdict; absent = never checked
LIVE_PIN_ENUM = ["keep"]                    # `live_pin: keep` = check-live --close-gone never closes this job

# canonical key order used when a note is created
FIELD_ORDER = [
    "schema", "id", "company", "role", "lane", "comp", "comp_max_k", "url",
    "sightings", "status", "reached", "outcome", "found", "found_estimated", "applied", "updated",
    "closed", "next", "source", "jd_flag", "live", "live_checked", "live_pin", "aliases", "tags",
]
REQUIRED = ["schema", "id", "company", "role", "status"]
LIST_FIELDS = {"sightings", "aliases", "tags"}
DATE_FIELDS = ["found", "applied", "updated", "closed", "live_checked"]

TEXT_FIELDS = ["id", "company", "role", "lane", "comp", "url", "next", "status",
               "reached", "outcome", "source", "jd_flag", "live", "live_pin"]

ID_RE = re.compile(r"^J-(\d{3,})$")
DATE_RE = re.compile(r"^\d{4}-\d{2}-\d{2}$")

_ENUMS = {
    "status": STATUS_ENUM,
    "reached": REACHED_ENUM,
    "outcome": OUTCOME_ENUM,
    "source": SOURCE_ENUM,
    "jd_flag": JD_FLAG_ENUM,
    "live": LIVE_ENUM,
    "live_pin": LIVE_PIN_ENUM,
}


_COMP_RANGE_RE = re.compile(
    r"\$\s*(\d[\d,]*(?:\.\d+)?)\s*(k)?(?:\s*(?:[–—-]|to)\s*\$?\s*(\d[\d,]*(?:\.\d+)?)\s*(k)?)?", re.I)


def _comp_bounds(comp: str) -> tuple[float, float] | None:
    """(low, high) in $K of the posted base range: each end is read on its own ('K' on either end
    of a range applies to a bare number under 1000); the range with the largest top wins. A single
    figure has low == high. Hourly, 'TBD' and bonuses under $20K -> None."""
    best = None
    for m in _COMP_RANGE_RE.finditer(comp or ""):
        lo_s, lo_k, hi_s, hi_k = m.group(1), m.group(2), m.group(3), m.group(4)
        try:
            ends = [(float(lo_s.replace(",", "")), bool(lo_k))]
            if hi_s:
                ends.append((float(hi_s.replace(",", "")), bool(hi_k)))
        except ValueError:
            continue
        any_k = any(k for _, k in ends)
        vals = []
        for n, k in ends:
            if k:
                vals.append(n)                # an explicit K is already thousands ($1,100K)
            elif n >= 1000:
                vals.append(n / 1000.0)
            elif any_k:
                vals.append(n)
        if vals:
            v = max(vals)
            if v >= 20 and (best is None or v > best[1]):     # a $5K bonus is not a base range
                best = (min(vals), v)
    return best


def comp_max_k(comp: str) -> float | None:
    """Posted comp ceiling in $K from '$120K-$210K', '$120-210K', '$120,000 - $210,000',
    '$100K - $130,000' ('TBD', hourly, bonuses under $20K -> None)."""
    b = _comp_bounds(comp)
    return b[1] if b else None


def comp_min_k(comp: str) -> float | None:
    """Posted comp floor in $K, same parsing as comp_max_k; a single figure is its own floor."""
    b = _comp_bounds(comp)
    return b[0] if b else None


def valid_date(v) -> bool:
    if not (isinstance(v, str) and DATE_RE.match(v)):
        return False
    try:
        date.fromisoformat(v)
    except ValueError:
        return False
    return True


def id_number(job_id: str) -> int | None:
    m = ID_RE.match(job_id or "")
    return int(m.group(1)) if m else None


def format_id(n: int) -> str:
    return f"J-{n:03d}"  # width grows past 999 on its own


def stage_rank(stage: str) -> int:
    return REACHED_ENUM.index(stage) if stage in REACHED_ENUM else -1


def bump_reached(current: str | None, status: str) -> str | None:
    """Monotonic `reached`: the furthest stage ever seen, never lowered."""
    cands = [s for s in (current, status) if s in REACHED_ENUM]
    return max(cands, key=stage_rank) if cands else current


def validate(fields: dict) -> list[str]:
    """Return human-readable problems (empty list = valid)."""
    out: list[str] = []
    for k in REQUIRED:
        if fields.get(k) in (None, ""):
            out.append(f"missing required field {k!r}")
    sv = fields.get("schema")
    if sv is not None and (isinstance(sv, bool) or sv != SCHEMA_VERSION):
        out.append(f"unsupported schema {fields.get('schema')!r} (this engine reads {SCHEMA_VERSION})")
    for k in TEXT_FIELDS:
        v = fields.get(k)
        if v is not None and not isinstance(v, str):
            out.append(f"{k} must be text, got {type(v).__name__}")
    jid = fields.get("id")
    if jid not in (None, "") and not ID_RE.match(str(jid)):
        out.append(f"id {jid!r} is not J-### form")
    for k, allowed in _ENUMS.items():
        v = fields.get(k)
        if v not in (None, "") and v not in allowed:
            out.append(f"{k} {v!r} not in {allowed}")
    for k in DATE_FIELDS:
        v = fields.get(k)
        if v not in (None, "") and not valid_date(v):
            out.append(f"{k} {v!r} is not a real YYYY-MM-DD date")
    for k in LIST_FIELDS:
        v = fields.get(k)
        if v not in (None, "") and not (isinstance(v, list) and all(isinstance(x, str) for x in v)):
            out.append(f"{k} must be a list of text")
    v = fields.get("found_estimated")
    if v is not None and not isinstance(v, bool):
        out.append(f"found_estimated {v!r} must be true or false")
    v = fields.get("comp_max_k")
    if v not in (None, "") and (isinstance(v, bool) or not isinstance(v, (int, float))):
        out.append(f"comp_max_k {v!r} is not a number")
    return out
