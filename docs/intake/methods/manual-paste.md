# Method: Manual paste

- **Maturity:** in use
- **Maintainer:** career-hub maintainers
- **Code:** none (manual)

## What it finds

Anything you spot yourself: a careers page, a LinkedIn posting you opened, a link in a newsletter.
It's also the fallback for every other method.

## What you need

A vault and the CLI. Nothing else.

## Setup

None beyond [../../onboarding.md](../../onboarding.md).

## Each run

1. Check the posting against your own rules (excluded employers, lanes, pay floor). If it fails,
   stop there.
2. Find the employer's own job-application page. A LinkedIn or aggregator link is where you saw
   it, not the URL to record.
3. `python career.py next-id` shows the id the job will get (say `J-025`).
4. `python career.py check-jd "<employer URL>" --jid J-025 --write` (for a saved page, keep the URL and
   add `--file posting.html`).
5. `python career.py add --company 'Example Co' --role 'Cloud Security Engineer' --comp '$170-195K' --lane cloud --url "<employer URL>" --seen-at "<where you saw it>"`
   (`--source manual` is the default).
6. If it prints `folded into J-nnn`, you already had the job; the new link is now on that note.

## State it keeps

None. The job note is the record.

## Failure modes

- Skipping step 4 leaves `jd_flag: unverified`. Run `check-jd` before tailoring.

## Privacy notes

Keep people's names and contact details out of `--notes`. Vault-bound text is redacted for emails,
phone numbers and local paths, not for names.
