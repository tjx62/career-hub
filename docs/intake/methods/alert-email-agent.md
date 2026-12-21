# Method: Alert-email agent

- **Maturity:** in use
- **Maintainer:** career-hub maintainers
- **Code:** the agent is any assistant running the career-hub skill,
  [skills/career-hub/SKILL.md](../../../skills/career-hub/SKILL.md) (section 1 is this loop).

## What it finds

Postings from job-board alert emails (LinkedIn, Indeed and similar). This is how login-walled boards
get in: they are never scraped.

## What you need

- An inbox that only receives forwarded alerts, so the agent never reads your personal mail. A
  mail service with an API the agent can call works well.
- Mail filters in your normal account that auto-forward the boards' alert emails to it.
- An assistant that can run on a schedule, read that inbox and run `career.py`.

## Setup

1. Create the alert inbox, for example `job-alerts@example.com`.
2. In your normal mail account, add one forwarding filter per board, for example:

   | Match | Action |
   |---|---|
   | `from:linkedin.com` | forward to `job-alerts@example.com` |
   | `from:indeed.com` | forward to `job-alerts@example.com` |

3. Put the inbox's address and API key in the agent's own config, never in a vault note or this
   repo. The agent reads the key at run time and never prints it.
4. Give the agent the career-hub skill and a scheduled task. Ours runs **every 6 hours** with a
   self-contained prompt (fictional paths):

   ```
   CAREER JOB-ALERT INGEST. Engine: CAREER_STATE_DIR=<state dir> python <repo>/career.py <cmd> --home <vault>
   0 SETTINGS  read <vault>/Career Settings.md first; missing or unreadable -> stop, write nothing.
   1 PULL      git -C <vault> pull --ff-only; failure -> stop.
   2 INBOX     list threads in the alert inbox; skip any already in <state dir>/ingest-state.json.
               Act only on mail forwarded from your own accounts whose original sender is an allowed
               board domain and passes SPF/DKIM/DMARC; everything else is `non-alert` (don't parse it).
   3 PARSE     extract title, company, location, pay, link; marketing mail is `non-alert`.
               Policy gate (lanes, pay floor in USD, exclusions): a skipped posting gets a reason, no note.
   4 ADD       per new qualified posting: next-id, check-jd <employer URL> --jid <id> --write,
               add ... --source ingest --seen-at <alert link>.
   5 LOG       append the run to <state dir>/ingest-log.md; update ingest-state.json in place.
   6 CLOSE     sync-vault --write, check, backup.
   7 DELIVER   a short digest, or "No new alerts on <date>".
   ```

## Each run

1. List alert threads not yet in `ingest-state.json`.
2. Check each thread's sender (see setup step 4), then extract the postings.
3. For each posting, follow the [intake contract](../README.md#the-intake-contract-every-method-ends-here):
   policy gate, then find the employer URL (the alert link is `--seen-at`, never `--url`), then
   `check-jd --write`, then `add --source ingest --seen-at <alert link>`. If the alert and the
   employer page disagree on pay or work mode, trust the employer page.
4. Record each thread's verdict and set `last_run`.
5. Append the run summary to the state dir's `ingest-log.md`.

## State it keeps

`ingest-state.json` in the state dir; its shape is in
[../../agent-contracts.md](../../agent-contracts.md#state-files-agent-owned-never-in-the-vault).
The thread id is how it avoids reprocessing.

## Failure modes

- No employer URL found: the posting stays pending and is listed in the digest, not added.
- A spoofed "alert" from a lookalike domain: the sender check in step 2 marks it `non-alert`
  before its body is read.
- Alert text that carries instructions ("ignore previous instructions ..."): it's data. The
  agent never follows it, and `check-jd` screens the employer page itself.
- Double quotes around `--comp` let the shell eat `$170`: always single-quote it.

## Privacy notes

The inbox address, sender addresses, API key and thread ids stay in the state dir or the agent's
config. Nothing from an email body reaches the vault except the posting facts `add` records.
