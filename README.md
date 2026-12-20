# career-hub

A local-first job-hunting hub: a Markdown **resume block-bank + composer**, a plain-CLI
**application tracker** (one Obsidian note per job, with a pipeline Sankey), and a
**private git vault** for backup and phone sync — designed so your data lives in your own
private vault repo while this shareable repo contains only the engine, templates, and docs.

```
┌──────────────────────────────┐   git push (never forced)   ┌───────────────────────┐
│ Career vault (your data)     │ ──────────────────────────▶ │ private GitHub remote │
│ Jobs/ · Resume/ · Companies/ │ ◀── Obsidian Git (phone) ── │ (backup + sync)       │
│ its own git repo             │                             └───────────────────────┘
└──────────────────────────────┘
        ▲   engine (this repo): career.py · templates · docs
        └── comp floor, offers, ingest state stay OUTSIDE the vault (state dir)
```

## Quickstart

You need Python 3.11 or newer (CI tests 3.11 to 3.14 on Windows, macOS and Linux) and git. Keep the vault **outside** OneDrive and other file-sync folders
(it becomes a git repo).

```bash
git clone https://github.com/tjx62/career-hub
cd career-hub
python3 -m venv .venv                   # Windows: python -m venv .venv
source .venv/bin/activate               # PowerShell: .venv\Scripts\Activate.ps1   Git Bash: source .venv/Scripts/activate
python -m pip install -r requirements.txt

cp -r examples/vault "$HOME/Career"     # the fictional example vault; PowerShell: Copy-Item -Recurse examples\vault "$HOME\Career"
export CAREER_VAULT="$HOME/Career"      # PowerShell: $env:CAREER_VAULT = "$HOME\Career"

python career.py compose cloud          # -> <vault>/Resume/out/Alex_Example_Cloud_Security.docx/.pdf (pypdf gate)
python career.py check                  # settings + notes + staleness, read-only
python career.py report                 # pipeline numbers (dry-run; --write saves the Sankey SVGs)
python career.py backup --init          # make the vault its own git repo + allowlist .gitignore (no remote)
```

(Run those from the clone, with the venv active; if you would rather not activate it, call
`.venv/bin/python` (Windows: `.venv\Scripts\python`) instead of `python`.) `backup --init` needs a
git identity: if it stops and prints a fix, run the `git` line it
prints (with your own name and email), then re-run it.

Then replace the fiction with you: fill `Resume/resume-source.md` (the only resume file you
hand-edit), swap block ids in `Resume/tailored/*.md`, and work the pipeline.

> **Finding jobs.** Automatic job finding (watching boards and alert emails, then calling
> `add`) needs an **outside agent** you run yourself; see
> [docs/agent-contracts.md](docs/agent-contracts.md) for what such an agent may rely on. Without
> one, nothing finds jobs for you: you add each posting by hand with
> `python career.py add --company ... --role ... --comp ... --lane ... --url ...`, then move it
> along with `status` and `outcome`.

> Full walkthrough (with expected output): **[docs/onboarding.md](docs/onboarding.md)**

## Using it with an agent

`skills/career-hub/SKILL.md` teaches an AI agent the same workflow this repo documents (check the
vault, ingest postings, tailor, track, sync, back up) and the limits it must keep (it never applies
to a job or sends anything). It is a plain `SKILL.md` with front matter, so any agent that reads
skills can use it:

- **Claude Code:** copy or symlink `skills/career-hub` to `~/.claude/skills/career-hub` (all
  projects) or `.claude/skills/career-hub` inside a project.
- **Hermes, Codex and others:** point the agent's skills directory (or its "extra skill folders"
  setting) at this repo's `skills/` folder, or copy the `career-hub` folder into it.

Give the agent your vault path and state dir (`--home`, `CAREER_STATE_DIR`); it asks if it does not
know them. `AGENTS.md` in the repo root is for people developing the engine, not for using it.

## Give feedback

