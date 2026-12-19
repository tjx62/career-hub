#!/usr/bin/env python3
"""tracker.md parser + validator for career-hub (plan 1.2).

Tracker table columns (the canonical workspace header):
    | ID | Company | Role | Comp | Lane variant | Status | Next action | Applied date | Notes |

- Cells may contain markdown-escaped pipes (``\\|``).
- A blank line ends a table block; stray ``|``-lines after a blank gap inside
  the first table's span are reported as non-contiguous (plan task 0.5 bug class).
- Status enum (plan D9): matrix, tailored, applied, screen, interview, offer,
  closed, excluded, hold. ``user-decide`` is a next action, not a status.
- Dedupe key: normalized-company | normalized-title | canonical ATS URL.

Read-only library + report CLI: ``python engine/tracker.py <path-to-tracker.md>``
"""
from __future__ import annotations

import re
import sys
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

COLUMNS = ["ID", "Company", "Role", "Comp", "Lane variant",
           "Status", "Next action", "Applied date", "Notes"]

STATUS_ENUM = ["matrix", "tailored", "applied", "screen", "interview",
               "offer", "closed", "excluded", "hold"]

URL_RE = re.compile(r"https?://\S+")
LINKEDIN_ID_RES = [re.compile(r"LinkedIn\s+(?:posting\s+|id\s+|saved\s+(?:job\s+)?|job\s+)?#?\s*(\d{6,})", re.I),
                   re.compile(r"/jobs/view/(\d{6,})")]
ID_RE = re.compile(r"^J-\d{3,}$")   # width grows past J-999, like the job-note allocator

# finding severities
ERROR = "error"
WARNING = "warning"


@dataclass
class Row:
    line_no: int
    cells: list[str]

    @property
    def id(self) -> str:
        return self.cells[0].strip()

    @property
    def company(self) -> str:
        return self.cells[1].strip()

    @property
    def role(self) -> str:
        return self.cells[2].strip()

    @property
    def status(self) -> str:
        return self.cells[5].strip().lower()

    @property
    def action_notes(self) -> str:
        return " | ".join(c.strip() for c in self.cells[6:])

    @property
    def url(self) -> str:
        m = URL_RE.search(self.action_notes)
        return m.group(0).rstrip(") ,.;") if m else ""

    @property
    def linkedin_ids(self) -> list[str]:
        found: set[str] = set()
        for rx in LINKEDIN_ID_RES:
            found.update(rx.findall(self.action_notes))
        return sorted(found)

    @property
    def dedupe_key(self) -> tuple[str, str, str]:
        return (normalize(self.company), normalize(self.role), self.url)


def normalize(s: str) -> str:
    """Dedupe form: accents dropped, case folded, punctuation collapsed. Non-Latin letters and
    digits are kept (a name with no ASCII must never normalize to the empty string)."""
    s = unicodedata.normalize("NFKD", s)
    s = "".join(ch for ch in s if not unicodedata.combining(ch)).casefold()
    s = re.sub(r"[\W_]+", " ", s).strip()
    return re.sub(r"\s+", " ", s)


def _split_row(line: str) -> list[str] | None:
    s = line.strip()
    if not (s.startswith("|") and s.endswith("|")):
        return None
    inner = s[1:-1]
    parts = re.split(r"(?<!\\)\|", inner)
    parts = [p.replace("\\|", "|").strip() for p in parts]
    return parts


@dataclass
class Report:
    path: str
    rows: list[Row] = field(default_factory=list)
    findings: list[tuple[str, str, str]] = field(default_factory=list)  # (severity, code, detail)

    def error(self, code: str, detail: str) -> None:
        self.findings.append((ERROR, code, detail))

    def warn(self, code: str, detail: str) -> None:
        self.findings.append((WARNING, code, detail))

    @property
    def errors(self) -> list[tuple[str, str, str]]:
        return [f for f in self.findings if f[0] == ERROR]

    def summary(self) -> str:
        counts: dict[str, int] = {}
        for r in self.rows:
            counts[r.status] = counts.get(r.status, 0) + 1
        counts_s = ", ".join(f"{k}={v}" for k, v in sorted(counts.items()))
        lines = [f"tracker: {self.path}",
                 f"rows: {len(self.rows)} ({counts_s or 'no status values'})",
                 f"findings: {len(self.errors)} error(s), "
                 f"{len(self.findings) - len(self.errors)} warning(s)"]
        for sev, code, detail in self.findings:
            lines.append(f"  [{sev.upper()}] {code}: {detail}")
        return "\n".join(lines)


