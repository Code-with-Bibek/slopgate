"""SlopGate core pipeline — deterministic, no LLM, no black box.

Steps per pull request:
    1. test evidence   (GitHub check runs on the head commit — real CI results)
    2. claim vs diff    (does the change do what the title/body says it does?)
    3. description      (empty / generic / AI-boilerplate body?)
    4. diff shape       (zero-change, huge dump, scattered across many areas?)
    5. author history   (new account? empty profile? — weakest signal, capped)

Each signal returns 0-100 slop points plus human-readable evidence strings.
The slop score is a transparent weighted sum (weights are public, shown in
the UI). The verdict is MERGE READY / NEEDS WORK / SLOP, or AUTOMATED for
bot PRs, which are triaged in a separate lane and never called slop.

Design rules a 3rd-semester data-science student can defend to judges:
  * The LLM is deliberately absent. Every number comes from the PR itself
    or from public GitHub data. There is nothing to hallucinate.
  * No single signal can condemn a PR. The author signal is capped at 15
    of 100 points: a new contributor can write a great PR.
  * "No test evidence" is reported as unverified, never as failed.
  * A PR description is untrusted input. It is quoted as data and scored
    against the diff; it never instructs the judge.
  * Everything the gate cannot see is listed under "not checked" instead
    of being guessed: linked-issue validity, review-thread reasons for a
    close, whether the code is actually correct.

Run the tests:  python3 -m unittest discover -s tests -v
"""
import re
from datetime import datetime, timezone

# ---------------------------------------------------------------------------
# Weights — public, shown in the UI. They sum to 100.
# ---------------------------------------------------------------------------
WEIGHTS = {
    "tests": 30,        # real CI results on the head commit
    "claim": 25,        # does the diff match what the PR says it does
    "description": 15,  # is there a real human description
    "diff": 15,         # shape of the change itself
    "author": 15,       # author history (weakest signal, capped by design)
}

VERDICT_SLOP_AT = 65
VERDICT_NEEDS_WORK_AT = 20
# Calibration, measured 2026-12-11 on 26 real PRs (see eval/eval.md):
# good PRs scored 0-12.5, agent-generated / unverified PRs scored 20.9-35.9.
# NEEDS WORK is set at 20, in the gap between the two clusters. SLOP stays
# at 65 so that only overwhelming evidence (or the zero-change override)
# condemns a PR — the gate is biased toward false negatives, because a
# false positive (calling real work slop) gets the tool uninstalled.

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def parse_iso(s):
    if not s:
        return None
    try:
        return datetime.fromisoformat(s.replace("Z", "+00:00"))
    except ValueError:
        return None


def is_bot(pr):
    """Renovate, Dependabot and friends go in the AUTOMATED lane."""
    author = (pr.get("author") or {}).get("login", "")
    return author.endswith("[bot]") or (pr.get("author") or {}).get("type") == "Bot"


def is_docs_only(pr):
    """True if every changed file is documentation / config text."""
    files = pr.get("files") or []
    if not files:
        return False
    doc_exts = (".md", ".rst", ".txt", ".adoc")
    return all(
        f["filename"].lower().endswith(doc_exts)
        or f["filename"].lower().startswith("docs/")
        or f["filename"] in (".gitignore", "LICENSE", "CHANGELOG.md", "AUTHORS")
        for f in files
    )


def top_level_dirs(pr):
    """Distinct top-level directories touched (root files count as '.')."""
    dirs = set()
    for f in pr.get("files") or []:
        parts = f["filename"].split("/")
        dirs.add(parts[0] if len(parts) > 1 else ".")
    return dirs


# ---------------------------------------------------------------------------
# Signal 1 — test evidence, from GitHub check runs on the head commit
# ---------------------------------------------------------------------------

