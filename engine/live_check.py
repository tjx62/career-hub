"""check-live: is a tracked job posting still open? (read-only network checks, fail safe)

Verdicts: ``open`` | ``gone`` | ``unknown``. Only a definite 404, or the id being absent from a
successfully parsed board list, is ``gone``. Every network error, timeout, 5xx, 429, odd redirect,
oversize or unparseable answer is ``unknown``. By default this module only reports and, with the
caller's ``--write``, records ``live`` / ``live_checked`` on the note. With ``--close-gone`` a job is
auto-closed only when every guardrail in ``decide_closes`` passes (see its docstring). Standard library only.
"""
from __future__ import annotations

import json
import os
import re
import urllib.error
import urllib.request
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlparse

from engine import jobnote, schema, tracker_ops
from engine.posting_hygiene import ALLOWED_HOSTS

TIMEOUT = 15
MAX_BYTES = 32 * 1024 * 1024       # some Ashby board lists pass 10 MB
USER_AGENT = "career-hub-check-live/1 (job posting liveness check)"
STATE_FILE = "live-check.json"
_SEG = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,99}$")


class FetchError(Exception):
    """Any failure to get a trustworthy answer (network, timeout, 5xx, 429, bad redirect, too big)."""



def _host_ok(host: str) -> bool:
    return any(host == d or host.endswith("." + d) for d in ALLOWED_HOSTS)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    """The API endpoints never need a redirect; following one could land on an unrelated posting."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise FetchError(f"redirect to {urlparse(newurl).hostname} not followed")


def default_fetch(url: str) -> tuple[int, bytes]:
    """https + allowlist only; 404 comes back as a status, everything else non-200 raises."""
    p = urlparse(url)
    if p.scheme != "https" or not _host_ok(p.hostname or ""):
        raise FetchError(f"not an allowlisted https URL: {url}")
    req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(req, timeout=TIMEOUT) as resp:
            data = resp.read(MAX_BYTES + 1)
            status = resp.status
    except urllib.error.HTTPError as e:
        if e.code == 404:
            return 404, b""
        raise FetchError(f"HTTP {e.code}") from e
    except FetchError:
        raise
    except Exception as e:                                    # noqa: BLE001 - fail safe
        raise FetchError(f"{e.__class__.__name__}: {e}") from e
    if len(data) > MAX_BYTES:
        raise FetchError("response over the size cap")
    return status, data


# ---------------------------------------------------------------- URL -> check plan
@dataclass(frozen=True)
class Target:
    ats: str                # greenhouse | ashby | lever | workday | other
    kind: str = ""          # "item" (one request per job) | "list" (one per board) | ""
    board: str = ""
    ident: str = ""
    api_url: str = ""
    reason: str = ""        # why it cannot be checked (kind == "")


def _unchecked(ats: str, reason: str) -> Target:
    return Target(ats=ats, reason=reason)


# only these hosts serve posting pages we know how to read (API hosts etc. stay unknown)
PAGE_HOSTS = {
    "greenhouse": ("boards.greenhouse.io", "job-boards.greenhouse.io", "job-boards.eu.greenhouse.io"),
    "ashby": ("jobs.ashbyhq.com",),
    "lever": ("jobs.lever.co", "jobs.eu.lever.co"),
}


_WD_HOST = re.compile(r"^([a-z0-9][a-z0-9-]{0,62})\.wd\d{1,3}\.myworkdayjobs\.com$")
_WD_LOCALE = re.compile(r"^[a-z]{2}([-_][A-Za-z]{2,4})?$")
_WD_SEG = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.%+~-]{0,199}$")


def _classify_workday(host: str, segs: list[str]) -> Target:
    """https://<tenant>.<wdN>.myworkdayjobs.com/[<locale>/]<site>/job/<location>/<slug>_<reqid>
    (or the location-less /<site>/details/<slug>_<reqid>) -> the public /wday/cxs/ JSON endpoint."""
    bad = _unchecked("workday", "cannot derive the Workday tenant/site/job id: check by hand")
    m = _WD_HOST.match(host)
    if not m:
        return bad
    tenant = m.group(1)
    if len(segs) > 2 and segs[1] not in ("job", "details") and _WD_LOCALE.match(segs[0]):
        segs = segs[1:]                                   # a leading locale; a site may itself look like one
    if len(segs) < 3 or segs[1] not in ("job", "details"):
        return bad
    site, tail = segs[0], segs[2:]
    if segs[1] == "details" and len(tail) != 1:
        return bad
    if segs[1] == "job" and len(tail) not in (1, 2, 3):
        return bad
    if not all(_WD_SEG.match(x) for x in [site, *tail]) or "_" not in tail[-1]:
        return bad
    reqid = tail[-1].rsplit("_", 1)[1]
    if not reqid:
        return bad
    return Target("workday", "item", f"{tenant}/{site}", reqid,
                  f"https://{host}/wday/cxs/{tenant}/{site}/job/{'/'.join(tail)}")


def classify(url: str) -> Target:
    try:
        p = urlparse((url or "").strip())
        host = (p.hostname or "").lower()
        p.port                                            # noqa: B018 - a bad port raises here
    except ValueError:
        return _unchecked("other", "malformed URL: check by hand")
    if p.scheme != "https":
        return _unchecked("other", "not an https URL: check by hand")
    if re.search(r"[\s\x00-\x1f]", (url or "").strip()):
        return _unchecked("other", "malformed URL: check by hand")
    if not _host_ok(host):
        return _unchecked("other", "not a known ATS host: check by hand")
    segs = [s for s in p.path.split("/") if s]
    q = parse_qs(p.query)

    def good(*xs):
        return all(x and _SEG.match(x) for x in xs)

    if host in PAGE_HOSTS["greenhouse"]:
        board = ident = ""
        if segs[:1] == ["embed"]:
            board = (q.get("for") or [""])[0]
            ident = (q.get("token") or [""])[0]
        elif len(segs) >= 3 and segs[1] == "jobs":
            board, ident = segs[0], segs[2]
        elif segs and (q.get("gh_jid") or [""])[0]:
            board, ident = segs[0], q["gh_jid"][0]
        if not good(board, ident) or not ident.isdigit():
            return _unchecked("greenhouse", "cannot derive the Greenhouse board/job id: check by hand")
        return Target("greenhouse", "item", board, ident,
                      f"https://boards-api.greenhouse.io/v1/boards/{board}/jobs/{ident}")
    if host in PAGE_HOSTS["ashby"]:
        if len(segs) < 2 or not good(segs[0], segs[1]):
            return _unchecked("ashby", "cannot derive the Ashby board/job id: check by hand")
        return Target("ashby", "list", segs[0], segs[1],
                      f"https://api.ashbyhq.com/posting-api/job-board/{segs[0]}")
    if host in PAGE_HOSTS["lever"]:
        if len(segs) < 2 or not good(segs[0], segs[1]):
            return _unchecked("lever", "cannot derive the Lever company/job id: check by hand")
        api = "api.eu.lever.co" if ".eu." in host else "api.lever.co"
        return Target("lever", "item", segs[0], segs[1], f"https://{api}/v0/postings/{segs[0]}/{segs[1]}")
    if host.endswith("myworkdayjobs.com"):
        return _classify_workday(host, segs)
    return _unchecked("other", "check by hand")


# ---------------------------------------------------------------- verdicts
@dataclass
class Verdict:
    live: str            # open | gone | unknown
    reason: str
    definite: bool = False   # a clean 404 from a trusted per-job endpoint (not list absence)


def _json(body: bytes):
    try:
        return json.loads(body.decode("utf-8"))
    except (ValueError, UnicodeDecodeError):
        return None


TRUSTED_ITEM_ATS = ("greenhouse", "lever")      # per-job endpoints whose 404 may auto-close


def _judge_item(t: Target, status: int, body: bytes) -> Verdict:
    if status == 404:
        return Verdict("gone", "404: posting removed", definite=t.kind == "item" and t.ats in TRUSTED_ITEM_ATS)
    if status != 200:
        return Verdict("unknown", f"unexpected HTTP {status}")
    data = _json(body)
    if not isinstance(data, dict) or isinstance(data.get("id"), bool) \
            or not isinstance(data.get("id"), (str, int)):
        return Verdict("unknown", "could not parse the answer")
    if str(data["id"]).lower() != t.ident.lower():
        return Verdict("unknown", "answer is for a different posting")
    return Verdict("open", "posting is up")


def _judge_workday(t: Target, status: int, body: bytes) -> Verdict:
    """200 + readable jobPostingInfo = open, unless it plainly says closed; a clean 404 = gone.
    Never ``definite``: Workday has no board-level liveness check yet, so it is never auto-closed."""
    if status == 404:
        return Verdict("gone", "404: posting removed")
    if status != 200:
        return Verdict("unknown", f"unexpected HTTP {status}")
    data = _json(body)
    info = data.get("jobPostingInfo") if isinstance(data, dict) else None
    if not isinstance(info, dict) or not (info.get("title") or info.get("jobReqId")):
        return Verdict("unknown", "could not parse the answer")
    req = info.get("jobReqId")
    # the URL's id and jobReqId can differ in punctuation ("R0063920" / "R.0063920") and Workday appends
    # "-<n>" to the URL's id for a reposted requisition
    def norm(x: str) -> str:
        return re.sub(r"[^a-z0-9]", "", x.lower())
    want = re.sub(r"-\d{1,3}$", "", t.ident)
    if req is not None and (not isinstance(req, str) or norm(req) not in (norm(t.ident), norm(want))):
        return Verdict("unknown", "answer is for a different posting")
    end = info.get("endDate")
    if isinstance(end, str):
        try:
            if datetime.strptime(end[:10], "%Y-%m-%d").date() < datetime.now(timezone.utc).date():
                return Verdict("gone", "posting end date has passed")
        except ValueError:
            pass
    if info.get("canApply") is False and info.get("posted") is False:
        return Verdict("gone", "posting is marked as not open")
    return Verdict("open", "posting is up")


def _judge_ashby(t: Target, status: int, body: bytes) -> Verdict:
    if status != 200:
        return Verdict("unknown", f"board list answered HTTP {status}")
    data = _json(body)
    jobs = data.get("jobs") if isinstance(data, dict) else None
    if not isinstance(jobs, list) or not all(isinstance(j, dict) and isinstance(j.get("id"), str) and j["id"]
                                              for j in jobs):
        return Verdict("unknown", "could not parse the board list")
    if any(str(j.get("id", "")).lower() == t.ident.lower() for j in jobs):
        return Verdict("open", "listed on the board")
    return Verdict("gone", "not on the board's job list")


def check_targets(targets: dict[str, Target], fetch=None) -> dict[str, Verdict]:
    """{key: Target} -> {key: Verdict}. One request per board for list endpoints, one per job else."""
    fetch = fetch or default_fetch
    out: dict[str, Verdict] = {}
    list_cache: dict[str, tuple[int, bytes] | FetchError] = {}
    for key, t in targets.items():
        if not t.kind:
            out[key] = Verdict("unknown", t.reason)
            continue
        try:
            if t.kind == "list":
                if t.api_url not in list_cache:
                    try:
                        list_cache[t.api_url] = fetch(t.api_url)
                    except FetchError as e:
                        list_cache[t.api_url] = e
                got = list_cache[t.api_url]
                if isinstance(got, FetchError):
                    raise got
                status, body = got
                out[key] = _judge_ashby(t, status, body)
            else:
                status, body = fetch(t.api_url)
                out[key] = (_judge_workday if t.ats == "workday" else _judge_item)(t, status, body)
        except FetchError as e:
            out[key] = Verdict("unknown", f"fetch failed: {e}")
        except Exception as e:                                # noqa: BLE001 - never gone on a surprise
            out[key] = Verdict("unknown", f"error: {e.__class__.__name__}")
    return out


# ---------------------------------------------------------------- vault run
@dataclass
class Row:
    jid: str
    company: str
    role: str
    ats: str
    live: str
    reason: str
    url: str
    status: str = ""
    pin: str = ""
    board: str = ""          # "<ats>/<board>" for per-job ATS targets, else ""
    board_url: str = ""      # list endpoint of that board (greenhouse / lever)
    ident: str = ""
    definite: bool = False


def board_list_url(t: Target) -> str:
    if t.ats == "greenhouse" and t.kind == "item":
        return f"https://boards-api.greenhouse.io/v1/boards/{t.board}/jobs"
    if t.ats == "lever" and t.kind == "item":
        return t.api_url.rsplit("/", 1)[0]
    return ""


def open_jobs(vault: Path, only_jid: str | None = None) -> tuple[list[jobnote.Note], int]:
    """(notes to check, count skipped for being closed/excluded or having no URL)."""
    idx = tracker_ops._index(vault)
    if only_jid and idx.by_id(only_jid) is None:
        raise tracker_ops.OpsError(f"{only_jid} not found (have {len(idx.notes)} jobs)")
    keep, skipped = [], 0
    for n in sorted(idx.notes, key=lambda x: x.id):
        if only_jid and n.id != only_jid:
            continue
        if n.fields.get("status") in tracker_ops.TERMINAL or not str(n.fields.get("url") or "").strip():
            skipped += 1
            continue
        keep.append(n)
    return keep, skipped


def run(vault: Path, only_jid: str | None = None, fetch=None) -> tuple[list[Row], int]:
    notes, skipped = open_jobs(vault, only_jid)
    targets = {n.id: classify(str(n.fields["url"])) for n in notes}
    verdicts = check_targets(targets, fetch)
    rows = []
    for n in notes:
        t, v = targets[n.id], verdicts[n.id]
        bu = board_list_url(t)
        rows.append(Row(n.id, str(n.fields.get("company") or ""), str(n.fields.get("role") or ""),
                        t.ats, v.live, v.reason, str(n.fields["url"]),
                        status=str(n.fields.get("status") or ""), pin=str(n.fields.get("live_pin") or ""),
                        board=f"{t.ats}/{t.board.lower()}" if bu else "", board_url=bu,
                        ident=t.ident, definite=v.definite))
    return rows, skipped


# ---------------------------------------------------------------- which hosts are left unchecked
# host suffix -> ATS family, so the remaining ``unknown`` jobs can be counted by family (host names only)
HOST_FAMILIES = (
    ("smartrecruiters.com", "smartrecruiters"), ("icims.com", "icims"), ("workable.com", "workable"),
    ("myworkdayjobs.com", "workday"), ("greenhouse.io", "greenhouse"), ("ashbyhq.com", "ashby"),
    ("lever.co", "lever"), ("bamboohr.com", "bamboohr"), ("jobvite.com", "jobvite"),
    ("taleo.net", "taleo"), ("oraclecloud.com", "oracle"), ("successfactors.com", "successfactors"),
    ("successfactors.eu", "successfactors"), ("recruitee.com", "recruitee"), ("teamtailor.com", "teamtailor"),
    ("breezy.hr", "breezy"), ("personio.de", "personio"), ("personio.com", "personio"),
    ("rippling.com", "rippling"), ("paylocity.com", "paylocity"), ("ultipro.com", "ukg"),
    ("dayforcehcm.com", "dayforce"), ("linkedin.com", "linkedin"), ("indeed.com", "indeed"),
)


def host_family(url: str) -> tuple[str, str]:
    """(family, host) for a URL; family is ``custom`` for a host that is no known ATS, ``invalid`` if unreadable."""
    try:
        host = (urlparse((url or "").strip()).hostname or "").lower()
    except ValueError:
        host = ""
    if not host:
        return "invalid", ""
    for suffix, fam in HOST_FAMILIES:
        if host == suffix or host.endswith("." + suffix):
            return fam, host
    return "custom", host


def unknown_hosts(rows: list[Row]) -> dict[str, dict[str, int]]:
    """{family: {host: count}} over the ``unknown`` rows: host names only, never company or role.
    A tenant-style ATS host is folded to its family name so no company subdomain is listed."""
    out: dict[str, dict[str, int]] = {}
    for r in rows:
        if r.live != "unknown":
            continue
        fam, host = host_family(r.url)
        key = host if fam in ("custom", "invalid") else fam
        out.setdefault(fam, {})
        out[fam][key] = out[fam].get(key, 0) + 1
    return out


def state_path(evidence_dir: Path) -> Path:
    return Path(evidence_dir).parent / STATE_FILE


STAMP = "%Y-%m-%dT%H:%M:%SZ"
MIN_GONE_HOURS = 20
PRE_APPLY = ("matrix", "tailored")      # statuses before applying; hold/applied-or-later never auto-close


def _now(now: datetime | None) -> datetime:
    return (now or datetime.now(timezone.utc)).astimezone(timezone.utc).replace(microsecond=0)


def load_state(evidence_dir: Path) -> dict:
    try:
        old = json.loads(state_path(evidence_dir).read_text(encoding="utf-8"))
        return old if isinstance(old, dict) else {}
    except (OSError, ValueError):
        return {}


def _save_state(evidence_dir: Path, data: dict) -> None:
    sp = state_path(evidence_dir)
    sp.parent.mkdir(parents=True, exist_ok=True)
    tmp = sp.with_name(sp.name + ".tmp")
    tmp.write_text(json.dumps(data, indent=2, sort_keys=True) + "\n", encoding="utf-8", newline="\n")
    os.replace(tmp, sp)


def update_state(evidence_dir: Path, mutate) -> None:
    """Read-modify-write the state file under a cross-process lock, so parallel runs never restore
    each other's stale snapshot."""
    sp = state_path(evidence_dir)
    sp.parent.mkdir(parents=True, exist_ok=True)
    with jobnote._process_lock(sp):
        data = load_state(evidence_dir)
        mutate(data)
        _save_state(evidence_dir, data)