def parse_tracker(path: Path) -> Report:
    rep = Report(path=str(path))
    lines = path.read_text(encoding="utf-8").splitlines()

    header_idx = None
    for i, line in enumerate(lines, 1):
        s = line.strip()
        if s.upper().startswith("| ID |") or s.upper().startswith("|ID |") or s.upper().startswith("| ID|"):
            header_idx = i
            break
    if header_idx is None:
        rep.error("E-HEADER", "no tracker table header row found")
        return rep
    head = _split_row(lines[header_idx - 1]) or []
    if [h.strip().lower() for h in head] != [c.lower() for c in COLUMNS]:
        # cells are read by position: a reordered or renamed header would silently swap fields
        rep.error("E-HEADER", f"header columns {head} do not match the expected {COLUMNS}")
        return rep

    # walk the contiguous block after the header (+ its |---| separator)
    i = header_idx + 1
    if i <= len(lines) and set(lines[i - 1].replace("|", "").replace("-", "").strip()) == set():
        i += 1
    blank_seen = False
    started = False
    while i <= len(lines):
        s = lines[i - 1].strip()
        if s.startswith("|"):
            if blank_seen:
                rep.error("E-CONTIGUITY",
                          f"table resumes after a blank line at line {i}: {s[:60]!r} — "
                          "rows after the gap are stranded (markdown renders them outside the table)")
            cells = _split_row(lines[i - 1])
            if cells is None or len(cells) < len(COLUMNS):
                rep.error("E-COLUMNS", f"line {i}: {len(cells or [])} cells, expected >= {len(COLUMNS)}")
            else:
                # keep the Notes tail joined rather than dropping overflow cells
                if len(cells) > len(COLUMNS):
                    rep.warn("W-OVERFLOW", f"line {i}: {len(cells)} cells, expected {len(COLUMNS)} "
                             "(escape a literal pipe as \\|); extra cells were folded into Notes")
                    tail = " | ".join(cells[len(COLUMNS) - 1:])
                    cells = cells[:len(COLUMNS)]
                    cells[-1] = tail
                rep.rows.append(Row(line_no=i, cells=cells))
            started = True
            blank_seen = False
        elif s == "":
            if started:
                blank_seen = True
        else:
            # a heading or prose after the table ends the block
            if started:
                rep.warn("W-SECTION", f"table block interrupted by prose/heading at line {i}: {s[:50]!r}")
            break
        i += 1
    # anything below the end of the table that still looks like a job row is a stranded row
    # (a malformed line mid-table, e.g. a missing leading pipe, must not silently drop the rest)
    for j in range(1, len(lines) + 1):
        if header_idx < j < i:
            continue        # inside the table block (parsed above)
        if j != header_idx and re.match(r"^\s*\|?\s*J-\d+\s*\|", lines[j - 1]):
            rep.error("E-STRANDED", f"line {j} looks like a job row but is outside the table "
                      f"(table ended at line {i}): {lines[j - 1].strip()[:60]!r}")

    # per-row validation
    ids: dict[str, int] = {}
    by_url: dict[str, list[Row]] = {}
    by_key: dict[tuple[str, str], list[Row]] = {}
    by_li: dict[str, list[Row]] = {}
    for row in rep.rows:
        if not ID_RE.match(row.id):
            rep.error("E-ID", f"line {row.line_no}: bad tracker id {row.id!r}")
        ids.setdefault(row.id, 0)
        ids[row.id] += 1
        if row.status not in STATUS_ENUM:
            rep.error("E-STATUS", f"line {row.line_no} ({row.id}): status {row.status!r} not in enum {STATUS_ENUM}")
        if row.url:
            by_url.setdefault(row.url, []).append(row)
        key2 = row.dedupe_key[:2]
        by_key.setdefault(key2, []).append(row)
        for li in row.linkedin_ids:
            by_li.setdefault(li, []).append(row)
    for rid, n in ids.items():
        if n > 1:
            rep.error("E-DUPID", f"tracker id {rid!r} appears {n} times")
    for url, rs in by_url.items():
        if len(rs) > 1:
            rep.warn("W-DUPURL", f"url shared by {', '.join(r.id for r in rs)}: {url}")
    for (co, ti), rs in by_key.items():
        if len(rs) > 1 and len({r.url for r in rs}) > 1:
            rep.warn("W-SAMEROLE", f"company/title pair shared by {', '.join(r.id for r in rs)} with different reqs: {co} | {ti}")
    for li, rs in by_li.items():
        if len(rs) > 1:
            rep.warn("W-LINKEDIN", f"LinkedIn id {li} cited by {', '.join(r.id for r in rs)}")
    for row in rep.rows:
        if row.status == "tailored" and "jd:flagged" in row.cells[8].casefold():
            rep.warn("W-JDFLAG", f"{row.id}: posting flagged by the hygiene firewall while "
                       f"being tailored - follow the Truthful-AI rule (hand-write)")
    return rep


def main(argv: list[str]) -> int:
    if len(argv) != 2:
        print(__doc__)
        return 2
    rep = parse_tracker(Path(argv[1]))
    print(rep.summary())
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv))
