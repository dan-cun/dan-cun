#!/usr/bin/env python3
"""Tests for the profile generator: live-data resilience, trace windowing, assets and README."""
from __future__ import annotations

import copy
import json
import re
import sys
import tempfile
import unittest
from datetime import date, timedelta
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(Path(__file__).resolve().parent))

import generate as gen  # noqa: E402
import fetch_data as fetch  # noqa: E402


def load() -> tuple[dict, dict, dict]:
    snapshot = json.loads(gen.SNAPSHOT_PATH.read_text(encoding="utf-8"))
    content = json.loads(gen.CONTENT_PATH.read_text(encoding="utf-8"))
    return snapshot, content, gen.prepare(snapshot, content)


def asset_parts(ctx: dict) -> list[str]:
    parts = ["hero"]
    for index in range(1, len(ctx["projects"]) + 1):
        parts.append(f"card-{index}")
        parts.append(f"card-{index}-footer")
    parts += ["trace", "cta"]
    return parts


def bar_widths(svg: str) -> list[float]:
    return [float(value) for value in re.findall(r'class="bar"[^>]*?width="([0-9.]+)"', svg)]


class DataTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.snapshot, cls.content, cls.ctx = load()

    def test_snapshot_stats_match_merged_prs(self) -> None:
        stats = self.snapshot["stats"]
        trace = self.ctx["trace"]
        merged = self.snapshot["merged_prs"]
        self.assertEqual(stats["merged_prs"], len(merged))
        self.assertEqual(trace["all_time_total"], len(merged))
        self.assertEqual(trace["window_total"], sum(trace["totals"]))
        self.assertEqual(trace["window_total"], sum(entry["total"] for entry in trace["bins"]))
        self.assertEqual(trace["window_total"] + trace["older_total"], len(merged))
        self.assertEqual(self.snapshot["owner"], self.ctx["owner"])

    def test_trace_invariants_for_any_bucket_mode(self) -> None:
        trace = self.ctx["trace"]
        totals = [sum(entry["counts"][i] for entry in trace["bins"]) for i in range(len(trace["cats"]))]
        self.assertEqual(totals, trace["totals"])
        self.assertEqual(max(entry["total"] for entry in trace["bins"]), trace["max_day"])
        self.assertEqual(trace["peak"]["total"], trace["max_day"])
        self.assertIn(trace["bucket"], ("day", "week"))
        if trace["bucket"] == "day":
            self.assertEqual(len(trace["bins"]), trace["span_days"])
            self.assertEqual(trace["window_total"], self.snapshot["stats"]["merged_prs"])
            self.assertEqual(trace["older_total"], 0)
        else:
            self.assertLessEqual(trace["window_bins"], gen.WEEKLY_WINDOW_WEEKS)
            self.assertEqual(trace["window_bins"], len(trace["bins"]))
        self.assertGreater(trace["max_day"], 0)

    def test_pinned_projects_are_primary_and_real(self) -> None:
        snapshot = self.snapshot
        projects = self.ctx["projects"]
        self.assertGreaterEqual(len(projects), 2)
        self.assertEqual(
            [p["repo"] for p in projects],
            [p["full_name"] for p in snapshot["pinned"][: len(projects)]],
        )
        merged = snapshot["merged_prs"]
        repo_counts = {item["repo"]: item["count"] for item in snapshot["merged_repositories"]}
        for project in projects:
            self.assertEqual(project["merged_count"], repo_counts.get(project["repo"], 0))
            self.assertEqual(project["stars"], next(p["stars"] for p in snapshot["pinned"] if p["full_name"] == project["repo"]))
            self.assertTrue(project["repo_url"].startswith("https://github.com/"))
            self.assertIn(f"author%3A{snapshot['owner']}", project["prs_url"])
            self.assertGreaterEqual(len(project["selected"]), 2)
            for item in project["selected"]:
                match = next(
                    pr
                    for pr in merged
                    if pr["repo"] == project["repo"] and pr["number"] == item["number"]
                )
                self.assertEqual(item["url"], match["url"])
                self.assertEqual(item["title"], match["title"])

    def test_pinned_copy_follows_content_config(self) -> None:
        for project in self.ctx["projects"]:
            meta = self.content["pinned"].get(project["repo"])
            if not meta:
                continue
            self.assertEqual(project["display"], meta["display"])
            self.assertEqual(project["subtitle"], meta["subtitle"])
            self.assertEqual(project["blurb"], meta["blurb"])
            selected_meta = meta.get("selected", [])
            self.assertGreaterEqual(len(selected_meta), 2)
            expected_numbers = [item["number"] for item in selected_meta[:3]]
            self.assertEqual([item["number"] for item in project["selected"]], expected_numbers)
            expected_accent = "accent" if meta["accent"] == "mint" else meta["accent"]
            self.assertEqual(project["accent"], expected_accent)

    def test_live_stat_changes_do_not_break_generation(self) -> None:
        snap = copy.deepcopy(self.snapshot)
        new_total = snap["stats"]["merged_prs"] + 1
        repo_name = snap["pinned"][0]["full_name"]
        base_day = max(date.fromisoformat(pr["merged_at"][:10]) for pr in snap["merged_prs"])
        merged_at = f"{base_day.isoformat()}T23:59:59Z"
        snap["merged_prs"].append(
            {
                "repo": repo_name,
                "repo_url": f"https://github.com/{repo_name}",
                "repo_stars": snap["pinned"][0]["stars"] + 1,
                "repo_forks": snap["pinned"][0]["forks"],
                "repo_language": snap["pinned"][0]["language"],
                "number": 999999,
                "title": "Synthetic test PR after a live refresh",
                "url": f"https://github.com/{repo_name}/pull/999999",
                "merged_at": merged_at,
                "created_at": merged_at,
                "additions": 1,
                "deletions": 0,
                "changed_files": 1,
            }
        )
        for repo in snap["merged_repositories"]:
            if repo["repo"] == repo_name:
                repo["count"] += 1
                repo["stars"] += 1
                repo["last_merged"] = base_day.isoformat()
        snap["stats"]["merged_prs"] = new_total
        snap["stats"]["issues_opened"] += 1
        snap["stats"]["prs_opened"] += 1
        snap["stats"]["contributions_12mo"] += 3
        snap["stats"]["apache_repos"] = len(
            {pr["repo"] for pr in snap["merged_prs"] if pr["repo"].startswith("apache/")}
        )
        snap["pinned"][0]["stars"] += 1
        ctx = gen.prepare(snap, self.content)
        project = ctx["projects"][0]
        self.assertEqual(project["merged_count"], self.ctx["projects"][0]["merged_count"] + 1)
        self.assertEqual(project["stars"], self.ctx["projects"][0]["stars"] + 1)

        hero = gen.render_hero(gen.THEMES["dark"], ctx, False)
        self.assertIn(f">{new_total}<", hero)
        self.assertIn(f">{snap['stats']['issues_opened']}<", hero)
        footer = gen.render_card_footer(gen.THEMES["dark"], ctx, project, False)
        self.assertIn(f"OPEN {project['merged_count']} MERGED PULL REQUESTS ↗", footer)
        body = gen.readme_body(ctx, "https://example.test/assets")
        self.assertIn(f"{project['merged_count']} merged pull requests by {snap['owner']}", body)
        self.assertIn(f"{project['stars']} stars", body)
        self.assertIn("More upstream work", body)

    def test_fallback_when_pinned_metadata_is_missing(self) -> None:
        content = copy.deepcopy(self.content)
        repo_name = self.snapshot["pinned"][0]["full_name"]
        content["pinned"].pop(repo_name, None)
        ctx = gen.prepare(self.snapshot, content)
        project = ctx["projects"][0]
        self.assertEqual(project["repo"], repo_name)
        self.assertIn("/ CONTRIBUTOR", project["eyebrow"])
        self.assertGreaterEqual(len(project["selected"]), 2)
        self.assertTrue(project["subtitle"])

    def test_upstream_and_builds_are_grounded(self) -> None:
        repo_counts = {item["repo"]: item["count"] for item in self.snapshot["merged_repositories"]}
        self.assertGreaterEqual(len(self.ctx["more_upstream"]), 2)
        for item in self.ctx["more_upstream"]:
            self.assertEqual(item["count"], repo_counts[item["repo"]])
            self.assertIn(item["repo"], self.content["more_upstream"])
        own = {item["full_name"]: item for item in self.snapshot["own_repos"]}
        self.assertGreaterEqual(len(self.ctx["builds"]), 3)
        for item in self.ctx["builds"]:
            self.assertIn(item["repo"], own)
            self.assertEqual(item["stars"], own[item["repo"]]["stars"])

    def test_profile_bio_fits_github_limit(self) -> None:
        bio = self.content["profile"]["bio"]
        self.assertGreater(len(bio), 20)
        self.assertLessEqual(len(bio), 160)

    def test_snapshot_rejects_inconsistent_counts(self) -> None:
        broken = copy.deepcopy(self.snapshot)
        broken["stats"]["merged_prs"] += 1
        with self.assertRaises(ValueError):
            gen.validate_snapshot(broken)
        broken = copy.deepcopy(self.snapshot)
        broken["merged_prs"].pop()
        with self.assertRaises(ValueError):
            gen.validate_snapshot(broken)