def test_evidence(pr):
    """Return (points 0-100, evidence list, summary dict).

    Points mean "how much this signal pushes towards slop".
    0 = tests green. 100 = tests failing. No runs at all = 55 (unverified,
    not failed) — 20 for docs-only PRs, which do not need CI.
    """
    runs = pr.get("check_runs") or []
    ev = []
    if not runs:
        if is_docs_only(pr):
            ev.append("No CI check runs on this PR, but it only touches "
                      "documentation, which does not need CI.")
            return 20, ev, {"runs": 0, "state": "no ci (docs only)"}
        ev.append("No CI check runs on this PR: no test evidence at all. "
                  "The repo may have no CI configured — reported as "
                  "unverified, not as failed.")
        return 55, ev, {"runs": 0, "state": "no ci"}

    counts = {}
    for r in runs:
        counts[r.get("conclusion") or r.get("status")] = \
            counts.get(r.get("conclusion") or r.get("status"), 0) + 1
    success = counts.get("success", 0)
    failure = counts.get("failure", 0)
    cancelled = counts.get("cancelled", 0)
    skipped = counts.get("skipped", 0)
    neutral = counts.get("neutral", 0)
    pending = sum(v for k, v in counts.items()
                  if k in ("queued", "in_progress", "pending", "waiting",
                           "requested", "action_required"))
    completed = success + failure
    summary = {"runs": len(runs), "success": success, "failure": failure,
               "cancelled": cancelled, "skipped": skipped, "neutral": neutral,
               "pending": pending,
               "state": "unknown"}

    if pending and completed == 0:
        ev.append(f"CI is still running ({pending} run(s) pending, "
                  f"{len(runs)} total): no verdict on tests yet.")
        summary["state"] = "running"
        return 50, ev, summary

    if completed == 0:
        ev.append(f"{len(runs)} check run(s) but none completed "
                  f"({skipped} skipped, {neutral} neutral, "
                  f"{cancelled} cancelled): nothing actually ran.")
        summary["state"] = "nothing ran"
        return 40, ev, summary

    ratio = failure / completed
    summary["failure_ratio"] = round(ratio, 3)
    if failure == 0:
        ev.append(f"CI green: {success}/{completed} completed check run(s) "
                  f"passed"
                  + (f" ({cancelled} cancelled, {skipped} skipped)"
                     if cancelled or skipped else "")
                  + ".")
        summary["state"] = "green"
        return 0, ev, summary
    ev.append(f"CI failing: {failure} of {completed} completed check run(s) "
              f"failed ({success} passed).")
    summary["state"] = "failing" if ratio > 0.5 else "mostly green"
    return round(100 * ratio), ev, summary


# ---------------------------------------------------------------------------
# Signal 2 — claim vs diff
# ---------------------------------------------------------------------------

# Words that carry no claim content on their own.
_STOP = {"the", "and", "for", "with", "from", "into", "that", "this",
         "when", "then", "than", "are", "was", "were", "has", "have",
         "not", "but", "use", "using", "fix", "fixed", "fixes", "add",
         "adds", "added", "update", "updates", "updated", "remove",
         "removes", "removed", "change", "changes", "changed", "new",
         "make", "made", "allow", "allows", "support", "avoid", "stop",
         "before", "after", "more", "also", "only", "just", "per",
         "via", "our", "your", "its", "all", "one", "two", "replace",
         "replaces", "replaced", "implement", "implements", "implemented",
         "introduce", "introduces", "introduced", "refactor", "cleanup"}

_ADD_TEST_RE = re.compile(
    r"\b(add|adds|adding|new|introduce|introduces|include|includes)\b"
    r"[^.\n]{0,50}\b(unit|regression|integration)?\s*tests?\b",
    re.IGNORECASE)
_TEST_WORD_RE = re.compile(r"\btests?\b", re.IGNORECASE)


_CONVENTIONAL_RE = re.compile(
    r"^(feat|fix|chore|docs|refactor|test|perf|build|ci|style|revert)"
    r"\(([^)]+)\)$", re.IGNORECASE)
_ISSUE_KEY_RE = re.compile(r"^[A-Za-z]+-\d+$")


def _component_from_title(title):
    """The claimed component of a PR, or None when there is no checkable one.

    Rules, each learned from a real false positive on 2026-12-11:
      * the prefix before ':' must be ONE token (no spaces) — "Fix core
        flashes: ..." is a sentence, not a component;
      * conventional-commit scopes are unwrapped: "fix(finance)" -> the
        scope "finance" is the component, not the verb;
      * issue keys ("SOLR-7632") are not components — no filename will
        ever mention an issue number;
      * scopes shorter than 3 letters ("ai") are skipped: a 2-letter
        substring matches almost anything, so it proves nothing.
    """
    if ":" not in title:
        return None
    prefix = title.split(":", 1)[0].strip()
    if not prefix or len(prefix) > 30 or " " in prefix:
        return None
    m = _CONVENTIONAL_RE.match(prefix)
    if m:
        comp = m.group(2).strip().lower()
    else:
        comp = prefix.lower()
    if len(comp) < 3:
        return None
    if _ISSUE_KEY_RE.match(comp):
        return None
    if not re.fullmatch(r"[a-z0-9][a-z0-9_\-./+]*", comp):
        return None
    return comp


