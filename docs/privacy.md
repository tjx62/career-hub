# Privacy

This repo shares a *system*, never a person's data. The design keeps it that way even
against mistakes.

## Layered controls

1. **Two trees, physically separate.** Personal data lives in a private workspace (its own
   local git, no remote). This repo never contains it — not via `.gitignore` hygiene but by
   absence.
2. **Deny-by-default `.gitignore`.** Everything ignored; tracked content is explicitly
   allowlisted; new files are deliberate.
3. **Pre-commit scanner** (`.git/hooks/pre-commit` → `scripts/precommit_scan.py`):
   - a denylist of the owner's identifiers, kept *outside both repos* in the user profile
     (ACL-limited; location overridable via the `CAREER_DENY` env var; never committed);
   - regex layers: email-like strings (with the `example.com` family exempt for fiction),
     phone-shaped strings, absolute user-profile paths (home-dir literals);
   - **fail closed**: if the denylist cannot be read, the commit is denied;
   - `--all` mode scans every tracked and untracked file (used before shared syncs).
4. **Publish gate** (`scripts/prepublish_scan.py`): everything above over the full tree
   **and git history** (`git log -p --all`), plus gitleaks over all commits, an
   author-email check (GitHub noreply only), and a tracked-binaries check. First publish is
   one squashed orphan commit — no historical leak surface.
5. **Example persona only**: "Alex Example", "Example Cloud Co", "Sample State University",
   `example.com` URLs. Sample PII in tests is composed at runtime from fragments so the
   committed source holds nothing scannable.

## If the scanner fires

Reshape the content — never bypass the hook. It fires for real reasons: a path literal in
a comment, sample PII in a test, a name in fixtures. See the pitfalls recorded during
development (compose banned-words and PII-shaped test samples at runtime; scanners must
not contain the patterns they scan for).
