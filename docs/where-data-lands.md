# Where data lands

One source of truth per data type. "Workspace" = your private career workspace (scaffold by
`career.py init`); "repo" = this shareable repository; "vault" = your Obsidian Career folder.

| Data type | Canonical home | Mirror / consumer | Direction |
|---|---|---|---|
| Engine code, templates, docs | repo → GitHub | assistants read the repo | git pull |
| Resume block bank + pick lists | workspace `resume/resume-source.md`, `resume/tailored/*.md` | none (deliberately not mirrored) | — |
| JD copies (optional) | workspace `jobs/jd/J-xxx.md` when `save_jd = true` | none; private, never committed | — |
| Exports (.docx/.pdf/.md preview) | workspace `resume/` + `resume/out/` | none | build only |
| Intake, prior resumes, LinkedIn copy | workspace | none | — |
| Application pipeline rows | workspace `jobs/tracker.md` | Job Pipeline, Dashboard, Companies managed blocks | workspace → vault |
| Ingest history | workspace `jobs/ingest-log.md` | Ingest Log (redacted) | workspace → vault |
| Agent state (ingest ledger, board state) | workspace `jobs/*.json` | none | — |
| Campaign config (vault path, comp floor, exclusions) | workspace `career.toml` | engine + assistants (read) | read |
| Company research prose | vault `Companies/*.md` outside the managed block | none | edit in place |
| Company preferences (tiers, exclusions) | vault `Career Settings.md` | engine + assistants (read-only) | vault → engine |
| Hub / workflow notes | vault (seeded once from `templates/vault/`) | none | seed once |
| Sync bookkeeping | workspace `jobs/.vault-sync.json` (keyed by vault) | engine | — |

Why the vault is never canonical for tracked state: Obsidian edits + CLI/agent writes on a
cloud-synced folder invite conflict copies and move negotiation-sensitive data (comp floor)
into the cloud. The hub is where you **live**; the workspace is where machine state is
**stored**; the repo is what the engine shares.

Cloud-sync note: keep the workspace off OneDrive/known-folder-move. `career.py check`
reports if the configured vault is present, and the plan file documents the workspace
placement checks.
