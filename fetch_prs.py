"""Fetch real PRs from GitHub (unauthenticated public API, no key, $0).

Usage:
    python3 fetch_prs.py            # fetch eval set from curl/curl (16 PRs)
    python3 fetch_prs.py --slop     # also search for AI-slop PRs (search API)

Saves:
    data/prs_eval.json   - eval PRs with files + check runs + author info
    data/prs_slop.json   - slop-showcase PRs found via search (if --slop)
    data/fetch_log.json  - what was fetched, when, and the rate-limit state

Rate budget (unauthenticated GitHub API: 60 core calls/hour):
    1 list call + 4 calls per PR (single PR, files, check-runs, author).
    16 eval PRs = 65 calls, which is OVER one hour's budget: run the
    merged and unmerged fetches in separate hours, or accept a partial
    save (the script saves incrementally and can be re-run after reset).
    Search API is a separate bucket (10 calls/min).

Everything saved is real public GitHub data. Nothing is invented.
Labels are applied by hand afterwards in eval/labels.json, using the
maintainer outcome (merged vs closed unmerged) as ground truth.
"""
import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.parse
import urllib.request

BASE = "https://api.github.com"
HEADERS = {
    "User-Agent": "SlopGate-Hackathon/1.0 (research prototype, no key)",
    "Accept": "application/vnd.github+json",
}
DATA = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")

REPO = ("curl", "curl")
EVAL_MERGED = 8
EVAL_CLOSED = 8


def get(url):
    req = urllib.request.Request(url, headers=HEADERS)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8")), dict(resp.headers)
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", "replace")[:300]
        raise RuntimeError(f"GET {url} -> HTTP {e.code}: {body}")


def rate_limit():
    data, _ = get(BASE + "/rate_limit")
    core = data["resources"]["core"]
    return core["remaining"], core["reset"]


def fetch_eval_prs():
    """Fetch recently updated closed PRs from curl/curl, half merged, half not."""
    remaining, reset = rate_limit()
    print(f"rate limit: {remaining} core calls remaining, reset epoch {reset}")
    if remaining < 50:
        print("WARNING: fewer than 50 calls left; fetch may hit the limit. "
              "Re-run after the reset time.")

    prs, _ = get(f"{BASE}/repos/{REPO[0]}/{REPO[1]}/pulls"
                 f"?state=closed&per_page=30&sort=updated&direction=desc")
    merged = [p for p in prs if p.get("merged_at")]
    closed = [p for p in prs if not p.get("merged_at")]
    print(f"listed {len(prs)} closed PRs: {len(merged)} merged, {len(closed)} unmerged")
    chosen = merged[:EVAL_MERGED] + closed[:EVAL_CLOSED]
    print(f"chosen {len(chosen)} PRs: "
          + ", ".join(f"#{p['number']}" for p in chosen))

    out = []
    for p in chosen:
        try:
            rec = fetch_pr_detail(p)
        except RuntimeError as e:
            print(f"  FAILED #{p['number']}: {e} -- saving partial set and stopping")
            break
        out.append(rec)
        # save incrementally so a rate-limit hit mid-run keeps what we have
        with open(os.path.join(DATA, "prs_eval.json"), "w") as f:
            json.dump({"fetched_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                       "source": "GitHub REST API v3, unauthenticated, no key",
                       "repo": f"{REPO[0]}/{REPO[1]}",
                       "prs": out}, f, indent=2)
        time.sleep(0.5)  # be polite; unauthenticated search/core are shared
    return out


