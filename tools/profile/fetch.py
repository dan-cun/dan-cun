"""Fetch fresh public profile data for dan-cun into data/stats.json and data/calendar.json.

Only public repositories, public pull requests and public issues are counted, so a local
run with a user token and a CI run with the default GITHUB_TOKEN produce the same numbers.

Environment variables:
  GITHUB_TOKEN   token used for GitHub GraphQL (falls back to `gh auth token` locally)
  PROFILE_OWNER  GitHub login to profile (defaults to content.json "user")
"""
from __future__ import annotations

import datetime
import json
import os
import pathlib
import re
import subprocess
import sys
import time
import urllib.error
import urllib.request
from collections import Counter

HERE = pathlib.Path(__file__).resolve().parent
DATA = HERE / "data"
CONTENT = json.loads((HERE / "content.json").read_text(encoding="utf-8"))
LOGIN_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")
USER = os.environ.get("PROFILE_OWNER") or CONTENT.get("user") or "dan-cun"
if not LOGIN_RE.match(USER):
    raise SystemExit(f"invalid GitHub login: {USER!r}")
UA = f"{USER}-profile-updater"


def http_json(url, *, headers=None, body=None, timeout=30):
    req = urllib.request.Request(
        url,
        data=None if body is None else json.dumps(body).encode("utf-8"),
        headers={"User-Agent": UA, "Accept": "application/json", **(headers or {})},
    )
    if body is not None:
        req.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(req, timeout=timeout) as response:
        return json.loads(response.read().decode("utf-8"))


def _graphql_gh(token, query, variables=None):
    cmd = ["gh", "api", "graphql", "-f", f"query={query}"]
    for key, value in (variables or {}).items():
        if value is not None:
            cmd += ["-f", f"{key}={value}"]
    env = os.environ.copy()
    if token:
        env["GH_TOKEN"] = token
        env.pop("GITHUB_TOKEN", None)
    last_error = ""
    for attempt in range(3):
        result = subprocess.run(
            cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90, env=env
        )
        if result.returncode == 0:
            break
        last_error = result.stderr.strip()
        if attempt < 2:
            time.sleep(1.5 * (attempt + 1))
    else:
        raise RuntimeError(f"gh api graphql failed after retries: {last_error}")
    res = json.loads(result.stdout)
    if res.get("errors"):
        raise RuntimeError("GraphQL error: " + "; ".join(e.get("message", "?") for e in res["errors"]))
    return res["data"]


def graphql(token, query, variables=None):
    """Prefer the gh CLI (reliable behind proxies); fall back to plain HTTPS requests."""
    try:
        return _graphql_gh(token, query, variables)
    except FileNotFoundError:
        res = http_json(
            "https://api.github.com/graphql",
            headers={"Authorization": f"bearer {token}"},
            body={"query": query, "variables": variables or {}},
        )
        if res.get("errors"):
            raise RuntimeError("GraphQL error: " + "; ".join(e.get("message", "?") for e in res["errors"]))
        return res["data"]


def resolve_token():
    token = os.environ.get("GITHUB_TOKEN") or os.environ.get("PROFILE_TOKEN")
    if token:
        return token.strip()
    try:
        return subprocess.check_output(["gh", "auth", "token"], text=True, timeout=15).strip()
    except Exception:  # noqa: BLE001 - optional local fallback
        return None


