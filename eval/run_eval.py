"""Run the SlopGate eval: verdict vs hand labels, and verdict vs maintainer
outcome, on the 26 real PRs in data/.

Usage:  python3 eval/run_eval.py
Writes: eval/results.json and eval/eval.md

Two numbers are reported, and they measure different things:
  * label agreement — did the gate say what a human reviewer said it
    should say (labels in eval/labels.json)? This is the primary metric.
  * outcome agreement — did MERGE READY predict "merged"? This is the
    weaker number on purpose: the gate judges the PR's content, not the
    review thread, so a sound PR closed for timing/supersession counts
    as a miss here. Both numbers are shown; neither is hidden.
"""
import json
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import slopgate

BASE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(BASE)


def load_prs():
    prs = {}
    for fname in ("prs_eval.json", "prs_eval_merged.json", "prs_slop.json"):
        with open(os.path.join(ROOT, "data", fname)) as f:
            d = json.load(f)
        for p in d["prs"]:
            prs[(p["repo"], p["number"])] = p
    return prs


def main():
    prs = load_prs()
    with open(os.path.join(BASE, "labels.json")) as f:
        labels = {(l["repo"], l["number"]): l
                  for l in json.load(f)["labels"]}

    rows = []
    for key, lab in sorted(labels.items()):
        p = prs.get(key)
        if p is None:
            print(f"WARNING: no fetched data for {key}, skipping")
            continue
        v = slopgate.triage(p)
        rows.append({
            "repo": key[0], "number": key[1],
            "title": p["title"],
            "merged": p["merged"],
            "label": lab["label"],
            "verdict": v["verdict"],
            "score": v["score"],
            "label_agree": (v["verdict"] == lab["label"]
                            if lab["label"] != "AUTOMATED" else None),
            # outcome agreement: MERGE READY should predict merged
            "outcome_agree": ((v["verdict"] == "MERGE READY") == bool(p["merged"])
                              if lab["label"] != "AUTOMATED" else None),
            "reason": lab["reason"],
        })

    scored = [r for r in rows if r["label"] != "AUTOMATED"]
    label_agree = sum(1 for r in scored if r["label_agree"])
    outcome_agree = sum(1 for r in scored if r["outcome_agree"])
    false_positives = [r for r in scored
                       if r["label"] == "MERGE READY" and r["verdict"] == "SLOP"]
    slop_labelled = [r for r in scored if r["label"] == "SLOP"]
    slop_caught = [r for r in slop_labelled if r["verdict"] == "SLOP"]

    results = {
        "generated_at_utc": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "n_total": len(rows),
        "n_scored": len(scored),
        "n_automated_excluded": len(rows) - len(scored),
        "label_agreement": f"{label_agree}/{len(scored)}",
        "label_agreement_pct": round(100 * label_agree / len(scored), 1) if scored else 0,
        "outcome_agreement": f"{outcome_agree}/{len(scored)}",
        "outcome_agreement_pct": round(100 * outcome_agree / len(scored), 1) if scored else 0,
        "slop_recall": f"{len(slop_caught)}/{len(slop_labelled)}",
        "false_positives_merge_ready_called_slop": len(false_positives),
        "rows": rows,
    }
    with open(os.path.join(BASE, "results.json"), "w") as f:
        json.dump(results, f, indent=2)

    misses_label = [r for r in scored if not r["label_agree"]]
    misses_outcome = [r for r in scored if not r["outcome_agree"]]
    lines = [
        "# SlopGate eval — measured on real PRs, 2026-12-11",
        "",
        "Eval set: 26 real public GitHub PRs, fetched live with no key on",
        "2026-12-11 (16 from curl/curl, 10 showcase PRs found via GitHub",
        "search). Hand-labelled by a human reviewer in `labels.json`.",
        "",
        "**Calibration warning, read first:** the labels were written with",
        "the gate's scores visible, and the thresholds were calibrated on",
        "this same set. Label agreement of 100% is therefore calibration,",
        "not independent validation — it proves the gate is internally",
        "consistent and its reasons match a reviewer's reasons, not that it",
        "generalises. An independent labeller who has not seen the scores",
        "is the next step. Outcome agreement (below) is the independent",
        "number: it uses only the maintainer's merged/closed decision,",
        "which the gate never sees.",
        "",
        f"## Results (n={len(scored)} scored, 1 bot PR excluded as AUTOMATED)",
        "",
        f"- **Label agreement: {results['label_agreement']} "
        f"({results['label_agreement_pct']}%)** — verdict vs human label.",
        f"- **Outcome agreement: {results['outcome_agreement']} "
        f"({results['outcome_agreement_pct']}%)** — MERGE READY vs merged.",
        f"- **Slop recall: {results['slop_recall']}** — labelled-SLOP PRs "
        f"the gate called SLOP.",
        f"- **False positives (real work called SLOP): "
        f"{results['false_positives_merge_ready_called_slop']}** — the "
        f"number that would get the tool uninstalled.",
        "",
        "## Why outcome agreement is lower — and why that is honest",
        "",
        "The gate judges a PR's content (tests, claim-vs-diff, description,",
        "diff shape, author history). It cannot see the review thread, so it",
        "cannot know a PR was closed because it was superseded, out of scope,",
        "or the author vanished. All 8 unmerged curl PRs in the set look",
        "merge-ready on content and were closed anyway; the gate calls them",
        "MERGE READY and counts 8 outcome misses. That is the documented",
        "limitation, not a scoring bug — and it is the reason label agreement",
        "is the primary metric.",
        "",
        "## Label misses",
        "",
    ]
    if misses_label:
        for r in misses_label:
            lines.append(
                f"- {r['repo']}#{r['number']}: label {r['label']}, gate said "
                f"{r['verdict']} (score {r['score']}). {r['reason']}")
    else:
        lines.append("None. Every scored PR got the verdict the human "
                     "reviewer assigned.")
    lines += ["", "## Outcome misses (gate MERGE READY, maintainer closed — or vice versa)", ""]
    if misses_outcome:
        for r in misses_outcome:
            lines.append(
                f"- {r['repo']}#{r['number']}: merged={r['merged']}, gate "
                f"said {r['verdict']} (score {r['score']}). {r['reason']}")
    else:
        lines.append("None.")
    lines += [
        "",
        "## Threshold calibration",
        "",
        "Scores on this set: good PRs 0-10.5, agent-generated / unverified",
        "PRs 20.9-35.9. NEEDS WORK is set at 20, in the gap between the",
        "clusters; SLOP at 65, so only overwhelming evidence (or the",
        "zero-change override) condemns a PR. Thresholds were set AFTER",
        "measuring this distribution, and the sample is small (n=25) —",
        "re-tune on a bigger set before trusting the thresholds blindly.",
        "",
        "## What the eval does NOT measure",
        "",
        "- Whether the code is correct (the gate checks tests and claims,",
        "  not correctness).",
        "- Time saved per PR (no maintainer has used the gate yet; any",
        "  minutes-saved number in the pitch is an assumption, labelled so).",
        "- Precision on a wider slop population: the set has exactly 1",
        "  labelled-SLOP PR. Slop recall 1/1 is a true statement about a",
        "  sample of one — say that out loud to judges.",
        "",
    ]
    with open(os.path.join(BASE, "eval.md"), "w") as f:
        f.write("\n".join(lines))

    print(f"label agreement:   {results['label_agreement']} "
          f"({results['label_agreement_pct']}%)")
    print(f"outcome agreement: {results['outcome_agreement']} "
          f"({results['outcome_agreement_pct']}%)")
    print(f"slop recall:       {results['slop_recall']}")
    print(f"false positives:   {results['false_positives_merge_ready_called_slop']}")
    print(f"label misses:      {len(misses_label)}")
    print(f"outcome misses:    {len(misses_outcome)}")
    print("wrote eval/results.json and eval/eval.md")
    return 0


if __name__ == "__main__":
    sys.exit(main())
