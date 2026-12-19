---
owner: user
---
# Find Jobs

## Sourcing policy

- **Pull employer ATS boards directly** (Greenhouse, Ashby, Lever, Workday, company career
  portals) + role-focused aggregators for **discovery only** (SecRoles, Welcome to the
  Jungle, JobLeads-style listings...). Aggregators' URLs are recorded in row notes as the
  discovery path, never as the apply target.
- **Canonical URL = the employer ATS link.** A posting only counts as *captured* once its
  employer URL is on file and comp is posted; otherwise it stays *pending* (ATS hunt).
- **LinkedIn is not scraped** (login-walled): postings enter when you forward their alert
  emails (below) or paste links.

## Alert forwarding (optional; agent-assisted)

- In Gmail, create filters that auto-forward `from:linkedin.com` and `from:indeed.com`
  alert emails to your ingestion inbox (wherever your assistant reads mail — the address
  belongs in the private workspace config, never in synced notes).
- Manual alternative: open the posting yourself and run the `add` command below.

## Adding a posting

    python career.py add --company "Employer" --role "Title" --comp '$160-210K' \
        --lane security --url "https://boards.example.com/employer/req-1" --workspace <WS>

- `add` allocates the next `J-###`, enforces the dedupe key, refuses an excluded employer
  (`--force` overrides) and warns on below-floor comp.

## Dedupe key (the rule the engine enforces)

`normalized-company | normalized-title | ATS-URL`

- Same employer+role+URL = **one job note**: `add` refuses the second one (`dedupe: J-nnn already
  covers ...`); fold the new sighting into that note's body or `sightings` yourself.
- Same employer+role at a *different* URL is added with a warning; check it is not the same req.
- `J-###` ids are never recycled (`career next-id` shows the next one).
- The same LinkedIn posting id on two notes is not checked automatically: search the vault for it.

## Liveness check

Re-open the ATS URL **the day you tailor**. Aggregators cache stale boards; deadlines pass
while listings still look live.

## Cadence

Postings refresh weekly; market reference data quarterly. Status legend lives in the
`status` property of each job note: `matrix → tailored → applied → screen → interview → offer | closed | excluded | hold`.
