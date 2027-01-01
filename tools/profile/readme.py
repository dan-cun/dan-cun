"""Updates dynamic alt text in README.md from data/*.json and content.json.

Usage:
  python tools/profile/readme.py          # rewrite dynamic alt attributes
  python tools/profile/readme.py --check  # exit non-zero when README.md is stale
"""
from __future__ import annotations

import argparse
import datetime
import html
import json
import pathlib
import re
import sys

HERE = pathlib.Path(__file__).resolve().parent
README = HERE.parent.parent / "README.md"
DATA = HERE / "data"
CONTENT = json.loads((HERE / "content.json").read_text(encoding="utf-8"))
USER = CONTENT.get("user", "dan-cun")


def esc_attr(value: str) -> str:
    return html.escape(value, quote=True)


def fmt(n) -> str:
    return "—" if n is None else f"{n:,}"


def merged_count(stats, repo):
    for item in stats.get("merged_by_repo", []):
        if item.get("repo") == repo:
            return int(item.get("count", 0))
    return 0


def pinned_meta(stats, repo):
    entry = next((item for item in stats.get("pinned", []) if item.get("full_name") == repo), None)
    if entry:
        return int(entry.get("merged_prs", 0)), int(entry.get("stars", 0)), int(entry.get("forks", 0))
    return merged_count(stats, repo), 0, 0


def format_handle(template, stats):
    values = {
        "merged_prs": stats.get("merged_prs", 0),
        "skywalking": merged_count(stats, "apache/skywalking"),
        "shenyu": merged_count(stats, "apache/shenyu"),
    }
    out = template
    for key, value in values.items():
        out = out.replace("{" + key + "}", str(value))
    return out


def spread_items(stats):
    merged = stats.get("merged_by_repo", [])
    total = sum(int(item.get("count", 0)) for item in merged)
    if total <= 0:
        return []
    top = merged[:5]
    other = total - sum(int(item.get("count", 0)) for item in top)
    display = CONTENT.get("repo_display", {})
    items = []
    for item in top:
        repo = item["repo"]
        label = display.get(repo, repo.split("/")[-1])
        if len(label) > 18:
            label = label[:17].rstrip() + "…"
        items.append((label, int(item["count"]) / total))
    if other > 0:
        items.append(("Other", other / total))
    return items[:6]


def header_alt(stats):
    header = CONTENT["header"]
    summary = " ".join("".join(segment["text"] for segment in line) for line in header["lines"])
    sky = merged_count(stats, "apache/skywalking")
    shenyu = merged_count(stats, "apache/shenyu")
    return (
        f"{header['name']} — {summary}. "
        f"{fmt(stats.get('merged_prs'))} public merged pull requests across {fmt(stats.get('apache_repos'))} Apache projects, "
        f"including {fmt(sky)} in Apache SkyWalking and {fmt(shenyu)} in Apache ShenYu."
    )


def stats_alt(stats):
    sky = merged_count(stats, "apache/skywalking")
    shenyu = merged_count(stats, "apache/shenyu")
    parts = [
        f"{fmt(stats.get('merged_prs'))} public merged pull requests across {fmt(stats.get('apache_repos'))} Apache projects "
        f"and {fmt(stats.get('merged_repo_count'))} public repositories",
        f"{fmt(sky)} in Apache SkyWalking",
        f"{fmt(shenyu)} in Apache ShenYu",
        f"{fmt(stats.get('issues_opened'))} issues opened",
        f"{fmt(stats.get('contributions_12mo'))} contributions in the last 12 months",
        f"current streak {fmt(stats.get('streak_current'))} days",
        f"{fmt(stats.get('public_repos'))} public repositories",
    ]
    spread = ", ".join(f"{label} {share*100:.1f}%" for label, share in spread_items(stats))
    return "Stats: " + "; ".join(parts) + ". Open-source spread: " + spread + "."


def city_alt(calendar):
    total = sum(count for _, count in calendar)
    busiest = max(calendar, key=lambda pair: pair[1]) if calendar else None
    active_days = sum(1 for _, count in calendar if count > 0)
    text = (
        "Contribution city: an isometric night skyline with one building per day of the last year. "
        f"{total:,} public contributions across {active_days} active days"
    )
    if busiest and busiest[1]:
        day = datetime.date.fromisoformat(busiest[0])
        text += f", busiest day {day:%B} {day.day} with {busiest[1]}"
    return text + "."


def card_alt(project, stats):
    display = project["display"]
    merged, stars, forks = pinned_meta(stats, project["repo"])
    works = "; ".join(f"#{item['number']} {item['text']}" for item in project.get("work", [])[:3])
    return (
        f"{display}: {project['desc']} Selected merged work: {works}. "
        f"{merged} merged pull requests by {USER}; project scale {stars} stars and {forks} forks; stack: {project['stack']}."
    )


def link_alt(link, stats):
    handle = format_handle(link["handle"], stats)
    return f"{link['label']}: {handle} — {link['url']}"


def expected_alts(stats, calendar):
    alts = {
        "assets/header.svg": header_alt(stats),
        "assets/stats.svg": stats_alt(stats),
        "assets/links.svg": "Links",
    }
    if calendar is not None:
        alts["assets/contribution-city.svg"] = city_alt(calendar)
    for project in CONTENT.get("pinned", []):
        alts[f"assets/card-{project['slug']}.svg"] = card_alt(project, stats)
    for link in CONTENT.get("links", []):
        alts[f"assets/links/{link['id']}.svg"] = link_alt(link, stats)
    return alts


def apply_alts(text, alts):
    for asset, alt in alts.items():
        pattern = re.compile(r'(<img\b[^>]*\bsrc="\./' + re.escape(asset) + r'"[^>]*?\balt=")[^"]*(")')
        text, count = pattern.subn(lambda match, value=esc_attr(alt): match.group(1) + value + match.group(2), text)
        if count != 1:
            raise SystemExit(f"error: README.md needs exactly one <img> with src='./{asset}' and alt, found {count}")
    return text


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="verify README.md is up to date without writing")
    args = parser.parse_args(argv)
    stats = json.loads((DATA / "stats.json").read_text(encoding="utf-8"))
    calendar_path = DATA / "calendar.json"
    calendar = json.loads(calendar_path.read_text(encoding="utf-8")) if calendar_path.exists() else None
    original = README.read_text(encoding="utf-8")
    updated = apply_alts(original, expected_alts(stats, calendar))
    if args.check:
        if updated != original:
            print("error: README.md dynamic alt text is out of date; run tools/profile/readme.py", file=sys.stderr)
            return 1
        print("README dynamic alt text is up to date")
        return 0
    README.write_text(updated, encoding="utf-8")
    print("README updated")
    return 0


if __name__ == "__main__":
    sys.exit(main())
