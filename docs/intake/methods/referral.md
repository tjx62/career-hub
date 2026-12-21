# Method: Referral

- **Maturity:** in use
- **Maintainer:** career-hub maintainers
- **Code:** none (manual)

## What it finds

Roles someone sends you: a friend at the company, a former colleague, a recruiter you trust.

## What you need

Nothing beyond the CLI.

## Setup

None.

## Each run

The same steps as [manual paste](manual-paste.md), with `--source referral`:

`python career.py add --company 'Example Co' --role 'Platform Engineer' --comp '$160-190K' --lane platform --url "<employer URL>" --source referral`

If the referral came with its own link (an internal referral portal, a shared posting), pass it as
`--seen-at`. The employer's public job page is still the `--url`.

`python career.py report` then shows how referrals do against everything else.

## State it keeps

None. The note's `source: referral` is the record.

## Failure modes

- A referral link that only works for the referrer (an internal portal): find the public posting
  for `--url`. If there isn't one, keep the role in your own notes until it's posted.

## Privacy notes

**Never** record who referred you in the vault: not in `--notes`, the note body, or a Company note.
The vault is pushed to a git remote, and names aren't redacted. Keep that in your own private
notes, outside the vault.
