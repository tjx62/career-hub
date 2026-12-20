---
owner: user
---
## What is where (one source of truth per data type)

| Data | Lives in | Notes |
|---|---|---|
| Engine code, templates, docs | the career-hub repo | shared, published, zero personal data |
| Resume block bank + pick lists | vault `Resume/` | `resume-source.md` is the only file you hand-edit |
| Resume exports (.docx/.pdf) | vault `Resume/out/` | build artifacts, regenerated |
| Application pipeline | vault `Jobs/J-###*.md` | one note per job; the properties are canonical (`Jobs/Jobs.base` is the live table) |
| Ingest history | local machine state | redacted mirror in the vault (`Ingest Log`) |
| Filters, comp floor | local `career.toml` (state dir) | private (negotiation-sensitive); never in the vault |
| Company research prose | vault `Companies/*.md` | yours; the managed block is engine-written from the job notes |
| Tiers, exclusions, queue pay order and size | vault [[Career Settings]] | read-only to every tool |

## Engine commands

| Command | What it does |
|---|---|
| `career add` | new job note + dedupe enforcement |
| `career compose <lane>` | tailor from a pick list → docx/pdf + pypdf gate |
| `career verify <lane> --golden <md>` | byte-identical regression gate after engine changes |
| `career status J-xxx <state>` | move a job through the pipeline |
| `career outcome J-xxx <outcome>` | record how a job ended |
| `career check` | job-note validity, settings validity, mirror staleness |
| `career sync-vault` | regenerate Dashboard, Jobs.base, Ingest Log and Companies blocks (dry-run by default) |
| `career backup` | commit the vault repo and push to your private remote (`--init` first) |

*(all commands live behind `python career.py …`, run from the repo clone with its venv active; `--home` or `$CAREER_VAULT` points them at this vault.)*

## Safety rules the engine enforces

- **Fail-closed settings**: a malformed `Career Settings.md` aborts sync and ingest rather
  than ever resurfacing an excluded employer; the command fails with the reason, `add` refuses to run, and
  the dashboard keeps its last good version.
- **Hand-edit detection**: generated files are hashed; if you edit one by hand it is
  skipped (never clobbered) and reported — resolve then delete its ledger entry. The
  generated notes carry `jobs sha256:<12 hex>`, so a stale one is provable.
- **Redaction backstop**: emails, phone numbers and absolute local paths never reach the
  vault (it is pushed to a git remote).
- **Pre-commit scan** (in the repo): denylist + personal-looking emails/phones + absolute
  paths are blocked from every commit.