def _title_words(title):
    """Distinctive words of the title (length >= 4, minus stopwords)."""
    words = re.findall(r"[a-z0-9][a-z0-9\-]{3,}", title.lower())
    return [w for w in words if w not in _STOP]


def claim_vs_diff(pr):
    """Return (points 0-100, evidence list, summary dict)."""
    title = pr.get("title") or ""
    body = pr.get("body") or ""
    files = pr.get("files") or []
    filenames = [f["filename"].lower() for f in files]
    ev = []
    points = 0

    if not files:
        ev.append("The diff is empty: there is no change to check the "
                  "claim against. (Scored under diff shape, not here.)")
        return 0, ev, {"component": None, "component_match": None,
                       "test_claim": False, "test_files": False}

    # 1. Component prefix vs changed files, with a title-words fallback.
    # The check passes if the component, or any distinctive title word,
    # appears in a changed filename. If neither matches, the PR claims a
    # subject its diff does not touch.
    comp = _component_from_title(title)
    comp_match = None
    matched_word = None
    if comp:
        comp_match = any(comp in fn for fn in filenames)
        if comp_match:
            matched_word = comp
    if not comp_match:
        for w in _title_words(title):
            if any(w in fn for fn in filenames):
                matched_word = w
                comp_match = True
                break
    if comp_match:
        ev.append(f"Claim check: title word '{matched_word}' appears in "
                  f"the changed files.")
    elif comp is not None or _title_words(title):
        checked = comp or ", ".join(_title_words(title)[:4])
        ev.append(f"Claim check FAILED: title says the change is about "
                  f"'{checked}', but no changed file mentions it "
                  f"({', '.join(filenames[:5])}"
                  f"{'...' if len(filenames) > 5 else ''}).")
        points = max(points, 60)
    else:
        ev.append("Title has no checkable component or distinctive word — "
                  "nothing to verify against the diff.")

    # 2. "Adds tests" claim vs test files in the diff.
    text = (title + "\n" + body)
    test_claim = bool(_ADD_TEST_RE.search(text))
    test_files = any("test" in fn for fn in filenames)
    if test_claim and not test_files:
        ev.append("Claim check FAILED: the PR says it adds tests, but no "
                  "test file is in the diff.")
        points = max(points, 70)
    elif test_claim and test_files:
        ev.append("Claim check: PR says it adds tests, and test files are "
                  "in the diff.")
    # A mere mention of existing tests ("verified in test 3308") is not a
    # claim to add tests, so it is not scored here.
    elif _TEST_WORD_RE.search(text):
        ev.append("Body mentions existing tests being run/verified; no new "
                  "test files claimed.")

    if points == 0 and comp is None and not _title_words(title) \
            and not test_claim:
        ev.append("No checkable claim in the title/body (no component "
                  "prefix, no distinctive title word, no test claim) — "
                  "nothing to verify, nothing to penalise.")
    return points, ev, {"component": comp, "component_match": comp_match,
                        "test_claim": test_claim, "test_files": test_files}


# ---------------------------------------------------------------------------
# Signal 3 — description quality
# ---------------------------------------------------------------------------

# Phrases that are near-certain AI boilerplate when they appear in a PR
# body as the author's own voice. Quoted and backticked spans are stripped
# first: a doc *about* refusal phrases ("As an AI" counts only with a
# refusal after it) must not be flagged for quoting the phrase.
_AI_MARKERS = [
    (r"as an ai\b", "says 'as an AI' in its own voice"),
    (r"as a language model\b", "says 'as a language model' in its own voice"),
    (r"\bi have implemented\b", "'I have implemented' boilerplate"),
    (r"\bi have determined\b", "'I have determined' boilerplate"),
    (r"\bi have created\b", "'I have created' boilerplate"),
    (r"comprehensive review of the codebase", "'comprehensive review of the codebase'"),
    (r"in this pr, i\b", "'In this PR, I ...' boilerplate"),
    (r"this pr introduces\b", "'This PR introduces ...' boilerplate"),
    (r"this pull request implements\b", "'This pull request implements ...' boilerplate"),
    (r"generated entirely by\b", "says it was generated entirely by an AI tool"),
    (r"prompt used\s*:", "pastes the agent prompt into the PR body"),
    (r"claude-projects-attribution", "carries a Claude project attribution footer"),
    (r"co-authored-by:\s*claude", "co-authored-by Claude footer"),
    (r"requested by \*\*", "carries an agent 'Requested by' footer"),
    (r"^bolt:", "title starts with 'Bolt:' (agent tool name)"),
]

_GENERIC_TITLES = {"update", "fix", "fix bug", "bug fix", "changes",
                   "update readme", "readme", "wip", "stuff", "misc",
                   "patch", "updates", "fix typo"}


