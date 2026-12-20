# Where data lands

One source of truth per data type. "Vault" = your private Career folder, which is also its
own private git repo. "Repo" = this shareable repository. "State dir" = machine-local
folder outside the vault (`$CAREER_STATE_DIR`, else `%LOCALAPPDATA%/career-hub`, else
`$XDG_STATE_HOME/career-hub`, else `~/.local/state/career-hub`; the engine refuses a state dir
inside the vault, links included).

| Data type | Canonical home | Mirror / consumer | Leaves the machine? |
|---|---|---|---|
| Engine code, templates, docs | repo → GitHub (public) | assistants read the repo | git pull |
| Job pipeline (one note per job) | vault `Jobs/J-###….md` properties | `Jobs.base`, Dashboard, Companies, Sankey | vault git remote |
| Job prose (contacts, prep notes) | same note, body | you | vault git remote |
| Resume block bank, pick lists, intake | vault `Resume/` | `compose` | vault git remote |
| Resume exports (.docx/.pdf/.md) | vault `Resume/out/` | you | **no** (build output, git-ignored) |
| Company prose | vault `Companies/` | none | vault git remote |
| Preferences (tiers, never-work-for, queue pay order and size) | vault `Career Settings.md` | engine (read-only, fail-closed) | vault git remote |
| Hub / workflow notes | vault (seeded once from `templates/vault/`) | none | vault git remote |
| Canary phrases, schema/id hint, non-sensitive config | vault `.career/` | engine | vault git remote |
| Dashboard, Ingest Log, `Reports/*.svg` | vault (generated; the notes carry a hash footer, the SVGs are tracked by the sync ledger) | you (the phone reads the SVGs) | vault git remote |
| Comp floor, exclude keywords | state dir `career.toml` | engine | **never** |
| Offers / negotiation notes | local folder outside the vault | you | **never** |
| Ingest ledger, board state, sync ledger, JD evidence, locks | state dir | ingest agent, engine | **never** (rebuildable) |

## The vault is the one store

The old split (private workspace → one-way mirror into a synced vault) is retired. Every
job is its own small note, so a write touches one file, and a hand edit in Obsidian is as
canonical as a CLI write. What stays out of the vault is exactly the negotiation-sensitive
and churny part: comp floor, offers, and ingest/agent state.

## Sync and backup are the same thing: git

The vault is a git repo (`.git` inside it), pushed to a **private** GitHub repo. That
remote is the backup and the transport; phones sync through the Obsidian Git plugin. The
vault does **not** live in OneDrive or any other file-sync folder (git inside a synced
folder corrupts). The allowlist `.gitignore`
(`templates/vault/.gitignore`) is deny-by-default and additionally hard-denies
`career.toml`, `Offers/`, `Private/`, `*-state.json`, `jd-evidence/`, `Resume/out/`,
`*.docx`, `*.pdf`, migration manifests (absolute local paths) and `.obsidian/`. Before every
backup, `career backup` probes that the vault's `.gitignore` really is that allowlist, and
aborts if a forbidden file is tracked or already in history (history is what gets pushed),
or if a merge/rebase is unfinished.

Because a second cloud copy (GitHub) now holds your job notes and resume source, keep the
remote **private** and never add it as a remote of the public engine repo.
