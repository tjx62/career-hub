#!/usr/bin/env python3
"""Cherry-pick composer engine (plan D7) — the de-personalized generalization of the
Dec-6 workspace compose.

Differences from the original (and nothing else — parse/compose stay line-for-line):
- home discovery lives in engine/paths.py (find_home); a bare path is auto-detected
- identity for the pypdf gate comes from the source's `@block name` line (D7-1)
- lanes resolve `tailored/_<x>.md` first, then `tailored/<x>.md` (D7-2)
- output naming stays in the pick's `output:` key (D7-3)
- `max_pages` from career.toml `[engine]` (D7-4)
- renderer import is a normal `from engine import render` (D7-5)
"""
from __future__ import annotations

import hashlib
import re
import sys
from pathlib import Path

from engine import paths, render  # noqa: E402

SOURCE_NAME = "resume-source.md"
TAILOR_SUBDIR = "tailored"


def resolve_lane(workspace, name: str) -> Path:
    tailor = paths.as_home(workspace).resume_dir / TAILOR_SUBDIR
    for cand in (tailor / f"_{name}.md", tailor / f"{name}.md"):
        if cand.exists():
            return cand
    raise SystemExit(f"compose: pick list not found for lane/name {name!r} in {tailor}")


def parse_source(text):
    """Parse @section/@role/@block directives into a block registry."""
    blocks, order = {}, []
    section = role = ""
    cur = None  # [id, tags, section, role, lines]

    def flush(cur):
        if cur is not None and cur[4]:
            blocks[cur[0]] = {"id": cur[0], "tags": cur[1], "section": cur[2],
                              "role": cur[3], "lines": cur[4]}
            order.append(cur[0])

    for raw in text.splitlines():
        line = raw.rstrip()
        s = line.strip()
        if s.startswith("@section "):
            flush(cur); cur = None
            section = s[len("@section "):].strip()
            role = ""
        elif s.startswith("@role "):
            flush(cur); cur = None
            role = s[len("@role "):].strip()
        elif s.startswith("@block "):
            flush(cur)
            parts = s[len("@block "):].strip().split()
            tags = []
            for p in parts[1:]:
                if p.startswith("tags:"):
                    tags = [t for t in p[5:].split(",") if t]
            cur = [parts[0], tags, section, role, []]
        elif s.startswith("@end"):
            flush(cur); cur = None
        elif s.startswith(">"):
            continue  # source-file annotations (block quotes) never render
        elif cur is not None and s:
            cur[4].append(line)
    flush(cur)
    return blocks, order


def parse_pick(text):
    """Parse a pick list (tailored/<name>.md)."""
    pick = {"experience": []}
    ctx = None
    for raw in text.splitlines():
        s = raw.strip()
        if not s or s.startswith("#"):
            continue
        m = re.match(r"^(\s+)([\w-]+):\s*(.*)$", raw.rstrip())
        if m and ctx == "experience":
            ids = [i for i in re.split(r"[,\s]+", m.group(3).strip()) if i]
            pick["experience"].append((m.group(2), ids))
            continue
        m = re.match(r"^([\w-]+):\s*(.*)$", s)
        if not m:
            continue
        k, v = m.group(1), m.group(2).strip()
        ctx = k
        if k == "experience":
            continue
        if k in ("skills", "certs", "education"):
            pick[k] = [i for i in re.split(r"[,\s]+", v) if i]
        else:
            pick[k] = v
    return pick


def compose(pick, blocks):
    """Assemble the rendered markdown line list from the pick."""
    def bl(bid):
        blk = blocks.get(bid)
        if blk is None:
            sys.exit(f"compose: block id not found in {SOURCE_NAME}: {bid}")
        return blk["lines"]

    name = blk_lines_name(blocks)
    out = []
    out += name + bl(pick["headline"]) + bl("contact") + [""]
    if pick.get("summary"):
        out += ["## Summary"] + bl(pick["summary"]) + [""]
    if pick.get("experience"):
        out += ["## Experience", ""]
        groups = []
        for role, ids in pick["experience"]:
            lines = bl(f"{role}--hdr") + bl(f"{role}--date")
            lines += [ln for bid in ids for ln in bl(bid)]
            groups.append(lines)
        for i, g in enumerate(groups):
            out += g
            if i < len(groups) - 1:
                out += [""]
    if pick.get("skills"):
        out += ["", "## Skills"] + [ln for bid in pick["skills"] for ln in bl(bid)]
    if pick.get("certs"):
        out += ["", "## Certifications"] + [ln for bid in pick["certs"] for ln in bl(bid)]
    if pick.get("education"):
        out += ["", "## Education"] + [ln for bid in pick["education"] for ln in bl(bid)]
    return out


def blk_lines_name(blocks) -> list[str]:
    blk = blocks.get("name")
    if blk is None:
        sys.exit(f"compose: block id not found in {SOURCE_NAME}: name")
    return blk["lines"]


def resume_name(blocks) -> str:
    """Full name for the pypdf gate, from the `@block name` line minus '# ' (D7-1)."""
    lines = blk_lines_name(blocks)
    first = lines[0].strip()
    return first[len("# "):].strip() if first.startswith("# ") else first


