# SlopGate — Demo Script (for judges, 2 minutes)

## Setup (before the demo)
1. `cd ~/workspace/hackathon-mission/slopgate && python3 server.py`
   (or `nohup python3 -u server.py > /tmp/slopgate_server.log 2>&1 &`
   to keep it running in the background).
2. Open http://localhost:8001. Check the top banner: it says the data
   origin (`sample` for the bundled real PRs, fetched 2026-12-11) and the
   counts: 1 SLOP, 5 NEEDS WORK, 19 MERGE READY, 1 AUTOMATED.
3. Have the three showcase PRs ready: click the **Slop** filter, then
   **Needs work**. Have the "Triage a live PR" box ready with
   `curl/curl` and a PR number (use the newest open one from the
   Refresh button, or `24415`).
4. If the venue Wi-Fi is dead, the bundled sample still demos fully —
   say so out loud. The live paths are the bonus, not the demo.

## 30-second pitch
"AI writes pull requests in seconds. Humans review them in hours.
Maintainers are shutting down their projects to survive — curl closed a
$86,000 bounty programme, Godot has 4,681 open PRs. SlopGate runs the
tests, checks whether the PR does what it claims, and tells the
maintainer what's real — with the evidence attached."

## The demo (about 90 seconds)
1. **The problem (10s):** "This is a maintainer's Monday queue: 26 real
   pull requests, already triaged. One is slop, five need work, nineteen
   are merge-ready, one is a bot. The maintainer reviews verdicts, not
   the raw flood."
2. **The wow moment — SLOP (30s):** Click the **Slop** filter. Open
   `rab781/Portofolio-web#389`, "Bolt: No suitable performance
   improvements found". "A Bolt agent opened a PR that changes literally
   nothing — zero files, zero lines — with an AI-boilerplate body saying
   it did a comprehensive review. The gate calls it SLOP, and the reason
   is the override: a zero-change PR is slop whatever its score, because
   there is nothing to merge. Open the evidence drawer: every signal,
   every reason, is shown."
3. **The false-positive trap (25s):** Click **All**, open
   `future-agi/docs#1485`. "This doc is about refusal phrases, so its
   body quotes the words 'As an AI'. A keyword detector flags it as AI
   slop. SlopGate strips quoted phrases first, sees green CI and a
   2-line docs fix, and says MERGE READY. The trap is the point: a gate
   that cries slop on real work gets uninstalled."
4. **The live moment (25s):** In "Triage a live PR", enter a PR number
   the judge names (any public repo) and click **Run the gate**. "Fresh
   from GitHub, no key, in a few seconds — tests, claim check, verdict."
   If the network fails, say so and point at the bundled queue: the
   demo does not die.
5. **The number (10s):** "On 26 real PRs: label agreement 25 out of 25,
   zero false positives — no real work called slop. Outcome agreement
   15 out of 25, and we show why: the gate judges content, not the
   review thread. Slop recall is 1 out of 1 — a sample of one, and we
   say that out loud."

## Closing argument
"The agents are not going away. The reviewers are the bottleneck. We
built the gate that lets humans keep up — and every verdict it makes is
evidence a maintainer can check. No LLM, no black box, no bill: the
whole thing runs on public GitHub data for $0."

## If something fails live
- **GitHub rate limit (60 calls/hour, no key):** the Refresh button
  checks first and says so; the bundled sample keeps demoing. One live
  triage costs 4 calls.
- **Network dead / sandbox proxy slow:** live triage returns a clear
  error; the bundled queue is the demo. The server fetches through
  curl when available because Python's urllib hangs on this sandbox's
  egress proxy — that is documented in the README.
- **Judge names a private or nonexistent PR:** the gate returns "No PR
  found (or it is private)" — ask for a public one.
- **A live PR has no CI runs:** the verdict says "no CI — unverified,
  not failed" and the score reflects that. That is the design, not a bug.

## Questions judges will ask (and the answers)
- *"Why no LLM?"* — "The verdict must be auditable. Every number comes
  from the PR or public GitHub data, so there is nothing to hallucinate.
  An LLM could summarise the evidence later; it would never decide the
  verdict."
- *"Why is outcome agreement only 60%?"* — "Because the gate judges
  content and cannot see the review thread. Eight sound curl PRs were
  closed for reasons outside the diff — superseded, timing, scope. We
  report both numbers: label agreement 25/25 is the calibrated number,
  outcome agreement 15/25 is the independent one. Hiding the weaker
  number would be dishonest."
- *"Isn't 25/25 label agreement just you grading your own homework?"* —
  "Yes — that is exactly the calibration warning in eval.md. The labels
  were written with the scores visible. The next step is an independent
  labeller. We would rather tell you that than let you discover it."
- *"A new contributor gets flagged as slop?"* — "No. The author signal
  is capped at 15 of 100 points, and there is a test proving a
  brand-new account with a clean PR is still MERGE READY. A false
  positive gets the tool uninstalled; the gate is biased toward false
  negatives on purpose."
- *"What about a PR with no tests in the repo at all?"* — "The gate says
  'no CI — unverified, not failed'. A repo with no tests gives the gate
  nothing to verify, and the verdict says so instead of pretending."
- *"Could a PR description inject instructions into the judge?"* —
  "The description is untrusted input. It is quoted as data and scored
  against the diff; it never instructs the judge. One PR in our own
  eval set contains an instruction-override attempt in its body — the
  gate scored it on its content and ignored the injection."
- *"Would maintainers actually use it?"* — "Unvalidated — that is our
  stated next step: one conversation with a maintainer of a flooded
  repo. We do not claim adoption we have not measured."
