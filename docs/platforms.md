# Platforms

## Interpreters

- Use `python` on Windows, `python3` on macOS/Linux. Any CPython ≥ 3.11 (stdlib `tomllib`).
- `requirements.txt` pins python-docx, fpdf2 and pypdf exactly; install into a fresh venv
  (`python -m venv .venv`) and use that interpreter for every engine command.

## Windows notes

- Keep the workspace OUT of OneDrive / known-folder-move (the vault is cloud-synced on
  purpose; the workspace is not).
- The engine writes text files with `newline="\n"` so byte-for-byte golden gates stay
  measurable regardless of `core.autocrlf`.
- `career.py` runs fine from PowerShell or Git Bash. In Git Bash, prefer forward-slash
  Windows paths (`%USERPROFILE%/...` style) when passing native tool arguments.

## Rendering notes

- fpdf2 core helvetica is cp1252-only; the renderer maps unicode dashes/quotes/bullets to
  safe equivalents (`render.py: clean()`). Emoji and CJK are not ATS-relevant and are not
  shipped.
- In the .docx, Calibri is only a font *name*; machines without it fall back silently —
  ATS parsers read text, not fonts.
- The pypdf gate asserts the extracted text layer is readable and pages ≤ `max_pages`
  (default 2, from `career.toml `[engine] max_pages``).

## Optional: scheduled freshness (Windows Task Scheduler)

If you run the tracker by hand, nothing is scheduled. If you also use an assistant that
refreshes the mirrors, you can audit staleness on a clock. Example (dry-run check, never
mutates): a daily task running

```
"C:\path\to\venv\Scripts\python.exe" "C:\path\to\career-hub\career.py" check --workspace "C:\path\to\workspace"
```

`check` exits 3 when the mirror is stale — point your task monitor at that exit code. The
example here is documentation only; this repo ships no scheduler integration.
