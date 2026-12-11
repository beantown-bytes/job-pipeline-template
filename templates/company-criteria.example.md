# Company pool criteria

> EXAMPLE ONLY: a fictional person's rules, for the shape of `user/company-criteria.md`. The agent uses this
> file to find companies for `user/companies.yaml`. Edit it freely.

## Include companies that
- Sell **software to businesses** (B2B SaaS) and have a **product marketing** team, or are big enough to need one
- Hire in the **Austin area** (hybrid or onsite) or are **remote-friendly in the US**
- Publish jobs on **Greenhouse, Lever or Ashby** (the boards this pipeline can read)

## Signals to favor
- Recent funding, growth, or several open marketing roles
- A product with more than one buyer persona or a platform with several products (more launches, more positioning work)
- Favored domains: `profile.favored_domains` in criteria.yaml

## Exclude
- Excluded employers: `profile.excluded_employers` in criteria.yaml
- Staffing agencies and recruiters posing as employers
- Marketing agencies (client service, not product marketing)
- Companies with recent mass layoffs and no visible marketing hiring

## Pool rules
- Every slug verified against the live endpoint before it's added (`python src/fetch_ats.py verify <ats> --name <company>`)
- Add 3-5 new companies per daily run; target 40-60 to start
- Remove a company after 60 days with no matching roles
