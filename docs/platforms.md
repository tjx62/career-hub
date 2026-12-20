# Platforms

## Interpreters

- Use `python` on Windows, `python3` on macOS/Linux. Any CPython ≥ 3.11 (stdlib `tomllib`).
- `requirements.txt` pins python-docx, fpdf2 and pypdf exactly; install into a fresh venv
  (`python -m venv .venv`) and use that interpreter for every engine command.

## Windows notes

- **Keep the vault OUT of OneDrive / known-folder-move.** The vault is a git repo; git
  inside a file-synced folder corrupts its index. Put it somewhere local
  (e.g. `%USERPROFILE%/Career`). The state dir (`%LOCALAPPDATA%/career-hub`) is local too.
- The engine writes text files with `newline="\n"` so byte-for-byte golden gates stay
  measurable regardless of `core.autocrlf`. Set `core.autocrlf=false` (or `input`) in the
  vault repo so the phone and PC do not fight over line endings.
- `career.py` runs fine from PowerShell or Git Bash. In Git Bash, prefer forward-slash
  Windows paths (`%USERPROFILE%/...` style) when passing native tool arguments.
- Under WSL, reach the vault through its `/mnt/c/...` path only if the vault lives on the
  Windows drive; run git from the same side as the vault repo so there is one set of file
  permissions and line endings.

- A vault on the Windows drive can be used from Windows and from WSL interchangeably: both sides
  map to one vault key (`C:\...` and `/mnt/c/...`), so the sync ledger and hand-edit detection are shared.

## Phone (Obsidian Git)

Phones sync through the **Obsidian Git** community plugin against the same private GitHub
remote: clone the vault repo into the phone vault, authenticate over HTTPS with a fine-scoped personal access token (the plugin does not
support SSH on mobile),
and set the plugin to pull on open and commit-and-push on an interval. Obsidian mobile
git is slower and less capable than desktop; keep edits small, pull before editing, and
commit/push when done. A job edited on the phone and by the CLI at the same time is an
ordinary git merge (per-property, one small file); resolve it in a desktop git client.
`career backup` never force-pushes and reports a rejected push instead of overriding it.

## Rendering notes

- fpdf2 core helvetica is cp1252-only; the renderer maps unicode dashes/quotes/bullets to
  safe equivalents (`render.py: clean()`). Emoji and CJK are not ATS-relevant and are not
  shipped.
- In the .docx, Calibri is only a font *name*; machines without it fall back silently —
  ATS parsers read text, not fonts.
- The pypdf gate asserts the extracted text layer is readable and pages ≤ `max_pages`
  (default 2, from `[engine] max_pages` in `.career/config.toml`).

## Optional: scheduled freshness (Windows Task Scheduler)

If you run the tracker by hand, nothing is scheduled. If you also use an assistant that
refreshes the generated notes, you can audit staleness on a clock. Example (dry-run check, never
mutates): a daily task running

```
"C:\path\to\venv\Scripts\python.exe" "C:\path\to\career-hub\career.py" check --home "C:\path\to\Career"
```

`check` exits 3 when generated notes are stale — point your task monitor at that exit code. The
example here is documentation only; this repo ships no scheduler integration.

## Note file names (Windows and phones)

Note names must not contain `< > : " / \ | ? *`, control characters or trailing dots/spaces, and must not be a
Windows device name (CON, NUL, ...). Under WSL a `:` is stored as a private-use character, so Windows git and
Obsidian see a different name than WSL git. The engine writes safe names (`Re:Build` -> `Re-Build`); company
matching treats the safe stem and the original name as the same company. `career check` warns about any
existing note with an unsafe name; `career rename-unsafe` (dry-run) / `--write` renames it and fixes wikilinks.
