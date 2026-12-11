#!/usr/bin/env python3
"""LaTeX template renderer — markdown resume lines -> .tex -> PDF.

Stylish-PDF stage for the apply pipeline. Content is escaped automatically;
templates are self-contained `.tex` files that define the four `%%…%%` markers
and the body macros (`\\namestyle`, `\\headline`, `\\contactline`, `\\cvheading`,
`\\cvdates`, `\\cvsub`; `##` sections arrive uppercased and rule-styled by the
template). Template content rules (verified against Tectonic 0.17 + titlesec):
never put bare `\\uppercase` in titleformat's <format>; an after-code
`\\titlerule[n]` must be braced — `[{\\titlerule[0.5pt]}]` compiles while a bare
one throws `Missing \\begin{document}`.

CLI (also imported by engine/compose.py):
  python engine/latex_render.py --md resume.md --template modern --out out/ [--list]
"""
from __future__ import annotations

import argparse
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

# Tectonic discovery (committed code must stay machine-portable — the pre-commit
# firewall blocks absolute Users-dir literals). Order: CAREER_TECTONIC env override,
# %LOCALAPPDATA%/hermes/tools (this project's standard install), bare PATH fallbacks.
_TECTONIC_KNOWN = [
    Path(v) for v in (
        os.environ.get('CAREER_TECTONIC') or '',
        str(Path(os.environ.get('LOCALAPPDATA', 'x')) / 'hermes/tools/tectonic/tectonic.exe'),
    ) if v
]
# Non-Windows/users can still win via PATH (tectonic|pdflatex|xelatex) or CAREER_TECTONIC.

UNI_CHARS = {
 '\u2014': '---', '\u2013': '--', '\u2018': '`', '\u2019': "'",
 '\u201c': '``', '\u201d': "''", '\u00b7': r'\textperiodcentered{}',
 '\u2022': r'$\bullet$', '\u2192': '->', '\u00e9': "\\'e",
}
BOLD_RE = re.compile(r'\*\*(.+?)\*\*')
MARKERS = ('%%NAME%%', '%%HEADLINE%%', '%%CONTACT%%', '%%BODY%%')


def esc_text(t: str) -> str:
    out = []
    for ch in t:
        if ch == '\\': out.append(r'\textbackslash{}')
        elif ch in {'&', '%', '$', '#', '_', '{', '}'}: out.append('\\' + ch)
        elif ch == '~': out.append(r'\textasciitilde{}')
        elif ch == '^': out.append(r'\textasciicircum{}')
        elif ord(ch) > 127: out.append(UNI_CHARS.get(ch, f'\\char{(ord(ch)):d}{{}}'))
        else: out.append(ch)
    return ''.join(out)


def segments(text: str):
    parts, pos = [], 0
    for m in BOLD_RE.finditer(text):
        if m.start() > pos: parts.append((False, text[pos:m.start()]))
        parts.append((True, m.group(1)))
        pos = m.end()
    if pos < len(text): parts.append((False, text[pos:]))
    return [(b, re.sub(r'\*(.+?)\*', r'\1', seg)) for b, seg in parts if seg]


def render(text: str) -> str:
    return ''.join(f'\\textbf{{{esc_text(s)}}}' if b else esc_text(s) for b, s in segments(text))


def find_engine() -> list[str] | None:
    for p in _TECTONIC_KNOWN:
        if p.exists(): return [str(p)]
    for exe in ('tectonic', 'pdflatex', 'xelatex'):
        p = shutil.which(exe)
        if p: return [p]
    return None


def parse_front(lines: list[str]):
    name = headline = contact = None
    i = 0
    for i, raw in enumerate(lines):
        s = raw.strip()
        if not s: continue
        if name is None and s.startswith('# '):
            name = s[2:]; continue
        if headline is None and i < 8 and re.fullmatch(r'\*\*.+\*\*', s):
            headline = s[2:-2]; continue
        if contact is None and '\u00b7' in s and not s.startswith('#'):
            contact = s; break
        if s.startswith('## '):
            break
    if s.strip().startswith('## '):  # loop ended pointing at first section
        body_raw = lines[i:]
    else:
        body_raw = lines[i + 1:]
    if contact is not None:
        # the contact line itself must not leak into the body
        body_raw = [l for k, l in enumerate(body_raw) if not (contact and l.strip() == contact)]
    return name or '', headline or '', contact or '', body_raw


