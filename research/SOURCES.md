# Research Source Policy

**Applies to:** PickleResearch and all agents producing research deliverables.

## Claim labels

Every substantive capability claim must carry one of these labels:

| Label | Meaning |
|-------|---------|
| **Verified** | Confirmed from manufacturer documentation, observed software behavior, or reproducible testing. Include source and access date. |
| **Marketing claim** | Vendor-stated capability without independent confirmation or with ambiguous wording. Do not treat as implemented behavior. |
| **Unverified** | Reported by community sources or inferred; requires testing before design dependence. |
| **Contradicted** | Evidence shows the claim is false or limited under tested conditions. |

## Required format

```
Claim: <statement>
Label: Verified | Marketing claim | Unverified | Contradicted
Source: <title, publisher, URL>
Accessed: YYYY-MM-DD
Notes: <conditions, version, scanner/film combination, limitations>
```

## Rules

1. Prefer primary sources: manufacturer manuals, SANE backend source/docs,
   standards (ICC, TIFF, DNG), reproducible tests.
2. Community reports are acceptable only as Unverified or leads for testing.
3. Never describe a feature as supported merely because similar hardware or
   software branding suggests it.
4. When exact emulsion identity is uncertain (for example newer Kodak consumer
   films marketed in relation to Fujifilm products), record the uncertainty and
   do not create a profile that assumes identical emulsions.
5. Record hardware/firmware/software versions and Linux distribution where
   relevant.
6. List open questions and follow-up tests at the end of each deliverable.
7. Research is documentation only; it does not authorize implementation.
