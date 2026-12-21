# AGENTS.md

## Setup
- `python -m venv .venv`, then install with `.venv/bin/python -m pip install -r requirements.txt`
  (`.venv/Scripts/python` on Windows).
- Tests: `python -m unittest discover -s tests`. Set `UPDATE_GOLDENS=1` only for intended golden changes.
- Links: `python scripts/check_links.py`.

## Commits
- Install the pre-commit hook once per checkout: `python scripts/install_hooks.py`.
- Every commit must pass the personal-data scan (`scripts/precommit_scan.py`). Do not use `--no-verify`;
  reshape the content instead. The hook needs the private denylist (see `docs/privacy.md`);
  no denylist means the commit is blocked.
- `.gitignore` is deny-by-default: allowlist new top-level paths deliberately.
- Never commit absolute local paths, emails (except example.com) or phone numbers.
- `scripts/prepublish_scan.py` needs `gitleaks` on PATH. If the denylist lives outside the default
  profile dir, set `CAREER_DENY=<denylist path>` for the pre-commit hook.
