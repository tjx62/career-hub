"""Pipeline report (P6): KPI row + compact Sankey SVG for 30 days / 90 days / all time.

Pure and deterministic: rows in, text out; standard library only, no clock reads (the
caller passes ``today``). Rows are any objects with ``status``, ``reached``, ``outcome``,
``found``, ``applied`` and ``updated`` text attributes (engine.vault_sync.Job).

Flow per job: Found -> Applied -> Interview -> Offer, stopping at the furthest stage the
job reached (``reached``, raised to ``status`` when status is further along), then exiting
to its outcome node, or to "In flight" while it is still active. Screen is folded into the
Applied -> Interview step (mockup 2's compact card) but counts as a response in the KPIs.

Cohort: a job belongs to a window by its ``found`` date (falling back to ``applied``, then
``updated``); jobs with no date at all appear only in "All time". A job whose ``found`` date is only an
estimate (``found_estimated``, set by ``career migrate`` from the tracker's file date) is also
left out of the 30/90-day windows: a guessed date would put a whole backlog on one day and make
"last 30 days" a statement nobody observed. The card says how many were left out; they stay in
"All time", which does not depend on dates.

By source: the same KPIs per ``source`` (how the job entered: ingest, manual, referral; notes
without one count as ``unset``), all time. The card shows it only when the vault has jobs from
more than one source: a single row compares nothing.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import date, timedelta
from html import escape

from engine import schema

WINDOWS = (("30d", "Last 30 days", 30), ("90d", "Last 90 days", 90), ("all", "All time", None))
REPORT_DIR = "Reports"

# ---- palette (colour-blind safe: outcomes also differ by symbol, position and label) ----
STAGE = "#2f5d8a"
C_NOT_APPLIED = "#9aa5b1"
C_GHOSTED = "#b7aea3"
C_NOT_SELECTED = "#c4553a"
C_WITHDREW = "#6b7a8d"
C_ACCEPTED = "#1f8a6a"
C_DECLINED = "#d9a21b"
C_ACTIVE = "#5aa0c8"
C_CLOSED = "#9aa5b1"
INK = "#1d2733"
SUB = "#4a5a6a"
FONT = "Inter,Segoe UI,Helvetica,Arial,sans-serif"

RANK = {s: schema.stage_rank(s) for s in schema.REACHED_ENUM}
R_APPLIED, R_SCREEN, R_INTERVIEW, R_OFFER = (RANK[s] for s in ("applied", "screen", "interview", "offer"))

# exit kinds -> (label, symbol, colour, sub-line, sort order)
EXITS = {
    "accepted":     ("Offer accepted", "✓ ", C_ACCEPTED, "", 0),
    "declined":     ("Offer declined", "↩ ", C_DECLINED, "", 1),
    "not-selected": ("Not selected", "✕ ", C_NOT_SELECTED, "", 2),
    "withdrew":     ("Withdrew", "– ", C_WITHDREW, "you stepped out", 3),
    "ghosted":      ("Ghosted", "", C_GHOSTED, "no further reply", 4),
    "closed":       ("Closed", "", C_CLOSED, "no outcome recorded", 5),
    "active":       ("In flight", "", C_ACTIVE, "", 6),
}


# ------------------------------------------------------------------ aggregation
def effective_reached(row) -> int:
    """Furthest stage rank: `reached`, raised to `status` (or to applied when an applied date is recorded)."""
    return max(RANK.get(row.reached, -1), RANK.get(row.status, -1),
               R_APPLIED if (row.applied or "").strip() else -1,
               R_OFFER if row.outcome in ("accepted", "declined") else -1, 0)


def exit_kind(row) -> str:
    if row.outcome in schema.OUTCOME_ENUM:
        return row.outcome
    if row.status in ("closed", "excluded"):
        return "closed"
    return "active"


def cohort_date(row) -> date | None:
    for v in (row.found, row.applied, row.updated):
        try:
            return date.fromisoformat((v or "").strip())
        except ValueError:
            continue
    return None


def select(rows, today: date, days: int | None) -> list:
    if days is None:
        return list(rows)
    start = today - timedelta(days=days - 1)   # `days` calendar dates, today included
    out = []
    for r in rows:
        if getattr(r, "found_estimated", False):
            continue
        d = cohort_date(r)
        if d is not None and start <= d <= today:
            out.append(r)
    return out


@dataclass
class Kpis:
    found: int = 0
    applied: int = 0
    responded: int = 0
    interviewed: int = 0
    offers: int = 0
    in_flight: int = 0

    def rate(self, n: int) -> str:
        return f"{round(100 * n / self.applied)}%" if self.applied else "—"


def estimated_count(rows) -> int:
    """Jobs whose found date is a guess: left out of the dated windows."""
    return sum(1 for r in rows if getattr(r, "found_estimated", False))


def kpis(rows) -> Kpis:
    k = Kpis(found=len(rows))
    for r in rows:
        rk = effective_reached(r)
        if rk < R_APPLIED:
            continue
        k.applied += 1
        kind = exit_kind(r)
        if rk >= R_SCREEN or kind == "not-selected":
            k.responded += 1          # any reply, rejection included
        if rk >= R_INTERVIEW:
            k.interviewed += 1
        if rk >= R_OFFER:
            k.offers += 1
        if kind == "active":
            k.in_flight += 1
    return k


SOURCE_ORDER = (*schema.SOURCE_ENUM, "unset")


def by_source(rows) -> list[tuple[str, Kpis]]:
    """(source, KPIs) for each source that has jobs, in SOURCE_ORDER; unknown values count as unset."""
    groups: dict[str, list] = {}
    for r in rows:
        s = (getattr(r, "source", "") or "").strip().lower()
        groups.setdefault(s if s in schema.SOURCE_ENUM else "unset", []).append(r)
    return [(s, kpis(groups[s])) for s in SOURCE_ORDER if s in groups]


def source_table(groups: list[tuple[str, Kpis]]) -> list[str]:
    head = ["Source", "Found", "Applied", *(c[0] for c in kpi_cells(Kpis()))]
    out = ["| " + " | ".join(head) + " |", "|" + "---|" * len(head)]
    for s, k in groups:
        out.append("| " + " | ".join([s, str(k.found), str(k.applied), *(c[1] for c in kpi_cells(k))]) + " |")
    return out


def kpi_cells(k: Kpis) -> list[tuple[str, str, str]]:
    """(label, value, note) in the order of mockup 2's KPI row."""
    return [("Response rate", k.rate(k.responded), "any reply, incl. rejection"),
            ("Interview rate", k.rate(k.interviewed), "of applied"),
            ("Offer rate", k.rate(k.offers), "of applied"),
            ("In flight", str(k.in_flight), "still active")]


