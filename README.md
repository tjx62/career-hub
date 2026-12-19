# career-hub

A local-first job-hunting hub: a Markdown **resume block-bank + composer**, a plain-CLI
**application tracker**, and an **Obsidian hub mirror** — designed so your private data
lives in your own private workspace (local git, no remote) while the shareable repo
contains only the engine, templates, and docs.

```
┌────────────────────┐      one-way, deterministic       ┌──────────────────────┐
│ private workspace  │  …career sync-vault (dry-run by   │  Obsidian vault hub  │
│ (your data; git)   │       default, hash-stamped)      │  (user-owned notes)  │
└────────────────────┘                                   └──────────────────────┘
        ▲                                                        │
        └──── engine (this repo): career.py · templates · docs ──┘
```

## Quickstart

```bash
git clone https://github.com/tjx62/career-hub
cd career-hub
python -m venv .venv && .venv/Scripts/python -m pip install -r requirements.txt   # Windows
# (macOS/Linux: python3 -m venv .venv && .venv/bin/python -m pip install -r requirements.txt)

python career.py init "%USERPROFILE%/career-workspace"    # scaffolds the example persona
python career.py compose cloud --workspace "%USERPROFILE%/career-workspace"
#  -> <workspace>/out/Alex_Example_Cloud_Security.docx/.pdf  (pypdf gate: text layer + pages ≤ max)
```

Then replace the fiction with you: fill `resume/resume-source.md` (the only resume file you
hand-edit), swap block ids in `resume/tailored/*.md`, and work the tracker.

> Full walkthrough (with expected output): **[docs/onboarding.md](docs/onboarding.md)**

## The CLI

| Command | What it does |
|---|---|
| `init <ws>` | scaffold a workspace (example persona by default; `--blank` for empty templates) |
| `compose <name>` | pick-list → markdown + `.docx`/`.pdf` with a pypdf gate (text layer readable, pages ≤ max) |
| `verify <lane> --golden <md> [--pdf <pdf>]` | byte-identical regression gate; composes into a temp dir, never overwrites approved exports |
| `add` | new posting: allocates `J-###`, enforces the dedupe key, blocks excluded employers, warns on below-floor comp |
| `status <J-xxx> <state>` | move a posting: `matrix → tailored → applied → screen → interview → offer / closed / excluded / hold` |
| `check` | tracker integrity + settings validity + mirror staleness (read-only) |
| `sync-vault` | regenerate the Obsidian mirrors + managed application-record blocks (dry-run by default; `--write` applies) |

Home resolution (`engine/paths.py`): `--home`, else `$CAREER_VAULT`, else walk up from the CWD
for a vault (a folder with a hidden `.career/`) or an old-style workspace (`career.toml`).
`--workspace` and `$CAREER_HOME` still work but are deprecated. In a vault, resume files live in
`Resume/`, durable machine files (canary phrases, config) in `.career/`, and local-only state
(JD evidence, ingest/sync state, comp floor in `career.toml`) in the state dir
(`$CAREER_STATE_DIR`, else `%LOCALAPPDATA%/career-hub`, else `~/.local/state/career-hub`).
`check` scans the whole vault tree for conflict copies. `add`/`status`/`sync-vault` still need an
old-style workspace until the job-note port lands. All commands: `python career.py --help`.

## Where your data lives (one source of truth per type)

| Data | Canonical home | Never in the repo |
|---|---|---|
| Resume block bank + pick lists | workspace `resume/resume-source.md`, `resume/tailored/` | ✅ |
| Resume exports (.docx/.pdf) | workspace `resume/` + `resume/out/` (build artifacts) | ✅ |
| Application pipeline | workspace `jobs/tracker.md` | ✅ |
| Intake, prior resumes, LinkedIn copy | workspace | ✅ |
| Filters, comp floor, vault path | workspace `career.toml` | ✅ |
| Agent state (ingest ledger) | workspace `jobs/ingest-state.json` | ✅ |
| Engine, templates, docs, example persona | **this repo** | no personal data, ever |

Details: **[docs/where-data-lands.md](docs/where-data-lands.md)** · architecture:
**[docs/architecture.md](docs/architecture.md)**

## Safety rules (enforced, not aspirational)

- **Fail-closed settings**: a malformed `Career Settings.md` **aborts** sync/ingest rather
  than ever resurfacing an excluded employer. A settings-error banner appears on the dashboard.
- **Hand-edit detection**: mirror files are hashed (`.vault-sync.json`, keyed by vault);
  a hand-edited mirror is skipped and reported — never clobbered.
- **Redaction backstop**: emails, phone numbers and absolute local paths never reach the
  cloud-synced vault.
- **Pre-commit + publish gates**: a denylist (kept outside the repo, ACL-limited to you)
  plus email/phone/path regexes block every commit; `scripts/prepublish_scan.py` runs the
  same checks over the full tree and git history before anything is shared.
- **Truthfulness**: resume prose and company notes may only claim skills the intake
  questionnaire marks as owned; knowledge-level tools stay framed as roadmap depth.

## Truthful-AI rule for applications

Some job posts embed anti-AI instructions or detection canaries. The rule lives in
**[docs/onboarding.md](docs/onboarding.md)** and in the hub's *Apply Workflow* note:
**hand-write that application entirely** when the JD says so — the engine stays out of
the prose.

## License

MIT — see [LICENSE](LICENSE).
