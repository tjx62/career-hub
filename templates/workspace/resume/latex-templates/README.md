# LaTeX Resume Templates — usage

Convert a composed markdown resume into a styled PDF (plus a `.tex` you can hand-edit).
The engine needs a LaTeX compiler: `tectonic` (preferred), `pdflatex` or `xelatex` on your `PATH`, or
point `CAREER_TECTONIC` at a tectonic binary. Without one, `--no-compile` still writes the `.tex`.

## Usage
```bash
python career.py render-latex --md Resume/out/Alex_Example_Cloud_Security.md --template modern
python career.py compose cloud --template modern     # compose, then also render this template
```
Output: `<vault>/Resume/latex-out/<name>__<template>.tex|.pdf` (override with `--out`). Templates are
looked up in `<vault>/Resume/latex-templates/`, then in this folder.

## Built-in templates
| id | look |
|---|---|
| `classic` | centered name, serif (newtx), small-caps sections with rules — conservative |
| `modern` | large left name, accent-blue sans section titles with rules — tech-forward |
| `compact` | 0.45in margins, dense itemize, bold sections, no rules — max density |
| `executive` | centered sc-shape name, serif, **double-rule section dividers** — senior/exec look |
| `minimal` | airy 0.8in margins, gray small-cap heads, no rules, dash bullets — quiet |
| `navyband` | full-width dark-navy header band (white name+contact), navy section titles |
| `slate` | charcoal sans headings over serif body, light-gray rules, en-dash bullets |
| `libertine` | Linux Libertine serif throughout, burgundy italic section titles — warm and editorial |
| `developer` | monospace teal section titles + `>` prompt-style bullets — CLI/dev aesthetic |

## Macros templates must define (body generator calls them)
`\namestyle{}` · `\headline{}` · `\contactline{}` · `\cvheading{}` (### employer lines) · `\cvdates{}` (full-bold date lines) · `\cvsub{}` (italic sub-labels) · `itemize` for `-` bullets · `\section{}` for `##` (titles arrive uppercased; do **not** put `\uppercase` inside `titleformat` — it breaks titlesec).

## Creating your own
1. Copy `classic.tex` → `latex-templates/myname.tex`
2. Edit the preamble freely (fonts as your LaTeX engine supports, colors, geometry, section rules)
3. Keep the four markers `%%NAME%% %%HEADLINE%% %%CONTACT%% %%BODY%%` and the `%%template name=<id>` first line
4. Content is auto-escaped (`&%$#_{}~^`, unicode mapped) — never escape content yourself
5. Copy it to `<vault>/Resume/latex-templates/` and pass `--template myname`
