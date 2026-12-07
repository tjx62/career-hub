# Onboarding — from clone to first tailored PDF

All fictional. Every command must succeed exactly as written; if you need to edit
anything, that is a bug in the docs (open an issue). Windows paths shown; macOS/Linux uses
`python3` and `.venv/bin/`.

> **Truthful-AI rule:** if a job posting embeds anti-AI instructions or a detection
> canary, hand-write that application entirely — do not use engine output for the prose.

## 0 · Prerequisites

- Python ≥ 3.11 (stdlib `tomllib`) and git.
- An Obsidian vault is **optional** — the tracker and composer work without one.

## 1 · Clone + install

```bash
git clone https://github.com/tjx62/career-hub
cd career-hub
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements.txt
```

## 2 · Scaffold your workspace

```bash
python career.py init "%USERPROFILE%/career-workspace"
```

Expected:

```
scaffolded workspace at <your-home>\career-workspace (from the example persona (fictional); vault_dir is commented out - set it to enable vault sync)
```

This copies `examples/workspace/`: a fictional resume block bank, two lane pick lists, a
9-row example tracker, and a `career.toml` with the vault commented out.

## 3 · Compose the example cloud lane

```bash
python career.py compose cloud --workspace "%USERPROFILE%/career-workspace"
```

Expected (tail):

```
composed Alex_Example_Cloud_Security: 31 lines, md -> ...\out\Alex_Example_Cloud_Security.md
built Alex_Example_Cloud_Security.docx + Alex_Example_Cloud_Security.pdf
pypdf round-trip: pages=1, text-layer=OK
```

Open `out\Alex_Example_Cloud_Security.pdf` — that is the recruiter's view.

## 4 · Add a (fictional) posting

```bash
python career.py add --company "Meridian Logistics" --role "Senior Cloud Security Engineer" --comp "$170-195K" --lane security --url "https://gh.example.com/meridian/sec-31" --workspace "%USERPROFILE%/career-workspace"
```

Expected:

```
added J-025 - Meridian Logistics / Senior Cloud Security Engineer
sync skipped (no vault_dir set)
```

(`add` allocates the next id; a same employer+title+URL repeat is rejected with a fold
instruction; comp under your floor prints a warning; an employer on your
`never_work_for` list is refused unless `--force`.)

## 4b · Screen the posting (canary & injection firewall)

Before tailoring, run the posting through the hygiene firewall — it detects hidden text
(white-on-white, transparency, off-screen, zero-width smuggling, …) and directive-shaped
content ("if using AI, include the phrase …", "ignore previous instructions", exfil-shaped
text) inside the employer-authored block, and *cannot* be fooled by a failed fetch
(exit `1 unverified`, never clean):

```bash
python career.py check-jd "https://gh.example.com/meridian/sec-31" --jid J-025 --write \
  --workspace "%USERPROFILE%/career-workspace"
```

Expected:

```
source: gh.example.com/meridian/sec-31 (greenhouse) sha256:<prefix>
scope: greenhouse div#content
verdict: clean
policy: flagged verdicts trigger the Truthful-AI rule (hand-write that application)
```

Exit codes: `0` clean · `4` flagged · `1` unverified (failed/unknown host fetch). A
`flagged` verdict with `--write` saves `jobs/jd-evidence/<jid>/` (raw HTML, visible/hidden
text splits, `flags.json`, human-readable `flags.md`) and appends quarantined canary
phrases to `jobs/canary-phrases.txt`, which the composer checks as a read-only guard:
a quarantined phrase can never reach composed output. If a hidden directive-shaped phrase
is flagged, follow the Truthful-AI rule at the top of this doc.

## 5 · Move it through the pipeline

```bash
python career.py status J-025 tailored --workspace "%USERPROFILE%/career-workspace"
```

Expected:

```
J-025: matrix -> tailored
```

## 6 · Health check

```bash
python career.py check --workspace "%USERPROFILE%/career-workspace"
```

Expected:

```
workspace: <your-home>\career-workspace
config: ok
tracker: <your-home>\career-workspace\jobs\tracker.md
rows: 10 (applied=1, excluded=1, matrix=6, tailored=2)
findings: 0 error(s), 4 warning(s)
  [WARNING] W-SECTION: table block interrupted by prose/heading at line 21: '*(Rows live in ONE contiguous table: a blank line inside the table strands the rows'
  [WARNING] W-DUPURL: url shared by J-002, J-006: https://boards.example.com/ecc/staff-777
  [WARNING] W-SAMEROLE: company/title pair shared by J-002, J-005, J-006 with different reqs: example cloud co | staff security engineer
  [WARNING] W-LINKEDIN: LinkedIn id 4458902275 cited by J-022, J-024
vault: (not configured - set vault_dir in career.toml for hub sync)
```

(No vault configured → the vault/mirror checks are skipped; settings checks run once you
set `vault_dir`. The four warnings are the fixture's deliberate dedupe test-cases.)

## 7 · Make it yours

1. Fill `resume/intake.md` (the questionnaire) — especially the skill truth-table.
2. Replace the fiction in `resume/resume-source.md` with your blocks.
3. Edit the lane pick lists (`resume/tailored/_cloud.md`, `_platform.md`) and re-run
   `compose` until the PDF reads right.
4. Optional (Obsidian): point `vault_dir` in `career.toml` at your Career folder, copy
   `templates/vault/*.md` into it, then run `python career.py sync-vault --write` —
   the hub notes land, the generated mirrors render, and from now on
   `add`/`status` refresh them automatically.

## 8 · Upgrades

Template changes never auto-apply: re-run `career.py init --force` into a scratch dir to
diff new templates against yours, then port manually. Your data is outside the repo, so
`git pull` never conflicts.
