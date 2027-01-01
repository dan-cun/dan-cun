#!/usr/bin/env python3
"""Fetch live GitHub data for the dan-cun profile README into data/snapshot.json."""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_OWNER = "dan-cun"
LOGIN_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,38})$")


def gh_graphql(
    query: str, paginate: bool = False, fields: dict[str, str] | None = None
) -> list[dict]:
    cmd = ["gh", "api", "graphql"]
    if paginate:
        cmd += ["--paginate", "--slurp"]
    cmd += ["-f", f"query={query}"]
    for key, value in (fields or {}).items():
        cmd += ["-f", f"{key}={value}"]
    result = subprocess.run(
        cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120
    )
    if result.returncode != 0:
        raise RuntimeError(f"gh api graphql failed: {result.stderr.strip()}")
    try:
        payload = json.loads(result.stdout)
    except json.JSONDecodeError as exc:
        raise RuntimeError(f"gh api graphql returned invalid JSON: {exc}") from exc
    pages = payload if isinstance(payload, list) else [payload]
    for page in pages:
        if page.get("errors"):
            raise RuntimeError(f"GraphQL errors: {page['errors']}")
    return pages


def overview_query(owner: str) -> str:
    return f"""
query {{
  user(login: "{owner}") {{
    login
    name
    bio
    avatarUrl
    url
    createdAt
    followers {{ totalCount }}
    following {{ totalCount }}
    pinnedItems(first: 6, types: REPOSITORY) {{
      nodes {{
        ... on Repository {{
          nameWithOwner
          name
          description
          url
          homepageUrl
          stargazerCount
          forkCount
          isFork
          updatedAt
          primaryLanguage {{ name color }}
          defaultBranchRef {{ name }}
        }}
      }}
    }}
    repositories(first: 100, ownerAffiliations: OWNER, privacy: PUBLIC, isFork: false, orderBy: {{field: STARGAZERS, direction: DESC}}) {{
      totalCount
      nodes {{
        nameWithOwner
        name
        description
        url
        homepageUrl
        stargazerCount
        forkCount
        primaryLanguage {{ name color }}
        pushedAt
        createdAt
      }}
    }}
    contributionsCollection {{
      contributionCalendar {{ totalContributions }}
      totalCommitContributions
      totalPullRequestContributions
      totalIssueContributions
    }}
  }}
  issuesOpened: search(query: "author:{owner} is:issue is:public", type: ISSUE) {{ issueCount }}
  prsOpened: search(query: "author:{owner} is:pr is:public", type: ISSUE) {{ issueCount }}
  openPrs: search(query: "author:{owner} is:pr is:open is:public", type: ISSUE) {{ issueCount }}
}}
"""


MERGED_PRS_QUERY = """
query($login: String!, $endCursor: String) {
  user(login: $login) {
    pullRequests(states: MERGED, first: 100, after: $endCursor, orderBy: {field: CREATED_AT, direction: DESC}) {
      totalCount
      pageInfo { hasNextPage endCursor }
      nodes {
        number
        title
        url
        mergedAt
        createdAt
        additions
        deletions
        changedFiles
        repository {
          nameWithOwner
          isPrivate
          url
          stargazerCount
          forkCount
          primaryLanguage { name color }
        }
      }
    }
  }
}
"""


def normalize_repo(node: dict, *, pinned: bool = False) -> dict:
    lang = node.get("primaryLanguage") or {}
    return {
        "full_name": node["nameWithOwner"],
        "name": node["name"],
        "description": node.get("description"),
        "url": node["url"],
        "homepage": node.get("homepageUrl"),
        "stars": node["stargazerCount"],
        "forks": node["forkCount"],
        "language": lang.get("name"),
        "language_color": lang.get("color"),
        "is_fork": bool(node.get("isFork")),
        "updated_at": node.get("updatedAt"),
        "default_branch": ((node.get("defaultBranchRef") or {}).get("name")),
    }


def collect_public_merged_prs(pages: list[dict]) -> list[dict]:
    """Flatten paginated merged PR pages, keeping only PRs in public repositories.

    Local runs use a user token that can see private repositories, while the CI
    GITHUB_TOKEN only sees public ones. Filtering here keeps both consistent and
    prevents private-repo activity from leaking into the public profile.
    """
    prs: list[dict] = []
    declared_total = None
    seen_all = 0
    seen: set[str] = set()
    for page in pages:
        block = page["data"]["user"]["pullRequests"]
        if declared_total is None:
            declared_total = block["totalCount"]
        elif declared_total != block["totalCount"]:
            raise RuntimeError("merged PR total changed while paginating")
        for node in block["nodes"]:
            if not node or not node.get("mergedAt"):
                continue
            repo_node = node["repository"]
            repo = repo_node["nameWithOwner"]
            key = f"{repo}#{node['number']}"
            if key in seen:
                raise RuntimeError(f"duplicate merged PR while paginating: {key}")
            seen.add(key)
            seen_all += 1
            if repo_node.get("isPrivate"):
                continue
            prs.append(
                {
                    "repo": repo,
                    "repo_url": repo_node["url"],
                    "repo_stars": repo_node["stargazerCount"],
                    "repo_forks": repo_node["forkCount"],
                    "repo_language": (repo_node.get("primaryLanguage") or {}).get("name"),
                    "number": node["number"],
                    "title": node["title"],
                    "url": node["url"],
                    "merged_at": node["mergedAt"],
                    "created_at": node["createdAt"],
                    "additions": node["additions"],
                    "deletions": node["deletions"],
                    "changed_files": node["changedFiles"],
                }
            )
        if block["pageInfo"]["hasNextPage"] is False:
            break
    if declared_total is None:
        raise RuntimeError("no merged PR data returned")
    if declared_total != seen_all:
        raise RuntimeError(
            f"incomplete merged PR history: expected {declared_total}, parsed unique {seen_all}"
        )
    prs.sort(key=lambda item: (item["merged_at"], item["repo"], item["number"]))
    return prs