def _strip_quoted(text):
    """Remove double-quoted, single-quoted and backticked spans."""
    text = re.sub(r"`[^`]*`", " ", text)
    text = re.sub(r'"[^"]*"', " ", text)
    text = re.sub(r"'[^']*'", " ", text)
    return text


def description_quality(pr):
    """Return (points 0-100, evidence list, summary dict)."""
    title = (pr.get("title") or "").strip()
    body = pr.get("body") or ""
    stripped = body.strip()
    ev = []
    points = 0
    markers_hit = []

    if not stripped:
        ev.append("No description at all: the body is empty.")
        points += 70
    elif len(stripped) < 40:
        ev.append(f"Description is only {len(stripped)} characters: too "
                  f"short to explain the change.")
        points += 40

    check_text = _strip_quoted(title + "\n" + body).lower()
    for pattern, label in _AI_MARKERS:
        if re.search(pattern, check_text, re.IGNORECASE | re.MULTILINE):
            markers_hit.append(label)
    if markers_hit:
        ev.append("AI boilerplate markers: " + "; ".join(markers_hit) + ".")
        points += min(40, 15 * len(markers_hit))

    if title.lower() in _GENERIC_TITLES or len(title) < 8:
        ev.append(f"Title is generic ({title!r}): it says nothing about "
                  f"the change.")
        points += 25
    else:
        ev.append("Title names the change.")

    if points == 0:
        ev.append("Description reads as a human explanation of the change.")
    return min(100, points), ev, {"body_chars": len(stripped),
                                  "markers": markers_hit,
                                  "title": title}


# ---------------------------------------------------------------------------
# Signal 4 — diff shape
# ---------------------------------------------------------------------------

def diff_shape(pr):
    """Return (points 0-100, evidence list, summary dict)."""
    additions = pr.get("additions") or 0
    deletions = pr.get("deletions") or 0
    nfiles = pr.get("changed_files")
    if nfiles is None:
        nfiles = len(pr.get("files") or [])
    commits = pr.get("commits")
    dirs = top_level_dirs(pr)
    ev = []
    points = 0

    if additions == 0 and deletions == 0 and nfiles == 0:
        ev.append("ZERO-CHANGE PR: 0 additions, 0 deletions, 0 files. "
                  "There is nothing to merge; the body is the whole PR.")
        return 100, ev, {"additions": 0, "deletions": 0, "files": 0,
                         "dirs": 0, "zero_change": True}

    ev.append(f"Diff: +{additions}/-{deletions} across {nfiles} file(s) "
              f"in {len(dirs)} top-level area(s)"
              + (f", {commits} commit(s)" if commits is not None else
                 ", commit count unknown") + ".")
    if additions > 3000:
        ev.append(f"Very large diff (+{additions} lines): a drive-by dump "
                  f"is hard to review in one go.")
        points += 60
    elif additions > 1000:
        ev.append(f"Large diff (+{additions} lines) for a single PR.")
        points += 40
    if commits is not None and commits <= 2 and additions > 500:
        ev.append(f"Large change delivered in only {commits} commit(s): "
                  f"no sign of iterated, reviewed work.")
        points += 15
    if len(dirs) > 6:
        ev.append(f"Diff sprawls across {len(dirs)} top-level areas "
                  f"({', '.join(sorted(dirs))}): no single focus.")
        points += 30
    elif len(dirs) > 3:
        ev.append(f"Diff touches {len(dirs)} top-level areas.")
        points += 10
    if points == 0:
        ev.append("Diff shape is focused and reviewable.")
    return min(100, points), ev, {"additions": additions,
                                  "deletions": deletions, "files": nfiles,
                                  "dirs": len(dirs), "commits": commits,
                                  "zero_change": False}


# ---------------------------------------------------------------------------
# Signal 5 — author history (weakest signal, capped by its 15-point weight)
# ---------------------------------------------------------------------------

