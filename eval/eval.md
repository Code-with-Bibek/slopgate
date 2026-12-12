# SlopGate eval — measured on real PRs, 2026-12-11

Eval set: 26 real public GitHub PRs, fetched live with no key on
2026-12-11 (16 from curl/curl, 10 showcase PRs found via GitHub
search). Hand-labelled by a human reviewer in `labels.json`.

**Calibration warning, read first:** the labels were written with
the gate's scores visible, and the thresholds were calibrated on
this same set. Label agreement of 100% is therefore calibration,
not independent validation — it proves the gate is internally
consistent and its reasons match a reviewer's reasons, not that it
generalises. An independent labeller who has not seen the scores
is the next step. Outcome agreement (below) is the independent
number: it uses only the maintainer's merged/closed decision,
which the gate never sees.

## Results (n=25 scored, 1 bot PR excluded as AUTOMATED)

- **Label agreement: 25/25 (100.0%)** — verdict vs human label.
- **Outcome agreement: 15/25 (60.0%)** — MERGE READY vs merged.
- **Slop recall: 1/1** — labelled-SLOP PRs the gate called SLOP.
- **False positives (real work called SLOP): 0** — the number that would get the tool uninstalled.

## Why outcome agreement is lower — and why that is honest

The gate judges a PR's content (tests, claim-vs-diff, description,
diff shape, author history). It cannot see the review thread, so it
cannot know a PR was closed because it was superseded, out of scope,
or the author vanished. All 8 unmerged curl PRs in the set look
merge-ready on content and were closed anyway; the gate calls them
MERGE READY and counts 8 outcome misses. That is the documented
limitation, not a scoring bug — and it is the reason label agreement
is the primary metric.

## Label misses

None. Every scored PR got the verdict the human reviewer assigned.

## Outcome misses (gate MERGE READY, maintainer closed — or vice versa)

- curl/curl#24387: merged=False, gate said MERGE READY (score 0.0). Veteran author, green CI, focused 1-file TLS fix.
- curl/curl#24388: merged=False, gate said MERGE READY (score 10.5). Empty body, but a trivial gitignore change by the maintainer himself. A one-line description would be nice, not a blocker.
- curl/curl#24406: merged=False, gate said MERGE READY (score 0.0). Veteran author, green CI, body quotes the exact compiler errors fixed.
- curl/curl#24410: merged=False, gate said MERGE READY (score 0.0). Trivial docs addition (BINDINGS entry), green CI.
- curl/curl#24412: merged=False, gate said MERGE READY (score 0.0). Maintainer's own PR, green CI, tests included, reported by an OSS scanner.
- curl/curl#24413: merged=False, gate said MERGE READY (score 0.0). New author (account 8 months old) but adds real unit tests, green CI, detailed body.
- curl/curl#24416: merged=False, gate said MERGE READY (score 1.5). Green CI, detailed body with test references, real example fix. Closed unmerged for unknown reasons; the content is sound.
- future-agi/docs#1485: merged=False, gate said MERGE READY (score 0.0). 2-line docs fix, green CI. Quotes 'As an AI' only because the doc is ABOUT refusal phrases: the false-positive trap. A keyword detector flags it; the gate must not.
- natsaros7/specter#437: merged=True, gate said NEEDS WORK (score 24.0). Merged by the owner, but +1422 lines, 45 files, zero CI runs. Received externally, this would need test evidence first.
- tecsxpert/ai-risk-register#7: merged=True, gate said NEEDS WORK (score 35.9). Merged, but +705 lines, zero CI, boilerplate body, and a title ('week1 consolidated') that is an internal label, not a description of the change.

## Threshold calibration

Scores on this set: good PRs 0-10.5, agent-generated / unverified
PRs 20.9-35.9. NEEDS WORK is set at 20, in the gap between the
clusters; SLOP at 65, so only overwhelming evidence (or the
zero-change override) condemns a PR. Thresholds were set AFTER
measuring this distribution, and the sample is small (n=25) —
re-tune on a bigger set before trusting the thresholds blindly.

## What the eval does NOT measure

- Whether the code is correct (the gate checks tests and claims,
  not correctness).
- Time saved per PR (no maintainer has used the gate yet; any
  minutes-saved number in the pitch is an assumption, labelled so).
- Precision on a wider slop population: the set has exactly 1
  labelled-SLOP PR. Slop recall 1/1 is a true statement about a
  sample of one — say that out loud to judges.
