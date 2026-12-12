"""SlopGate server — Python standard library only, zero dependencies.

Run:  python3 server.py        (serves http://localhost:8001)
Then open http://localhost:8001 in a browser.

Endpoints:
  GET  /                  the maintainer queue UI (static/index.html)
  GET  /api/state         triaged queue of the bundled real PRs
  POST /api/refresh       fetch the 5 newest OPEN curl/curl PRs live and
                          triage them (uses ~21 unauthenticated GitHub API
                          calls; falls back to the bundled sample if the
                          rate limit is hit or the network fails)
  GET  /api/triage?repo=owner/name&number=N
                          triage ONE live public PR by number — the demo
                          wow moment (a judge names a PR, the gate runs it)
  GET  /api/eval          the measured eval numbers (eval/results.json)

Data honesty: the bundled queue is real public GitHub data fetched live on
2026-12-11 with no key (see data/fetch_log.json and eval/labels.json).
The UI always shows the fetch date and the origin ("sample" for the bundle,
"live" for a fresh fetch). Nothing is presented as a live PR unless it was
fetched in this session. The gate never invents a PR, an author, or a
test result.
"""
import json
import os
import re
import shutil
import subprocess
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlparse, parse_qs

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import slopgate

BASE = os.path.dirname(os.path.abspath(__file__))
DATA = os.path.join(BASE, "data")
LIVE_CACHE = os.path.join(DATA, "live_cache.json")
EVAL_RESULTS = os.path.join(BASE, "eval", "results.json")

GITHUB = "https://api.github.com"
UA = {"User-Agent": "SlopGate-Hackathon/1.0 (student hackathon prototype)",
      "Accept": "application/vnd.github+json"}
DEMO_REPO = ("curl", "curl")
LIVE_OPEN_COUNT = 5

_state = {"status": "not loaded"}


def _get_json(url, timeout=40, retries=1):
    """GET JSON with one retry.

    Fetches go through curl (not urllib) when curl is available: in this
    sandbox Python's urllib hangs on reads through the egress proxy while
    curl works, so curl is the reliable path here. If curl is missing
    (e.g. a minimal container), fall back to urllib. Either way the
    server degrades to the bundled sample on failure — the demo never
    dies because the network did.
    """
    last = None
    for attempt in range(retries + 1):
        try:
            if shutil.which("curl"):
                return _curl_json(url, timeout)
            return _urllib_json(url, timeout)
        except Exception as e:  # timeouts and transient network errors
            last = e
            print(f"GET {url} attempt {attempt + 1} failed: "
                  f"{type(e).__name__}: {e}", flush=True)
    raise last


def _curl_json(url, timeout):
    cmd = ["curl", "-sS", "-m", str(timeout),
           "-H", "User-Agent: %s" % UA["User-Agent"],
           "-H", "Accept: application/vnd.github+json",
           "-w", "\n%{http_code}", url]
    out = subprocess.run(cmd, capture_output=True, text=True,
                         timeout=timeout + 10)
    body, _, code = out.stdout.rpartition("\n")
    try:
        code = int(code.strip())
    except ValueError:
        code = 0
    if out.returncode != 0:
        raise RuntimeError("curl failed (%d): %s"
                           % (out.returncode, out.stderr.strip()[:200]))
    if code in (404, 403):
        raise urllib.error.HTTPError(url, code,
                                     "Not Found" if code == 404
                                     else "Forbidden", {}, None)
    if code != 200:
        raise RuntimeError(f"GitHub returned HTTP {code}")
    return json.loads(body)


