"""Pipeline report: aggregation, KPIs, golden SVGs on a fictional fixture, dashboard card.

Regenerate goldens intentionally with UPDATE_GOLDENS=1 and review the diff."""
from __future__ import annotations

import os
import re
import sys
import unittest
import xml.etree.ElementTree as ET
from datetime import date, timedelta
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO))

from engine import report  # noqa: E402
from engine.vault_sync import Job  # noqa: E402

GOLDEN = REPO / "tests" / "golden" / "report"
TODAY = date(2026, 12, 18)


def fixture_rows() -> list[Job]:
    """Fictional pipeline shaped like mockup 2's mock data (all names invented).

    Recent 30 days: 34 found, 13 applied, 3 interviewed, 2 offers, 1 accepted, 8 in flight."""
    rows: list[Job] = []

    def add(n, days_ago, status, reached, outcome="", applied_after=None):
        for _ in range(n):
            i = len(rows) + 1
            found = TODAY - timedelta(days=days_ago)
            applied = (found + timedelta(days=applied_after)).isoformat() if applied_after is not None else ""
            rows.append(Job(id=f"J-{i:03d}", company=f"Fixture Co {i}", role="Engineer", status=status,
                            reached=reached, outcome=outcome, found=found.isoformat(),
                            applied=applied, updated=TODAY.isoformat()))

    # --- found within 30 days (34)
    add(17, 10, "matrix", "found")                       # queued, never applied
    add(4, 12, "excluded", "found", "")                  # skipped
    add(2, 15, "closed", "applied", "ghosted", 1)
    add(2, 15, "closed", "screen", "not-selected", 1)
    add(4, 15, "applied", "applied", "", 1)
    add(2, 15, "screen", "screen", "", 1)
    add(1, 20, "interview", "interview", "", 2)
    add(1, 20, "closed", "offer", "accepted", 2)
    add(1, 20, "offer", "offer", "", 2)
    # --- 31-90 days (17)
    add(4, 60, "closed", "applied", "ghosted", 3)
    add(2, 60, "closed", "applied", "not-selected", 3)
    add(1, 60, "closed", "applied", "withdrew", 3)
    add(1, 60, "closed", "applied", "", 3)               # closed, no outcome recorded
    add(2, 70, "closed", "interview", "not-selected", 3)
    add(1, 70, "closed", "offer", "declined", 3)
    add(1, 70, "closed", "offer", "withdrew", 3)
    add(3, 80, "closed", "found", "")
    add(1, 80, "closed", "found", "withdrew")            # dropped before applying
    add(2, 85, "applied", "applied", "", 3)
    # --- older (6)
    add(3, 200, "closed", "applied", "ghosted", 3)
    add(1, 200, "closed", "interview", "not-selected", 3)
    add(1, 200, "closed", "offer", "accepted", 3)
    add(1, 200, "closed", "found", "")
    # undated job: counts in "All time" only
    rows.append(Job(id="J-999", company="Undated Co", role="Engineer", status="applied", reached="applied"))
    return rows


def nodes_by_label(rows):
    return {(n.col, n.label): n.value for n in report.build_nodes(rows)}


