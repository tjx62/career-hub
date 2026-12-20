# Resume source — Alex Example (fictional example persona)

**This is the only resume file you hand-edit.** Every bullet, line, and variant lives here
once as a tagged block. The composer cherry-picks blocks per job and formats the .docx/.pdf.

## How to use

Keep it up to date (edit blocks here, then rebuild your lanes):

    python career.py compose cloud        -> Resume/out/Alex_Example_Cloud_Security.docx/.pdf
    python career.py compose platform     -> Resume/out/Alex_Example_Platform_Security.docx/.pdf

Tailor for a job:

    1. Copy Resume/tailored/TEMPLATE.md -> Resume/tailored/J-xxx.md
    2. List the block ids you want per section (cherry-pick)
    3. python career.py compose J-xxx   -> Resume/out/<output: name from the pick list>.docx/.pdf (+ .md preview)

## File format

- `@section <name>` — groups content; `## Heading` lines are emitted by the composer.
- `@role <name>` — human grouping for an employer; needs `<role>--hdr` + `<role>--date` blocks.
- `@block <id> tags:a,b` — one rendered line; tags mark lane + theme so picks are easy to assemble.
- Variant ids end `-c` (cloud) / `-p` (platform) where the two lanes word a line differently.
- The composer ignores the preamble, blank lines, and `>` blockquote notes.

---

@section identity

@block name
# Alex Example

@block contact
Remote, US · alex@example.com · 555-0100 (fictional number) · linkedin.example.com/alex-example

@section headline

@block h-cloud tags:cloud
**Cloud Security Engineer | AWS Security · IAM · Terraform · Kubernetes**

@block h-platform tags:platform,devsecops
**Platform Security Engineer | AWS · Kubernetes · Terraform · CI/CD Security**

@section summary

@block sum-cloud tags:cloud
Cloud security engineer with 7+ years across security engineering, vulnerability management, and offensive security. Operates AWS security end to end — GuardDuty, Security Hub, Inspector, CloudTrail, Config, KMS — with least-privilege IAM as a core discipline. Built a security enclave aligned to NIST 800-171/800-53 and owns an enterprise secret-scanning program across 40k+ repositories that cut false positives ~60%.

@block sum-platform tags:platform,devsecops
Platform security engineer with 7+ years across infrastructure, security engineering, and automation. Builds and operates AWS platforms end to end: stood up Kubernetes clusters with autoscaling, migrated workloads from standalone Docker into ECS/EKS, and authored reusable Terraform modules for repeatable outcomes. Runs delivery pipelines with security built in and keeps AWS security operations (GuardDuty, Security Hub, CloudTrail) running.

@section experience

@role ecc

@block ecc--hdr
### Example Cloud Co — Principal Security Consultant

@block ecc--date
**March 2024 – Present** · *joined as Senior Security Consultant; promoted to Principal, 2026*

@block ecc--rem-c tags:cloud
- Lead cloud-security remediation across client AWS estates: triaged findings, implemented secure-by-default practices, drove remediation to closure

@block ecc--rem-p tags:platform,devsecops
- Lead cloud-infrastructure remediation across client AWS estates: drove findings to closure while implementing secure-by-default platform practices

@block ecc--pentest tags:cloud,platform,compliance,pentest
- Executed penetration tests and vulnerability assessments as evidence for clients' SOC 2 attestations

@block ecc--enclave tags:cloud,platform,compliance
- Engineered an AWS security enclave aligned to NIST SP 800-171 / 800-53 controls for a regulated client

@block ecc--tf tags:platform,devops
- Authored reusable Terraform modules that standardized repeatable infrastructure outcomes across engagements

@role ssu

@block ssu--hdr
### Sample State University — Security Engineer

@block ssu--date
**June 2021 – March 2024**

@block ssu--fpcut tags:cloud,platform,iam
- Owned enterprise secret-scanning across 40k+ repositories; cut the false-positive rate ~60% through automation and triage refinements

@block ssu--k8s tags:platform,k8s,devops
- Stood up a new Kubernetes cluster with autoscaling to support containerized internal systems

@block ssu--ecs tags:platform,devops
- Migrated workloads from standalone Docker containers to AWS ECS and EKS

@role erw

@block erw--hdr
### Example Rocket Works — Cybersecurity Analyst

@block erw--date
**August 2018 – June 2021**

@block erw--vuln tags:cloud,platform,vulnmgt
- Owned and matured the vulnerability-management program from a single scanner to hundreds of agents across a hybrid workforce

@block erw--pentest tags:cloud,platform,pentest
- Delivered external and internal penetration tests across the organization

@section skills

@block skills--awssec tags:cloud,platform
**AWS Security:** GuardDuty, Security Hub, Inspector, CloudTrail, Config, KMS · IAM Access Analyzer (best-practice level)

@block skills--cloud tags:cloud,platform
**Cloud/Platform:** AWS (ECS, EKS, EC2, IAM), Kubernetes, Docker, Terraform (reusable module authorship), Linux

@block skills--code tags:cloud,platform
**Code/Tooling:** Python (triage automation), Bash, PowerShell

@block skills--cicd tags:cloud,platform,devops
**CI/CD:** GitHub Actions (incl. self-hosted runners), GitLab CI · Terraform lint/validate gates

@section certifications

@block certs--sap
- AWS Certified Solutions Architect – Professional, 2025

@block certs--dop
- AWS Certified DevOps Engineer – Professional, 2026

@block certs--early tags:optional
- Earlier career: GIAC GPEN
