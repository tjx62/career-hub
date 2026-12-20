"""jd_flag: the posting-hygiene verdict, recorded on the job note (single source of truth).

``check-jd --write`` saves evidence under ``<state>/vaults/<id>/jd-evidence/<J-id>/flags.json``;
that record is also the pending verdict for a scan made before the note exists (`add` applies it)
and the source `backfill-flags` reads. A flagged note is never downgraded to clean by the engine:
the owner adjudicates, by hand. Standard library only.
"""
from __future__ import annotations

import json
from pathlib import Path

from engine import jobnote, schema, tracker_ops

UNVERIFIED = "unverified"


def evidence_verdict(evidence_dir: Path, jid: str) -> str | None:
    """The verdict saved for ``jid`` (clean | flagged), or None when there is none or it is
    unreadable / not a recorded verdict (an absent or unverified scan never counts as clean)."""
    found = None
    # flags.json is the latest scan; verdict.json is the sticky record (a flagged scan survives a
    # later clean rescan of the same posting before the note exists)
    for name, key in (("flags.json", "verdict"), ("verdict.json", "jd_flag")):
        try:
            v = json.loads((Path(evidence_dir) / jid / name).read_text(encoding="utf-8")).get(key)
        except (OSError, ValueError, AttributeError):
            continue
        if v in ("clean", "flagged"):
            found = "flagged" if "flagged" in (found, v) else v
    return found


def save_sticky(evidence_dir: Path, jid: str, verdict: str, prior: str | None) -> None:
    """Record the verdict beside the evidence, keeping an earlier flagged one."""
    d = Path(evidence_dir) / jid
    d.mkdir(parents=True, exist_ok=True)
    (d / "verdict.json").write_text(json.dumps({"jd_flag": merge(prior, verdict)}) + "\n",
                                    encoding="utf-8", newline="\n")


def merge(current: str | None, verdict: str | None) -> str:
    """The flag a note should carry: flagged is sticky, clean beats unverified, else unchanged."""
    current = current if current in schema.JD_FLAG_ENUM else UNVERIFIED
    if current == "flagged" or verdict is None:
        return current
    return verdict


def pending_flag(evidence_dir: Path, jid: str) -> str:
    """What a brand-new note for ``jid`` starts with (a scan-before-add verdict, else unverified)."""
    return merge(UNVERIFIED, evidence_verdict(evidence_dir, jid))


def set_flag(vault: Path, jid: str, verdict: str, on_date: str | None = None,
             touch: bool = False) -> tuple[str, str]:
    """Set ``jd_flag`` (and ``updated``) on the note for ``jid``. Returns (old, new).
    Flagged is never downgraded. A no-op rewrites nothing, unless ``touch`` (an explicit scan
    refreshes ``updated``). Raises tracker_ops.OpsError."""
    today = tracker_ops._today(on_date)
    seen: dict = {}

    def build(note):
        old = note.fields.get("jd_flag")
        seen["old"] = old if old in schema.JD_FLAG_ENUM else UNVERIFIED
        new = merge(old, verdict)
        seen["new"] = new
        if old == new and not touch:
            return {}
        return {"jd_flag": new, "updated": today}

    tracker_ops._update(vault, jid, build)
    return seen["old"], seen["new"]


def note_flag(vault: Path, jid: str) -> str | None:
    """The jd_flag on the note for ``jid`` (None when the note is missing/unreadable)."""
    try:
        idx = jobnote.build_index(tracker_ops.jobs_dir(vault))
    except (tracker_ops.OpsError, OSError, jobnote.JobNoteError):
        return None
    n = idx.by_id(jid)
    return None if n is None else str(n.fields.get("jd_flag") or UNVERIFIED)


def backfill(vault: Path, evidence_dir: Path, write: bool) -> list[str]:
    """Set jd_flag on every note from saved evidence. Returns report lines; dry-run unless write."""
    idx = tracker_ops._index(vault)
    lines, n = [], 0
    for jid in sorted(x.id for x in idx.notes if x.id):
        verdict = evidence_verdict(evidence_dir, jid)
        if verdict is None:
            continue
        note = idx.by_id(jid)
        old = str(note.fields.get("jd_flag") or "") or UNVERIFIED
        new = merge(old, verdict)
        if new == old and "jd_flag" in note.fields:
            continue
        n += 1
        if write:
            set_flag(vault, jid, verdict)
        lines.append(f"{'SET' if write else 'DRY SET'} {jid}: jd_flag {old} -> {new}")
    lines.append(f"{'updated' if write else 'would update'} {n} note(s)")
    return lines
