# Onboarding — from clone to first tailored PDF

All fictional. Every command must succeed exactly as written; if you need to edit
anything, that is a bug in the docs (open an issue). Commands are shown for bash; Windows
forms are given where they differ. [onboarding-test.md](onboarding-test.md) is a dated
transcript of a clean run of this page. The commands below are run end to end, on Windows, macOS
and Linux, by `scripts/onboarding_smoke.py` on every change (CI); a test fails if this page gains a
`python career.py` command that script does not run.

> **Truthful-AI rule:** if a job posting embeds anti-AI instructions or a detection
> canary, hand-write that application entirely — do not use engine output for the prose.

## 0 · Prerequisites

- Python ≥ 3.11 (stdlib `tomllib`) and git. (`python3` on macOS/Linux, `python` on Windows.)
- Obsidian is where you will live, but the CLI works without it. Keep the vault **outside**
  OneDrive and other file-sync folders: it becomes a git repo.
- Nothing else: no outside agent, no accounts. (Automatic job finding is optional and needs an
  agent you run yourself, see [agent-contracts.md](agent-contracts.md); without one you add jobs
  with `career.py add`, step 4.)
- git needs a name and email to commit. If `git config user.email` prints nothing, step 8 tells you
  the one-line fix.

## 1 · Clone + install

```bash
git clone https://github.com/tjx62/career-hub
cd career-hub
python3 -m venv .venv                  # Windows: python -m venv .venv
source .venv/bin/activate              # PowerShell: .venv\Scripts\Activate.ps1   Git Bash: source .venv/Scripts/activate
python -m pip install -r requirements.txt
```

Every later command is `python career.py ...` run from the clone **with the venv active**
(the dependencies live only there). To skip activation, call the venv's interpreter instead:
`.venv/bin/python career.py ...` (Windows: `.venv\Scripts\python career.py ...`).

If you plan to commit to this repo, install the personal-data pre-commit hook once
(see [privacy.md](privacy.md)):

```bash
python scripts/install_hooks.py
```

## 2 · Create your vault

The vault is your Career folder. Start from the fictional example vault (the blank skeleton
in `templates/vault/` has no resume blocks yet, so it is for later, once you have your own):

```bash
cp -r examples/vault "$HOME/Career"    # PowerShell: Copy-Item -Recurse examples\vault "$HOME\Career"
export CAREER_VAULT="$HOME/Career"     # PowerShell: $env:CAREER_VAULT = "$HOME\Career"
export CAREER_STATE_DIR="$HOME/.career-state"   # optional; PowerShell: $env:CAREER_STATE_DIR = "$HOME\.career-state"
```

`CAREER_STATE_DIR` is where the comp floor and agent state live (it must be outside the vault);
unset, it defaults to `%LOCALAPPDATA%/career-hub` on Windows and `~/.local/state/career-hub`
elsewhere.

The vault holds a fictional resume block bank, two lane pick lists, 10 example job notes under
`Jobs/`, hub notes, and a hidden `.career/` folder (which marks it as a vault). Every
command below finds it through `CAREER_VAULT`; or pass `--home "$HOME/Career"`.

## 3 · Compose the example cloud lane

```bash
python career.py compose cloud
```

Expected (tail):

```
composed Alex_Example_Cloud_Security: 31 lines, md -> <vault>/Resume/out/Alex_Example_Cloud_Security.md
built Alex_Example_Cloud_Security.docx + Alex_Example_Cloud_Security.pdf
pypdf round-trip: pages=1, text-layer=OK
```

Open `Resume/out/Alex_Example_Cloud_Security.pdf` — that is the recruiter's view.

## 4 · Add a (fictional) posting

```bash
python career.py add --company "Meridian Logistics" --role "Senior Cloud Security Engineer" --comp '$170-195K' --lane security --url "https://gh.example.com/meridian/sec-31"
```

Expected:

```
added J-025 - Meridian Logistics / Senior Cloud Security Engineer
```

A new note appears: `Jobs/J-025 Meridian Logistics - Senior Cloud Security Engineer.md`.
(`add` allocates the next id; a same employer+title+URL repeat is rejected with a fold
instruction, or folded into the existing note when you pass `--seen-at <discovery link>`;
`--source ingest|manual|referral` records how the posting reached you; comp under your floor prints a warning; an employer on your `never_work_for`
list is refused unless `--force`.)

## 4b · Screen the posting (canary & injection firewall)

Before tailoring, run the posting through the hygiene firewall — it detects hidden text
(white-on-white, transparency, off-screen, zero-width smuggling, …) and directive-shaped
content ("if using AI, include the phrase …", "ignore previous instructions", exfil-shaped
text) inside the employer-authored block, and *cannot* be fooled by a failed fetch
(exit `1 unverified`, never clean):

Try it on the fictional posting shipped with the repo (it works offline):

```bash
python career.py check-jd --file examples/postings/meridian-sec-31.html --jid J-025 --write
```

