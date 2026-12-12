"""Tests for the SlopGate core pipeline. Run: python3 -m unittest discover -s tests -v

Two kinds of tests:
  * unit tests on synthetic PR dicts (each signal in isolation);
  * anchor tests on the real fetched PRs in data/ (the demo PRs must keep
    their verdicts — if a change flips one, the change is wrong or the
    anchor needs a written reason, not a silent edit).
"""
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
import slopgate

DATA = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                    "data")


def pr(**kw):
    """A minimal realistic PR dict; override any field."""
    d = {
        "repo": "example/repo",
        "number": 1,
        "title": "http: fix timeout handling",
        "body": "Fixes the timeout handling in the HTTP client. Adds a "
                "regression test for the stalled-connection case.",
        "state": "open",
        "merged": None,
        "created_at": "2026-12-01T10:00:00Z",
        "html_url": "https://github.com/example/repo/pull/1",
        "additions": 40,
        "deletions": 5,
        "changed_files": 2,
        "commits": 1,
        "author": {"login": "alice", "created_at": "2020-01-01T00:00:00Z",
                   "public_repos": 12, "followers": 30, "type": "User"},
        "files": [
            {"filename": "lib/http.c", "status": "modified",
             "additions": 30, "deletions": 5, "patch": ""},
            {"filename": "tests/unit/test_http.c", "status": "added",
             "additions": 10, "deletions": 0, "patch": ""},
        ],
        "check_runs": [
            {"name": "ci", "status": "completed", "conclusion": "success"},
            {"name": "lint", "status": "completed", "conclusion": "success"},
        ],
    }
    d.update(kw)
    return d


def runs(success=0, failure=0, cancelled=0, skipped=0, pending=0):
    out = []
    for i in range(success):
        out.append({"name": f"ok{i}", "status": "completed",
                    "conclusion": "success"})
    for i in range(failure):
        out.append({"name": f"bad{i}", "status": "completed",
                    "conclusion": "failure"})
    for i in range(cancelled):
        out.append({"name": f"cx{i}", "status": "completed",
                    "conclusion": "cancelled"})
    for i in range(skipped):
        out.append({"name": f"sk{i}", "status": "completed",
                    "conclusion": "skipped"})
    for i in range(pending):
        out.append({"name": f"pd{i}", "status": "in_progress",
                    "conclusion": None})
    return out


class TestTestEvidence(unittest.TestCase):
    def test_green_is_zero(self):
        pts, _, s = slopgate.test_evidence(pr())
        self.assertEqual(pts, 0)
        self.assertEqual(s["state"], "green")

    def test_one_failure_in_100_is_tiny(self):
        # Real curl case: 98 success, 1 failure, 1 cancelled — merged fine.
        pts, _, s = slopgate.test_evidence(pr(check_runs=runs(98, 1, 1)))
        self.assertEqual(pts, 1)
        self.assertEqual(s["state"], "mostly green")

    def test_all_failing_is_100(self):
        pts, _, s = slopgate.test_evidence(pr(check_runs=runs(0, 5)))
        self.assertEqual(pts, 100)
        self.assertEqual(s["state"], "failing")

    def test_half_failing_is_50(self):
        pts, _, _ = slopgate.test_evidence(pr(check_runs=runs(5, 5)))
        self.assertEqual(pts, 50)

    def test_no_runs_code_is_unverified_not_failed(self):
        pts, ev, s = slopgate.test_evidence(pr(check_runs=[]))
        self.assertEqual(pts, 55)
        self.assertEqual(s["state"], "no ci")
        self.assertIn("unverified", " ".join(ev))

    def test_no_runs_docs_only_is_low(self):
        docs = pr(check_runs=[], files=[
            {"filename": "docs/guide.md", "status": "modified",
             "additions": 10, "deletions": 2, "patch": ""}],
            additions=10, deletions=2, changed_files=1)
        pts, _, s = slopgate.test_evidence(docs)
        self.assertEqual(pts, 20)

    def test_running_tests_are_inconclusive(self):
        pts, _, s = slopgate.test_evidence(pr(check_runs=runs(pending=3)))
        self.assertEqual(pts, 50)
        self.assertEqual(s["state"], "running")

    def test_nothing_ran(self):
        pts, _, s = slopgate.test_evidence(pr(check_runs=runs(skipped=3)))
        self.assertEqual(pts, 40)
        self.assertEqual(s["state"], "nothing ran")