def _urllib_json(url, timeout):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _load_json_file(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _save_json_file(path, obj):
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(obj, f)
    os.replace(tmp, path)


def _fetch_pr_detail(owner, repo, number):
    """Fetch one live PR + files + check runs + author (4 core calls)."""
    p = _get_json(f"{GITHUB}/repos/{owner}/{repo}/pulls/{number}")
    files = _get_json(
        f"{GITHUB}/repos/{owner}/{repo}/pulls/{number}/files?per_page=100")
    checks = _get_json(
        f"{GITHUB}/repos/{owner}/{repo}/commits/{p['head']['sha']}"
        f"/check-runs?per_page=100")
    author = _get_json(p["user"]["url"])
    return {
        "repo": f"{owner}/{repo}",
        "number": number,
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
        "additions": p.get("additions"),
        "deletions": p.get("deletions"),
        "changed_files": p.get("changed_files"),
        "commits": p.get("commits"),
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


def _load_bundled():
    """The real PRs fetched on 2026-12-11, with their fetch dates."""
    prs = []
    fetched = {}
    for fname in ("prs_eval.json", "prs_eval_merged.json", "prs_slop.json"):
        d = _load_json_file(os.path.join(DATA, fname))
        fetched[fname] = d["fetched_at_utc"]
        prs.extend(d["prs"])
    return prs, fetched


def build_state(prs, origin, fetched_at):
    """Triage every PR and return the queue state dict."""
    verdicts = [slopgate.triage(p) for p in prs]
    order = {"SLOP": 0, "NEEDS WORK": 1, "MERGE READY": 2, "AUTOMATED": 3}
    verdicts.sort(key=lambda v: (order[v["verdict"]],
                                 -(v["score"] or 0)))
    counts = {k: sum(1 for v in verdicts if v["verdict"] == k)
              for k in ("SLOP", "NEEDS WORK", "MERGE READY", "AUTOMATED")}
    return {
        "status": "ok",
        "origin": origin,  # "sample" | "live" | "cached"
        "fetched_at": fetched_at,
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "counts": counts,
        "total": len(verdicts),
        "weights": slopgate.WEIGHTS,
        "thresholds": {"needs_work_at": slopgate.VERDICT_NEEDS_WORK_AT,
                       "slop_at": slopgate.VERDICT_SLOP_AT},
        "queue": verdicts,
    }


def load_state(force_live=False):
    """Load state: bundled sample by default; live on refresh."""
    global _state
    if not force_live and _state.get("status") == "ok":
        return _state
    if not force_live:
        # Default to the bundled sample (the labelled 26-PR demo set).
        # data/live_cache.json is kept as a record of the last live
        # refresh, but it is NOT auto-loaded: the demo should open on
        # the labelled set, and the Refresh button is the explicit way
        # to go live.
        prs, fetched = _load_bundled()
        _state = build_state(prs, "sample", max(fetched.values()))
        return _state
    # Live refresh: check the rate limit first so we fail gracefully.
    try:
        remaining = _get_json(GITHUB + "/rate_limit")["resources"]["core"]["remaining"]
        need = 1 + LIVE_OPEN_COUNT * 4
        if remaining < need:
            raise RuntimeError(
                f"GitHub rate limit: {remaining} core calls left, need {need}. "
                f"Wait for the hourly reset, or demo on the bundled sample.")
        listed = _get_json(
            f"{GITHUB}/repos/{DEMO_REPO[0]}/{DEMO_REPO[1]}/pulls"
            f"?state=open&per_page={LIVE_OPEN_COUNT}&sort=created&direction=desc")
        prs = [_fetch_pr_detail(DEMO_REPO[0], DEMO_REPO[1], p["number"])
               for p in listed]
        fetched_at = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
        _save_json_file(LIVE_CACHE, {"prs": prs, "fetched_at": fetched_at,
                                     "repo": f"{DEMO_REPO[0]}/{DEMO_REPO[1]}"})
        _state = build_state(prs, "live", fetched_at)
        return _state
    except Exception as e:
        print("live refresh failed:", type(e).__name__, e)
        _state = {"status": "error", "error": str(e),
                  "fallback": "bundled sample still available — "
                              "reload /api/state without refresh"}
        return _state


def public_state(state):
    return state


class Handler(SimpleHTTPRequestHandler):
    def __init__(self, *a, **kw):
        super().__init__(*a, directory=os.path.join(BASE, "static"), **kw)

    def log_message(self, *a):
        pass

    def _json(self, obj, code=200):
        body = json.dumps(obj, ensure_ascii=False).encode("utf-8")
        self.send_response(code)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        global _state
        parsed = urlparse(self.path)
        qs = parse_qs(parsed.query)
        if parsed.path == "/api/state":
            self._json(public_state(load_state()))
        elif parsed.path == "/api/sample":
            # Go back to the bundled real PRs (the labelled demo set)
            # after a live refresh.
            prs, fetched = _load_bundled()
            _state = build_state(prs, "sample", max(fetched.values()))
            self._json(public_state(_state))
        elif parsed.path == "/api/eval":
            try:
                self._json(_load_json_file(EVAL_RESULTS))
            except (OSError, ValueError) as e:
                self._json({"error": f"eval results not found: {e}"}, code=500)
        elif parsed.path == "/api/triage":
            repo = qs.get("repo", [""])[0].strip()
            number = qs.get("number", [""])[0].strip()
            if not re.fullmatch(r"[A-Za-z0-9_.\-]+/[A-Za-z0-9_.\-]+", repo):
                self._json({"error": "repo must look like owner/name"}, code=400)
                return
            if not number.isdigit():
                self._json({"error": "number must be a PR number"}, code=400)
                return
            owner, name = repo.split("/")
            try:
                p = _fetch_pr_detail(owner, name, int(number))
                v = slopgate.triage(p)
                v["fetched_live_at"] = datetime.now(timezone.utc).strftime(
                    "%Y-%m-%dT%H:%M:%SZ")
                self._json(v)
            except urllib.error.HTTPError as e:
                if e.code == 404:
                    self._json({"error": f"No PR {repo}#{number} found "
                                         f"(or it is private)."}, code=404)
                elif e.code == 403:
                    self._json({"error": "GitHub rate limit hit (60 calls/hour "
                                         "without a key). Wait for the reset."},
                               code=429)
                else:
                    self._json({"error": f"GitHub returned HTTP {e.code}"},
                               code=502)
            except Exception as e:
                self._json({"error": f"{type(e).__name__}: {e}"}, code=502)
        elif parsed.path in ("/", "/index.html"):
            super().do_GET()
        else:
            super().do_GET()

    def do_POST(self):
        if urlparse(self.path).path == "/api/refresh":
            length = int(self.headers.get("Content-Length") or 0)
            if length:
                self.rfile.read(length)
            st = load_state(force_live=True)
            if st.get("status") == "error":
                # Fall back to the bundled sample so the demo never dies.
                prs, fetched = _load_bundled()
                _state = build_state(prs, "sample", max(fetched.values()))
                self._json({"status": "ok", "origin": "sample",
                            "refresh_error": st["error"],
                            "counts": _state["counts"],
                            "note": "Live refresh failed; showing the bundled "
                                    "real PRs instead. See refresh_error."})
            else:
                self._json({"status": st["status"], "origin": st["origin"],
                            "counts": st["counts"]})
        else:
            self._json({"error": "unknown endpoint"}, code=404)


if __name__ == "__main__":
    port = int(os.environ.get("PORT", "8001"))
    load_state()
    print("SlopGate running at http://localhost:%d  (origin: %s, %d PRs)"
          % (port, _state.get("origin"), _state.get("total", 0)))
    ThreadingHTTPServer(("127.0.0.1", port), Handler).serve_forever()