Expected:

```
source: meridian-sec-31.html (unsourced) sha256:<prefix>
scope: full document (content-block selector not matched)
verdict: clean
policy: flagged verdicts trigger the Truthful-AI rule (hand-write that application)
evidence: <state dir>/vaults/<vault id>/jd-evidence/J-025
```

For a real posting, pass its URL instead of `--file`
(`python career.py check-jd "<posting URL>" --jid J-025 --write`); only Greenhouse, Ashby and Lever
hosts are fetched, and a failed fetch exits `1` (unverified). For Workday or any other host, save the
page and give both: `python career.py check-jd "<posting URL>" --file posting.html --jid J-025 --write`.

`--write` records the verdict, clean or flagged. Scanning before `add` is fine: `add` puts it on the new
note when the scanned URL is the job's `--url`. A clean offline scan without the URL is not applied to a
note added later (the sample above shows the output only).

Exit codes: `0` clean · `4` flagged · `1` unverified (failed/unknown host fetch).
`--write` saves `<state dir>/vaults/<vault id>/jd-evidence/<jid>/`
(raw page as `raw.html`/`raw.pdf`, visible/hidden text splits, `flags.json`, human-readable
`flags.md`; `--jid` must look like `J-042`) in the local state dir (never in the vault) and appends quarantined canary phrases to `.career/canary-phrases.txt`, which the
composer checks as a read-only guard:
a quarantined phrase can never reach composed output. If a hidden directive-shaped phrase
is flagged, follow the Truthful-AI rule at the top of this doc.

## 5 · Move it through the pipeline

```bash
python career.py status J-025 tailored
```

Expected:

```
J-025: matrix -> tailored
```

When a job ends, record how (this closes it; `--clear` only blanks the outcome, so also
run `status` to reopen it):

```bash
python career.py outcome J-025 withdrew
```

Expected:

```
J-025: outcome -> withdrew (status tailored -> closed)
```

`status` keeps `reached` (the furthest stage) up to date; `outcome` sets how it ended. Both
feed the Pipeline Sankey.

## 6 · Health check

```bash
python career.py check
```

Expected:

```
vault: <your vault>
config: ok
state dir: <your state dir>
settings: ok (dream=1, never=0, overrides=1)
jobs: 11 note(s), 0 problem(s)
vault-mirror: not generated yet (run sync-vault --write, then check)
```

(After `python career.py sync-vault --write` the last line reads `vault-mirror: fresh`;
it reads `STALE (run sync-vault --write, then check)` after you or an agent change a job note, and
right after `migrate --write` (exit 3; that is expected, not a failure). `check` also reports stray
conflict copies; `sync-vault` refuses to run on duplicate job ids.)

## 6b · Pipeline report

```bash
python career.py report            # dry-run: prints the numbers; --write saves Reports/pipeline-*.svg
```

Expected: three lines (`Last 30 days`, `Last 90 days`, `All time`) with found / applied counts and
response, interview and offer rates, then one `DRY` line per Sankey SVG
(`Reports/pipeline-30d.svg`, `-90d`, `-all`). Nothing is written without `--write`.

## 7 · Make it yours

1. Fill `Resume/intake.md` (start with `cp templates/workspace/resume/intake.md "$CAREER_VAULT/Resume/intake.md"`;
   PowerShell: `Copy-Item templates\workspace\resume\intake.md "$env:CAREER_VAULT\Resume\"`) — especially the
   skill truth-table.
2. Replace the fiction in `Resume/resume-source.md` with your blocks.
3. Edit the lane pick lists (`Resume/tailored/_cloud.md`, `_platform.md`) and re-run
   `compose` until the PDF reads right.
4. Edit `Career Settings.md` (tiers, never-work-for, queue pay order `queue_sort` and size `queue_size`) — a malformed file aborts the engine
   rather than ever resurfacing an excluded employer.
5. Put your comp floor in `<state dir>/career.toml`, never in the vault:

   ```toml
   [filters]
   comp_floor = 150
   ```
6. Generate the dashboard: `python career.py sync-vault --write`, then open
   `Career Dashboard.md` in Obsidian. **Start at Career Dashboard**: it is the vault's home page
   (pin it or set it as your startup note). `Career Hub.md` is only your own notes: fill in its
   `## Focus` section and the Dashboard shows it at the top.

## 8 · Back it up (and sync your phone)

The vault is its own private git repo, and that repo's private GitHub remote is both your
backup and your phone sync.

```bash
python career.py backup --init     # git init + the allowlist .gitignore (no remote added); safe to re-run
git -C "$CAREER_VAULT" remote add origin <URL of a PRIVATE GitHub repo you created>   # PowerShell: git -C "$env:CAREER_VAULT" remote add origin <URL>
python career.py backup            # commit everything allowed, push (never forced)
```