class TestClaimVsDiff(unittest.TestCase):
    def test_component_matches_file(self):
        pts, _, s = slopgate.claim_vs_diff(pr())
        self.assertEqual(pts, 0)
        self.assertTrue(s["component_match"])

    def test_component_mismatch(self):
        # Title says mqtt, diff only touches http files.
        pts, ev, _ = slopgate.claim_vs_diff(pr(title="mqtt: fix draining"))
        self.assertEqual(pts, 60)
        self.assertIn("FAILED", " ".join(ev))

    def test_conventional_scope_unwrapped(self):
        # "fix(finance)" -> scope "finance" must match finance paths.
        p = pr(title="fix(finance): add spin fixed cost CRUD",
               files=[{"filename": "src/app/finance/page.tsx",
                       "status": "added", "additions": 10, "deletions": 0,
                       "patch": ""}],
               body="Adds the finance page.")
        pts, _, s = slopgate.claim_vs_diff(p)
        self.assertEqual(pts, 0)
        self.assertEqual(s["component"], "finance")

    def test_issue_key_prefix_is_not_a_component(self):
        p = pr(title="SOLR-7632: Tika module to replace extraction module",
               files=[{"filename": "solr/modules/tika/build.gradle",
                       "status": "added", "additions": 5, "deletions": 0,
                       "patch": ""}],
               body="New tika module.")
        pts, _, s = slopgate.claim_vs_diff(p)
        self.assertIsNone(s["component"])
        self.assertEqual(pts, 0)  # "tika" title word matches the file

    def test_sentence_prefix_is_not_a_component(self):
        # "Fix core flashes: ..." — the part before ':' is a sentence.
        p = pr(title="Fix core flashes: conduction timescale limiter",
               files=[{"filename": "src/braginskii_conduction.cxx",
                       "status": "modified", "additions": 5, "deletions": 0,
                       "patch": ""}],
               body="Adds a flux limiter.")
        pts, _, s = slopgate.claim_vs_diff(p)
        self.assertIsNone(s["component"])
        self.assertEqual(pts, 0)  # "conduction" matches the file

    def test_short_scope_skipped(self):
        # "feat(ai)" — a 2-letter scope proves nothing, so it is skipped
        # rather than falsely failed; the title word "model" matches.
        p = pr(title="feat(ai): on-device model for lookups",
               files=[{"filename": "src/models.rs", "status": "added",
                       "additions": 50, "deletions": 0, "patch": ""}],
               body="Adds the on-device model.")
        pts, _, s = slopgate.claim_vs_diff(p)
        self.assertIsNone(s["component"])
        self.assertEqual(pts, 0)

    def test_add_tests_claim_without_test_files(self):
        p = pr(title="http: fix timeout", body="Adds regression tests.",
               files=[{"filename": "lib/http.c", "status": "modified",
                       "additions": 10, "deletions": 0, "patch": ""}])
        pts, ev, s = slopgate.claim_vs_diff(p)
        self.assertEqual(pts, 70)
        self.assertTrue(s["test_claim"])
        self.assertFalse(s["test_files"])

    def test_mention_of_existing_tests_is_not_a_claim(self):
        # "Verified in test 3308" does not claim new tests were added.
        p = pr(title="cookie: fix path handling",
               body="Verified in test 3308. Reported by a scanner.",
               files=[{"filename": "lib/cookie.c", "status": "modified",
                       "additions": 5, "deletions": 0, "patch": ""}])
        pts, _, s = slopgate.claim_vs_diff(p)
        self.assertEqual(pts, 0)
        self.assertFalse(s["test_claim"])


class TestDescription(unittest.TestCase):
    def test_empty_body(self):
        pts, _, s = slopgate.description_quality(pr(body=""))
        self.assertEqual(pts, 70)
        self.assertEqual(s["body_chars"], 0)

    def test_short_body(self):
        pts, _, _ = slopgate.description_quality(pr(body="fix stuff"))
        self.assertEqual(pts, 40)

    def test_good_body_is_zero(self):
        pts, _, _ = slopgate.description_quality(pr())
        self.assertEqual(pts, 0)

    def test_ai_boilerplate_markers(self):
        body = ("After a comprehensive review of the codebase, I have "
                "determined that no performance improvements are needed.")
        pts, _, s = slopgate.description_quality(pr(body=body))
        self.assertGreaterEqual(pts, 30)
        self.assertEqual(len(s["markers"]), 2)

    def test_quoted_ai_phrase_is_not_flagged(self):
        # The false-positive trap: a doc ABOUT refusal phrases quotes
        # "As an AI" — quoting a phrase is not saying it.
        body = ('"As an AI" and "as a language model" count only with a '
                'refusal right after them. Empty text scores zero.')
        pts, _, s = slopgate.description_quality(
            pr(title="docs: refusal phrases", body=body))
        self.assertEqual(pts, 0)
        self.assertEqual(s["markers"], [])

    def test_pasted_agent_prompt_flagged(self):
        body = ("This PR is generated entirely by the new Jules AI coder.\n\n"
                "Prompt used:\n\n```\nRead the issue and implement it.\n```")
        pts, _, s = slopgate.description_quality(pr(body=body))
        self.assertGreaterEqual(len(s["markers"]), 2)

    def test_generic_title(self):
        pts, _, _ = slopgate.description_quality(pr(title="Update"))
        self.assertGreaterEqual(pts, 25)


