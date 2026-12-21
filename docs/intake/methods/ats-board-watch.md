# Method: ATS board watch

- **Maturity:** in use
- **Maintainer:** career-hub maintainers
- **Code:** the agent is any assistant running the career-hub skill,
  [skills/career-hub/SKILL.md](../../../skills/career-hub/SKILL.md), fed by a small polling script
  you write for your boards (not in this repo).

## What it finds

New openings on the employer job boards you list (Greenhouse, Ashby). The URL is already the
employer link, so step 2 of the contract is free.

## What you need

- A watchlist of employer boards.
- A polling script that fetches each board's public job list, compares it with the state file and
  prints only new openings that pass a keyword prefilter.
- An assistant on a schedule that runs the script and evaluates what it prints.

## Setup

1. Pick the boards. A good start is the employers in your `Companies/` notes, minus anyone on
   `never_work_for`. Ours watches 17.
2. Name each board `<kind>/<board slug>`: `gh/example-co` for a Greenhouse board,
   `ab/sample-labs` for an Ashby one. The script owns the state file:

   ```json
   {"boards": {"gh/example-co": {"4012345": "Security Engineer"}, "ab/sample-labs": {"a1b2c3": "Platform Engineer"}},
    "loaded_boards": ["gh/example-co", "ab/sample-labs"],
    "last_run": "2026-01-05 06:00"}
   ```

   A board's first fetch only fills in what's already there (it goes into `loaded_boards`), so
   adding a board doesn't flood you with its whole backlog.
3. Schedule the agent. Ours runs **every 6 hours**: the script runs first, and its output goes to
   the agent with a prompt like the alert agent's (settings, pull, evaluate, add, close, deliver),
   using `add ... --source ingest`. The script's line already holds the employer URL, so there's no
   `--seen-at`.

## Each run

1. The script fetches each board, prints new openings and updates `ats-board-state.json`.
2. For each new opening, the agent follows the [intake contract](../README.md#the-intake-contract-every-method-ends-here):
   policy gate (lane, pay, keywords), then `check-jd --write` on the opening's URL, then
   `add --source ingest`.
3. It appends the run summary to `ingest-log.md` and closes with `sync-vault --write`, `check` and
   `backup`. A run with nothing new reports "No new postings on <date>".

## State it keeps

`ats-board-state.json` in the state dir (shape above, and in
[../../agent-contracts.md](../../agent-contracts.md#state-files-agent-owned-never-in-the-vault)).
The agent never edits it: the script does.

## Failure modes

- A board changes format or rate-limits: the script logs it and skips that board. Never guess at
  postings.
- A reposted req with a new URL: `add` warns about the same company and role at a different URL.
  Check before tailoring.
- Closed postings: run `python career.py check-live --write` to mark them `gone`. It never closes
  a job; that stays your call.

## Privacy notes

The watchlist shows which employers you're targeting. Keep it in the state dir, out of git.
