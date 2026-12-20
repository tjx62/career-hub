# Pick list template — copy to Resume/tailored/J-xxx.md and fill in

output: Alex_Example_Role_J-xxx_Employer
headline: h-cloud
summary: sum-cloud
experience:
  ecc: ecc--rem-c, ecc--pentest, ecc--enclave
  ssu: ssu--fpcut, ssu--k8s
skills: skills--awssec, skills--cloud, skills--cicd, skills--code
certs: certs--sap, certs--dop

## Notes
- Cherry-pick block ids from resume-source.md; order inside each list = render order.
- Omit a section entirely to drop it (e.g. no `education:` key if the source has none).
- Headline/summary blocks are lane variants; write a per-job `@block h-jxxx` in the source
  for a JD-tuned headline and reference it here.
