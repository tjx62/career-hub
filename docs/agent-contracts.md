# Contracts for outside agents (Hermes and friends)

An agent that drives the engine from outside (a scheduled ingest job, a board watcher) may rely on
exactly this. Anything not listed can change between versions; a change to a line below is
announced in the release notes and keeps a deprecation path.

## Commands and flags

- `add --company --role --comp --lane --url [--status --next --notes --force --source --seen-at --no-sync]`
  `--source ingest|manual|referral` (default `manual`) is recorded as the note's `source`; anything an
  agent finds from a feed is `ingest`. `--seen-at <http(s) URL>` is the discovery link (alert,
  aggregator) and lands in `sightings`.
  (`--workspace` still works but is deprecated: use `--home` or `$CAREER_VAULT`). `--no-sync` does nothing.
  Quote money with single quotes (`--comp '$170-195K'`): a shell expands `$170`.
- `status J-nnn <state>`, `outcome J-nnn <value>|--clear`, `sync-vault [--write]`, `report`,
  `check`, `compose`, `verify`, `render-latex`, `backup`, `migrate`, and read-only `next-id`.
- `add` with `--seen-at` on a job it already has does not refuse: it records the link in that
  note's `sightings` and exits `0` with exactly one stdout line, `folded into J-nnn: recorded
  sighting <url>` or `folded into J-nnn: sighting already recorded` (re-running is safe).
- `add` refuses (exit 1, reason on stderr): a duplicate without `--seen-at` (`dedupe: J-nnn already covers ...`), an
  excluded employer (`never_work_for`, unless `--force`), a missing or malformed
  `Career Settings.md` (**fail closed**: exclusions never silently stop applying), an unreadable
  or schema-invalid note anywhere in `Jobs/`, and a legacy workspace whose tracker has not been
  migrated (`career migrate` first). Below-floor comp is a warning that never prints the floor.
- `outcome accepted|declined` needs a job that reached `offer`; moving a closed job back to an
  open status clears its outcome.

## Exit codes

- `compose`: `4` refused because the job note (J-id from `--jid`, the pick list's name or its
  `output:`) says `jd_flag: flagged`; `--allow-flagged` overrides. `0` built, `1` gate failed.
- `check-live` (CH-32): records `live` / `live_checked` on job notes. A `live: gone` open job leaves the dashboard queue and shows under "Possibly closed"; closing is `outcome`, except `--write --close-gone` (CH-37), which auto-closes only pre-apply Greenhouse/Lever jobs (Workday postings are checked since CH-39 but never auto-close) with a 404, a live board, no mass event, a second gone sighting at least 20 h later and no `live_pin: keep` (reopen: `status J-### <previous>`).
- `check-jd`: `0` clean, `4` flagged, `1` unverified (a failed fetch, an unknown host). With
  `--json`, stdout is exactly one JSON document (the `evidence:` line and any backup message go
  to stderr); an unverified posting prints `{"verdict": "unverified", "error": ...}` and exits 1.
  Only `--write` records a verdict (clean or flagged). Before the note exists, `add` applies it if the
  scanned URL (the positional one, also with `--file`) is the job's `--url`; `add` prints `jd_flag: <value>`.
- `check`: `0` fine, `3` the dashboard is stale (job notes or `Career Settings.md` changed
  since it was generated), `1` a job note is unreadable/invalid or ids clash. Lines that agents
  may match on: `vault-mirror: fresh`, `vault-mirror: STALE (run sync-vault --write, then check)`, and
  `SKIP <file>: hand-edited since last sync ...` for each generated note whose content someone changed
  (Obsidian's formatting-only rewrites, like table re-padding, are ignored), and
  `MISSING <file>` (also exit 3) for a generated file that went away.
- `migrate --write`: `2` and nothing written while any `[ERROR]` line is shown (a row it could not
  convert, a stranded or mis-ordered tracker, an unreadable note already in `Jobs/`).

## Ids

`J-nnn`, sequential, never reused: the next number is above every note, every id this machine ever
claimed (`<state dir>/locks/`) and the counter `migrate` left in `.career/schema.json`. Preview it
with `career next-id` (the id the next `add` will try; two machines can still collide offline, and
`check` reports duplicate ids and, as a warning, notes with the same company, role and url).
Each `add` also raises `next_id` in `.career/schema.json` (it travels with the vault and never goes
down), so an id survives a deleted note or a restored/moved vault. `check-jd --jid` takes this
form only.

## State files (agent-owned, never in the vault)

Two files live in the state dir:

```json
{"processed_thread_ids": {"<thread id>": {"status": "processed", "classified": "2026-01-05", "note": "<why>"}},
 "last_run": "2026-01-05T06:00:00"}
```

`ingest-state.json`: one entry per alert thread the agent has seen, with its verdict (`status`,
one of `processed`, `handled`, `excluded`, `non-alert`), the date it was classified and a short
reason, so a thread is never parsed twice. `processed_thread_ids` is always an object, never a
list.

```json
{"boards": {"gh/example-co": {"4012345": "Security Engineer"}, "ab/sample-labs": {"a1b2c3": "Platform Engineer"}},
 "loaded_boards": ["gh/example-co", "ab/sample-labs"],
 "last_run": "2026-01-05 06:00"}
```

`ats-board-state.json`: `boards` maps `<kind>/<board slug>` (`gh` Greenhouse, `ab` Ashby) to the
openings seen there (posting id -> title); `loaded_boards` lists the boards that have been
fetched at least once, so a newly added board's existing openings count as already seen, not as
new.

The engine only moves these files (`migrate` copies them byte for byte and warns when a file lacks
those keys); the agent that owns a file validates it when it reads it.

## Private-data rules

No email addresses, phone numbers, local paths or third-party names in vault-bound text (the
generated notes redact the first three as a backstop); the comp floor, offers and agent state stay
in the state dir; the vault's `.gitignore` allowlist plus `career backup`'s checks keep them out of
git. Canary phrases from flagged postings are quarantined in the vault's `.career/` on purpose (so
every machine's compose guard has them) and are never copied into notes.