def save(name, obj):
    DATA.mkdir(parents=True, exist_ok=True)
    (DATA / name).write_text(json.dumps(obj, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def warn(msg):
    print(f"::warning::{msg}" if os.environ.get("GITHUB_ACTIONS") else f"warning: {msg}", file=sys.stderr)


OVERVIEW_QUERY = """
query($login: String!) {
  user(login: $login) {
    login
    name
    createdAt
    followers { totalCount }
    following { totalCount }
    pinnedItems(first: 6, types: REPOSITORY) {
      nodes {
        ... on Repository {
          nameWithOwner
          name
          description
          url
          stargazerCount
          forkCount
          primaryLanguage { name }
        }
      }
    }
    repositories(first: 100, ownerAffiliations: OWNER, privacy: PUBLIC, isFork: false, orderBy: {field: STARGAZERS, direction: DESC}) {
      nodes {
        nameWithOwner
        name
        stargazerCount
        forkCount
        languages(first: 10) { edges { size node { name } } }
      }
    }
    contributionsCollection { contributionYears }
  }
  issuesOpened: search(query: "author:%(user)s is:issue is:public", type: ISSUE) { issueCount }
  prsOpened: search(query: "author:%(user)s is:pr is:public", type: ISSUE) { issueCount }
  openPrs: search(query: "author:%(user)s is:pr is:open is:public", type: ISSUE) { issueCount }
  mergedPrs: search(query: "author:%(user)s is:pr is:merged is:public", type: ISSUE) { issueCount }
}
""" % {"user": USER}


def years_query(years):
    parts = []
    for year in years:
        parts.append(
            f"""
    y{year}: contributionsCollection(from: "{year}-01-01T00:00:00Z", to: "{year}-12-31T23:59:59Z") {{
      totalCommitContributions
      contributionCalendar {{ totalContributions weeks {{ contributionDays {{ date contributionCount }} }} }}
    }}"""
        )
    return "query($login: String!) {\n  user(login: $login) {" + "".join(parts) + "\n  }\n}"


MERGED_PRS_QUERY = """
query($login: String!, $cursor: String) {
  user(login: $login) {
    pullRequests(states: MERGED, first: 100, after: $cursor, orderBy: {field: CREATED_AT, direction: DESC}) {
      totalCount
      pageInfo { hasNextPage endCursor }
      nodes {
        number
        title
        url
        mergedAt
        repository {
          nameWithOwner
          isPrivate
          url
          stargazerCount
          forkCount
          primaryLanguage { name }
        }
      }
    }
  }
}
"""


def collect_public_merged_prs(pages):
    """Keep only PRs in public repositories and verify that pagination was complete."""
    prs, seen = [], set()
    declared_total = None
    seen_all = 0
    for data in pages:
        block = data["user"]["pullRequests"]
        if declared_total is None:
            declared_total = block["totalCount"]
        elif declared_total != block["totalCount"]:
            raise RuntimeError("merged PR total changed while paginating")
        for node in block["nodes"]:
            if not node or not node.get("mergedAt"):
                continue
            repo = node["repository"]
            key = f"{repo['nameWithOwner']}#{node['number']}"
            if key in seen:
                raise RuntimeError(f"duplicate merged PR while paginating: {key}")
            seen.add(key)
            seen_all += 1
            if repo.get("isPrivate"):
                continue
            prs.append(
                {
                    "repo": repo["nameWithOwner"],
                    "repo_url": repo["url"],
                    "repo_stars": repo["stargazerCount"],
                    "repo_forks": repo["forkCount"],
                    "number": node["number"],
                    "title": node["title"],
                    "url": node["url"],
                    "merged_at": node["mergedAt"],
                }
            )
    if declared_total is None:
        raise RuntimeError("no merged PR data returned")
    if declared_total != seen_all:
        raise RuntimeError(f"incomplete merged PR history: expected {declared_total}, parsed unique {seen_all}")
    prs.sort(key=lambda item: (item["merged_at"], item["repo"], item["number"]))
    return prs


def fetch_merged_prs(token):
    prs, pages, cursor = [], [], None
    while True:
        page = graphql(token, MERGED_PRS_QUERY, {"login": USER, "cursor": cursor})
        pages.append(page)
        block = page["user"]["pullRequests"]
        if not block["pageInfo"]["hasNextPage"]:
            break
        cursor = block["pageInfo"]["endCursor"]
    prs = collect_public_merged_prs(pages)
    return prs


def streaks(days, today):
    """days: {date: count}. Current streak may end yesterday if today has no contributions yet."""
    dates = sorted(d for d in days if d <= today)
    longest = run = 0
    for day in dates:
        run = run + 1 if days[day] > 0 else 0
        longest = max(longest, run)
    current, day = 0, today
    if days.get(day, 0) == 0:
        day -= datetime.timedelta(days=1)
    while days.get(day, 0) > 0:
        current += 1
        day -= datetime.timedelta(days=1)
    return current, longest


def fetch_github(token, today):
    data = graphql(token, OVERVIEW_QUERY, {"login": USER})
    u = data["user"]
    if not u:
        raise RuntimeError(f"GitHub user not found: {USER}")
    years = sorted(set(u["contributionsCollection"]["contributionYears"]) | {today.year})
    ydata = graphql(token, years_query(years), {"login": USER})["user"]

    days, commits_all, contribs_all = {}, 0, 0
    for year in years:
        block = ydata[f"y{year}"]
        commits_all += block["totalCommitContributions"]
        contribs_all += block["contributionCalendar"]["totalContributions"]
        for week in block["contributionCalendar"]["weeks"]:
            for day in week["contributionDays"]:
                days[datetime.date.fromisoformat(day["date"])] = day["contributionCount"]
    current, longest = streaks(days, today)

    # Last 53 weeks, starting on a Sunday like GitHub's own contribution graph (feeds the city).
    start = today - datetime.timedelta(weeks=52)
    start -= datetime.timedelta(days=(start.weekday() + 1) % 7)
    calendar = [
        [day.isoformat(), days.get(day, 0)]
        for day in (start + datetime.timedelta(days=i) for i in range((today - start).days + 1))
    ]
    contribs_12mo = sum(count for _, count in calendar)

    merged_prs = fetch_merged_prs(token)
    by_repo_counter = Counter(pr["repo"] for pr in merged_prs)
    merged_by_repo = [
        {"repo": repo, "count": count}
        for repo, count in sorted(by_repo_counter.items(), key=lambda kv: (-kv[1], kv[0].casefold()))
    ]
    merged_repo_meta = {}
    for pr in merged_prs:
        merged_repo_meta.setdefault(
            pr["repo"],
            {"stars": pr["repo_stars"], "forks": pr["repo_forks"], "url": pr["repo_url"]},
        )
    apache_repos = sum(1 for item in merged_by_repo if item["repo"].startswith("apache/"))

    repos = [node for node in u["repositories"]["nodes"] if node]
    languages = {}
    for repo in repos:
        for edge in repo["languages"]["edges"]:
            name = edge["node"]["name"]
            languages[name] = languages.get(name, 0) + edge["size"]

    pinned = []
    for node in u["pinnedItems"]["nodes"]:
        if not node or not node.get("nameWithOwner"):
            continue
        full_name = node["nameWithOwner"]
        meta = merged_repo_meta.get(full_name, {})
        pinned.append(
            {
                "full_name": full_name,
                "name": node["name"],
                "description": node.get("description"),
                "url": node["url"],
                "stars": node["stargazerCount"],
                "forks": node["forkCount"],
                "language": (node.get("primaryLanguage") or {}).get("name"),
                "merged_prs": by_repo_counter.get(full_name, 0),
            }
        )

    merged_total = len(merged_prs)
    search_merged = data["mergedPrs"]["issueCount"]
    if search_merged != merged_total:
        warn(f"search merged PR count {search_merged} differs from paginated public list {merged_total}; using list")

    this_year = ydata.get(f"y{today.year}", {})
    stats = {
        "updated": today.isoformat(),
        "year": today.year,
        "created_at": u["createdAt"],
        "followers": u["followers"]["totalCount"],
        "following": u["following"]["totalCount"],
        "public_repos": len(repos),
        "stars": sum(repo["stargazerCount"] for repo in repos),
        "forks": sum(repo["forkCount"] for repo in repos),
        "prs": data["prsOpened"]["issueCount"],
        "prs_merged": merged_total,
        "open_prs": data["openPrs"]["issueCount"],
        "issues_opened": data["issuesOpened"]["issueCount"],
        "merged_prs": merged_total,
        "apache_repos": apache_repos,
        "merged_repo_count": len(merged_by_repo),
        "merged_by_repo": merged_by_repo,
        "pinned": pinned,
        "repo_stars": {repo["name"]: repo["stargazerCount"] for repo in repos},
        "languages": dict(sorted(languages.items(), key=lambda kv: -kv[1])),
        "commits_year": this_year.get("totalCommitContributions", 0),
        "commits_all": commits_all,
        "contributions_12mo": contribs_12mo,
        "contributions_year": ydata[f"y{today.year}"]["contributionCalendar"]["totalContributions"],
        "contributions_all": contribs_all,
        "streak_current": current,
        "streak_longest": longest,
        "_calendar": calendar,
    }
    return stats


def main():
    today = datetime.datetime.now(datetime.timezone.utc).date()
    token = resolve_token()
    if not token:
        warn("No GitHub token available (set GITHUB_TOKEN or run `gh auth login`)")
        if (DATA / "stats.json").exists() and (DATA / "calendar.json").exists():
            print("kept previous data")
            return
        sys.exit(1)
    try:
        stats = fetch_github(token, today)
    except Exception as exc:  # noqa: BLE001 - keep last good snapshot when GitHub hiccups
        warn(f"GitHub fetch failed: {exc}")
        if (DATA / "stats.json").exists() and (DATA / "calendar.json").exists():
            print("kept previous data")
            return
        raise
    calendar = stats.pop("_calendar")
    save("calendar.json", calendar)
    save("stats.json", stats)
    print(
        f"github: ok — {stats['merged_prs']} public merged PRs, {stats['apache_repos']} Apache repos, "
        f"{stats['issues_opened']} issues, {stats['contributions_12mo']} contributions (12 mo)"
    )


if __name__ == "__main__":
    main()