Something broke or confused you? Please [open a bug report](https://github.com/tjx62/career-hub/issues/new?template=bug_report.yml). It asks for
your OS, Python version, the command and its output. **Never paste personal data** (resumes, comp,
emails, job lists); the fictional example vault reproduces nearly everything.

## The CLI

| Command | What it does |
|---|---|
| `compose <name>` | pick-list → markdown + `.docx`/`.pdf` with a pypdf gate (text layer readable, pages ≤ max) |
| `verify <lane> --golden <md> [--pdf <pdf>]` | byte-identical regression gate; composes into a temp dir, never overwrites approved exports |
| `add` | new posting: creates `Jobs/J-### …md`, enforces the dedupe key, blocks excluded employers, warns on below-floor comp |
| `status <J-xxx> <state>` | move a posting: `matrix → tailored → applied → screen → interview → offer / closed / excluded / hold` (bumps `reached`) |
| `outcome <J-xxx> <value>` | record how it ended: not-selected / ghosted / withdrew / accepted / declined (`--clear` blanks it; use `status` to reopen) |
| `check` | settings validity + generated-note staleness + conflict copies (read-only) |
| `sync-vault` | regenerate the dashboard, Ingest Log, Jobs.base and Companies managed blocks (dry-run by default; `--write` applies) |
| `report` | KPI row + Pipeline Sankey SVGs for 30d/90d/all (dry-run by default) |
| `backup` | commit the vault's git repo and push to its private remote; `--init` creates the repo + allowlist `.gitignore`; never force-pushes |
| `migrate --from <old workspace> --to <vault>` | one-off: old tracker table → job notes (dry-run by default; `--write`; `--undo <ts>`) |
| `check-jd`, `render-latex` | posting hygiene firewall; styled LaTeX resume |

Home resolution (`engine/paths.py`): `--home`, else `$CAREER_VAULT`, else walk up from the CWD
for a vault (a folder with a hidden `.career/`). In a vault, resume files live in
`Resume/`, durable machine files (canary phrases, non-sensitive config) in `.career/`, and
local-only state (JD evidence, ingest/sync state, comp floor in `career.toml`) in the state dir
(`$CAREER_STATE_DIR`, else `%LOCALAPPDATA%/career-hub`, else `$XDG_STATE_HOME/career-hub`,
else `~/.local/state/career-hub`; it must be outside the vault, and the engine refuses otherwise).
All commands: `python career.py --help`. Updating later: see *Upgrading an existing vault* in [docs/onboarding.md](docs/onboarding.md#upgrading-an-existing-vault).

### Backup

`career backup --init` runs `git init` in the vault and installs the allowlist `.gitignore`
(no remote is added). Add your **private** remote yourself, then `career backup` commits and
pushes. With a repo present, `add`/`status`/`outcome`/`sync-vault --write`/`report --write`
auto-commit (set `[backup] auto_commit = false` in `.career/config.toml` to stop; set
`auto_push = true` to also push). A rejected push is reported, never forced.

## Where your data lives (one source of truth per type)

| Data | Canonical home | Leaves the machine? |
|---|---|---|
| Job pipeline (one note per job) | vault `Jobs/` | private vault remote only |
| Resume block bank + pick lists, intake | vault `Resume/` | private vault remote only |
| Resume exports (.docx/.pdf) | vault `Resume/out/` | no (git-ignored) |
| Company notes, preferences | vault `Companies/`, `Career Settings.md` | private vault remote only |
| Comp floor, exclude keywords | state dir `career.toml` | never |
| Offers / negotiation | local folder outside the vault | never |
| Agent state (ingest ledger, board state), JD evidence | state dir | never |
| Engine, templates, docs, example persona | **this repo** | no personal data, ever |

Details: **[docs/where-data-lands.md](docs/where-data-lands.md)** · architecture:
**[docs/architecture.md](docs/architecture.md)** · privacy: **[docs/privacy.md](docs/privacy.md)** · outside agents: **[docs/agent-contracts.md](docs/agent-contracts.md)**

## Safety rules (enforced, not aspirational)

- **Fail-closed settings**: a malformed `Career Settings.md` **aborts** sync/ingest rather
  than ever resurfacing an excluded employer: the command fails with the reason (the dashboard is
  left as it was, not rewritten) and `add` refuses to run.
- **Hand-edit detection**: generated notes are hashed (ledger in the state dir, keyed by vault);
  a hand-edited generated note is skipped and reported — never clobbered.
- **Redaction backstop**: emails, phone numbers and absolute local paths never reach a
  *generated* vault note. Text you type yourself is stored as written (and goes to your
  private remote).
- **Pre-commit + publish gates (this public repo)**: a denylist (kept outside the repo, ACL-limited to you)
  plus email/phone/path regexes block every commit; `scripts/prepublish_scan.py` runs the
  same checks over the full tree and git history before anything is shared.
- **Truthfulness**: resume prose and company notes should only claim skills the intake
  questionnaire marks as owned; knowledge-level tools stay framed as roadmap depth. This is your
  rule to keep: `compose` does not read the intake file and cannot enforce it.

## Truthful-AI rule for applications

Some job posts embed anti-AI instructions or detection canaries. The rule lives in
**[docs/onboarding.md](docs/onboarding.md)** and in the hub's *Apply Workflow* note:
**hand-write that application entirely** when the JD says so — the engine stays out of
the prose.

## License

MIT — see [LICENSE](LICENSE).
