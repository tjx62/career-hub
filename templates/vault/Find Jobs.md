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
```

`live` is `open`, `gone` or `unknown` (no field = never checked); `live_checked` is the date.
Jobs marked `gone` leave the Application queue on [[Career Dashboard]] and appear under
**Possibly closed**, with the command to close each one. `check-live` **never closes a job**:
closing is your call, through `python career.py outcome J-xxx <value>`. Still re-open the ATS
page yourself the day you tailor.

## Cadence

Postings refresh weekly; market reference data quarterly. Status legend lives in the
`status` property of each job note: `matrix → tailored → applied → screen → interview → offer | closed | excluded | hold`.
