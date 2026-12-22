---
owner: user
---
## Sourcing policy

- **Pull employer ATS boards directly** (Greenhouse, Ashby, Lever, Workday, company career
  portals) + role-focused aggregators for **discovery only** (SecRoles, Welcome to the
  Jungle, JobLeads-style listings...). Aggregators' URLs are recorded in the job note as the
  discovery path, never as the apply target.
- **Canonical URL = the employer ATS link.** A posting only counts as *captured* once its
  employer URL is on file and comp is posted; otherwise it stays *pending* (ATS hunt).
- **LinkedIn is not scraped** (login-walled): postings enter when you forward their alert
  emails (below) or paste links.

## Alert forwarding (optional; agent-assisted)

- In Gmail, create filters that auto-forward `from:linkedin.com` and `from:indeed.com`
  alert emails to your ingestion inbox (wherever your assistant reads mail — the address
  belongs in your state-dir config, never in a vault note).
- Manual alternative: open the posting yourself and run the `add` command below.

## Adding a posting

Scan the posting for hidden instructions first, then add it. `python career.py next-id` shows the id:

    python career.py check-jd "https://boards.example.com/employer/req-1" --jid J-025 --write --home "/path/to/your/vault"

(For a saved page keep the URL and add `--file posting.html`.) `--write` records the verdict, clean or
flagged, and `add` puts it on the new note as `jd_flag` when you give it the same URL.

    python career.py add --company "Employer" --role "Title" --comp '$160-210K' \
        --lane security --url "https://boards.example.com/employer/req-1" --home "/path/to/your/vault"

- `add` allocates the next `J-###`, enforces the dedupe key, refuses an excluded employer
  (`--force` overrides) and warns on below-floor comp.

## Dedupe key (the rule the engine enforces)

`normalized-company | normalized-title | ATS-URL`

- Same employer+role+URL = **one job note**: `add` refuses the second one (`dedupe: J-nnn already
  covers ...`). Pass `--seen-at <where you found it>` and `add` folds instead: it records that link
  in the existing note's `sightings` and exits 0 (`folded into J-nnn`).
- Say how a posting reached you with `--source ingest|manual|referral` (default `manual`);
  `career report` breaks the pipeline down by it.
- Same employer+role at a *different* URL is added with a warning; check it is not the same req.
- `J-###` ids are never recycled (`career next-id` shows the next one).
- The same LinkedIn posting id on two notes is not checked automatically: search the vault for it.

## Liveness check

Aggregators cache stale boards; deadlines pass while listings still look live. Let the engine
re-check the employer ATS pages for you:

```
python career.py check-live --home <vault>                 # dry-run: shows what it would record
python career.py check-live --home <vault> --write         # records live / live_checked on each job note
python career.py check-live --home <vault> --jid J-xxx --write   # one job
python career.py check-live --home <vault> --close-gone            # dry-run: "would close" / "held back" lines
python career.py check-live --home <vault> --write --close-gone    # also auto-close confirmed-gone jobs
```

`live` is `open`, `gone` or `unknown` (no field = never checked); `live_checked` is the date.
check-live reads Greenhouse, Ashby, Lever and Workday postings; any other host stays `unknown`
(check it by hand). `--hosts` counts the `unknown` jobs by ATS family, to show which one to support next.
Jobs marked `gone` leave the Application queue on [[Career Dashboard]] and appear under
**Possibly closed**, with the command to close each one. Without `--close-gone`, `check-live`
**never closes a job**: closing is your call, through `python career.py outcome J-xxx <value>`.

With `--write --close-gone` a job is closed automatically (status `closed`, no outcome, `next:`
says why and how to reopen) only when **all** of these hold; otherwise it stays `live: gone`
under **Possibly closed**:

1. Greenhouse or Lever's per-job address answered a clean 404 (Ashby, other hosts and
   every error, 5xx, 429 or timeout never close).
2. In the same run the board's job list answered, was readable, had jobs, and lacks this one
   (a missing board means the company moved or renamed it).
3. Not a mass event: if more than half of a board's tracked open jobs (and at least 3) are gone
   in one run, none of that board's jobs close.
4. Confirmed twice: also `gone` on an earlier check at least 20 hours before (first sighting only
   marks `gone`; any `open` result resets the clock).
5. Still before applying (`matrix` / `tailored`): applied-or-later and `hold` jobs never close.
6. Not pinned: put `live_pin: keep` in the note's front matter to stop a false positive for good.

To undo an auto-close run the command in the job's `next:` (`python career.py status J-xxx
<previous status>`); a reopened job is never auto-closed again. Still re-open the ATS page
yourself the day you tailor.

## Cadence

Postings refresh weekly; market reference data quarterly. Status legend lives in the
`status` property of each job note: `matrix → tailored → applied → screen → interview → offer | closed | excluded | hold`.