def build_snapshot(owner: str, now: datetime | None = None) -> dict:
    if not LOGIN_RE.match(owner):
        raise ValueError(f"invalid GitHub login: {owner!r}")

    overview_pages = gh_graphql(overview_query(owner), paginate=False)
    data = overview_pages[0]["data"]
    user = data.get("user")
    if not user:
        raise RuntimeError(f"GitHub user not found: {owner}")

    pr_pages = gh_graphql(MERGED_PRS_QUERY, paginate=True, fields={"login": owner})
    prs = collect_public_merged_prs(pr_pages)

    pinned_nodes = [
        node
        for node in (((user.get("pinnedItems") or {}).get("nodes")) or [])
        if node and node.get("nameWithOwner")
    ]
    if not pinned_nodes:
        raise RuntimeError(f"{owner} has no public pinned repositories")

    repo_counts = Counter(pr["repo"] for pr in prs)
    repos_by_name = {}
    for pr in prs:
        repos_by_name.setdefault(pr["repo"], pr)
    merged_repositories = []
    for full_name, count in sorted(
        repo_counts.items(), key=lambda kv: (-kv[1], kv[0].casefold())
    ):
        sample = repos_by_name[full_name]
        dates = sorted(pr["merged_at"][:10] for pr in prs if pr["repo"] == full_name)
        merged_repositories.append(
            {
                "repo": full_name,
                "count": count,
                "url": sample["repo_url"],
                "stars": sample["repo_stars"],
                "forks": sample["repo_forks"],
                "language": sample["repo_language"],
                "is_apache": full_name.startswith("apache/"),
                "first_merged": dates[0],
                "last_merged": dates[-1],
            }
        )

    apache_repos = sum(1 for repo in merged_repositories if repo["is_apache"])
    cc = user["contributionsCollection"]

    snapshot = {
        "schema": 1,
        "fetched_at": (now or datetime.now(timezone.utc)).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "owner": user["login"],
        "profile": {
            "login": user["login"],
            "name": user.get("name"),
            "bio": user.get("bio"),
            "avatar_url": user["avatarUrl"],
            "url": user["url"],
            "created_at": user["createdAt"],
            "followers": user["followers"]["totalCount"],
            "following": user["following"]["totalCount"],
        },
        "stats": {
            "merged_prs": len(prs),
            "open_prs": data["openPrs"]["issueCount"],
            "prs_opened": data["prsOpened"]["issueCount"],
            "issues_opened": data["issuesOpened"]["issueCount"],
            "apache_repos": apache_repos,
            "contribution_repos": len(merged_repositories),
            "contributions_12mo": cc["contributionCalendar"]["totalContributions"],
            "commits_12mo": cc["totalCommitContributions"],
            "pr_contributions_12mo": cc["totalPullRequestContributions"],
            "issue_contributions_12mo": cc["totalIssueContributions"],
        },
        "pinned": [normalize_repo(node, pinned=True) for node in pinned_nodes],
        "merged_prs": prs,
        "merged_repositories": merged_repositories,
        "own_repos": [
            normalize_repo(node)
            for node in (((user.get("repositories") or {}).get("nodes")) or [])
            if node and node.get("nameWithOwner")
        ],
    }
    return snapshot


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--owner",
        default=os.environ.get("PROFILE_OWNER")
        or os.environ.get("GITHUB_REPOSITORY_OWNER")
        or DEFAULT_OWNER,
    )
    parser.add_argument("--out", default=str(ROOT / "data" / "snapshot.json"))
    args = parser.parse_args()

    snapshot = build_snapshot(args.owner)
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(
        json.dumps(snapshot, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    stats = snapshot["stats"]
    print(
        "snapshot: "
        f"{stats['merged_prs']} merged PRs, "
        f"{stats['apache_repos']} Apache repos, "
        f"{stats['issues_opened']} issues, "
        f"{len(snapshot['pinned'])} pinned, "
        f"{len(snapshot['own_repos'])} own public repos"
    )
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # noqa: BLE001 - report a concise CI error
        print(f"fetch_data failed: {exc}", file=sys.stderr)
        sys.exit(1)
