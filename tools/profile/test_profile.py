#!/usr/bin/env python3
"""Tests for the adapted console profile: fetcher filters, renderer output and README consistency."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from xml.etree import ElementTree as ET

HERE = Path(__file__).resolve().parent
ROOT = HERE.parent.parent
sys.path.insert(0, str(HERE))

import fetch  # noqa: E402
import readme  # noqa: E402

CONTENT = json.loads((HERE / "content.json").read_text(encoding="utf-8"))
STATS = json.loads((HERE / "data" / "stats.json").read_text(encoding="utf-8"))
CALENDAR = json.loads((HERE / "data" / "calendar.json").read_text(encoding="utf-8"))
README_TEXT = (ROOT / "README.md").read_text(encoding="utf-8")


class FetchTests(unittest.TestCase):
    @staticmethod
    def node(number, repo, private=False):
        return {
            "number": number,
            "title": f"PR {number}",
            "url": f"https://github.com/{repo}/pull/{number}",
            "mergedAt": "2026-12-20T10:00:00Z",
            "repository": {
                "nameWithOwner": repo,
                "isPrivate": private,
                "url": f"https://github.com/{repo}",
                "stargazerCount": 10,
                "forkCount": 1,
                "primaryLanguage": {"name": "Java"},
            },
        }

    @staticmethod
    def page(nodes, total, has_next=False):
        return {
            "user": {
                "pullRequests": {
                    "totalCount": total,
                    "pageInfo": {"hasNextPage": has_next, "endCursor": "cursor"},
                    "nodes": nodes,
                }
            }
        }

    def test_private_repo_prs_are_filtered(self):
        pages = [self.page([self.node(1, "apache/skywalking"), self.node(2, "private/repo", True)], total=2)]
        prs = fetch.collect_public_merged_prs(pages)
        self.assertEqual([(pr["repo"], pr["number"]) for pr in prs], [("apache/skywalking", 1)])

    def test_incomplete_or_duplicate_pages_raise(self):
        with self.assertRaises(RuntimeError):
            fetch.collect_public_merged_prs([self.page([self.node(1, "apache/a")], total=2)])
        duplicate = [self.page([self.node(1, "apache/a"), self.node(1, "apache/a")], total=2)]
        with self.assertRaises(RuntimeError):
            fetch.collect_public_merged_prs(duplicate)

    def test_paginated_mixed_nodes(self):
        pages = [
            self.page([self.node(1, "apache/a"), self.node(2, "private/x", True)], total=3, has_next=True),
            self.page([self.node(3, "apache/b")], total=3, has_next=False),
        ]
        self.assertEqual([pr["number"] for pr in fetch.collect_public_merged_prs(pages)], [1, 3])


class ContentTests(unittest.TestCase):
    def test_content_shape(self):
        self.assertEqual(CONTENT["user"], "dan-cun")
        self.assertEqual(len(CONTENT["pinned"]), 2)
        self.assertEqual([p["repo"] for p in CONTENT["pinned"]], ["apache/skywalking", "apache/shenyu"])
        self.assertEqual(len(CONTENT["links"]), 5)
        for project in CONTENT["pinned"]:
            self.assertGreaterEqual(len(project["work"]), 3)
            for item in project["work"]:
                self.assertLessEqual(len(item["text"]), 46, item["text"])
            self.assertLessEqual(len(project["tag"]), 40)

    def test_stats_are_public_and_consistent(self):
        stats = STATS
        self.assertEqual(stats["merged_prs"], stats["prs_merged"])
        self.assertEqual(stats["merged_prs"], sum(item["count"] for item in stats["merged_by_repo"]))
        self.assertNotIn("hackathon_wins", stats)
        self.assertNotIn("dev", stats)
        self.assertGreater(stats["contributions_12mo"], 0)
        self.assertEqual(sum(count for _, count in CALENDAR), stats["contributions_12mo"])
        self.assertNotIn("noxlys/Chiron-Agent", {item["repo"] for item in stats["merged_by_repo"]})


class RenderTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.out = Path(cls._tmp.name) / "assets"
        env = {**os.environ, "PYTHONIOENCODING": "utf-8"}
        subprocess.run(
            [sys.executable, str(HERE / "render.py"), "--out", str(cls.out)],
            check=True,
            env=env,
            capture_output=True,
            text=True,
            encoding="utf-8",
        )
        cls.files = {p.relative_to(cls.out).as_posix(): p for p in cls.out.rglob("*.svg")}

    def test_expected_assets_and_xml_validity(self):
        expected = {
            "header.svg",
            "footer.svg",
            "links.svg",
            "stats.svg",
            "contribution-city.svg",
            "projects.svg",
            "stack.svg",
            "card-skywalking.svg",
            "card-shenyu.svg",
            "links/github.svg",
            "links/merged-prs.svg",
            "links/skywalking.svg",
            "links/shenyu.svg",
            "links/say-hi.svg",
        }
        self.assertEqual(set(self.files), expected)
        for name, path in self.files.items():
            svg = path.read_text(encoding="utf-8")
            ET.fromstring(svg)
            self.assertIn('role="img"', svg, name)
            self.assertIn('aria-labelledby="t d"', svg, name)
            self.assertIn("prefers-reduced-motion:reduce", svg, name)
            self.assertIn("data:font/woff2;base64,", svg, name)
            for forbidden in ("GIORGI", "PILOTRONICA", "hackathon", "dev.to", "George"):
                self.assertNotIn(forbidden, svg, f"{name} still mentions {forbidden}")
            self.assertNotIn("feGaussianBlur", svg, f"{name} still uses heavy glow filters")

    def test_stats_and_spread_reflect_live_data(self):
        stats_svg = self.files["stats.svg"].read_text(encoding="utf-8")
        sky = fetch_count = next(i["count"] for i in STATS["merged_by_repo"] if i["repo"] == "apache/skywalking")
        shenyu = next(i["count"] for i in STATS["merged_by_repo"] if i["repo"] == "apache/shenyu")
        for value in (STATS["merged_prs"], STATS["apache_repos"], sky, shenyu, STATS["issues_opened"]):
            self.assertIn(f">{value}<", stats_svg)
        self.assertIn("OPEN-SOURCE SPREAD", stats_svg)
        self.assertIn(f"{STATS['merged_prs']} public PRs", self.files["links/merged-prs.svg"].read_text(encoding="utf-8"))
        self.assertIn(f"{sky} merged", self.files["links/skywalking.svg"].read_text(encoding="utf-8"))
        self.assertIn(f"{shenyu} merged", self.files["links/shenyu.svg"].read_text(encoding="utf-8"))

    def test_pinned_cards_show_real_work(self):
        sky = self.files["card-skywalking.svg"].read_text(encoding="utf-8")
        shenyu = self.files["card-shenyu.svg"].read_text(encoding="utf-8")
        for svg, repo, project in (
            (sky, "apache/skywalking", CONTENT["pinned"][0]),
            (shenyu, "apache/shenyu", CONTENT["pinned"][1]),
        ):
            count = next(i["count"] for i in STATS["merged_by_repo"] if i["repo"] == repo)
            self.assertIn(f"{count} merged", svg)
            self.assertIn("SELECTED MERGED WORK", svg)
            for item in project["work"]:
                self.assertIn(f"#{item['number']}", svg)
        self.assertNotIn("Notion", sky + shenyu)
        self.assertNotIn("Kotlin", sky + shenyu)

    def test_links_buttons_have_targets_in_readme(self):
        for link in CONTENT["links"]:
            self.assertIn(f'assets/links/{link["id"]}.svg', README_TEXT)
            self.assertIn(f'href="{link["url"]}"', README_TEXT)


class ReadmeTests(unittest.TestCase):
    def test_readme_references_existing_assets_and_no_stale_sections(self):
        self.assertNotIn("writing:start", README_TEXT)
        self.assertNotIn("dev.to", README_TEXT)
        self.assertNotIn("hackathon", README_TEXT.lower())
        self.assertNotIn('alt="pending"', README_TEXT)
        for rel in __import__("re").findall(r'(?:src|href)="\./(assets/[^"]+)"', README_TEXT):
            self.assertTrue((ROOT / rel).exists(), f"README references missing asset: {rel}")
        self.assertIn("George Kobaidze's profile template", README_TEXT)
        self.assertIn("(MIT)", README_TEXT)

    def test_dynamic_alts_are_current_and_idempotent(self):
        self.assertEqual(readme.main(["--check"]), 0)
        alts = readme.expected_alts(STATS, CALENDAR)
        updated = readme.apply_alts(README_TEXT, alts)
        self.assertEqual(updated, README_TEXT)
        for asset in ("assets/header.svg", "assets/stats.svg", "assets/contribution-city.svg",
                      "assets/card-skywalking.svg", "assets/card-shenyu.svg", "assets/links/github.svg"):
            self.assertIn(asset, alts)
            self.assertTrue(alts[asset])

    def test_check_detects_drift(self):
        stale = README_TEXT.replace("Stats:", "Stats: ", 1) if "Stats:" in README_TEXT else README_TEXT + " "
        updated = readme.apply_alts(stale, readme.expected_alts(STATS, CALENDAR))
        self.assertNotEqual(updated, stale)


if __name__ == "__main__":
    unittest.main(verbosity=2)
