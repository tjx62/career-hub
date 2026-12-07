# Architecture — career-hub

Two trees, **never co-located**: every consumer's `git pull` never touches their data, and
the publishing tool (git in this repo) has no read path to the private workspace. A
gitignore-only split fails open — one `git add -f` publishes everything — so the physical
split is the control.

```mermaid
flowchart LR
  subgraph GH["GitHub: this repo (zero personal data)"]
    R["engine/ · templates/ · docs/ · examples/ (fictional persona) · tests/"]
  end
  subgraph LOCAL["Local disk (not cloud-synced)"]
    E["career.py CLI"]
    W["private workspace: resume-source + tracker + intake + career.toml (local git, no remote)"]
  end
  subgraph V["Obsidian vault (cloud-synced)"]
    H["hub notes (user-owned)"]
    G["generated mirrors (engine-owned, hash-stamped)"]
    C["Companies notes: user prose + managed record block"]
  end
  OTHERS["other users: their own workspace + vault"]
  USER(["you"])

  R -->|clone / git pull| E
  USER -->|find: add| E
  E -->|writes rows| W
  USER -->|apply: compose J-xxx| E
  E -->|docx/pdf + pypdf gate| W
  USER -->|submits on the employer ATS| ATS["employer ATS"]
  E -->|track: sync-vault, one-way| G
  E -->|managed block only| C
  H -->|read-only: tiers, never_work_for| E
  GH -->|clone / fork| OTHERS
```

## Ownership classes in the vault

Declared in frontmatter:

- `owner: generated` — Dashboard, Job Pipeline, Ingest Log. Engine-rendered; the ledger
  records their hashes; a hand edit is skipped and reported, never clobbered.
- `owner: user` — the four hub notes, Career Settings, and Companies prose. Seeded once;
  no tool writes them afterwards. The one exception: a Companies note's
  `<!-- career-hub:begin application-record -->` managed block.

## Sync rules

- One-way: workspace → vault. The vault is never canonical for tracked state.
- Dry-run by default; `--write` applies; the footer carries `tracker sha256:<12 hex>` so
  staleness is provable, not guessed.
- Redaction backstop on every rendered line (emails, phones, absolute paths).
- OneDrive conflict copies (`Name - HOSTNAME.md`, `Name (n).md`) are reported for manual merge.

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
`--write` saves `jobs/jd-evidence/<jid>/` (raw, visible/hidden splits, `flags.json`,
`flags.md`) in the workspace and quarantines phrases to `jobs/canary-phrases.txt`, which
`compose` enforces read-only (a quarantined phrase can never reach composed output).
A flagged verdict never edits or sanitizes anything: it routes the application to the
Truthful-AI rule (hand-write). Exit codes `0` clean / `4` flagged / `1` unverified —
fetches that fail are unverified, never clean. The scan is scope-restricted to the
employer content block; `<script>`/`<style>` payloads are app code and are never scanned.

## Engine identity

`career.py compose` reads the resume headline name from the source's `@block name` block —
the engine holds no person. Lanes are a filename convention
(`resume/tailored/_<lane>.md`, then `resume/tailored/<lane>.md`), and output naming lives
in each pick list's `output:` key. There is no packaging: the entry point is
`python career.py …` from a clone.