def fetch_pr_detail(p):
    """Enrich one PR dict with files, check runs, and author profile.

    NOTE: the list endpoint does not return additions/deletions/
    changed_files/commits, so re-fetch the single-PR endpoint first.
    Cost: 4 core calls per PR (single PR + files + check-runs + author).
    """
    n = p["number"]
    repo = f"{REPO[0]}/{REPO[1]}"
    p, _ = get(f"{BASE}/repos/{repo}/pulls/{n}")
    files, _ = get(f"{BASE}/repos/{repo}/pulls/{n}/files?per_page=100")
    checks, _ = get(
        f"{BASE}/repos/{repo}/commits/{p['head']['sha']}/check-runs?per_page=100")
    author, _ = get(p["user"]["url"])
    rec = {
        "repo": repo,
        "number": n,
        "title": p.get("title") or "",
        "body": p.get("body") or "",
        "state": p.get("state"),
        "merged": bool(p.get("merged_at")),
        "merged_at": p.get("merged_at"),
        "closed_at": p.get("closed_at"),
        "created_at": p.get("created_at"),
        "updated_at": p.get("updated_at"),
        "html_url": p.get("html_url"),
        "head_sha": p["head"]["sha"],
        "base_ref": p["base"]["ref"],
        "additions": p.get("additions"),
        "deletions": p.get("deletions"),
        "changed_files": p.get("changed_files"),
        "commits": p.get("commits"),
        "comments": p.get("comments"),
        "review_comments": p.get("review_comments"),
        "author": {
            "login": p["user"]["login"],
            "created_at": author.get("created_at"),
            "public_repos": author.get("public_repos"),
            "followers": author.get("followers"),
            "type": author.get("type"),
        },
        "labels": [lab["name"] for lab in p.get("labels", [])],
        "files": [
            {"filename": f["filename"], "status": f["status"],
             "additions": f["additions"], "deletions": f["deletions"],
             "patch": f.get("patch", "")[:4000]}
            for f in files
        ],
        "check_runs": [
            {"name": c["name"], "status": c["status"],
             "conclusion": c.get("conclusion")}
            for c in checks.get("check_runs", [])
        ],
    }
    print(f"  #{n} '{rec['title'][:60]}' merged={rec['merged']} "
          f"files={len(rec['files'])} checks={len(rec['check_runs'])} "
          f"author={rec['author']['login']} since {rec['author']['created_at'][:10]}")
    return rec


def fetch_merged_prs():
    """Fetch recently merged curl PRs via the search API (separate 10/min
    bucket), then enrich each with files + check runs + author.

    The plain pulls list sorted by updated returns almost only unmerged
    closes for curl, so merged PRs need the search endpoint.
    """
    data, _ = get(BASE + "/search/issues?q="
                  + urllib.parse.quote("type:pr repo:curl/curl is:merged")
                  + "&per_page=8&sort=updated&order=desc")
    items = data.get("items", [])
    print(f"search merged -> {data.get('total_count')} hits, taking {len(items)}")
    out = []
    for item in items:
        p, _ = get(item["pull_request"]["url"])
        try:
            rec = fetch_pr_detail(p)
        except RuntimeError as e:
            print(f"  FAILED #{p['number']}: {e} -- saving partial set and stopping")
            break
        out.append(rec)
        with open(os.path.join(DATA, "prs_eval_merged.json"), "w") as f:
            json.dump({"fetched_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                       "source": "GitHub search + REST API, unauthenticated, no key",
                       "repo": f"{REPO[0]}/{REPO[1]}",
                       "prs": out}, f, indent=2)
        time.sleep(0.5)
    return out


