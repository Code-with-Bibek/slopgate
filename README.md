# SlopGate: AI slop PR triage for maintainers

A transparent gate that scores GitHub pull requests for AI generated slop
before a maintainer spends time on them. Every signal and weight is
public, and what the gate cannot check is listed instead of guessed.

## What it does

1. **Scores 5 signals, all public, no LLM:** test evidence from real CI
   check runs on the head commit (30), claim vs diff — does the change do
   what the title/body says (25), description quality (15), diff shape
   (15), author history (15, weakest signal, capped by design). The weights
   sum to 100 and are shown in the UI.
2. **Verdicts:** MERGE READY / NEEDS WORK / SLOP, plus AUTOMATED for bot
   PRs, which are triaged in a separate lane and never called slop.
3. **No single signal can condemn a PR.** A new contributor can write a
   great PR. "No test evidence" is reported as unverified, never as failed.
4. **Everything the gate cannot see is listed under "not checked"** instead
   of being guessed: linked-issue validity, review-thread reasons for a
   close, whether the code is actually correct.
5. **Triage any public PR live:** `GET /api/triage?repo=owner/name&number=N`
   fetches it from the GitHub API with no key. `POST /api/refresh` pulls
   the 5 newest open curl/curl PRs.

No agents, no LLM. The pipeline is deterministic Python. There is
nothing to hallucinate: every number comes from the PR itself or
public GitHub data.

## Run it

```bash
git clone https://github.com/Code-with-Bibek/slopgate.git
cd slopgate
python3 server.py        # Python 3.10+ standard library; curl for live
# fetches when available (urllib fallback). No packages to install.
# open http://localhost:8001
```

The bundled queue of 26 real PRs works offline. Live triage of any
public PR needs network access to the GitHub API (no key; the
unauthenticated rate limit applies, see "Data honesty").

Endpoints: `/api/state`, `/api/eval`, `/api/triage?repo=owner/name&number=N`,
`POST /api/refresh`.

## Tests

```bash
python3 -m unittest discover -s tests -v
# 42 tests: test evidence, claim-vs-diff, description, diff shape,
# author history, verdicts. All pass (2026-12-11).
```

## Eval (measured, honest)

Measured 2026-12-11 on 26 real public PRs fetched live with no key
(16 from curl/curl, 10 showcase PRs found via GitHub search), hand-labelled
by a human reviewer. See `eval/eval.md` and `eval/results.json`.

- Label agreement: **25/25 (100%)** — verdict vs human label.
- Outcome agreement: **15/25 (60%)** — MERGE READY vs merged. The gate
  judges a PR's content; it cannot see the review thread, so it cannot
  know a PR was closed because it was superseded, out of scope, or the
  author vanished. All 8 unmerged curl PRs in the set look merge-ready on
  content and were closed anyway.
- Slop recall: **1/1**. False positives (real work called SLOP): **0** —
  the number that would get the tool uninstalled.
- **Calibration warning:** the labels were written with the gate's scores
  visible, and the thresholds were calibrated on this same set, so 100%
  label agreement is calibration, not independent validation. Outcome
  agreement is the independent number. An independent labeller who has
  not seen the scores is the next step. Thresholds (NEEDS WORK at 20,
  SLOP at 65) were set after measuring the distribution — good PRs scored
  0–10.5, agent-generated/unverified PRs 20.9–35.9 — and the sample is
  small (n=25), so re-tune on a bigger set before trusting them blindly.

Endpoints (full list): `/api/state` (bundled queue), `/api/sample` (back
to the bundled queue after a live refresh), `POST /api/refresh` (triage
the 5 newest OPEN curl/curl PRs live), `/api/triage?repo=owner/name&number=N`
(triage one live public PR), `/api/eval` (measured eval numbers).

## Data honesty — read this before demoing

- **All 26 bundled PRs are real public GitHub data**, fetched live on
  2026-12-11 with no key: 16 from curl/curl (8 merged, 8 closed
  unmerged) and 10 showcase PRs found via GitHub search. Fetch dates,
  repos, numbers, and authors are in `data/*.json`; labels and reasons
  are in `eval/labels.json`. Nothing is invented.
- **The demo queue is a labelled sample, not a live queue.** The UI says
  so: origin `sample`, fetched 2026-12-11. The live paths (`Refresh` and
  `Triage a live PR`) fetch fresh data and are labelled `live`.
- **Check runs are capped at 100 per PR** (GitHub API page size). curl
  PR #23725 has 234 changed files but only 100 were fetched; the data
  flags this (`files_truncated`). Additions/deletions for the 8 unmerged
  curl PRs were derived by summing the fetched files (all have 5 or
  fewer files, so the sums are exact) — flagged `_derived_counts`.
- **One fetched PR body contains an instruction-override attempt** (a
  prompt-injection string inside a real PR description). It is treated
  as data, never followed — which is exactly the design rule: PR
  descriptions are untrusted input, quoted as data, never instructions.
- **GitHub rate limit is 60 core calls/hour without a key.** A live
  refresh uses ~21 calls; one live triage uses 4. The server checks the
  limit before refreshing and falls back to the bundled sample.
- **Sandbox network note (2026-12-11):** Python's urllib hangs on reads
  through this sandbox's egress proxy while curl works, and the proxy
  credentials rotate across service restarts. The server therefore
  fetches through curl when available (urllib fallback). On a normal
  network either path works. Live fetching was verified end to end on
  2026-12-11: open curl PR #24415 triaged live in ~3 s (MERGE READY,
  0.0), Portofolio-web #389 re-triaged live (SLOP), refresh fetched 5
  live open PRs.

## Files

| File | What it is |
|---|---|
| `slopgate.py` | Core pipeline: 5 signals + verdict, all deterministic |
| `server.py` | Stdlib HTTP server + API + live fetch (curl) + fallback |
| `static/index.html` | Maintainer queue UI (filters, evidence drawer, live triage) |
| `fetch_prs.py` | Fetcher: eval set, merged set, slop showcase (GitHub API, no key) |
| `tests/test_slopgate.py` | 42 unit + anchor tests |
| `eval/labels.json` | Hand labels + reasons (with calibration warning) |
| `eval/run_eval.py` | Runs the eval, writes results.json + eval.md |
| `eval/results.json`, `eval/eval.md` | Measured eval numbers |
| `data/prs_eval.json` | 8 closed-unmerged curl PRs, with files + check runs + authors |
| `data/prs_eval_merged.json` | 8 merged curl PRs |
| `data/prs_slop.json` | 10 showcase PRs found via GitHub search |
| `data/live_cache.json` | Last live refresh (created on first refresh) |
| `data/fetch_log.json` | Fetch provenance + rate-limit state |
| `DEMO_SCRIPT.md` | How to demo it to judges |

## What is NOT done yet

- Independent labelling (a second labeller who has not seen the scores).
- A bigger eval set (only 1 labelled-SLOP PR; slop recall is a sample
  of one). More slop examples from Godot / other flood repos.
- Local test-run sandbox (Docker): the dossier's 48-hour plan runs the
  repo's own test suite. The hackathon version uses real CI check runs
  instead — honest, but it trusts the repo's CI rather than running
  tests itself.
- GitHub App check + comment posting (design in the report; not built —
  it needs an app installation, which is a Jensen decision).
- Optional LLM claim extraction (Gemini Flash free tier) — the
  deterministic claim check ships first; an LLM would only summarise
  evidence the pipeline produced, never decide the verdict.
- Packaging as a GitHub Action so maintainers can run it on their own
  repositories without hosting the server.

## Licence

MIT. See LICENSE.