def pypdf_check(pdf_path: Path, expected_name: str, max_pages: int = 2):
    from pypdf import PdfReader
    reader = PdfReader(str(pdf_path))
    text = "\n".join((p.extract_text() or "") for p in reader.pages)
    pages = len(reader.pages)
    tokens = expected_name.split()
    ok = pages <= max_pages and all(tok in text for tok in tokens[:2])
    return pages, ok, text, expected_name


def run_compose(workspace: Path, name: str, outdir: Path | None = None,
                max_pages: int = 2, verbose: bool = True,
                template: str | None = None) -> dict:
    """Full composition + docx/pdf build + pypdf gate. Returns a result dict."""
    home = paths.as_home(workspace)
    src = home.resume_dir / SOURCE_NAME
    pick_file = resolve_lane(workspace, name)
    pick = parse_pick(pick_file.read_text(encoding="utf-8"))
    blocks, order = parse_source(src.read_text(encoding="utf-8"))
    out_lines = compose(pick, blocks)

    stem = pick.get("output") or name
    out_dir = Path(outdir) if outdir else home.out_dir
    out_dir.mkdir(parents=True, exist_ok=True)
    # canary & injection guard (read-only): quarantined phrases must never reach output
    from engine import posting_hygiene as posting_hygiene_mod
    posting_hygiene_mod.assert_no_canary(out_lines, posting_hygiene_mod.load_canary_phrases(home))
    md_path = out_dir / f"{stem}.md"
    md_path.write_text("\n".join(out_lines) + "\n", encoding="utf-8", newline="\n")

    docx_path = out_dir / f"{stem}.docx"
    pdf_path = out_dir / f"{stem}.pdf"
    render.build_docx(out_lines, docx_path)
    render.build_pdf(out_lines, pdf_path)

    expected_name = resume_name(blocks)
    pages, ok, text, exp = pypdf_check(pdf_path, expected_name, max_pages)
    if verbose:
        print(f"composed {stem}: {len(out_lines)} lines, md -> {md_path}")
        print(f"built {stem}.docx + {stem}.pdf")
        print(f"pypdf round-trip: pages={pages}, text-layer={'OK' if ok else 'FAIL'}")
        if not ok:
            sys.exit("compose: PDF validation FAILED")
    # Optional styled-PDF stage: render the same markdown through a LaTeX template.
    latex = {"tex": None, "pdf": None, "pages": None, "ok": None}
    if template:
        from engine import latex_render
        search_dirs = [home.resume_dir / "latex-templates",
                       Path(__file__).resolve().parent.parent / "templates" / "workspace" / "resume" / "latex-templates"]
        tpl_path = latex_render.resolve_template([d for d in search_dirs if d.exists()] or search_dirs, template)
        l_res = latex_render.render_md(md_path, tpl_path, out_dir)
        latex["tex"] = l_res.get("tex")
        latex["pdf"] = l_res.get("pdf")
        if l_res.get("ok") is False:
            sys.exit(f"compose: LaTeX render FAILED ({tpl_path.name}) — see {l_res['tex']}")
        if verbose:
            print(f"latex render: {tpl_path.stem} -> {latex['tex']}")
        if latex["pdf"] is not None:
            l_pages, l_ok, _, _ = pypdf_check(latex["pdf"], expected_name, max_pages)
            latex["pages"], latex["ok"] = l_pages, l_ok
            if verbose:
                print(f"latex pypdf round-trip: pages={l_pages}, text-layer={'OK' if l_ok else 'FAIL'}")
    return {"stem": stem, "md": md_path, "docx": docx_path, "pdf": pdf_path,
            "lines": len(out_lines), "pages": pages, "ok": ok, "md_lines": out_lines,
            "latex": latex}


def verify(workspace: Path, name: str, golden: Path, pdf: Path | None,
           max_pages: int = 2) -> bool:
    """Regression gate (plan D8): byte-identical md + pdf text match + page budget,
    composed into a TEMP outdir so approved exports are never overwritten."""
    import tempfile
    with tempfile.TemporaryDirectory() as td:
        res = run_compose(workspace, name, outdir=Path(td), verbose=False)
        made_sha = hashlib.sha256(Path(res["md"]).read_bytes()).hexdigest()
        gold_sha = hashlib.sha256(Path(golden).read_bytes()).hexdigest()
        md_match = made_sha == gold_sha
        print(f"md sha256 {'MATCH' if md_match else 'MISMATCH'} "
              f"({made_sha[:8].upper()}… vs {gold_sha[:8].upper()}…{'' if md_match else ' golden'})")
        if pdf is not None:
            from pypdf import PdfReader
            gold_reader = PdfReader(str(pdf))
            gold_text = "\n".join((p.extract_text() or "") for p in gold_reader.pages)
            new_reader = PdfReader(str(res["pdf"]))
            new_text = "\n".join((p.extract_text() or "") for p in new_reader.pages)
            text_match = new_text == gold_text
            print(f"pdf text {'MATCH' if text_match else 'MISMATCH'}")
        else:
            text_match = True
        pages_ok = res["pages"] <= max_pages
        print(f"pages<= {max_pages}: {'OK' if pages_ok else 'FAIL'} ({res['pages']})")
        return md_match and text_match and pages_ok