class AggregationTests(unittest.TestCase):
    def setUp(self):
        self.rows = fixture_rows()

    def test_windows_select_by_found_date(self):
        self.assertEqual(len(report.select(self.rows, TODAY, 30)), 34)
        self.assertEqual(len(report.select(self.rows, TODAY, 90)), 52)
        self.assertEqual(len(report.select(self.rows, TODAY, None)), 59)

    def test_window_is_n_calendar_dates_inclusive_of_today(self):
        def job(ago):
            return Job(id="J-001", company="X", role="Y", status="matrix", reached="found",
                       found=(TODAY - timedelta(days=ago)).isoformat())
        rows = [job(a) for a in (0, 29, 30, 89, 90)]
        self.assertEqual(len(report.select(rows, TODAY, 30)), 2)
        self.assertEqual(len(report.select(rows, TODAY, 90)), 4)

    def test_kpis_30d(self):
        k = report.kpis(report.select(self.rows, TODAY, 30))
        self.assertEqual((k.found, k.applied), (34, 13))
        self.assertEqual((k.responded, k.interviewed, k.offers, k.in_flight), (7, 3, 2, 8))
        self.assertEqual([c[1] for c in report.kpi_cells(k)], ["54%", "23%", "15%", "8"])

    def test_flow_conserves_jobs(self):
        for days in (30, 90, None):
            rows = report.select(self.rows, TODAY, days)
            nodes = report.build_nodes(rows)
            for n in nodes:
                if n.kids:
                    self.assertEqual(n.value, sum(k.value for k in n.kids), n.label)
            self.assertEqual(nodes[0].value, len(rows))

    def test_exit_nodes_30d(self):
        got = nodes_by_label(report.select(self.rows, TODAY, 30))
        self.assertEqual(got[(1, "Applied")], 13)
        self.assertEqual(got[(1, "Not applied")], 21)
        self.assertEqual(got[(2, "Interviewed")], 3)
        self.assertEqual(got[(2, "Ghosted")], 2)
        self.assertEqual(got[(2, "Not selected")], 2)
        self.assertEqual(got[(2, "In flight")], 6)
        self.assertEqual(got[(3, "Offer")], 2)
        self.assertEqual(got[(3, "In flight")], 1)
        self.assertEqual(got[(4, "Offer accepted")], 1)
        self.assertEqual(got[(4, "Open offer")], 1)

    def test_outcome_wording_and_symbols(self):
        labels = {v[0] for v in report.EXITS.values()}
        self.assertTrue({"Not selected", "Ghosted", "Withdrew", "Offer accepted", "Offer declined"} <= labels)
        self.assertNotIn("Passed over", labels)
        # outcome nodes differ by symbol or sub-line, not colour alone
        syms = {k: v[1] for k, v in report.EXITS.items()}
        self.assertEqual(len({syms["accepted"], syms["declined"], syms["not-selected"], syms["withdrew"]}), 4)

    def test_empty_window_has_no_division_error(self):
        k = report.kpis([])
        self.assertEqual([c[1] for c in report.kpi_cells(k)], ["—", "—", "—", "0"])
        svg = report.render_svg([], "Last 30 days")
        ET.fromstring(svg)
        self.assertIn("No jobs found", svg)

    def test_outcome_before_applying_is_kept(self):
        j = Job(id="J-001", company="X", role="Y", status="closed", reached="found", outcome="withdrew")
        got = nodes_by_label([j])
        self.assertEqual(got, {(0, "Found"): 1, (1, "Withdrew"): 1})
        self.assertEqual(report.kpis([j]).applied, 0)

    def test_status_raises_reached(self):
        j = Job(id="J-001", company="X", role="Y", status="interview", reached="applied")
        self.assertEqual(report.effective_reached(j), report.R_INTERVIEW)

    def test_deterministic(self):
        self.assertEqual(report.render_reports(self.rows, TODAY), report.render_reports(self.rows, TODAY))


class SvgTests(unittest.TestCase):
    def test_well_formed_and_accessible(self):
        for rel, svg in report.render_reports(fixture_rows(), TODAY).items():
            with self.subTest(rel):
                root = ET.fromstring(svg)
                self.assertEqual(root.get("role"), "img")
                self.assertIn("Offer accepted", svg)
                self.assertTrue(re.search(r"<desc[^>]*>.*Found \d+", svg))
                self.assertNotIn("Passed over", svg)

    def test_golden_svgs(self):
        out = report.render_reports(fixture_rows(), TODAY)
        out["pipeline-card.md"] = report.render_card(fixture_rows(), TODAY) + "\n"
        if os.environ.get("UPDATE_GOLDENS") == "1":
            GOLDEN.mkdir(parents=True, exist_ok=True)
            for rel, text in out.items():
                (GOLDEN / Path(rel).name).write_text(text, encoding="utf-8", newline="\n")
        for rel, text in out.items():
            with self.subTest(rel):
                self.assertEqual((GOLDEN / Path(rel).name).read_text("utf-8"), text)
        have = {p.name for p in GOLDEN.glob("*")}
        self.assertEqual(have, {Path(r).name for r in out})


def crowded_rows() -> list[Job]:
    """Every exit kind in every column, mostly tiny nodes next to a few big ones."""
    rows: list[Job] = []
    found = (TODAY - timedelta(days=5)).isoformat()
    combos = [("found", "closed", ""), ("found", "closed", "withdrew"), ("found", "matrix", ""),
              ("applied", "closed", "ghosted"), ("applied", "closed", "not-selected"),
              ("applied", "closed", "withdrew"), ("applied", "closed", ""), ("applied", "applied", ""),
              ("interview", "closed", "ghosted"), ("interview", "closed", "not-selected"),
              ("interview", "closed", "withdrew"), ("interview", "closed", ""), ("interview", "interview", ""),
              ("offer", "closed", "accepted"), ("offer", "closed", "declined"), ("offer", "closed", "not-selected"),
              ("offer", "closed", "withdrew"), ("offer", "offer", "")]
    for k, (reached, status, outcome) in enumerate(combos):
        for _ in range(60 if k in (2, 7) else 1):
            i = len(rows) + 1
            rows.append(Job(id=f"C-{i:03d}", company=f"Crowd Co {i}", role="Engineer", status=status,
                            reached=reached, outcome=outcome, found=found,
                            applied=found if reached != "found" else "", updated=TODAY.isoformat()))
    return rows


NUM = re.compile(r"[MLCZ]|-?\d+(?:\.\d+)?")


