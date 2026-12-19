# Privacy

This repo shares a *system*, never a person's data. The design keeps it that way even
against mistakes.

## Layered controls

1. **Two repos, physically separate.** Personal data lives in your vault, a *separate*
   private git repo (its own `.git`, a private remote). This public repo never contains
   it — not via `.gitignore` hygiene but by absence. Never add the vault's remote to a
   clone of this repo, or the reverse.
2. **Allowlist inside the vault, too.** The vault's `.gitignore`
   (`templates/vault/.gitignore`) ignores everything except named note types, and always
   denies the comp floor (`career.toml`), `Offers/`, `Private/`, agent/ingest state
   (`*-state.json`, `jd-evidence/`), build output, migration manifests and editor state.
   `career backup` fails closed unless the vault's `.gitignore` passes a probe of that
   policy, aborts if a forbidden file is tracked or in history, and never force-pushes.
3. **Sensitive data stays out of the vault.** Comp floor, exclude keywords, offer details
   and negotiation notes live outside it (state dir / a local-only folder). The redaction
   backstop strips emails, phone numbers and absolute local paths from every *generated*
   note. Text you type yourself (a job note's body, `add --notes`, your resume source,
   which holds contact details) is stored as written, and goes to the private remote:
   do not put secrets in notes.
4. **Deny-by-default `.gitignore` in this repo.** Everything ignored; tracked content is
   explicitly allowlisted; new files are deliberate.
5. **Pre-commit scanner for THIS public repo** (`.git/hooks/pre-commit` → `scripts/precommit_scan.py`):
   - a denylist of the owner's identifiers, kept *outside both repos* in the user profile
     (ACL-limited; location overridable via the `CAREER_DENY` env var; never committed);
   - regex layers: email-like strings (with the `example.com` family exempt for fiction),
     phone-shaped strings, absolute user-profile paths (home-dir literals);
   - **fail closed**: if the denylist cannot be read, the commit is denied;
   - `--all` mode scans every tracked and untracked file (used before shared syncs).
   - **Install it** with `python scripts/install_hooks.py` (idempotent; safe to re-run). The
     hook tries `python3`, then `python`, then `py -3`, and runs the scan relative to the
     repo root, so it works on Windows, macOS, Linux and WSL with no absolute paths.
   - **Denylist location**: `CAREER_DENY` if set; else `AppData/Local/career-hub/denylist.txt`
     in your home directory; under WSL, the same path inside your Windows profile (found at
     run time under `/mnt/c`, user name not hard-coded). One term per line. No denylist, no commit.
   - CI cannot run this scan (the denylist is private); run it locally via the hook.
6. **Publish gate** (`scripts/prepublish_scan.py`): everything above over the full tree
   **and git history** (`git log -p --all`), plus gitleaks over all commits, an
   author-email check (GitHub noreply only), and a tracked-binaries check. First publish is
   one squashed orphan commit — no historical leak surface.
7. **Example persona only**: "Alex Example", "Example Cloud Co", "Sample State University",
   `example.com` URLs. Sample PII in tests is composed at runtime from fragments so the
   committed source holds nothing scannable.

## What the private remote holds

Your job notes, company notes, resume source and preferences sit in a private GitHub repo
(a cloud copy you accept in exchange for history, backup and phone sync). Use a private
repo, enable two-factor auth, and use a fine-scoped HTTPS token for the phone (the
Obsidian Git plugin does not support SSH on mobile).
Posting text is untrusted input and is screened by the firewall before it reaches a note
(see architecture).

## If the scanner fires

Reshape the content — never bypass the hook. It fires for real reasons: a path literal in
a comment, sample PII in a test, a name in fixtures. See the pitfalls recorded during
development (compose banned-words and PII-shaped test samples at runtime; scanners must
not contain the patterns they scan for).