class FetcherTests(unittest.TestCase):
    @staticmethod
    def page(nodes: list[dict], total: int, has_next: bool = False) -> dict:
        return {
            "data": {
                "user": {
                    "pullRequests": {
                        "totalCount": total,
                        "pageInfo": {"hasNextPage": has_next, "endCursor": None},
                        "nodes": nodes,
                    }
                }
            }
        }

    @staticmethod
    def node(number: int, repo: str, private: bool = False, day: str = "2026-12-01") -> dict:
        return {
            "number": number,
            "title": f"PR {number}",
            "url": f"https://github.com/{repo}/pull/{number}",
            "mergedAt": f"{day}T10:00:00Z",
            "createdAt": f"{day}T09:00:00Z",
            "additions": 1,
            "deletions": 0,
            "changedFiles": 1,
            "repository": {
                "nameWithOwner": repo,
                "isPrivate": private,
                "url": f"https://github.com/{repo}",
                "stargazerCount": 10,
                "forkCount": 1,
                "primaryLanguage": {"name": "Java", "color": "#b07219"},
            },
        }

    def test_private_repo_prs_are_excluded(self) -> None:
        pages = [
            self.page(
                [
                    self.node(1, "apache/skywalking", day="2026-12-01"),
                    self.node(2, "private/repo", private=True, day="2026-12-02"),
                    self.node(3, "apache/shenyu", day="2026-12-03"),
                ],
                total=3,
            )
        ]
        prs = fetch.collect_public_merged_prs(pages)
        self.assertEqual([(pr["repo"], pr["number"]) for pr in prs], [("apache/skywalking", 1), ("apache/shenyu", 3)])

    def test_incomplete_or_duplicate_history_raises(self) -> None:
        incomplete = [self.page([self.node(1, "apache/skywalking")], total=2)]
        with self.assertRaises(RuntimeError):
            fetch.collect_public_merged_prs(incomplete)
        duplicate = [
            self.page(
                [self.node(1, "apache/skywalking"), self.node(1, "apache/skywalking")],
                total=2,
            )
        ]
        with self.assertRaises(RuntimeError):
            fetch.collect_public_merged_prs(duplicate)

    def test_paginated_public_and_private_nodes(self) -> None:
        pages = [
            self.page([self.node(1, "apache/a"), self.node(2, "private/x", True)], total=3, has_next=True),
            self.page([self.node(3, "apache/b")], total=3, has_next=False),
        ]
        prs = fetch.collect_public_merged_prs(pages)
        self.assertEqual([pr["number"] for pr in prs], [1, 3])
        self.assertNotIn("private/x", {pr["repo"] for pr in prs})