@dataclass
class Node:
    key: str
    col: int
    label: str
    value: int
    colour: str
    symbol: str = ""
    sub: str = ""
    parent: "Node | None" = None
    bold: bool = False
    hatch: bool = False
    # layout
    y: float = 0.0
    h: float = 0.0
    out: float = 0.0   # running offset of ribbons leaving this node
    x: float = 0.0
    w: float = 0.0
    lbox: tuple = ()   # label halo box x0, y0, x1, y1
    tx: float = 0.0
    ty: float = 0.0
    kids: list = field(default_factory=list)


def _pct(n: int, d: int, of: str) -> str:
    return f"{round(100 * n / d)}% of {of}" if d else ""


def build_nodes(rows) -> list[Node]:
    """Tree of nodes (every node has one parent) with non-zero values only."""
    counts: dict[tuple[int, str], int] = {}
    n_found = len(rows)
    n_applied = n_int = n_offer = 0
    for r in rows:
        rk = effective_reached(r)
        kind = exit_kind(r)
        n_applied += rk >= R_APPLIED
        n_int += rk >= R_INTERVIEW
        n_offer += rk >= R_OFFER
        # the stage the job stopped at decides which column its exit sits in
        stop = 0 if rk < R_APPLIED else 1 if rk < R_INTERVIEW else 2 if rk < R_OFFER else 3
        if stop == 0 and kind in ("active", "closed"):
            kind = "not-applied"      # skipped or still queued: no recorded outcome
        counts[(stop, kind)] = counts.get((stop, kind), 0) + 1

    nodes: list[Node] = []
    found = Node("found", 0, "Found", n_found, STAGE, bold=True)
    nodes.append(found)

    def add(node: Node, parent: Node) -> Node:
        node.parent = parent
        parent.kids.append(node)
        nodes.append(node)
        return node

    def exits(stop: int, parent: Node, col: int) -> None:
        for kind in sorted(EXITS, key=lambda k: EXITS[k][4]):
            n = counts.get((stop, kind), 0)
            if not n:
                continue
            label, sym, colour, sub, _ = EXITS[kind]
            if kind == "active" and stop == 3:
                label = "Open offer"
            if kind == "not-selected":
                sub = {0: "before applying", 1: "before interview", 2: "after interview", 3: "offer rescinded"}[stop]
            add(Node(f"x{stop}-{kind}", col, label, n, colour, sym, sub, hatch=(kind == "active")), parent)

    n_not_applied = counts.get((0, "not-applied"), 0)
    if n_applied:
        applied = add(Node("applied", 1, "Applied", n_applied, STAGE, sub=_pct(n_applied, n_found, "found"), bold=True), found)
    if n_not_applied:
        add(Node("not-applied", 1, "Not applied", n_not_applied, C_NOT_APPLIED, sub="skip or queue"), found)
    exits(0, found, 1)          # outcomes recorded before applying (e.g. withdrew)
    if n_applied:
        if n_int:
            interview = add(Node("interview", 2, "Interviewed", n_int, STAGE, sub=_pct(n_int, n_applied, "applied"), bold=True), applied)
        exits(1, applied, 2)
        if n_int:
            if n_offer:
                offer = add(Node("offer", 3, "Offer", n_offer, STAGE, sub=_pct(n_offer, n_int, "interviewed"), bold=True), interview)
            exits(2, interview, 3)
            if n_offer:
                exits(3, offer, 4)
    return nodes