def record(vault: Path, evidence_dir: Path, rows: list[Row], on_date: str | None = None,
           now: datetime | None = None) -> list[str]:
    """Write live / live_checked on each note (nothing else) and the per-vault state file, which
    keeps ``first_gone`` (UTC stamp of the first gone sighting of the current streak; an ``open``
    result resets it, ``unknown`` leaves it)."""
    stamp = _now(now).strftime(STAMP)
    today = tracker_ops._today(on_date)
    problems = []

    # state first: an observed `open` must invalidate the old streak before any other run can close on it
    def mutate(old):
        for r in rows:
            prev = old.get(r.jid) if isinstance(old.get(r.jid), dict) else {}
            ent = {"live": r.live, "checked": today, "reason": r.reason, "ats": r.ats, "url": r.url}
            kept = prev.get("first_gone") if prev.get("url") in (None, r.url) else None  # new URL = new posting
            if r.live == "gone":
                ent["first_gone"] = kept or stamp
            elif r.live == "unknown" and kept:
                ent["first_gone"] = kept
            if prev.get("auto_closed"):
                ent["auto_closed"] = prev["auto_closed"]
                ent["closed_from"] = prev.get("closed_from", "")
            old[r.jid] = ent
    update_state(evidence_dir, mutate)
    for r in rows:
        ups = {"live": r.live, "live_checked": today}

        def build(note, ups=ups, r=r):
            if str(note.fields.get("url") or "") != r.url:      # edited while we were checking
                raise tracker_ops.OpsError("URL changed during the check; rerun check-live")
            return ups
        try:
            tracker_ops._update(vault, r.jid, build)
        except tracker_ops.OpsError as e:
            problems.append(f"{r.jid}: not written: {e}")
    return problems


