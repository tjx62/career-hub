---
last-edited: YYYY-MM-DD
---
# Career Settings — pipeline preference layer

This file is **authoritative** over every automated step (job-alert ingest, dashboards,
tailoring order). Edit the YAML block below in Obsidian — your assistant reads it each run;
no tool ever writes it. Keep entries plain (company display names as used in the job notes).

> How it takes effect:
> - `dream_companies` — priority boost: postings sort to the top of the Dashboard queue.
> - `never_work_for` — hard exclude: `career add` refuses the employer (unless `--force`) and its
>   jobs are listed under Excluded on the Dashboard, never in the queue. Existing job notes are
>   not edited; set their status yourself. (Source feeds can't be filtered at the source, so
>   exclusion happens at ingest.) Matching ignores case, accents and punctuation; a trailing
>   `# comment` after a name is fine. A missing or malformed file stops the engine, it never
>   means "no exclusions".
> - `tier_overrides` — per-company fine-tuning: `dream`, `boost`, `normal`, `hold`, `avoid`.
>   `hold`/`avoid` = deprioritized or hidden.
> - `queue_sort` — optional. How the Dashboard queue ranks jobs *within a tier* by pay:
>   `max` = top of the posted range (the default), `mid` = middle of the range, `min` = bottom
>   (the guaranteed floor). A wide band like "$100-500K" tops the list under `max` but not under
>   `mid` or `min`. A single figure is its own top, middle and bottom; jobs with no posted pay
>   come last in their tier. Anything else is an error, never a silent default.
> - `queue_size` — optional. How many jobs the Dashboard queue shows: a whole number from 1 to
>   100 (default 15).
>
> Anything not listed behaves `normal`. Delete a line to revert to default.

```yaml
dream_companies: []
never_work_for: []
tier_overrides: {}
queue_sort: max      # max = top of posted range, mid = middle of the range, min = bottom (the guaranteed floor)
queue_size: 15       # how many jobs the Dashboard queue shows (1-100)
```

## Notes

- If a company appears under both lists, `never_work_for` wins.
- The `About`/`Why me` sections in `Companies/<name>.md` are free-text context — this file
  is the machine-read layer.