# ------------------------------------------------------------------ SVG layout
# A compact top-down Sankey, 400 units wide so that a phone shows it at about
# 1:1 (13px labels stay ~13px). Flow runs down the page: a node's width is its
# value, and a stage's children hang below it, left to right. Rows go Found,
# its exits, Applied, its exits, ... with each stage's exits stacked so that
# the bands to lower rows always run left of the bars above them. All labels
# live in one column on the right, clear of every bar and band, tied to their
# bar by a thin dotted leader; each has a soft halo box.
W = 400.0
COL_X0 = 12.0
BAR = 14.0              # bar thickness
MIN_BAR = 3.0           # narrowest bar
ROW_MIN = 30.0          # least spacing between row centres (leaves room for the bands)
ROW_GAP = 6.0           # least gap between two label boxes
LEAD = 12.0             # bars end at least this far before the label column
HALO = 2.5              # halo box padding around the text
RIGHT = 8.0
TOP = 62.0              # centre of the first row
LINE1, LINE2 = 13.0, 11.5
BOX_H1, BOX_H2 = 20.0, 36.0          # halo box height: one line / two lines


def _f(v: float) -> str:
    s = f"{v:.2f}".rstrip("0").rstrip(".")
    return "0" if s in ("", "-0") else s


def _tw(text: str, size: float, bold: bool = False) -> float:
    """Conservative text width (an overestimate for Inter, Segoe UI, Helvetica and Arial)."""
    return len(text) * size * (0.56 if bold else 0.54)


def _line1(n: Node) -> str:
    return f"{n.symbol}{n.label} {n.value}"


def _label_w(n: Node) -> float:
    w = _tw(_line1(n), LINE1, bold=n.bold)
    if n.sub:
        w = max(w, _tw(n.sub, LINE2))
    return w + 2 * HALO