def author_history(pr):
    """Return (points 0-100, evidence list, summary dict)."""
    author = pr.get("author") or {}
    login = author.get("login", "?")
    created = parse_iso(author.get("created_at"))
    pr_created = parse_iso(pr.get("created_at"))
    ev = []
    points = 0
    age_days = None
    if created and pr_created:
        age_days = (pr_created - created).days
        if age_days < 30:
            ev.append(f"Author @{login} created their account {age_days} "
                      f"day(s) before this PR: brand new.")
            points += 70
        elif age_days < 90:
            ev.append(f"Author @{login} account was {age_days} days old "
                      f"at PR time: very new.")
            points += 45
        elif age_days < 365:
            ev.append(f"Author @{login} account was {age_days} days old "
                      f"at PR time: under a year.")
            points += 20
        else:
            ev.append(f"Author @{login} account was {age_days // 365} "
                      f"year(s) old at PR time.")
    else:
        ev.append(f"Author @{login}: account age unknown (no dates).")

    repos = author.get("public_repos")
    followers = author.get("followers")
    if repos is not None and followers is not None:
        ev.append(f"Author profile: {repos} public repo(s), "
                  f"{followers} follower(s).")
        if repos == 0:
            points += 15
        elif repos <= 2 and followers == 0:
            points += 10
    if points == 0:
        ev.append("Author history gives no reason for suspicion.")
    return min(100, points), ev, {"login": login, "age_days": age_days,
                                  "public_repos": repos,
                                  "followers": followers}


# ---------------------------------------------------------------------------
# Verdict
# ---------------------------------------------------------------------------

def triage(pr):
    """Run the full gate on one PR dict. Returns a verdict dict."""
    if is_bot(pr):
        return {
            "repo": pr.get("repo", "?"),
            "number": pr.get("number"),
            "title": pr.get("title", ""),
            "html_url": pr.get("html_url", ""),
            "verdict": "AUTOMATED",
            "score": None,
            "signals": {},
            "evidence": [f"Author {pr.get('author', {}).get('login')} is a "
                         f"bot: dependency-update automation, triaged in "
                         f"the AUTOMATED lane, never called slop."],
            "not_checked": _NOT_CHECKED,
            "merged": pr.get("merged"),
            "state": pr.get("state"),
        }

    signals = {}
    evidence = []
    for name, fn in (("tests", test_evidence),
                     ("claim", claim_vs_diff),
                     ("description", description_quality),
                     ("diff", diff_shape),
                     ("author", author_history)):
        pts, ev, summary = fn(pr)
        signals[name] = {"points": pts,
                         "weight": WEIGHTS[name],
                         "contribution": round(WEIGHTS[name] * pts / 100, 1),
                         "evidence": ev,
                         "summary": summary}
        evidence.extend(ev)

    score = round(sum(s["contribution"] for s in signals.values()), 1)
    zero_change = signals["diff"]["summary"].get("zero_change", False)
    failing = signals["tests"]["summary"].get("state") == "failing"

    if zero_change:
        verdict = "SLOP"
        reason = "Zero-change PR: nothing to merge."
    elif score >= VERDICT_SLOP_AT:
        verdict = "SLOP"
        reason = f"Slop score {score} >= {VERDICT_SLOP_AT}."
    elif score >= VERDICT_NEEDS_WORK_AT:
        verdict = "NEEDS WORK"
        reason = (f"Slop score {score} is in the {VERDICT_NEEDS_WORK_AT}-"
                  f"{VERDICT_SLOP_AT - 1} band.")
    else:
        verdict = "MERGE READY"
        reason = f"Slop score {score} < {VERDICT_NEEDS_WORK_AT}."

    # Guardrail: a PR whose tests are actually failing cannot be merge-ready,
    # whatever the rest of the score says.
    if verdict == "MERGE READY" and failing:
        verdict = "NEEDS WORK"
        reason = ("Tests are failing on the head commit, so this cannot be "
                  "merge-ready despite a low slop score.")

    return {
        "repo": pr.get("repo", "?"),
        "number": pr.get("number"),
        "title": pr.get("title", ""),
        "html_url": pr.get("html_url", ""),
        "verdict": verdict,
        "score": score,
        "reason": reason,
        "signals": signals,
        "evidence": evidence,
        "not_checked": _NOT_CHECKED,
        "merged": pr.get("merged"),
        "state": pr.get("state"),
        "author": pr.get("author", {}).get("login"),
        # Context, not a score: the author owns the repo. An owner merging
        # their own agent-assisted work is normal; the gate judges the PR
        # the same way, but the maintainer reading the verdict should know.
        "author_is_owner": (pr.get("repo", "/").split("/")[0]
                            == pr.get("author", {}).get("login")),
        "created_at": pr.get("created_at"),
    }


_NOT_CHECKED = [
    "Whether a linked issue (#N) is real or matches this change — the gate "
    "does not fetch issues.",
    "Why a maintainer closed a PR — review-thread reasons, supersession and "
    "timing are invisible to the gate.",
    "Whether the code is actually correct — the gate checks tests, claims "
    "and shape, not correctness.",
    "Private contributor history — only public GitHub data is used.",
]