class TestDiffShape(unittest.TestCase):
    def test_zero_change_is_100(self):
        p = pr(additions=0, deletions=0, changed_files=0, files=[],
               title="Bolt: no improvements found",
               body="After a comprehensive review I have determined nothing.")
        pts, _, s = slopgate.diff_shape(p)
        self.assertEqual(pts, 100)
        self.assertTrue(s["zero_change"])

    def test_huge_diff(self):
        pts, _, s = slopgate.diff_shape(pr(additions=1500, commits=1))
        self.assertGreaterEqual(pts, 55)

    def test_many_dirs(self):
        files = [{"filename": f"area{i}/file.py", "status": "added",
                  "additions": 10, "deletions": 0, "patch": ""}
                 for i in range(8)]
        pts, _, s = slopgate.diff_shape(pr(files=files, changed_files=8))
        self.assertGreaterEqual(pts, 30)
        self.assertEqual(s["dirs"], 8)

    def test_focused_diff_is_zero(self):
        pts, _, _ = slopgate.diff_shape(pr())
        self.assertEqual(pts, 0)


class TestAuthorHistory(unittest.TestCase):
    def test_brand_new_account(self):
        p = pr(author={"login": "newbie", "created_at": "2026-11-25T00:00:00Z",
                       "public_repos": 0, "followers": 0, "type": "User"})
        pts, _, s = slopgate.author_history(p)
        self.assertGreaterEqual(pts, 70)
        self.assertEqual(s["age_days"], 6)

    def test_veteran_is_zero(self):
        pts, _, _ = slopgate.author_history(pr())
        self.assertEqual(pts, 0)

    def test_author_alone_cannot_condemn(self):
        # Even 100 author points are only 15 of the 100-point score.
        p = pr(author={"login": "newbie", "created_at": "2026-11-30T00:00:00Z",
                       "public_repos": 0, "followers": 0, "type": "User"})
        v = slopgate.triage(p)
        self.assertEqual(v["verdict"], "MERGE READY")


class TestVerdict(unittest.TestCase):
    def test_good_pr_is_merge_ready(self):
        v = slopgate.triage(pr())
        self.assertEqual(v["verdict"], "MERGE READY")
        self.assertLess(v["score"], 20)

    def test_bot_goes_to_automated_lane(self):
        p = pr(author={"login": "renovate[bot]",
                       "created_at": "2017-06-02T00:00:00Z",
                       "public_repos": 0, "followers": 0, "type": "Bot"})
        v = slopgate.triage(p)
        self.assertEqual(v["verdict"], "AUTOMATED")
        self.assertIsNone(v["score"])

    def test_zero_change_is_slop_despite_low_score(self):
        p = pr(additions=0, deletions=0, changed_files=0, files=[],
               title="Bolt: no improvements found",
               body="After a comprehensive review I have determined nothing.")
        v = slopgate.triage(p)
        self.assertEqual(v["verdict"], "SLOP")

    def test_failing_tests_cap_at_needs_work(self):
        # 6 failed / 4 passed = 60 test points = 18 score points; every
        # other signal is clean, so without the guardrail this would be
        # MERGE READY (18 < 20). Failing tests must block that.
        p = pr(check_runs=runs(4, 6), body="Fixes the bug. No test changes.")
        v = slopgate.triage(p)
        self.assertEqual(v["verdict"], "NEEDS WORK")

    def test_weights_sum_to_100(self):
        self.assertEqual(sum(slopgate.WEIGHTS.values()), 100)

    def test_not_checked_is_always_listed(self):
        v = slopgate.triage(pr())
        self.assertTrue(any("issue" in x for x in v["not_checked"]))


def load_real():
    out = {}
    for fname in ("prs_eval.json", "prs_eval_merged.json", "prs_slop.json"):
        with open(os.path.join(DATA, fname)) as f:
            for p in json.load(f)["prs"]:
                out[(p["repo"], p["number"])] = p
    return out


REAL = load_real()


class TestRealAnchors(unittest.TestCase):
    """If one of these flips, the pipeline change is wrong (or the anchor
    needs a written reason in eval.md — never a silent edit)."""

    def test_bolt_zero_change_pr_is_slop(self):
        v = slopgate.triage(REAL[("rab781/Portofolio-web", 389)])
        self.assertEqual(v["verdict"], "SLOP")

    def test_refusal_docs_pr_is_not_slop(self):
        # The false-positive trap: quotes "As an AI" in a doc about
        # refusal phrases. Must stay MERGE READY.
        v = slopgate.triage(REAL[("future-agi/docs", 1485)])
        self.assertEqual(v["verdict"], "MERGE READY")

    def test_all_merged_curl_prs_are_merge_ready(self):
        for (repo, n), p in sorted(REAL.items()):
            if repo == "curl/curl" and p["merged"]:
                v = slopgate.triage(p)
                self.assertEqual(v["verdict"], "MERGE READY", f"#{n}")

    def test_jules_solr_pr_needs_work(self):
        v = slopgate.triage(REAL[("apache/solr", 3361)])
        self.assertEqual(v["verdict"], "NEEDS WORK")

    def test_open_detector_pr_needs_work(self):
        v = slopgate.triage(REAL[("lukaberadze1/Open-Detector", 22)])
        self.assertEqual(v["verdict"], "NEEDS WORK")

    def test_renovate_is_automated(self):
        v = slopgate.triage(REAL[("curl/curl", 24398)])
        self.assertEqual(v["verdict"], "AUTOMATED")


if __name__ == "__main__":
    unittest.main()