def layout(nodes: list[Node]) -> float:
    """Assign x/y/w and the label box to every node. Returns the canvas height."""
    xl = W - RIGHT - max(_label_w(n) for n in nodes)       # left edge of the label column
    budget = xl - LEAD - COL_X0
    scale = budget / (nodes[0].value or 1)
    for _ in range(40):                # tiny bars have a floor width: shrink until the widest row fits
        for n in reversed(nodes):      # children are appended after parents
            n.w = max(n.value * scale, MIN_BAR, sum(k.w for k in n.kids))
            n.h = BAR
        if nodes[0].w <= budget + 0.01:
            break
        scale *= budget / nodes[0].w
    nodes[0].x = COL_X0
    for n in nodes:                    # children sit left to right under their parent
        off = 0.0
        for k in n.kids:
            k.x = n.x + off
            off += k.w
    # rows: each stage, then its exits (the rightmost exit first, so that the bands to
    # the rows below always run to the left of the bars above them)
    rows: list[Node] = []
    for st in (n for n in nodes if n.bold):
        rows.append(st)
        rows.extend(reversed([k for k in st.kids if not k.bold]))
    cy = TOP
    prev = 0.0
    for r in rows:
        bh = BOX_H2 if r.sub else BOX_H1
        cy = TOP if r is rows[0] else cy + max(ROW_MIN, prev / 2 + bh / 2 + ROW_GAP)
        prev = bh
        r.y = cy - BAR / 2
        r.lbox = (xl - HALO, cy - bh / 2, xl - HALO + _label_w(r), cy + bh / 2)
        r.tx = xl
        r.ty = r.lbox[1] + 14.5
    return cy + prev / 2 + 14


def _ribbon(p: Node, c: Node) -> str:
    y0, y1 = p.y + BAR, c.y
    xa, xb = c.x, c.x + c.w
    fill = c.colour if not c.hatch else C_ACTIVE
    op = "0.3" if c.colour == STAGE else "0.34"
    return (f'<path d="M{_f(xa)},{_f(y0)} L{_f(xb)},{_f(y0)} L{_f(xb)},{_f(y1)} L{_f(xa)},{_f(y1)} Z" '
            f'fill="{fill}" fill-opacity="{op}"/>')


def _text(x: float, y: float, size: float, weight: int, fill: str, body: str) -> str:
    return (f'<text x="{_f(x)}" y="{_f(y)}" font-size="{_f(size)}" font-weight="{weight}" fill="{fill}" '
            f'stroke="#fff" stroke-width="3" paint-order="stroke" stroke-linejoin="round">{body}</text>')


def alt_text(title: str, nodes: list[Node]) -> str:
    parts = [f"{n.label} {n.value}" for n in nodes]
    return f"{title}: " + ", ".join(parts) + "." if nodes else f"{title}: no jobs in this window."


