---
owner: user
---
# Apply Workflow

One application = the same nine steps. The engine does the formatting; you do the judgment.

1. **Open the JD on the employer ATS** (from [[Job Pipeline]] or the [[Career Dashboard]]
   queue) and **re-verify liveness** the same day.
2. *(optional)* Save the JD text to the workspace: `jobs/jd/J-xxx.md` — only if
   `save_jd = true` in `career.toml` (private, never mirrored or committed).
3. **Copy the tailoring template** and write the pick list:
   `resume/tailored/TEMPLATE.md → resume/tailored/J-xxx.md`. Cherry-pick block ids from
   `resume/resume-source.md` (the only resume file you maintain): headline, summary, and
   the bullets/skills whose tags match what the JD actually asks for.
4. **Compose**: `python career.py compose J-xxx` — renders markdown, builds `.docx` + `.pdf`
   into `resume/out/`, and runs the pypdf gate (text layer readable, ≤2 pages). Failing the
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
9. **Sync the hub**: runs automatically after `add`/`status` when `vault_dir` is set —
   the Dashboard queue, Pipeline and the employer's managed application-record block all
   update from the tracker. Dry-run first if you want to see it: `python career.py sync-vault`.

Interview stages: `career status J-xxx screen|interview|offer|closed` as things develop.
Every status change is one command; the vault mirror follows.
