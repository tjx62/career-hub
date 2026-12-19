# Architecture — career-hub

Two repos, **never co-located**: this public engine repo, and your private vault repo.
Every consumer's `git pull` of the engine never touches their data, and the engine repo
has no read path to the vault. A gitignore-only split fails open — one `git add -f`
publishes everything — so the physical split is the control. Inside the vault, a second
allowlist `.gitignore` keeps the comp floor, offers and agent state out of even the
private remote.

```mermaid
flowchart LR
  subgraph GH["GitHub (public): this repo, zero personal data"]
    R["engine/ · templates/ · docs/ · examples/ (fictional persona) · tests/"]
  end
  subgraph LOCAL["Local disk (not in a file-sync folder)"]
    E["career.py CLI"]
    V["Career vault = private git repo: Jobs/ one note per job · Resume/ · Companies/ · hubs · .career/"]
    S["state dir: comp floor, ingest + board state, sync ledger, JD evidence, locks"]
  end
  PR["GitHub (private): vault remote = backup + sync"]
  PH["phone: Obsidian Git"]
  OTHERS["other users: their own vault"]
  USER(["you"])

  R -->|clone / git pull| E
  USER -->|find: add| E
  E -->|one note per write| V
  E -->|never in the vault| S
  USER -->|edit in Obsidian| V
  E -->|compose: docx/pdf + pypdf gate| V
  E -->|"backup: commit, push (never forced)"| PR
  V <-->|git| PR
  PR <-->|Obsidian Git| PH
  GH -->|clone / fork| OTHERS
```

## The vault

Each job is `Jobs/J-### Company - Role.md`: front matter (status, reached, outcome, found,
applied, updated, url, comp, lane, …) plus a free-prose body. One write touches one small
file, atomically, with a revision check (`engine/jobnote.py`). `Jobs/Jobs.base` is the live
table view. The Pipeline Sankey and KPI row are deterministic SVGs (`engine/report.py`)
written to `Reports/` and embedded in the dashboard.

Ownership classes, declared in frontmatter:

- `owner: generated` — Career Dashboard, Ingest Log. Engine-rendered; the ledger (in the
  state dir) records their hashes; a hand edit is skipped and reported, never clobbered.
- `owner: user` — hub notes, Career Settings, Companies prose, job notes, Resume files.
  Seeded once; the engine edits only named job properties (front-matter surgery) and,
  in Companies notes, the `<!-- career-hub:begin application-record -->` managed block.

## Backup and sync rules

- The vault root holds its own `.git`; `career backup --init` creates it and installs the
  allowlist `.gitignore`. The remote is yours to add and must be private.
- Engine write commands (`add`, `status`, `outcome`, `sync-vault --write`, `report
  --write`, `check-jd --write`, `migrate --write`/`--undo`) commit after the batch when the vault is a repo
  (`[backup] auto_commit`, default on). `career backup` commits anything else (hand edits
  from Obsidian) and pushes if a remote is configured. Pushes are never forced; a
  rejected push is reported and you pull/merge first.
- Phones use the Obsidian Git plugin against the same remote.
- Dry-run by default for `sync-vault`, `report`, `migrate`; generated notes carry a hash
  of `Jobs/` so staleness is provable (`check` exits 3), not guessed.
- Redaction backstop on every generated line (emails, phones, absolute paths); text you
  type into notes is stored as written.
- `check` scans the whole vault tree for stray conflict copies; `sync-vault` refuses
  duplicate job ids.

## Posting hygiene firewall (trust boundary)

Posting text is **untrusted input**. `engine/posting_hygiene.py` + `career.py check-jd`
screen the employer-authored block before anything tailored happens: hidden-text
techniques (T1–T12: contrast, transparency, tiny fonts, not-rendered forms, visibility
chains, off-screen, clip/sr-only, aria-hidden, comments/attrs, unicode smuggling, images)
across HTML and PDF (white-fill / invisible-mode / off-page operators), plus a directive
content screen (AI-address, "include/mention phrase" inserts, ignore-instructions,
exfil-shaped text — exfil only counts on hidden runs). Severity is technique × content:
hidden + directive-shaped = high; visible policy statements ("please don't use AI") are
informational context on the same report, not findings. Results are recorded —
`--write` saves `jd-evidence/<jid>/` (raw, visible/hidden splits, `flags.json`,
`flags.md`) in the local state dir (never in the vault) and quarantines phrases to
`.career/canary-phrases.txt` (the vault, so every machine has the guard), which
`compose` enforces read-only (a quarantined phrase can never reach composed output).
A flagged verdict never edits or sanitizes anything: it routes the application to the
Truthful-AI rule (hand-write). Exit codes `0` clean / `4` flagged / `1` unverified —
fetches that fail are unverified, never clean. The scan is scope-restricted to the
employer content block; `<script>`/`<style>` payloads are app code and are never scanned.

## Engine identity

`career.py compose` reads the resume headline name from the source's `@block name` block —
the engine holds no person. Lanes are a filename convention
(`Resume/tailored/_<lane>.md`, then `Resume/tailored/<lane>.md`), and output naming lives
in each pick list's `output:` key. There is no packaging: the entry point is
`python career.py …` from a clone.
