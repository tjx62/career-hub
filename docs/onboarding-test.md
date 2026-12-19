> **Historical.** Recorded against the retired workspace layout. The current flow is in
> [onboarding.md](onboarding.md); commands there were re-run against `examples/vault`.

# Onboarding rehearsal transcript — CLEAN RUN (final); 2026-12-07 00:00 -0500

Repo: https://github.com/tjx62/career-hub (private, publish branch). Fresh venv + pinned deps.
Workspace-arg mapping: %USERPROFILE%/career-workspace -> <home>/AppData/Local/hermes/cache/scratch/onb-ws2 (scratch; identical command text). No job applications submitted — fictional fixture data only.

$ python career.py init "%USERPROFILE%/career-workspace"
scaffolded workspace at <home>\AppData\Local\hermes\cache\scratch\onb-ws2 (from the example persona (fictional); vault_dir is commented out - set it to enable vault sync)

$ python career.py compose cloud --workspace "<ws>"
composed Alex_Example_Cloud_Security: 31 lines, md -> <home>\AppData\Local\hermes\cache\scratch\onb-ws2\out\Alex_Example_Cloud_Security.md
built Alex_Example_Cloud_Security.docx + Alex_Example_Cloud_Security.pdf
pypdf round-trip: pages=1, text-layer=OK

$ python career.py add --company "Meridian Logistics" --role "Senior Cloud Security Engineer" --comp "$170-195K" --lane security --url "https://gh.example.com/meridian/sec-31" --workspace "<ws>"
added J-025 - Meridian Logistics / Senior Cloud Security Engineer
sync skipped (no vault_dir set)

$ python career.py status J-025 tailored --workspace "<ws>"
J-025: matrix -> tailored

$ python career.py check --workspace "<ws>"
workspace: <home>\AppData\Local\hermes\cache\scratch\onb-ws2
config: ok
tracker: <home>\AppData\Local\hermes\cache\scratch\onb-ws2\jobs\tracker.md
rows: 10 (applied=1, excluded=1, matrix=6, tailored=2)
findings: 0 error(s), 4 warning(s)
  [WARNING] W-SECTION: table block interrupted by prose/heading at line 21: '*(Rows live in ONE contiguous table: a blank line '
  [WARNING] W-DUPURL: url shared by J-002, J-006: https://boards.example.com/ecc/staff-777
  [WARNING] W-SAMEROLE: company/title pair shared by J-002, J-005, J-006 with different reqs: example cloud co | staff security engineer
  [WARNING] W-LINKEDIN: LinkedIn id 4458902275 cited by J-022, J-024
vault: (not configured - set vault_dir in career.toml for hub sync)