def _polygon(d: str) -> list[tuple[float, float]]:
    """Flatten an absolute M/L/C/Z path into a polyline."""
    toks = NUM.findall(d)
    pts: list[tuple[float, float]] = []
    i, cmd = 0, ""
    while i < len(toks):
        if toks[i] in "MLCZ":
            cmd = toks[i]
            i += 1
            continue
        n = 6 if cmd == "C" else 2
        v = [float(t) for t in toks[i:i + n]]
        i += n
        if cmd == "C":
            x0, y0 = pts[-1]
            for k in range(1, 25):
                t = k / 24
                m = 1 - t
                pts.append((m**3 * x0 + 3 * m * m * t * v[0] + 3 * m * t * t * v[2] + t**3 * v[4],
                            m**3 * y0 + 3 * m * m * t * v[1] + 3 * m * t * t * v[3] + t**3 * v[5]))
        else:
            pts.append((v[0], v[1]))
    return pts


def _hits(poly, box) -> bool:
    x0, y0, x1, y1 = box
    n = len(poly)
    inside = lambda p: x0 <= p[0] <= x1 and y0 <= p[1] <= y1  # noqa: E731
    if any(inside(p) for p in poly):
        return True
    for k in range(n):                       # sample along every edge
        (ax, ay), (bx, by) = poly[k], poly[(k + 1) % n]
        for t in range(1, 20):
            if inside((ax + (bx - ax) * t / 20, ay + (by - ay) * t / 20)):
                return True
    cx, cy, ins = (x0 + x1) / 2, (y0 + y1) / 2, False   # box swallowed by the polygon
    for k in range(n):
        (ax, ay), (bx, by) = poly[k], poly[(k + 1) % n]
        if (ay > cy) != (by > cy) and cx < ax + (cy - ay) * (bx - ax) / (by - ay):
            ins = not ins
    return ins


class LabelLayoutTests(unittest.TestCase):
    def check(self, rows, title):
        svg = report.render_svg(rows, title)
        root = ET.fromstring(svg)
        ns = "{http://www.w3.org/2000/svg}"
        vb = [float(v) for v in root.get("viewBox").split()]
        boxes = [(el.get("data-node"), (float(el.get("x")), float(el.get("y")),
                                        float(el.get("x")) + float(el.get("width")),
                                        float(el.get("y")) + float(el.get("height"))))
                 for el in root.iter(ns + "rect") if el.get("class") == "halo"]
        polys = [_polygon(el.get("d")) for el in root.iter(ns + "path")]
        self.assertGreater(len(boxes), 3)
        self.assertGreater(len(polys), 3)
        for key, b in boxes:
            self.assertTrue(b[0] >= 0 and b[1] >= 0 and b[2] <= vb[2] and b[3] <= vb[3], f"{key} leaves the canvas")
            for poly in polys:
                self.assertFalse(_hits(poly, b), f"label {key} sits on a flow band")
        for i, (ka, a) in enumerate(boxes):
            for kb, b in boxes[i + 1:]:
                self.assertFalse(a[0] < b[2] and b[0] < a[2] and a[1] < b[3] and b[1] < a[3],
                                 f"labels {ka} and {kb} overlap")
        # phone check: an image shown 390px wide must keep every label at 11px or more
        scale = 390 / vb[2]
        for el in root.iter(ns + "text"):
            if el.get("font-size"):
                self.assertGreaterEqual(float(el.get("font-size")) * scale, 11.0, "label too small at 390px")
        self.assertLessEqual(vb[2], 420)
        return svg

    def test_fixture_windows_have_clear_labels(self):
        for days, name in ((30, "30d"), (90, "90d"), (None, "all")):
            with self.subTest(name):
                self.check(report.select(fixture_rows(), TODAY, days), name)

    def test_crowded_case_has_clear_labels(self):
        rows = crowded_rows()
        kinds = {n.key for n in report.build_nodes(rows)}
        self.assertGreaterEqual(len(kinds), 12)          # really is crowded
        self.check(rows, "crowded")

    def test_checker_catches_a_label_on_a_band(self):
        poly = _polygon("M0,0 L100,0 C120,0 120,50 140,50 L140,60 C120,60 120,10 100,10 L0,10 Z")
        self.assertTrue(_hits(poly, (20, 2, 60, 8)))
        self.assertFalse(_hits(poly, (20, 20, 60, 40)))


class CardTests(unittest.TestCase):
    def test_card_embeds_each_window_and_kpis(self):
        card = report.render_card(fixture_rows(), TODAY)
        for key in ("30d", "90d", "all"):
            self.assertIn(f"![[pipeline-{key}.svg]]", card)
        self.assertIn("| **54%** | **23%** | **15%** | **8** |", card)
        self.assertIn("Young cohort", card)
        self.assertIn("[!abstract]+ Last 30 days", card)


if __name__ == "__main__":
    unittest.main()
