---
owner: user
---
# Career Reference

## What is where (one source of truth per data type)

| Data | Lives in | Notes |
|---|---|---|
| Engine code, templates, docs | the career-hub repo | shared, published, zero personal data |
| Resume block bank + pick lists | workspace `resume/` | `resume-source.md` is the only file you hand-edit |
| Resume exports (.docx/.pdf) | workspace `resume/` + `resume/out/` | build artifacts, regenerated |
| Application pipeline | workspace `jobs/tracker.md` | canonical; vault copies are mirrors |
| Ingest history | workspace `jobs/ingest-log.md` | redacted mirror in the vault |
| Filters, comp floor, vault path | workspace `career.toml` | private (negotiation-sensitive) |
| Company research prose | vault `Companies/*.md` | yours; the managed block is engine-written |
| Tiers, exclusions | vault [[Career Settings]] | read-only to every tool |

## Engine commands

| Command | What it does |
|---|---|
| `career add` | new posting + dedupe enforcement +(later) auto-sync |
| `career compose J-xxx` | tailor from a pick list → docx/pdf + pypdf gate |
| `career verify <lane> --golden <md>` | byte-identical regression gate after engine changes |
| `career status J-xxx <state>` | move a posting through the pipeline |
| `career check` | tracker integrity, settings validity, mirror staleness |
| `career sync-vault` | regenerate the vault mirrors (dry-run by default) |
| `career init` | scaffold a fresh workspace + optionally seed the hub |

*(all commands live behind `python career.py …` from the repo clone; Phase-2 note where
a command is not yet wired.)*

## Safety rules the engine enforces

- **Fail-closed settings**: a malformed `Career Settings.md` aborts sync and ingest rather
  than ever resurfacing an excluded employer; a settings-error banner appears on the dashboard.
- **Hand-edit detection**: generated notes are hashed; if you edit one by hand it is
  skipped (never clobbered) and reported — resolve then delete its ledger entry.
- **Redaction backstop**: emails, phone numbers and absolute local paths never reach the
  vault (it is cloud-synced).
- **Pre-commit scan** (in the repo): denylist + personal-looking emails/phones + absolute
  paths are blocked from every commit.
