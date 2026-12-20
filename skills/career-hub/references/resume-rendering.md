# Resume rendering

The resume has one hand-edited source: `Resume/resume-source.md`, a bank of tagged blocks. Everything
else is built from it, never edited by hand.

- **Pick lists** (`Resume/tailored/*.md`): lane defaults `_<lane>.md` and per-job files copied from
  `TEMPLATE.md`. Each section lists block ids; order is render order; omit a section to drop it.
- **Build**: `python career.py compose <name>` reads `_<name>.md` or `<name>.md`, writes markdown,
  `.docx` and `.pdf` to `Resume/out/` (git-ignored build output), then re-reads the PDF with pypdf:
  the text layer must be extractable and within the page limit (`max_pages`). A gate failure fails
  the run; shorten the pick list, do not loosen the gate.
- **Regression gate**: `python career.py verify <lane> --golden <approved.md> [--pdf <approved.pdf>]`
  composes into a temp dir and compares the markdown bytes (and, with `--pdf`, the extracted PDF
  text); `.docx` and `.pdf` bytes are not compared. Run it after any approved edit to the block bank.
  It never overwrites approved exports.
- **Styled PDFs**: `python career.py compose <name> --template <id>` or
  `python career.py render-latex --md <file.md> --template <id>` use `Resume/latex-templates/*.tex`
  and need a LaTeX engine on the machine (Tectonic; the engine finds it via `CAREER_TECTONIC`, then
  PATH). If none is found, say so and fall back to the plain `.docx`/`.pdf`.
- **Content stays inside what the source says.** Do not invent metrics or skills to fit a posting.
  Ownership framing (what the user owns, operates or reduced) beats task lists, but only where the
  source supports it. Changing wording is the user's edit: propose it, do not apply it.
- Exports are build artifacts: regenerate after every approved source edit, never patch a PDF.
- Keep source text to plain characters (hyphens, not em dashes or arrows) so the core-font PDF
  builder and ATS parsers do not garble it.
