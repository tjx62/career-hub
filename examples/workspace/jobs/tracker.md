# Application Tracker — example workspace (fictional data; tests fixture)

Legend: `matrix` -> `tailored` -> `applied` -> `screen` -> `interview` -> `offer` / `closed` / `excluded` / `hold`.
Sourcing & dedupe policy: dedupe key = normalized company | normalized title | canonical ATS URL; same LinkedIn posting on two boards is merged into one row.

## Included — live postings

| ID | Company | Role | Comp | Lane variant | Status | Next action | Applied date | Notes |
|---|---|---|---|---|---|---|---|---|
| J-001 | Example Cloud Co | Senior Cloud Security Engineer | $150–190K | security | matrix | read the JD; ATS: https://boards.example.com/acme/sre-123 | — | Live-verified Dec 1 |
| J-002 | Example Cloud Co | Staff Security Engineer | $205–231K | platform | tailored | apply by Dec 10; ATS: https://boards.example.com/ecc/staff-777 | — | Dream company |
| J-005 | Example Cloud Co | Staff Security Engineer | $205–231K | platform | matrix | duplicate-target check; ATS: https://boards.example.com/ecc/staff-999 | — | Same company/title, different req |
| J-003 | Acme Rocket Works | Principal Infrastructure Security Engineer | $220–240K | security | applied | recruiter screen scheduled; ATS: https://gh.example.com/rocket/eng-42 | Dec 2 | — |
| J-022 | Sample State University | Security Engineer, Product Infrastructure | $207–283K | security | matrix | liveness recheck (LinkedIn id 4458902275); ATS: https://gh.example.com/ssu/prod-11 | — | page prints deadline 11/30/2026 |
| J-024 | Sample State University | Security Engineer, Production Infra | $207–283K | security | matrix | consolidate with J-022 (LinkedIn saved 4458902275); ATS: https://gh.example.com/ssu/prod-12 | — | same posting mirrored on two boards |
| J-006 | Example Cloud Co | Staff Security Engineer | $205–231K | platform | pending | same req mirrored; ATS: https://boards.example.com/ecc/staff-777 | — | dup URL + bad status test |

| J-007 | Broken Table Co | Security Engineer | TBD | security | matrix | verify comp floor; ATS: https://gh.example.com/broken/sec-1 | — | row stranded after a blank line |

## Excluded

| ID | Company | Role | Comp | Lane variant | Status | Next action | Applied date | Notes |
|---|---|---|---|---|---|---|---|---|
| J-004 | Consulting R Us | Senior Security Consultant | $99K | security | excluded | none | — | MSP/MSSP consulting; excluded by rule |