def render_svg(rows, title: str) -> str:
    """The compact Sankey for one window. Deterministic: same rows -> same bytes."""
    nodes = build_nodes(rows)
    w = W
    if not rows:
        h = 96
        body = [f'<text x="16" y="26" font-size="16" font-weight="700" fill="{INK}">{escape(title)}</text>',
                f'<text x="16" y="62" font-size="13" fill="{SUB}">No jobs found in this window yet.</text>']
        desc = alt_text(title, [])
    else:
        h = layout(nodes)
        body = [f'<text x="16" y="26" font-size="16" font-weight="700" fill="{INK}">{escape(title)}</text>']
        for n in nodes:
            if n.parent:
                body.append(_ribbon(n.parent, n))
        for n in nodes:                       # dotted leader from the bar to its label
            x0, cy, x1 = n.x + n.w + 4, n.y + BAR / 2, n.lbox[0] - 3
            if x1 - x0 > 6:
                body.append(f'<line x1="{_f(x0)}" y1="{_f(cy)}" x2="{_f(x1)}" y2="{_f(cy)}" '
                            f'stroke="#c3ccd5" stroke-width="1" stroke-dasharray="1.5 3"/>')
        for n in nodes:
            fill = "url(#hatch)" if n.hatch else n.colour
            stroke = f' stroke="{C_ACTIVE}" stroke-width="1"' if n.hatch else ""
            body.append(f'<rect x="{_f(n.x)}" y="{_f(n.y)}" width="{_f(n.w)}" height="{_f(n.h)}" fill="{fill}"{stroke} rx="2"/>')
        for n in nodes:
            x0, y0, x1, y1 = n.lbox
            body.append(f'<rect class="halo" data-node="{n.key}" x="{_f(x0)}" y="{_f(y0)}" width="{_f(x1 - x0)}" '
                        f'height="{_f(y1 - y0)}" rx="5" fill="#fff" fill-opacity="0.85"/>')
            weight = 700 if n.bold else 500
            body.append(_text(n.tx, n.ty + (0 if n.sub else 1), LINE1, weight, INK,
                              f'{escape(n.symbol + n.label)} <tspan font-weight="700">{n.value}</tspan>'))
            if n.sub:
                body.append(_text(n.tx, n.ty + 16, LINE2, 400, SUB, escape(n.sub)))
        desc = alt_text(title, nodes)
    defs = ('<defs><pattern id="hatch" width="6" height="6" patternUnits="userSpaceOnUse" '
            'patternTransform="rotate(45)"><rect width="6" height="6" fill="#dcecf6"/>'
            f'<rect width="2.4" height="6" fill="{C_ACTIVE}"/></pattern></defs>')
    head = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {_f(w)} {_f(h)}" width="{_f(w)}" height="{_f(h)}" '
            f'font-family="{FONT}" role="img" aria-labelledby="t d">'
            f'<title id="t">Job pipeline, {escape(title.lower())}</title><desc id="d">{escape(desc)}</desc>')
    return "\n".join([head, defs, f'<rect width="{_f(w)}" height="{_f(h)}" fill="#ffffff"/>', *body, "</svg>"]) + "\n"


# ------------------------------------------------------------------ markdown card
def kpi_table(k: Kpis) -> list[str]:
    cells = kpi_cells(k)
    return ["| " + " | ".join(c[0] for c in cells) + " |",
            "|" + "---|" * len(cells),
            "| " + " | ".join(f"**{c[1]}**" for c in cells) + " |",
            "| " + " | ".join(f"*{c[2]}*" for c in cells) + " |"]


AS_OF_PREFIX = "*As of "


def render_card(rows, today: date, review_note: bool = False) -> str:
    """The dashboard's pipeline section: one foldable callout per window (30 days open)."""
    # a wikilink to a missing note is a dead link in Obsidian: link only when the note exists
    review = "[[Review - Backfill]]" if review_note else "`Review - Backfill.md`"
    lines = ["## Pipeline", f"{AS_OF_PREFIX}{today.isoformat()}. Flow per job: Found → Applied → Interview → Offer, "
             "exiting to its outcome or In flight. Windows count jobs by the date they were found.*", ""]
    for i, (key, title, days) in enumerate(WINDOWS):
        sel = select(rows, today, days)
        k = kpis(sel)
        lines.append(f"> [!abstract]{'+' if i == 0 else '-'} {title} · {k.found} found, {k.applied} applied")
        lines += ["> " + ln for ln in kpi_table(k)]
        lines += [">", f"> ![[pipeline-{key}.svg]]"]
        if days is not None and estimated_count(rows):
            n = estimated_count(rows)
            lines += [">", f"> *{n} job{'s' if n != 1 else ''} with an estimated found date "
                      f"{'are' if n != 1 else 'is'} left out of this window (still counted in All time); "
                      f"confirm the dates in {review}.*"]
        if days == 30 and k.applied:
            lines += [">", "> *Young cohort: recent applications are still resolving, so these rates "
                      "will keep moving.*"]
        lines.append("")
    groups = by_source(rows)
    if len(groups) > 1:
        lines.append("> [!abstract]- By source · all time")
        lines += ["> " + ln for ln in source_table(groups)]
        lines.append("")
    return "\n".join(lines)


def render_reports(rows, today: date) -> dict[str, str]:
    """Vault-relative path -> SVG text, for every window."""
    return {f"{REPORT_DIR}/pipeline-{key}.svg": render_svg(select(rows, today, days), title)
            for key, title, days in WINDOWS}
