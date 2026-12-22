"""jd_flag: the posting-hygiene verdict, recorded on the job note (single source of truth).

``check-jd --write`` saves evidence under ``<state>/vaults/<id>/jd-evidence/<J-id>/flags.json``;
that record is also the pending verdict for a scan made before the note exists (`add` applies it)
and the source `backfill-flags` reads. A saved verdict is only applied to the posting it was made on
(see `matches`). A flagged note is never downgraded to clean by the engine:
the owner adjudicates, by hand. Standard library only.
"""
from __future__ import annotations

import json
import re
from pathlib import Path
from typing import NamedTuple
from urllib.parse import urlsplit

from engine import jobnote, schema, tracker_ops, vault_sync

UNVERIFIED = "unverified"


class Scan(NamedTuple):
    """One saved verdict and the posting it was made on. ``url`` is "" when unknown (an offline
    ``--file`` scan without the posting URL); ``pre_add``: no note existed for the id yet."""
    verdict: str
    url: str = ""
    pre_add: bool = False


_TRACKING = re.compile(r"^(utm_\w+|gh_src|lever-source|lever-origin|ref|source)$", re.I)


def norm_url(url: str) -> str:
    """Comparison key for "same posting": the form a note stores, minus tracking noise."""
    url = jobnote.canonical_url(vault_sync.redact(url or ""))
    if not url:
        return ""
    u = urlsplit(url)
    host = u.netloc.lower().replace("job-boards.", "boards.")
    path = re.sub(r"/(apply|application)$", "", u.path.rstrip("/"))
    query = "&".join(q for q in u.query.split("&") if q and not _TRACKING.match(q.split("=")[0]))
    # some career sites route on the fragment (#/jobs/100); only plain page anchors are noise
    fragment = "" if u.fragment.lower() in ("app", "apply", "application") else u.fragment
    return f"{host}{path}?{query}#{fragment}"


def matches(scan: Scan, job_url: str) -> bool:
    """May this scan's verdict be applied to the job posted at ``job_url``? A scan with a URL
    must name the same posting; a clean offline scan made before the note existed, with no URL,
    cannot be tied to any job (the id may have gone to another posting), so it never applies."""
    if scan.url:     # a note with no url has nothing to compare against
        return not job_url or norm_url(scan.url) == norm_url(job_url)
    return not (scan.pre_add and scan.verdict == "clean")


