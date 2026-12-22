---
owner: user
---
One application = the same nine steps. The engine does the formatting; you do the judgment.

1. **Open the JD on the employer ATS** (from [[Jobs.base]] or the [[Career Dashboard]]
   queue) and **re-verify liveness** the same day (`python career.py check-live --home <vault> --jid J-xxx --write`
   records it; postings it finds gone show under **Possibly closed** on the dashboard; `--close-gone` auto-closes
   only pre-apply jobs confirmed gone twice (see [[Find Jobs]]), and an applied job is never auto-closed:
   you close it with `outcome`).
2. *(optional)* Write what you learn from the JD in the job's own note (`Jobs/J-xxx …md`,
   below the properties). JD evidence captured by `check-jd` stays in local machine state. The note's
   `jd_flag` is `clean`, `flagged` or `unverified`; if unverified, scan before tailoring
   (`python career.py check-jd "<posting URL>" --jid J-xxx --write --home <vault>`).
3. **Copy the tailoring template** and write the pick list:
   `Resume/tailored/TEMPLATE.md → Resume/tailored/J-xxx.md`. Cherry-pick block ids from
   `Resume/resume-source.md` (the only resume file you maintain): headline, summary, and
   the bullets/skills whose tags match what the JD actually asks for.
4. **Compose**: `python career.py compose J-xxx` — renders markdown, builds `.docx` + `.pdf`
   into `Resume/out/`, and runs the pypdf gate (text layer readable, ≤2 pages). Failing the
   gate fails the build.
5. **Read the PDF.** Not the preview markdown — the PDF itself. You are the last check
   before a recruiter is.
6. **AI-detector flags:** if the posting's JD contains anti-AI instructions or an
   AI-detection canary, **hand-write that entire application** — do not use the engine
   output at all for the prose. (Example seen in the wild: a "staff product security
   engineer" JD whose fine print demanded a fully human-written application. When in
   doubt, hand-write.)
7. **Submit on the employer ATS** (canonical URL only, never an aggregator link).
8. **Record it**: `python career.py status J-xxx applied` — with the date.
9. **Sync the hub**: `python career.py sync-vault --write` re-renders the Dashboard queue and
   the employer's managed application-record block from the job notes (`Jobs/`). The live
   table is `Jobs/Jobs.base` (Obsidian Bases, core plugin). Dry-run first: omit `--write`.

Interview stages: `career status J-xxx screen|interview|offer|closed` as things develop; record how a job
ended with `career outcome J-xxx not-selected|ghosted|withdrew|accepted|declined`.
Every change edits that one job note; run `sync-vault` to refresh the generated notes.
