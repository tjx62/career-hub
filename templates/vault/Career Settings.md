---
last-edited: <date>
---
# Career Settings — pipeline preference layer

This file is **authoritative** over every automated step (job-alert ingest, dashboards,
tailoring order). Edit the YAML block below in Obsidian — your assistant reads it each run;
no tool ever writes it. Keep entries plain (company display names as used in the tracker).

> How it takes effect:
> - `dream_companies` — priority boost: postings sort to the top of the Dashboard/Pipeline ordering.
> - `never_work_for` — hard exclude: postings never appear in digests; existing rows move to
>   excluded with reason `user-setting`. (Source feeds can't be filtered at the source, so
>   exclusion happens at ingest.)
> - `tier_overrides` — per-company fine-tuning: `dream`, `boost`, `normal`, `hold`, `avoid`.
>   `hold`/`avoid` = deprioritized or hidden.
>
> Anything not listed behaves `normal`. Delete a line to revert to default.

```yaml
dream_companies: []
never_work_for: []
tier_overrides: {}
```

## Notes

- If a company appears under both lists, `never_work_for` wins.
- The `About`/`Why me` sections in `Companies/<name>.md` are free-text context — this file
  is the machine-read layer.