def scans(evidence_dir: Path, jid: str) -> list[Scan]:
    """Every clean|flagged verdict saved for ``jid``: flags.json is the latest scan, verdict.json
    keeps the flagged ones (they survive a later clean rescan). Unreadable or unverified records
    are dropped: they never count as clean."""
    def load(name: str) -> dict:
        try:
            d = json.loads((Path(evidence_dir) / jid / name).read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return {}
        return d if isinstance(d, dict) else {}

    out: list[Scan] = []
    latest = load("flags.json")
    url = latest.get("url")
    if url is None:          # evidence saved before the url field: a fetched scan's source is its URL
        source = str(latest.get("source") or "")
        url = source if source.startswith("https://") else ""
    if latest.get("verdict") in ("clean", "flagged"):
        out.append(Scan(latest["verdict"], str(url), bool(latest.get("pre_add"))))
    sticky = load("verdict.json")
    if isinstance(sticky.get("flagged"), list):
        out += [Scan("flagged", str(s.get("url") or ""), bool(s.get("pre_add")))
                for s in sticky["flagged"] if isinstance(s, dict)]
    elif sticky.get("jd_flag") == "flagged":         # older record: the posting is the latest scan's
        out.append(Scan("flagged", str(url)))
    elif sticky.get("jd_flag") == "clean" and not latest:
        out.append(Scan("clean"))                    # only when there is no flags.json to overrule it
    return out


def judge(evidence_dir: Path, jid: str, job_url: str) -> tuple[str | None, list[Scan]]:
    """(verdict that applies to the job at ``job_url``, saved scans that do not apply)."""
    found, rejected = None, []
    for s in scans(evidence_dir, jid):
        if not matches(s, job_url):
            rejected.append(s)
        elif found != "flagged":
            found = s.verdict
    return found, rejected


def save_sticky(evidence_dir: Path, jid: str, scan: Scan, prior: list[Scan]) -> None:
    """Record beside the evidence every flagged scan, earlier ones included. ``prior`` is
    ``scans()`` as read before the new flags.json was written."""
    flagged = list(dict.fromkeys(s for s in [*prior, scan] if s.verdict == "flagged"))
    d = Path(evidence_dir) / jid
    d.mkdir(parents=True, exist_ok=True)
    (d / "verdict.json").write_text(json.dumps({
        "jd_flag": "flagged" if flagged else scan.verdict,
        "flagged": [{"url": s.url, "pre_add": s.pre_add} for s in flagged]}) + "\n",
        encoding="utf-8", newline="\n")


def void_clean(evidence_dir: Path, jid: str) -> bool:
    """A recorded scan failed: the saved clean verdict no longer stands for the next `add`
    (a fetch failure is never clean). Flagged records stay. True when something was voided."""
    path = Path(evidence_dir) / jid / "flags.json"
    try:
        d = json.loads(path.read_text(encoding="utf-8"))
        if d.get("verdict") != "clean":
            return False
    except (OSError, ValueError, AttributeError):
        return False
    d["verdict"] = UNVERIFIED
    path.write_text(json.dumps(d, indent=2) + "\n", encoding="utf-8", newline="\n")
    return True


def why_not(scan: Scan) -> str:
    """Plain words for a scan that `judge` rejected."""
    if scan.url:
        return f"a saved {scan.verdict} scan is for a different posting ({scan.url})"
    return f"a saved {scan.verdict} scan was made offline with no posting URL, so it cannot be matched"


def merge(current: str | None, verdict: str | None) -> str:
    """The flag a note should carry: flagged is sticky, clean beats unverified, else unchanged."""
    current = current if current in schema.JD_FLAG_ENUM else UNVERIFIED
    if current == "flagged" or verdict is None:
        return current
    return verdict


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


def note_url(vault: Path, jid: str) -> str | None:
    """The url on the note for ``jid`` (None when the note is missing/unreadable)."""
    try:
        idx = jobnote.build_index(tracker_ops.jobs_dir(vault))
    except (tracker_ops.OpsError, OSError, jobnote.JobNoteError):
        return None
    n = idx.by_id(jid)
    return None if n is None else str(n.fields.get("url") or "")


def note_flag(vault: Path, jid: str) -> str | None:
    """The jd_flag on the note for ``jid`` (None when the note is missing/unreadable)."""
    try:
        idx = jobnote.build_index(tracker_ops.jobs_dir(vault))
    except (tracker_ops.OpsError, OSError, jobnote.JobNoteError):
        return None
    n = idx.by_id(jid)
    return None if n is None else str(n.fields.get("jd_flag") or UNVERIFIED)


def backfill(vault: Path, evidence_dir: Path, write: bool) -> list[str]:
    """Set jd_flag on every note from saved evidence. Returns report lines; dry-run unless write.
    A scan of a different posting than the note's url is reported, never applied."""
    idx = tracker_ops._index(vault)
    lines, n = [], 0
    for jid in sorted(x.id for x in idx.notes if x.id):
        note = idx.by_id(jid)
        verdict, rejected = judge(evidence_dir, jid, str(note.fields.get("url") or ""))
        old = str(note.fields.get("jd_flag") or "") or UNVERIFIED
        if rejected and old != "flagged" and (verdict is None or any(s.verdict == "flagged" for s in rejected)):
            lines.append(f"SKIP {jid}: {why_not(rejected[-1])}")
        if verdict is None:
            continue
        new = merge(old, verdict)
        if new == old and "jd_flag" in note.fields:
            continue
        n += 1
        if write:
            set_flag(vault, jid, verdict)
        lines.append(f"{'SET' if write else 'DRY SET'} {jid}: jd_flag {old} -> {new}")
    lines.append(f"{'updated' if write else 'would update'} {n} note(s)")
    return lines