def body_to_latex(raw_lines: list[str]) -> str:
    out, para = [], []

    def flush():
        nonlocal para
        if para:
            out.append(render(' '.join(para)) + '\n')
            para = []

    k = 0
    while k < len(raw_lines):
        s = raw_lines[k].strip()
        if not s:
            flush(); k += 1; continue
        if s.startswith('## '):
            flush(); out.append(f'\\section{{{esc_text(s[3:].upper())}}}\n'); k += 1; continue
        if s.startswith('### '):
            flush(); out.append(f'\\cvheading{{{render(s[4:])}}}\n'); k += 1; continue
        if s.startswith('- '):
            flush()
            items = []
            while k < len(raw_lines) and raw_lines[k].strip().startswith('- '):
                items.append(render(raw_lines[k].strip()[2:])); k += 1
            out.append('\\begin{itemize}\n' + ''.join(f'  \\item {t}\n' for t in items) + '\\end{itemize}\n')
            continue
        if re.fullmatch(r'\*(?!\*).+\*', s):
            flush(); out.append(f'\\cvsub{{{esc_text(s[1:-1])}}}\n'); k += 1; continue
        if re.fullmatch(r'\*\*.+\*\*', s):
            flush(); out.append(f'\\cvdates{{{render(s[2:-2])}}}\n'); k += 1; continue
        para.append(s); k += 1
    flush()
    return ''.join(out)


def build_tex(md_lines: list[str], template_text: str) -> str:
    for marker in MARKERS:
        if marker not in template_text:
            raise SystemExit(f'latex_render: template missing marker {marker}')
    name, headline, contact, body_raw = parse_front(md_lines)
    tex = template_text.replace('%%NAME%%', esc_text(name)) \
                       .replace('%%HEADLINE%%', esc_text(headline)) \
                       .replace('%%CONTACT%%', esc_text(contact)) \
                       .replace('%%BODY%%', body_to_latex(body_raw))
    return tex


def resolve_template(search_dirs: list[Path], template_id: str) -> Path:
    for d in search_dirs:
        cand = d / f'{template_id}.tex'
        if cand.exists():
            return cand
    raise SystemExit(f'latex_render: template {template_id!r} not found in {search_dirs}')


def compile_tex(tex_path: Path, engine: list[str] | None = None,
                timeout: int = 900) -> Path | None:
    eng = engine or find_engine()
    if eng is None:
        return None
    subprocess.run(eng + [tex_path.name], cwd=str(tex_path.parent),
                   capture_output=True, text=True, timeout=timeout)
    pdf = tex_path.with_suffix('.pdf')
    return pdf if pdf.exists() else None


def render_md(md_path: Path, template_path: Path, out_dir: Path,
              engine: list[str] | None = None) -> dict:
    md_lines = [l for l in md_path.read_text(encoding='utf-8').splitlines()
                if not l.strip().startswith('*DRAFT')]
    tex_text = build_tex(md_lines, template_path.read_text(encoding='utf-8'))
    out_dir.mkdir(parents=True, exist_ok=True)
    tex = out_dir / f'{md_path.stem}__{template_path.stem}.tex'
    tex.write_text(tex_text, encoding='utf-8')
    res = {'tex': tex, 'pdf': None, 'pages': None, 'ok': None}
    pdf = compile_tex(tex, engine)
    if pdf is None and find_engine() is None:
        res['ok'] = None  # no engine — .tex only
        return res
    if pdf is None:
        res['ok'] = False
        return res
    res['pdf'] = pdf
    try:
        from pypdf import PdfReader
        res['pages'] = len(PdfReader(str(pdf)).pages)
    except Exception:
        res['pages'] = None
    res['ok'] = True
    return res


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument('--md', required=True)
    ap.add_argument('--template', dest='template_id', required=True)
    ap.add_argument('--templates', action='append', default=[],
                    help='search dirs for <id>.tex (repeatable)')
    ap.add_argument('--out', required=True)
    ap.add_argument('--list', action='store_true')
    args = ap.parse_args(argv)
    if args.templates:
        dirs = [Path(p) for p in args.templates]
    else:
        here = Path(__file__).resolve().parent.parent
        dirs = [Path.cwd() / 'resume' / 'latex-templates', here / 'templates' / 'workspace' / 'resume' / 'latex-templates']
    if args.template_id == 'list' or args.list:
        for d in dirs:
            if d.exists():
                for t in sorted(d.glob('*.tex')):
                    print(t.stem, '-', t)
        return 0
    tpl = resolve_template(dirs, args.template_id)
    res = render_md(Path(args.md), tpl, Path(args.out))
    pdf = res['pdf']
    if res['ok'] is None:
        print(f"built {res['tex']} (.tex only — no LaTeX engine found)")
    elif res['ok']:
        print(f"built {pdf}")
    else:
        print(f"latex compile FAILED for {res['tex']}"); return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