def outcome_command(jid: str, home_root) -> str:
    return f'python career.py outcome {jid} not-selected --home "{home_root}"'


def reopen_command(jid: str, status: str, home_root=None) -> str:
    tail = f' --home "{home_root}"' if home_root else ""
    return f"python career.py status {jid} {status}{tail}"


# ---------------------------------------------------------------- auto-close (--close-gone)
@dataclass
class Decision:
    jid: str
    close: bool
    why: str                 # the guardrail that blocked, or what passed
    guardrail: str = ""      # short key of the blocker: status|pin|reopened|signal|board|mass|history|"" (closes)


def _board_ids(row: Row, status: int, body: bytes) -> set[str] | None:
    """Lowercased ids on a board list, or None when the answer is not a trustworthy non-empty list."""
    if status != 200:
        return None
    data = _json(body)
    jobs = data.get("jobs") if row.board.startswith("greenhouse/") and isinstance(data, dict) else data
    if row.board.startswith("lever/") and not isinstance(data, list):
        return None
    if not isinstance(jobs, list) or not jobs:
        return None
    ids = set()
    for j in jobs:
        i = j.get("id") if isinstance(j, dict) else None
        if isinstance(i, bool) or not isinstance(i, (str, int)) or str(i) == "":
            return None
        ids.add(str(i).lower())
    return ids


