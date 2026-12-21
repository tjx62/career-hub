# Method: <name>

<!-- Copy to docs/intake/methods/<short-name>.md. Fictional examples only (example.com, Example Co). -->

- **Maturity:** proposed | experimental | in use
- **Maintainer:** <your GitHub handle, or "unmaintained">
- **Code:** <link to your repo, or "none (manual)">

## What it finds

Which postings this method surfaces, from where, and what it misses.

## What you need

Accounts, tools, an agent, a schedule. Note anything that costs money or needs a login.

## Setup

Steps for a new user. Where config lives: secrets and addresses go in the **state dir**, never in
the vault.

## Each run

The loop, step by step. It must end in the [intake contract](README.md#the-intake-contract-every-method-ends-here):
policy gate → canonical employer URL → `check-jd --write` → `add` → ingest log.

## State it keeps

Files it owns in the state dir, and their shape. Say how it avoids reprocessing the same item.

## Failure modes

What goes wrong (stale listings, login walls, rate limits, duplicates, injection in posting
text) and how the method handles each.

## Privacy notes

What personal data it touches (an inbox, an account) and how it keeps that out of the vault and
out of git.