def search_slop_prs():
    """Search GitHub for PRs whose bodies carry obvious AI-generation markers.

    Search API is a separate bucket (10 calls/min unauthenticated).
    Returns candidate PRs; each is then fetched in full by fetch_pr_detail
    (but with its own repo, so that function is re-implemented inline here).
    """
    queries = [
        'type:pr "As an AI language model" in:body',
        'type:pr "I have implemented" "comprehensive" in:body state:closed',
    ]
    found = []
    for q in queries:
        data, _ = get(BASE + "/search/issues?q=" + urllib.parse.quote(q)
                      + "&per_page=5&sort=updated&order=desc")
        print(f"search '{q}' -> {data.get('total_count')} hits, "
              f"showing {len(data.get('items', []))}")
        for item in data.get("items", []):
            found.append(item)
    return found


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--slop", action="store_true",
                    help="also search for AI-slop showcase PRs")
    ap.add_argument("--merged", action="store_true",
                    help="fetch recently merged PRs via search API instead")
    args = ap.parse_args()
    os.makedirs(DATA, exist_ok=True)

    if args.merged:
        merged_prs = fetch_merged_prs()
        print(f"saved {len(merged_prs)} merged PRs to data/prs_eval_merged.json")
        remaining, reset = rate_limit()
        print(f"done. core remaining: {remaining}")
        return 0

    eval_prs = fetch_eval_prs()
    with open(os.path.join(DATA, "prs_eval.json"), "w") as f:
        json.dump({"fetched_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                   "source": "GitHub REST API v3, unauthenticated, no key",
                   "repo": f"{REPO[0]}/{REPO[1]}",
                   "prs": eval_prs}, f, indent=2)
    print(f"saved {len(eval_prs)} eval PRs to data/prs_eval.json")

    if args.slop:
        cands = search_slop_prs()
        out = []
        for item in cands:
            repo = item["repository_url"].rsplit("/", 2)[-2:]
            url = (f"{BASE}/repos/{repo[0]}/{repo[1]}/pulls/{item['number']}")
            try:
                p, _ = get(url)
            except RuntimeError as e:
                print(f"  skip #{item['number']} {repo}: {e}")
                continue
            # fetch_pr_detail is curl-specific; inline the generic version
            n = p["number"]
            files, _ = get(f"{BASE}/repos/{repo[0]}/{repo[1]}/pulls/{n}/files?per_page=100")
            checks, _ = get(
                f"{BASE}/repos/{repo[0]}/{repo[1]}/commits/{p['head']['sha']}"
                f"/check-runs?per_page=100")
            author, _ = get(p["user"]["url"])
            out.append({
                "repo": f"{repo[0]}/{repo[1]}",
                "number": n, "title": p.get("title") or "",
                "body": p.get("body") or "", "state": p.get("state"),
                "merged": bool(p.get("merged_at")),
                "merged_at": p.get("merged_at"), "closed_at": p.get("closed_at"),
                "created_at": p.get("created_at"), "updated_at": p.get("updated_at"),
                "html_url": p.get("html_url"), "head_sha": p["head"]["sha"],
                "additions": p.get("additions"), "deletions": p.get("deletions"),
                "changed_files": p.get("changed_files"), "commits": p.get("commits"),
                "author": {"login": p["user"]["login"],
                           "created_at": author.get("created_at"),
                           "public_repos": author.get("public_repos"),
                           "followers": author.get("followers")},
                "labels": [lab["name"] for lab in p.get("labels", [])],
                "files": [{"filename": f["filename"], "status": f["status"],
                           "additions": f["additions"], "deletions": f["deletions"],
                           "patch": f.get("patch", "")[:4000]} for f in files],
                "check_runs": [{"name": c["name"], "status": c["status"],
                                "conclusion": c.get("conclusion")}
                               for c in checks.get("check_runs", [])],
            })
            print(f"  slop candidate {repo[0]}/{repo[1]}#{n}: '{p.get('title','')[:60]}'")
            time.sleep(0.5)
        with open(os.path.join(DATA, "prs_slop.json"), "w") as f:
            json.dump({"fetched_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                       "source": "GitHub search + REST API, unauthenticated",
                       "prs": out}, f, indent=2)
        print(f"saved {len(out)} slop showcase PRs to data/prs_slop.json")

    remaining, reset = rate_limit()
    with open(os.path.join(DATA, "fetch_log.json"), "w") as f:
        json.dump({"fetched_at_utc": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()),
                   "core_remaining_after": remaining,
                   "core_reset_epoch": reset}, f, indent=2)
    print(f"done. core remaining: {remaining}")


if __name__ == "__main__":
    sys.exit(main())