def _hours_since(stamp, now: datetime) -> float | None:
    try:
        return (now - datetime.strptime(stamp, STAMP).replace(tzinfo=timezone.utc)).total_seconds() / 3600
    except (TypeError, ValueError):
        return None


def _entry(state: dict, r: Row) -> dict:
    """The state entry for this job, or {} if it was recorded for a different posting URL."""
    ent = state.get(r.jid)
    return ent if isinstance(ent, dict) and ent.get("url") in (None, r.url) else {}


def decide_closes(rows: list[Row], state: dict, fetch=None, now: datetime | None = None) -> dict[str, Decision]:
    """Decide, for every ``gone`` row, whether it may be auto-closed. Guardrails, in order (the first
    that fails is the reason a job is held back):
      status   only pre-apply jobs (matrix/tailored); applied-or-later, hold, etc. never
      pin      `live_pin: keep` never; reopened   a job already auto-closed and reopened never again
      signal   a clean 404 from Greenhouse's / Lever's per-job endpoint (not Ashby list absence,
               other hosts or any error). Workday is explicitly excluded: its postings are checked and
               may be ``gone``, but there is no board-level liveness check, so they never auto-close
      board    the same run's board list answered 200, parsed, is non-empty and lacks the id
      mass     not more than half (and at least 3) of the board's tracked open jobs gone this run
      history  also `gone` at least 20 hours before, with no `open` since (state file first_gone)
    """
    fetch = fetch or default_fetch
    now = _now(now)
    out: dict[str, Decision] = {}
    per_board: dict[str, list[Row]] = {}
    for r in rows:
        if r.board:
            per_board.setdefault(r.board_url, []).append(r)
    mass = {b: sum(1 for x in rs if x.live == "gone") for b, rs in per_board.items()}   # b = full list URL
    mass = {b: g for b, g in mass.items() if g >= 3 and g * 2 > len(per_board[b])}
    boards: dict[str, set[str] | str] = {}      # board url -> ids, or the reason it cannot be trusted

    def board(r: Row):
        if r.board_url not in boards:
            try:
                status, body = fetch(r.board_url)
                ids = _board_ids(r, status, body)
                boards[r.board_url] = ids if ids is not None else \
                    f"board list unreachable/moved (HTTP {status}, empty or unparseable)"
            except FetchError as e:
                boards[r.board_url] = f"board list unreachable/moved ({e})"
            except Exception as e:                            # noqa: BLE001 - never close on a surprise
                boards[r.board_url] = f"board list unreachable/moved ({e.__class__.__name__})"
        return boards[r.board_url]

    for r in rows:
        if r.live != "gone":
            continue
        ent = _entry(state, r)

        def no(g, why, r=r):
            out[r.jid] = Decision(r.jid, False, why, g)
        if r.status not in PRE_APPLY:
            no("status", f"status {r.status or '?'} is applied-or-later or parked: never auto-closed")
        elif r.pin == "keep":
            no("pin", "live_pin: keep")
        elif ent.get("auto_closed"):
            no("reopened", "auto-closed before and reopened by you: never auto-closed again")
        elif r.ats == "workday":
            no("signal", "Workday never auto-closes (no board-level liveness check yet): stays Possibly closed")
        elif not r.definite:
            no("signal", "no definite signal (only a clean 404 from Greenhouse/Lever's per-job endpoint closes)")
        else:
            got = board(r)
            if isinstance(got, str):
                no("board", got)
            elif r.ident.lower() in got:
                no("board", "still on the board's job list despite the 404")
            elif r.board_url in mass:
                no("mass", f"{mass[r.board_url]} of {len(per_board[r.board_url])} tracked jobs on this board are gone "
                           "at once: likely a board migration, none closed")
            else:
                h = _hours_since(ent.get("first_gone"), now)
                if h is None:
                    no("history", "first sighting: needs a second gone check at least "
                                  f"{MIN_GONE_HOURS}h later (use --write to start the clock)")
                elif h < MIN_GONE_HOURS:
                    no("history", f"gone for only {h:.1f}h: needs {MIN_GONE_HOURS}h")
                else:
                    out[r.jid] = Decision(r.jid, True,
                                          f"404 on the job, board alive and lists it absent, gone {h:.0f}h")
    return out