class TraceWindowTests(unittest.TestCase):
    def make_ctx(self, trace: dict) -> dict:
        trace = dict(trace)
        trace["cats"] = [
            {"label": "APACHE SKYWALKING", "color_key": "amber"},
            {"label": "APACHE SHENYU", "color_key": "accent"},
            {"label": "OTHER APACHE", "color_key": "blue"},
            {"label": "COMMUNITY", "color_key": "coral"},
        ]
        return {"trace": trace, "sync_day": date(2026, 3, 1), "owner": "dan-cun"}

    def test_short_span_uses_daily_buckets(self) -> None:
        start = date(2026, 11, 23)
        dated = []
        for offset in range(39):
            if offset % 3 == 0 or offset == 38:
                dated.append((start + timedelta(days=offset), offset % 4, f"repo-{offset % 4}"))
        trace = gen.build_trace(dated, 4)
        self.assertEqual(trace["bucket"], "day")
        self.assertEqual(len(trace["bins"]), 39)
        self.assertEqual(trace["window_total"], len(dated))
        self.assertEqual(trace["older_total"], 0)
        self.assertEqual(trace["span_days"], 39)

    def test_seventy_day_span_stays_daily(self) -> None:
        start = date(2026, 1, 1)
        dated = [
            (start + timedelta(days=offset), offset % 2, "apache/a" if offset % 2 else "apache/b")
            for offset in range(70)
            if offset % 2 == 0 or offset == 69
        ]
        trace = gen.build_trace(dated, 4)
        self.assertEqual(trace["span_days"], 70)
        self.assertEqual(trace["bucket"], "day")
        self.assertEqual(len(trace["bins"]), 70)
        ticks = gen.tick_indices(trace["bins"], compact=False, bucket="day")
        self.assertLessEqual(len(ticks), 11)
        self.assertEqual(ticks[0], 0)
        self.assertEqual(ticks[-1], 69)
        self.assertEqual(len(gen.tick_indices(trace["bins"], compact=True, bucket="day")), 4)

    def test_seventy_one_day_span_switches_to_weekly(self) -> None:
        start = date(2026, 1, 1)
        dated = [(start, 0, "apache/skywalking"), (start + timedelta(days=70), 1, "apache/shenyu")]
        trace = gen.build_trace(dated, 4)
        self.assertEqual(trace["span_days"], 71)
        self.assertEqual(trace["bucket"], "week")
        self.assertLessEqual(trace["window_bins"], gen.WEEKLY_WINDOW_WEEKS)
        self.assertEqual(trace["window_bins"], len(trace["bins"]))
        self.assertEqual(trace["window_total"], 2)
        self.assertEqual(trace["totals"], [1, 1, 0, 0])
        self.assertEqual(trace["repo_count"], 2)
        self.assertEqual(trace["apache_repos"], 2)

    def test_long_span_rolls_into_26_week_window(self) -> None:
        start = date(2025, 1, 6)  # Monday
        repos = ["apache/skywalking", "apache/shenyu", "apache/hertzbeat", "Aias00/tool"]
        dated = [
            (start + timedelta(days=offset), offset % 4, repos[offset % 4])
            for offset in range(0, 420, 3)
        ]
        trace = gen.build_trace(dated, 4)
        self.assertEqual(trace["bucket"], "week")
        self.assertEqual(trace["window_bins"], 26)
        self.assertEqual(len(trace["bins"]), 26)
        self.assertEqual(trace["all_time_total"], len(dated))
        self.assertGreater(trace["older_total"], 0)
        self.assertEqual(trace["window_total"] + trace["older_total"], len(dated))
        self.assertEqual(sum(trace["totals"]), trace["window_total"])
        self.assertEqual(sum(entry["total"] for entry in trace["bins"]), trace["window_total"])
        self.assertLessEqual(trace["repo_count"], len(repos))
        self.assertLessEqual(trace["apache_repos"], 3)
        ticks = gen.tick_indices(trace["bins"], compact=False, bucket="week")
        self.assertLessEqual(len(ticks), 6)
        self.assertEqual(ticks[0], 0)
        self.assertEqual(ticks[-1], 25)
        self.assertEqual(len(gen.tick_indices(trace["bins"], compact=True, bucket="week")), 4)

        ctx = self.make_ctx(trace)
        desktop = gen.render_trace(gen.THEMES["dark"], ctx, compact=False)
        mobile = gen.render_trace(gen.THEMES["dark"], ctx, compact=True)
        for svg in (desktop, mobile):
            self.assertIn("WEEKLY", svg)
            self.assertIn("PEAK WK", svg)
            self.assertIn("Each bar = merged PRs per week", svg)
            self.assertIn(f"{trace['older_total']} older", gen.trace_description(ctx))
            self.assertIn("Stacked weekly chart", gen.trace_description(ctx))
        self.assertIn("PRs / WEEK", desktop)
        self.assertIn("LAST 26 WEEKS", desktop)
        self.assertIn("LAST 26 WKS", mobile)
        self.assertGreaterEqual(min(bar_widths(desktop)), 3.5)
        self.assertGreaterEqual(min(bar_widths(mobile)), 2.2)
        self.assertLessEqual(max(bar_widths(desktop)), 14.0)

    def test_seventy_day_daily_bars_do_not_collide(self) -> None:
        start = date(2026, 1, 1)
        dated = []
        for offset in range(70):
            dated.append((start + timedelta(days=offset), offset % 2, "apache/a" if offset % 2 else "apache/b"))
        trace = gen.build_trace(dated, 4)
        ctx = self.make_ctx(trace)
        desktop = gen.render_trace(gen.THEMES["dark"], ctx, compact=False)
        mobile = gen.render_trace(gen.THEMES["dark"], ctx, compact=True)
        slot_desktop = (928 - 64) / len(trace["bins"])
        slot_mobile = (460 - 44) / len(trace["bins"])
        self.assertGreaterEqual(min(bar_widths(desktop)), 3.5)
        self.assertLess(max(bar_widths(desktop)) + 1.0, slot_desktop)
        self.assertGreaterEqual(min(bar_widths(mobile)), 2.2)
        self.assertLess(max(bar_widths(mobile)) + 1.0, slot_mobile)
        self.assertIn("PRs / DAY", desktop)
        self.assertIn("70-DAY SPAN", desktop)


class AssetTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.snapshot, cls.content, cls.ctx = load()
        cls._tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls._tmp.cleanup)
        cls.assets_dir = Path(cls._tmp.name) / "assets"
        gen.build_assets(cls.ctx, cls.assets_dir)
        cls.parts = asset_parts(cls.ctx)

    def test_all_variants_exist(self) -> None:
        for part in self.parts:
            for theme in ("dark", "light"):
                self.assertTrue((self.assets_dir / f"{part}-{theme}.svg").exists(), f"{part}-{theme}")
                self.assertTrue(
                    (self.assets_dir / f"{part}-small-{theme}.svg").exists(), f"{part}-small-{theme}"
                )
        data = json.loads((self.assets_dir / "data.json").read_text(encoding="utf-8"))
        self.assertEqual(data["stats"], self.ctx["stats"])
        self.assertEqual([p["repo"] for p in data["pinned"]], [p["repo"] for p in self.ctx["projects"]])

    def test_svg_quality_guards(self) -> None:
        for svg_path in sorted(self.assets_dir.glob("*.svg")):
            svg = svg_path.read_text(encoding="utf-8")
            self.assertTrue(svg.startswith("<svg "), svg_path.name)
            ET.fromstring(svg)
            self.assertIn('role="img"', svg, svg_path.name)
            self.assertIn('aria-labelledby="t d"', svg, svg_path.name)
            self.assertIn('<title id="t">', svg, svg_path.name)
            self.assertIn('<desc id="d">', svg, svg_path.name)
            self.assertIn("prefers-reduced-motion:reduce", svg, svg_path.name)
            self.assertIn("data:font/woff2;base64,", svg, svg_path.name)
            self.assertNotIn("__FONT_", svg, svg_path.name)
            self.assertNotIn("http://", svg.replace("http://www.w3.org/2000/svg", ""), svg_path.name)
            self.assertLess(svg_path.stat().st_size, 90_000, svg_path.name)

    def test_payload_budget(self) -> None:
        for suffix in ("dark", "light"):
            desktop = sum((self.assets_dir / f"{name}-{suffix}.svg").stat().st_size for name in self.parts)
            self.assertLess(desktop, 600_000, f"desktop {suffix} payload {desktop}")
            mobile_names = []
            for name in self.parts:
                mobile_names.append(f"{name}-small")
            mobile = sum((self.assets_dir / f"{name}-{suffix}.svg").stat().st_size for name in mobile_names)
            self.assertLess(mobile, 600_000, f"mobile {suffix} payload {mobile}")

    def test_card_and_footer_contain_real_numbers(self) -> None:
        for index, project in enumerate(self.ctx["projects"], 1):
            card = (self.assets_dir / f"card-{index}-dark.svg").read_text(encoding="utf-8")
            footer = (self.assets_dir / f"card-{index}-footer-dark.svg").read_text(encoding="utf-8")
            self.assertIn(f">{project['merged_count']}<", card)
            self.assertIn("SELECTED MERGED WORK", card)
            self.assertIn(f"OPEN {project['merged_count']} MERGED PULL REQUESTS ↗", footer)
            for item in project["selected"]:
                self.assertIn(f"#{item['number']}", card)

    def test_trace_contains_all_categories_and_peak(self) -> None:
        trace_ctx = self.ctx
        trace_svg = (self.assets_dir / "trace-dark.svg").read_text(encoding="utf-8")
        for cat, total in zip(trace_ctx["trace"]["cats"], trace_ctx["trace"]["totals"]):
            self.assertIn(cat["label"], trace_svg)
            self.assertIn(f">{total}<", trace_svg)
        trace = trace_ctx["trace"]
        self.assertIn(
            f"PEAK · {trace['max_day']} MERGED · {gen.fmt_day(trace['peak']['date'])}"
            if trace["bucket"] == "day"
            else f"PEAK WK · {trace['max_day']} MERGED · {gen.fmt_day(trace['peak']['date'])}",
            trace_svg,
        )
        expected_bars = sum(1 for entry in trace["bins"] for count in entry["counts"] if count > 0)
        self.assertEqual(trace_svg.count('class="bar"'), expected_bars)

    def test_hero_and_cta_render_snapshot_stats(self) -> None:
        hero = (self.assets_dir / "hero-dark.svg").read_text(encoding="utf-8")
        stats = self.ctx["stats"]
        for value in (stats["merged_prs"], stats["apache_repos"], stats["issues_opened"], stats["contributions_12mo"]):
            self.assertIn(f">{value}<", hero)
        cta = (self.assets_dir / "cta-dark.svg").read_text(encoding="utf-8")
        self.assertIn("OPEN TO COLLABORATION", cta)

    def test_copy_changes_in_content_json_flow_into_assets_and_preview(self) -> None:
        content = copy.deepcopy(self.content)
        content["hero"]["name"] = "ADA-LIN"
        content["hero"]["tagline"] = "Observe every packet from edge to insight."
        content["hero"]["tagline_parts"] = [
            {"text": "Observe every ", "tone": "text"},
            {"text": "packet", "tone": "amber"},
            {"text": " from edge to ", "tone": "text"},
            {"text": "insight.", "tone": "accent"},
        ]
        content["hero"]["chips"] = ["CHIP ONE", "CHIP TWO", "CHIP THREE"]
        content["cta"]["headline"] = "Make every request explain itself."
        content["cta"]["chips"] = ["CHIP ALPHA", "CHIP BETA"]
        content["profile"]["bio"] = "Custom bio from content for testing."
        content["profile"]["highlights"] = ["Highlight one", "Highlight two"]
        content["profile"]["focus_label"] = "FOCUS REPOS TEST"
        content["headings"] = {"more_upstream": "Upstream extra", "also_building": "Side quests"}
        content["links"] = {
            "follow": "Follow {owner} now",
            "merged_prs": "Merged ledger",
            "conversation": "Say hello",
        }
        ctx = gen.prepare(self.snapshot, content)
        hero = gen.render_hero(gen.THEMES["dark"], ctx, False)
        hero_small = gen.render_hero(gen.THEMES["dark"], ctx, True)
        cta = gen.render_cta(gen.THEMES["dark"], ctx, False)
        cta_small = gen.render_cta(gen.THEMES["dark"], ctx, True)
        for word in ("Observe", "packet", "edge", "insight."):
            self.assertIn(word, hero)
            self.assertIn(word, hero_small)
        self.assertIn("ADA", hero)
        self.assertIn("LIN", hero)
        self.assertNotIn("DAN", hero)
        self.assertNotIn("Hardening the path", hero)
        for label in ("CHIP ONE", "CHIP TWO", "CHIP THREE"):
            self.assertIn(label, hero)
            self.assertIn(label, hero_small)
        self.assertIn("Make every request", cta)
        self.assertIn("Make every request", cta_small)
        self.assertNotIn("boring", cta)
        self.assertIn("CHIP ALPHA", cta)
        self.assertIn("CHIP BETA", cta_small)
        self.assertNotIn("OBSERVABILITY", cta_small)
        body = gen.readme_body(ctx, "https://example.test/assets")
        self.assertIn("Observe every packet from edge to insight.", body)
        self.assertIn("Make every request explain itself.", body)
        self.assertIn("Upstream extra", body)
        self.assertIn("Side quests", body)
        self.assertIn("Follow dan-cun now", body)
        self.assertIn("Merged ledger", body)
        self.assertIn("Say hello", body)

        assets_dir = Path(self._tmp.name) / "custom-assets"
        gen.build_assets(ctx, assets_dir)
        preview_dir = Path(self._tmp.name) / "custom-preview"
        preview_dir.mkdir(parents=True, exist_ok=True)
        (preview_dir / "avatar.png").write_bytes(b"")  # avoid network fetches in tests
        gen.build_preview(ctx, preview_dir, assets_dir=assets_dir)
        page = (preview_dir / "desktop-dark.html").read_text(encoding="utf-8")
        self.assertIn("Custom bio from content for testing.", page)
        self.assertIn("Highlight one", page)
        self.assertIn("Highlight two", page)
        self.assertIn("FOCUS REPOS TEST", page)
        self.assertIn("ADA", page)
        if not self.snapshot["profile"].get("bio"):
            self.assertIn("待同步到 GitHub", page)

    def test_invalid_tagline_parts_are_rejected(self) -> None:
        content = copy.deepcopy(self.content)
        content["hero"]["tagline_parts"][0]["text"] = "Mismatch"
        with self.assertRaises(ValueError):
            gen.prepare(self.snapshot, content)
        content = copy.deepcopy(self.content)
        content["hero"]["tagline_parts"][0]["tone"] = "neon"
        with self.assertRaises(ValueError):
            gen.prepare(self.snapshot, content)


class ReadmeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.snapshot, cls.content, cls.ctx = load()
        cls.parts = asset_parts(cls.ctx)

    def test_readme_body_structure_and_links(self) -> None:
        base = "https://example.test/assets"
        body = gen.readme_body(self.ctx, base)
        self.assertIn(f"{base}/hero-dark.svg", body)
        self.assertIn(f"{base}/hero-small-light.svg", body)
        self.assertIn("(max-width: 680px) and (prefers-color-scheme: dark)", body)
        self.assertEqual(body.count("<picture>"), len(self.parts))
        self.assertEqual(body.count("<img "), len(self.parts))
        self.assertIn(gen.alt_hero(self.ctx), body)
        self.assertIn("中文：", body)
        for project in self.ctx["projects"]:
            self.assertIn(project["repo_url"], body)
            self.assertIn(project["prs_url"], body)
            self.assertIn(gen.alt_card(project, self.ctx["owner"]), body)
            self.assertIn(gen.alt_footer(project, self.ctx["owner"]), body)
        for item in self.ctx["more_upstream"]:
            self.assertIn(f"https://github.com/{item['repo']}", body)
            self.assertIn(f"{item['count']} merged PR", body)
        self.assertNotIn("__FONT_", body)
        self.assertIsNone(re.search(r">None<", body))

    def test_card_and_footer_stay_in_one_block_with_br(self) -> None:
        base = "https://example.test/assets"
        body = gen.readme_body(self.ctx, base)
        for index, project in enumerate(self.ctx["projects"], 1):
            self.assertIn(f'</picture></a><br><a href="{project["prs_url"]}"><picture>', body)
            start = body.index(f"card-{index}-light.svg")
            end = body.index(f"card-{index}-footer-light.svg")
            between = body[start:end]
            self.assertNotIn("\n\n", between, f"blank line would split card-{index} from its footer")
            self.assertIn("</picture></a><br><a href=", between)

        preview = gen.readme_body(self.ctx, "static", theme="dark", compact=False)
        for index, project in enumerate(self.ctx["projects"], 1):
            start = preview.index(f"card-{index}-dark.svg")
            end = preview.index(f"card-{index}-footer-dark.svg")
            between = preview[start:end]
            self.assertNotIn("\n\n", between)
            self.assertIn(f'</a><br><a href="{project["prs_url"]}">', between)

    def test_committed_readme_is_structurally_valid(self) -> None:
        readme_path = ROOT / "README.md"
        self.assertTrue(readme_path.exists(), "README.md missing")
        text = readme_path.read_text(encoding="utf-8")
        self.assertIsNotNone(gen.extract_image_base(text))
        self.assertGreaterEqual(text.count("<picture>"), 5)
        self.assertNotIn("__FONT_", text)
        self.assertIn("中文：", text)

    def test_check_readme_accepts_fresh_file_and_detects_drift(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "README.md"
            base = "https://example.test/assets"
            path.write_text(gen.readme_body(self.ctx, base), encoding="utf-8")
            self.assertEqual(gen.extract_image_base(path.read_text(encoding="utf-8")), base)
            self.assertEqual(gen.check_readme(self.ctx, path), [])
            self.assertEqual(gen.extract_image_base('no image here'), None)

            snap = copy.deepcopy(self.snapshot)
            snap["stats"]["issues_opened"] += 1
            ctx = gen.prepare(snap, self.content)
            errors = gen.check_readme(ctx, path)
            self.assertEqual(len(errors), 1)
            self.assertIn("out of date", errors[0])
            path.write_text(gen.readme_body(ctx, base), encoding="utf-8")
            self.assertEqual(gen.check_readme(ctx, path), [])

            # A new image base (e.g. pinned output-branch SHA) is preserved by --check-readme.
            sha_base = "https://raw.githubusercontent.com/example/repo/abc123"
            path.write_text(gen.readme_body(self.ctx, sha_base), encoding="utf-8")
            self.assertEqual(gen.check_readme(self.ctx, path), [])


class WorkflowTests(unittest.TestCase):
    def test_workflow_orders_tests_before_publish_and_commits_snapshot(self) -> None:
        workflow = (ROOT / ".github" / "workflows" / "profile.yml").read_text(encoding="utf-8")
        self.assertIn("python scripts/fetch_data.py", workflow)
        self.assertIn("python scripts/generate.py --out dist", workflow)
        self.assertIn("unittest", workflow)
        self.assertIn("--readme-base", workflow)
        self.assertIn("--check-readme", workflow)
        self.assertIn("git add README.md data/snapshot.json", workflow)
        self.assertLess(workflow.index("fetch_data.py"), workflow.index("--out dist"))
        self.assertLess(workflow.index("--out dist"), workflow.index("unittest"))
        self.assertLess(workflow.index("unittest"), workflow.index("--check-readme"))
        self.assertLess(workflow.index("--readme-base"), workflow.index("--check-readme"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
