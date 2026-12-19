# Onboarding rehearsal transcript: clean run, 2026-12-19

A newcomer's run of the README Quickstart and [onboarding.md](onboarding.md) against the vault
layout, with real output. Paths are shown as `<home>` (a temporary HOME), `<tmp>` (the empty scratch
folder holding the clone) and `<repo>` (the repo being cloned; a friend clones the GitHub URL).

- Setup: fresh clone of commit `d76125c` into an empty folder, fresh venv, `pip install -r requirements.txt`
  (Python 3.14 on Linux/WSL), temporary `HOME`, `CAREER_STATE_DIR=<home>/.career-state`, no global git
  config (so git has no identity, as on a brand-new machine). Nothing of the maintainer's leaked in.
- Not echoed below: `cd career-hub` after the clone, and the `export CAREER_VAULT="$HOME/Career"` / `export CAREER_STATE_DIR="$HOME/.career-state"` lines of step 2 (the `echo` shows their values); all later commands ran from the clone with the venv active.
- Every command is fictional-data only; no network was used after `pip install`.
- Result: every command succeeded except one deliberate stop: `backup --init` refuses until git has an
  identity and prints the fix (`[exit 1]` below); after running the printed fix it passed.
- Windows: the same commands run in CI on `windows-latest` (the test suite drives these CLI paths).
  The docs give PowerShell forms for the shell-specific lines (venv activation, `cp -r`, `export`).

```
$ git clone -q <repo> career-hub
[exit 0]

$ python3 -m venv .venv
[exit 0]

$ source .venv/bin/activate
[exit 0]

$ python -m pip install -q -r requirements.txt
[exit 0]

$ python scripts/install_hooks.py
installed <tmp>/career-hub/.git/hooks/pre-commit
[exit 0]

$ cp -r examples/vault "$HOME/Career"
[exit 0]

$ echo "CAREER_VAULT=$CAREER_VAULT  CAREER_STATE_DIR=$CAREER_STATE_DIR"
CAREER_VAULT=<home>/Career  CAREER_STATE_DIR=<home>/.career-state
[exit 0]

$ python career.py compose cloud
composed Alex_Example_Cloud_Security: 31 lines, md -> <home>/Career/Resume/out/Alex_Example_Cloud_Security.md
built Alex_Example_Cloud_Security.docx + Alex_Example_Cloud_Security.pdf
pypdf round-trip: pages=1, text-layer=OK
[exit 0]

$ python career.py add --company "Meridian Logistics" --role "Senior Cloud Security Engineer" --comp '$170-195K' --lane security --url "https://gh.example.com/meridian/sec-31"
added J-025 - Meridian Logistics / Senior Cloud Security Engineer
[exit 0]

$ ls "$CAREER_VAULT/Jobs" | grep J-025
J-025 Meridian Logistics - Senior Cloud Security Engineer.md
[exit 0]

$ python career.py check-jd --file examples/postings/meridian-sec-31.html --jid J-025 --write
source: meridian-sec-31.html (unsourced) sha256:9086642abbb2
scope: full document (content-block selector not matched)
verdict: clean
policy: flagged verdicts trigger the Truthful-AI rule (hand-write that application)
evidence: <home>/.career-state/vaults/395d7147d1/jd-evidence/J-025
[exit 0]

$ python career.py status J-025 tailored
J-025: matrix -> tailored
[exit 0]

$ python career.py outcome J-025 withdrew
J-025: outcome -> withdrew (status tailored -> closed)
[exit 0]

$ python career.py check
vault: <home>/Career
config: ok
state dir: <home>/.career-state
settings: ok (dream=1, never=0, overrides=1)
jobs: 11 note(s), 0 problem(s)
vault-mirror: not generated yet (run sync-vault --write, then check)
[exit 0]

$ python career.py report
Last 30 days (10 found, 1 applied)  Response rate: 0%  Interview rate: 0%  Offer rate: 0%  In flight: 1
Last 90 days (11 found, 2 applied)  Response rate: 50%  Interview rate: 0%  Offer rate: 0%  In flight: 1
All time (11 found, 2 applied)  Response rate: 50%  Interview rate: 0%  Offer rate: 0%  In flight: 1
DRY Reports/pipeline-30d.svg: new -> would write 3922 bytes
DRY Reports/pipeline-90d.svg: new -> would write 4732 bytes
DRY Reports/pipeline-all.svg: new -> would write 4720 bytes
dry-run: 0 hand-edit skip(s); run sync-vault to refresh the dashboard card
[exit 0]

$ cp templates/workspace/resume/intake.md "$CAREER_VAULT/Resume/intake.md"
[exit 0]

$ python career.py sync-vault
DRY Career Dashboard.md: new -> would write 3459 bytes
OK   Jobs/Jobs.base: unchanged
DRY Ingest Log.md: new -> would write 238 bytes
DRY Reports/pipeline-30d.svg: new -> would write 3922 bytes
DRY Reports/pipeline-90d.svg: new -> would write 4732 bytes
DRY Reports/pipeline-all.svg: new -> would write 4720 bytes
DRY Companies/Acme Rocket Works.md: wrapped (+385 bytes)
DRY Companies/Example Cloud Co.md: wrapped (+585 bytes)
dry-run: 0 hand-edit/conflict skip(s)
[exit 0]

$ python career.py sync-vault --write
WRITE Career Dashboard.md
OK   Jobs/Jobs.base: unchanged
WRITE Ingest Log.md
WRITE Reports/pipeline-30d.svg
WRITE Reports/pipeline-90d.svg
WRITE Reports/pipeline-all.svg
WRITE Companies/Acme Rocket Works.md: wrapped
WRITE Companies/Example Cloud Co.md: wrapped
written: 0 hand-edit/conflict skip(s)
[exit 0]

$ python career.py check
vault: <home>/Career
config: ok
state dir: <home>/.career-state
settings: ok (dream=1, never=0, overrides=1)
jobs: 11 note(s), 0 problem(s)
vault-mirror: fresh
[exit 0]

$ python career.py backup --init
backup: git has no author identity, so no backup commit can be made; fix: git -C "<home>/Career" init -q; git -C "<home>/Career" config user.name "Your Name"; git -C "<home>/Career" config user.email "you@example.com"   # repo-local, use your own name and email; then re-run the same command
[exit 1]

$ git -C "$CAREER_VAULT" init -q; git -C "$CAREER_VAULT" config user.name "Example Friend"; git -C "$CAREER_VAULT" config user.email "friend@example.com"
[exit 0]

$ python career.py backup --init
already a git repo (nothing to init)
.gitignore: install allowlist template
remote: none added; add your PRIVATE remote yourself (git remote add origin <url>)
committed 34 file(s): career: backup
push: skipped (no remote configured; history is local only)
[exit 0]

$ python career.py backup --dry-run
0 changed file(s) would be committed (dry-run)
push: skipped (no remote configured; history is local only)
[exit 0]

$ python career.py backup --no-push
nothing to commit (vault matches the last backup)
[exit 0]

$ python career.py check
vault: <home>/Career
config: ok
state dir: <home>/.career-state
settings: ok (dream=1, never=0, overrides=1)
jobs: 11 note(s), 0 problem(s)
vault-mirror: fresh
[exit 0]
```
