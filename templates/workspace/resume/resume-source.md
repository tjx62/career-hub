# Resume source — <Your Name> (starter skeleton)

**This is the only resume file you hand-edit.** Every bullet lives here once as a tagged
block; the composer cherry-picks blocks per job. Fill this in from your completed
`Resume/intake.md` (`resume/` in an old-style workspace), then build your first lane pick list.

## How to use

    python career.py compose cloud        -> Resume/out/<stem> (`out/` in an old-style workspace).docx/.pdf

## File format

- `@section <name>` groups content; the composer adds `## Heading` lines.
- `@role <name>` groups an employer; needs `<role>--hdr` + `<role>--date` blocks.
- `@block <id> tags:...` one rendered line. Tags mark lane + theme.
- Variant ids end `-c` / `-p` (or any suffix you like) where lanes word a line differently.
- `>` blockquote lines are notes — they never render.

---

@section identity

@block name
# <Your Name>

@block contact
<City, ST> · <email> · <phone> · <linkedin url>

@section headline

@block h-cloud tags:cloud
**<One-line positioning title>**

@section summary

@block sum-cloud tags:cloud
<Three-sentence summary: seniority + specialty + one metric + certifications.>

@section experience

@block <employer>--hdr
### <Employer> — <Title>

@block <employer>--date
**<Start> – <End>**

@block <employer>--win-1 tags:cloud
- <Ownership bullet with a metric>

@section skills

@block skills--cloud tags:cloud
**Cloud/Platform:** <tools>

@section certifications

@block certs--main
- <Certification, year>