def close_gone(vault: Path, evidence_dir: Path, rows: list[Row], decisions: dict[str, Decision],
               home_root=None, on_date: str | None = None, now: datetime | None = None
               ) -> tuple[list[tuple[str, str, str]], list[str]]:
    """Close every approved job through tracker_ops.set_status. Returns ([(jid, prev_status,
    reopen_command)], problems). Refuses (per job) if status/URL/pin changed since the check."""
    today = tracker_ops._today(on_date)
    now_dt = _now(now)
    stamp = now_dt.strftime(STAMP)
    by = {r.jid: r for r in rows}
    done, problems = [], []
    for jid, d in decisions.items():
        if not d.close:
            continue
        r = by[jid]

        def pre(note, r=r):
            f = note.fields
            if f.get("status") != r.status or str(f.get("url") or "") != r.url or f.get("live_pin") == "keep" \
                    or f.get("live") != "gone":
                raise tracker_ops.OpsError("note changed during the check; rerun check-live")
        nxt = (f"auto-closed {today}: posting gone (check-live, confirmed twice); "
               f"reopen with: {reopen_command(jid, r.status)}")
        # one lock from history validation through the note write (order: state lock, then note lock;
        # record() never holds the state lock while taking a note lock), so a parallel `open` or an
        # earlier auto-close cannot slip between the check and the close
        sp = state_path(evidence_dir)
        sp.parent.mkdir(parents=True, exist_ok=True)
        try:
            with jobnote._process_lock(sp):
                data = load_state(evidence_dir)
                ent = _entry(data, r)
                h = _hours_since(ent.get("first_gone"), now_dt)
                if ent.get("auto_closed"):
                    raise tracker_ops.OpsError("already auto-closed once; not again")
                if h is None or h < MIN_GONE_HOURS:
                    raise tracker_ops.OpsError("gone history changed during the check; rerun check-live")
                data[jid] = {**ent, "auto_closed": stamp, "closed_from": r.status}
                _save_state(evidence_dir, data)        # marker durable before the note changes
                try:
                    tracker_ops.set_status(vault, jid, "closed", on_date=today, next_action=nxt, precheck=pre)
                except tracker_ops.OpsError:
                    data[jid] = ent
                    _save_state(evidence_dir, data)
                    raise
        except tracker_ops.OpsError as e:
            problems.append(f"{jid}: not closed: {e}")
            continue
        done.append((jid, r.status, reopen_command(jid, r.status, home_root)))
    return done, problems