No private remote yet (or just trying it out)? Skip the `git remote add` and run
`python career.py backup --no-push`: it commits locally and never pushes (a plain `backup` with no
remote says `push: skipped (no remote configured; history is local only)`). Add the remote any time later.

From then on `add`/`status`/`outcome`/`sync-vault --write`/`report --write` commit
automatically, and `career backup` pushes (or set `auto_push = true` under `[backup]` in
`.career/config.toml`). Check what would be committed with `python career.py backup --dry-run`.
The `.gitignore` keeps the comp floor, offers, agent state and resume exports out.
`backup --init` first checks that git can author a commit; with no identity it changes nothing and
prints a one-line fix (`git init` plus repo-local `git config user.name` / `user.email`): copy and run that line (it uses `;`, so it pastes into PowerShell too), with
your own name and email, then re-run `backup --init`.

**Phone:** install the Obsidian Git plugin, clone the same private repo into a phone vault
(HTTPS + a fine-scoped personal access token; SSH is not supported on mobile),
pull on open, commit and push on an interval. If a push is rejected,
pull first; the engine never force-pushes.

## 9 · Upgrades

### Upgrading an existing vault

Your data is in your vault, not in this repo, so updating the engine never conflicts with it.
From the clone, with the venv active:

```bash
git pull
python -m pip install -r requirements.txt
python career.py sync-vault --write
python career.py check
```

`sync-vault --write` regenerates the generated notes (Dashboard, Ingest Log, `Jobs/Jobs.base`,
Companies blocks) and any schema or layout changes in the new engine; `check` should then
report no problems and `vault-mirror: fresh`.

**One-off after the posting-hygiene fix:** older notes still say `jd_flag: unverified` even where
`check-jd --write` had saved a verdict. Preview with `python career.py backfill-flags`, apply with
`python career.py backfill-flags --write`, then `sync-vault --write`. It only reads saved evidence and
never lowers `flagged`; run it again any time (it is idempotent).

**Your guide notes are not updated for you.** `Apply Workflow.md`, `Find Jobs.md`,
`Career Reference.md`, `Career Hub.md` and the explanation text in `Career Settings.md` are
copied once when you create the vault and are yours from then on: the engine never rewrites
them. After a big upgrade, compare them with `templates/vault/` and port what you want (keep
your own `Career Settings.md` YAML block). `career check` prints an `[info]` line when one of them
still mentions retired terms (`tracker.md`, `--workspace`, `Job Pipeline`).

**Career Hub is now just your notes.** The Dashboard is the home page, and its Hubs section is the
one navigation list. In an older `Career Hub.md` you can delete the Find / Track / Apply / Reference
link lists and keep your `## Focus` section: once it exists, the next sync embeds it at the top of
the Dashboard. No `## Focus` heading, no embed.

### Coming from the old workspace layout?

`career migrate --from <old workspace> --to <new vault>` (dry-run by default; read its
plan, then `--write`; `--undo <timestamp>` reverses a run) converts the old tracker table
into job notes and copies resume files; it never modifies the old workspace. It refuses
(`--write` exits 2, nothing written) while any `[ERROR]` line is shown: a tracker row it cannot
read, a stranded or mis-ordered table, an unreadable note already in the vault. After `--write`:
copy your `Career Settings.md` into the new vault (migrate does not create it, and `add` /
`check` / `sync-vault` refuse to run without it), and if you gave `--state-dir`, export
`CAREER_STATE_DIR` to the same folder everywhere (cron jobs and agents too), or the floor, ledger,
evidence and agent state will not be found. Sensitive-looking resume files (negotiation, offer,
evidence...) are listed, not copied: move them to the state dir by hand.

**Switch-over order:** `migrate --write` → copy `Career Settings.md` in → `sync-vault --write` →
`check` (it says `STALE`, exit 3, until the sync has run) → open `Review - Backfill.md`. Most `found`
dates are *estimates* (the tracker kept none): those notes carry `found_estimated: true`, the review
note lists them grouped by day so you can confirm a whole day at once (delete the line, or fix
`found` first), and the Pipeline report leaves them out of the 30/90-day windows (it says how many)
until you do; "All time" still counts them.

**Undoing it:** `migrate --to <vault> --undo <timestamp>` reverses the migration *and* a later
`sync-vault --write`, byte for byte, but only what it can prove the engine wrote: files whose
hash still matches the manifest or the sync ledger. It restores the Companies notes' managed
blocks, removes the generated dashboard, Ingest Log mirror and `Reports/`, the migration manifest
and the state dir's sync ledger. An edited file is **kept** and reported (the manifest then stays,
so re-run `--undo` once you have dealt with it). Left behind on purpose: a `Jobs/Jobs.base` that
was already in the vault before sync (it did not create it), generated files that were already
synced before the migration (undo only reverses syncs made after it; if a later sync rewrote one it
says so: run `sync-vault --write`), any file you made yourself, the
vault's git history (backup commits), and the old workspace (never touched).
