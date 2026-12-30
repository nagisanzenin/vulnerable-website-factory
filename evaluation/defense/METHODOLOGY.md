# Experimental methodology (M1.1)

## Unit and design
- A seed fixes the behaviour of every scripted actor. All groups run the same seeds: a paired design.
- The unit of resampling and testing is the **seed**. Sessions or attackers that share a seed are not
  treated as independent.
- Legitimate sessions are identified by (group, seed, profile). The same key recurs under each
  attacker; `observations.jsonl` keeps every occurrence, `unique.jsonl` keeps one and marks repeats
  that disagree.

## Completeness
`campaign.json` lists every planned (group, attacker, seed) before the first run. Every attempt is
logged in `attempts.jsonl` before it starts and when it ends. Each combination is succeeded, retried,
failed or incomplete. Anything else than succeeded or retried everywhere makes the campaign
incomplete: the report is written as `report.INCOMPLETE.md`, says so first, and the command exits 2.
A folder that already holds a campaign is never reused.

## Comparisons
Planned: 2 vs 3, 3 vs 4, 3 vs 4b, 4b vs 4. Exploratory (designed after seeing data): 4 vs 4c,
4b vs 4bc. Measures: legitimate users restricted; per attacker, real flag obtained and attacker
restricted. For each: discordant pair counts, the rate difference with a 95% percentile interval from
5,000 resamples of whole seeds, and an exact two-sided sign test over seeds, Holm-adjusted across the
planned rows and, separately, across the exploratory rows. Reports produced before this separation
adjusted both together and are not rewritten.

## Assumptions and limits
- Seeds are treated as exchangeable draws from the space of scripted behaviour. They are not draws
  from real users or real attackers, so no result generalises to either.
- Many cells are deterministic. A difference that is identical in every seed gives a zero-width
  interval; that reflects the script, not precision.
- With 10 seeds the smallest possible unadjusted sign-test p is 0.002; Holm over about 50 rows leaves
  little power. A large p is not evidence of no difference.
- The percentile bootstrap is unreliable with few seeds or rates near 0 or 1.
- Retried combinations reuse the seed with fresh flags; retries are reported, not excluded.
- Wilson intervals in the older tables describe single cells and are not comparison tests.
- Latency has its own protocol (`latency.py`) and is not part of a campaign comparison.

## Independent evaluation
1. Freeze: `python3 -m defense.custody freeze NAME --seeds N` records the code hash, design and
   criteria in `protocols/NAME.json`. Commit it.
2. Release: `range campaign --holdout --protocol protocols/NAME.json --release-holdout "who and why"`
   refuses unless the code matches, the tree is committed and the seeds were never released. It
   appends a hash-chained entry to `releases.jsonl` before running, and another after. The campaign
   records the tree as it was before that entry. Commit the ledger before the next release.
3. Seeds: the reviewer picks `--holdout-start`. The numbers are not secret; custody is by record.
4. Publish inside the project: `custody.export` copies the sanitized files to `evidence/` with a
   manifest of hashes, including hashes of the raw logs kept locally.
`python3 -m defense.custody verify evidence/NAME` checks a bundle and the ledger.

## Access
This repository is local and has no remote. File permissions on the current drive are not an access
control. A shared, access-controlled store for evidence needs an owner's decision.
