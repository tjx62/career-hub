# LaTeX Resume Templates — usage

Convert markdown lanes to styled PDFs (plus .tex you can hand-edit). Engine: Tectonic 0.17 at `hermes/tools/tectonic/tectonic.exe` (auto-installed; first runs fetched the package bundle — subsequent compiles are seconds).

## Usage
```bash
python resume_tex.py --list-templates
python resume_tex.py                       # all resume-*.md lanes x all templates
python resume_tex.py --md resume-cloud-security.md --template modern
python resume_tex.py --md resume-cloud-security.md --template classic --no-compile   # .tex only
```
Output: `latex-out/<lane>__<template>.tex|.pdf`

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
2. Edit the preamble freely (fonts via tectonic auto-download, colors, geometry, section rules)
3. Keep the four markers `%%NAME%% %%HEADLINE%% %%CONTACT%% %%BODY%%` and the `%%template name=<id>` first line
4. Content is auto-escaped (`&%$#_{}~^`, unicode mapped) — never escape content yourself
5. `python resume_tex.py --list-templates` will pick it up automatically
