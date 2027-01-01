#!/usr/bin/env python3
"""Generate profile SVG assets, README.md and local preview pages.

Usage:
  python scripts/generate.py --out dist --readme-base dist --preview
  python scripts/generate.py --readme-base https://raw.githubusercontent.com/OWNER/REPO/SHA
  python scripts/generate.py --check-readme
"""
from __future__ import annotations

import argparse
import base64
import html
import io
import json
import math
import re
import sys
from collections import Counter
from datetime import date, timedelta
from pathlib import Path
from xml.sax.saxutils import escape, quoteattr

from fontTools import subset as font_subset

ROOT = Path(__file__).resolve().parent.parent
SNAPSHOT_PATH = ROOT / "data" / "snapshot.json"
CONTENT_PATH = ROOT / "data" / "content.json"
FONT_SOURCES = {
    "sans": ROOT / "assets" / "fonts-src" / "archivo-latin.woff2",
    "mono": ROOT / "assets" / "fonts-src" / "jetbrains-mono-latin.woff2",
}
FONT_TOKEN_SANS = "__FONT_ARCHIVO_B64__"
FONT_TOKEN_MONO = "__FONT_JETBRAINS_B64__"
FONT_SANS = "'Archivo','Arial Narrow','Helvetica Neue',Arial,sans-serif"
FONT_MONO = "'JetBrains Mono','SFMono-Regular',Consolas,'Liberation Mono',monospace"

THEMES = {
    "dark": {
        "panel": "#0A1714",
        "panel2": "#0E211C",
        "ink": "#ECF8F3",
        "text": "#C9DFD6",
        "muted": "#8FAA9F",
        "dim": "#71897F",
        "rule": "#1C322B",
        "rule2": "#14261F",
        "grid": "#10211C",
        "accent": "#63F2B7",
        "amber": "#F6B45D",
        "blue": "#78B9FF",
        "coral": "#FF8E76",
    },
    "light": {
        "panel": "#FAF7EF",
        "panel2": "#F2EDE1",
        "ink": "#0F211B",
        "text": "#2B4139",
        "muted": "#4F635A",
        "dim": "#607168",
        "rule": "#D6CEBC",
        "rule2": "#E7E1D2",
        "grid": "#ECE6D8",
        "accent": "#0B7A5B",
        "amber": "#A65A06",
        "blue": "#1E63B5",
        "coral": "#B94A34",
    },
}

MONTHS = ["JAN", "FEB", "MAR", "APR", "MAY", "JUN", "JUL", "AUG", "SEP", "OCT", "NOV", "DEC"]
DAILY_MAX_SPAN_DAYS = 70
WEEKLY_WINDOW_WEEKS = 26
TONE_KEYS = {"text", "ink", "muted", "dim", "accent", "amber", "blue", "coral"}
BASE_CHARS = set(
    " !\"#$%&'()*+,-./0123456789:;<=>?@ABCDEFGHIJKLMNOPQRSTUVWXYZ[\\]^_`abcdefghijklmnopqrstuvwxyz{|}~"
    "·×—–→↗•…"
)


# --------------------------------------------------------------------------- text helpers
def esc(value: object) -> str:
    return escape(str(value))


def mono_w(text: str, size: float, spacing: float = 0.0) -> float:
    return len(text) * (size * 0.6 + spacing)


def sans_w(text: str, size: float) -> float:
    width = 0.0
    for ch in text:
        if ch == " ":
            width += 0.27
        elif ch in "iljtfrI.,:;!'|":
            width += 0.30
        elif ch in "mwMW@":
            width += 0.87
        elif ch.isupper():
            width += 0.69
        elif ch.isdigit():
            width += 0.60
        else:
            width += 0.53
    return width * size


def clip_text(text: str, max_w: float, size: float, font: str = "sans", spacing: float = 0.0) -> str:
    measure = (lambda s: mono_w(s, size, spacing)) if font == "mono" else (lambda s: sans_w(s, size))
    if measure(text) <= max_w:
        return text
    ellipsis = "…"
    lo, hi = 0, len(text)
    while lo < hi:
        mid = (lo + hi + 1) // 2
        if measure(text[:mid].rstrip() + ellipsis) <= max_w:
            lo = mid
        else:
            hi = mid - 1
    return text[:lo].rstrip() + ellipsis


def fit_size(
    text: str,
    size: float,
    max_w: float,
    min_size: float,
    font: str = "sans",
    spacing: float = 0.0,
) -> float:
    measure = (lambda s, z: mono_w(s, z, spacing)) if font == "mono" else (lambda s, z: sans_w(s, z))
    current = size
    while current > min_size and measure(text, current) > max_w:
        current -= 0.25
    return current


def wrap_lines(text: str, max_w: float, size: float, font: str = "sans", max_lines: int = 2) -> list[str]:
    measure = mono_w if font == "mono" else (lambda s, z: sans_w(s, z))
    words = text.split()
    lines: list[str] = []
    current = ""
    for word in words:
        trial = f"{current} {word}".strip()
        if not current or measure(trial, size) <= max_w:
            current = trial
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    if len(lines) > max_lines:
        head = lines[: max_lines - 1]
        tail = " ".join(lines[max_lines - 1 :])
        head.append(clip_text(tail, max_w, size, font))
        return head
    return lines


SANS_SAFETY = 1.06


def sans_fit_w(text: str, size: float) -> float:
    # Archivo's real advances run a few percent wider than the heuristic, especially at 700/800.
    return sans_w(text, size) * SANS_SAFETY


def balanced_wrap(text: str, max_w: float, size: float, max_lines: int = 2) -> list[str] | None:
    words = text.split()
    if not words:
        return [""]
    lines: list[str] = []
    current = ""
    for word in words:
        trial = f"{current} {word}".strip()
        if not current or sans_fit_w(trial, size) <= max_w:
            current = trial
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    if len(lines) > max_lines or any(sans_fit_w(line, size) > max_w for line in lines):
        return None
    if len(lines) == 1:
        return lines
    best = lines
    best_score = sum(abs(sans_fit_w(a, size) - sans_fit_w(b, size)) for a, b in zip(lines, lines[1:]))
    for cuts in _cut_combinations(len(words), len(lines)):
        candidate = []
        start = 0
        for cut in cuts:
            candidate.append(" ".join(words[start:cut]))
            start = cut
        candidate.append(" ".join(words[start:]))
        if any(sans_fit_w(line, size) > max_w for line in candidate):
            continue
        score = sum(
            abs(sans_fit_w(a, size) - sans_fit_w(b, size)) for a, b in zip(candidate, candidate[1:])
        )
        if score < best_score:
            best, best_score = candidate, score
    return best


def _cut_combinations(total: int, parts: int) -> list[tuple[int, ...]]:
    if parts <= 1:
        return [()]
    if parts == 2:
        return [(cut,) for cut in range(1, total)]
    results: list[tuple[int, ...]] = []
    for first in range(1, total - parts + 2):
        for rest in _cut_combinations(total - first, parts - 1):
            results.append((first,) + tuple(first + cut for cut in rest))
    return results


def fit_wrap(text: str, max_w: float, sizes: list[float], max_lines: int = 2) -> tuple[float, list[str]]:
    for size in sizes:
        lines = balanced_wrap(text, max_w, size, max_lines)
        if lines is not None:
            return size, lines
    size = sizes[-1]
    words = text.split()
    lines: list[str] = []
    current = ""
    for word in words:
        trial = f"{current} {word}".strip()
        if not current or sans_w(trial, size) <= max_w:
            current = trial
        else:
            lines.append(current)
            current = word
    if current:
        lines.append(current)
    return size, lines


def normalize_tagline_parts(hero: dict) -> list[dict]:
    raw = hero.get("tagline_parts")
    if not raw:
        raw = [{"text": hero["tagline"], "tone": "text"}]
    joined = "".join(str(part.get("text", "")) for part in raw)
    if joined != hero.get("tagline"):
        raise ValueError("hero.tagline_parts must concatenate exactly to hero.tagline")
    parts: list[dict] = []
    for part in raw:
        tone = part.get("tone", "text")
        if tone not in TONE_KEYS:
            raise ValueError(f"unsupported hero.tagline_parts tone: {tone!r}")
        parts.append({"text": str(part["text"]), "tone": tone})
    return parts


def rich_words(parts: list[dict]) -> list[tuple[str, str]]:
    chars = [(ch, part["tone"]) for part in parts for ch in part["text"]]
    words: list[tuple[str, str]] = []
    index = 0
    while index < len(chars):
        while index < len(chars) and chars[index][0].isspace():
            index += 1
        if index >= len(chars):
            break
        tone = chars[index][1]
        buffer: list[str] = []
        while index < len(chars) and not chars[index][0].isspace():
            buffer.append(chars[index][0])
            index += 1
        words.append(("".join(buffer), tone))
    return words


def wrap_rich(parts: list[dict], max_w: float, size: float) -> list[list[tuple[str, str]]]:
    lines: list[list[tuple[str, str]]] = []
    current: list[tuple[str, str]] = []
    current_text = ""
    for word, tone in rich_words(parts):
        trial = word if not current_text else f"{current_text} {word}"
        if current and sans_fit_w(trial, size) > max_w:
            lines.append(current)
            current = [(word, tone)]
            current_text = word
        else:
            current.append((word, tone))
            current_text = trial
    if current:
        lines.append(current)
    return lines


def _balanced_rich_split(
    parts: list[dict], max_w: float, size: float
) -> list[list[tuple[str, str]]] | None:
    words = rich_words(parts)
    if len(words) < 2:
        return None
    best: list[list[tuple[str, str]]] | None = None
    best_score = float("inf")
    for cut in range(1, len(words)):
        first, second = words[:cut], words[cut:]
        first_text = " ".join(word for word, _ in first)
        second_text = " ".join(word for word, _ in second)
        if sans_fit_w(first_text, size) <= max_w and sans_fit_w(second_text, size) <= max_w:
            score = abs(sans_fit_w(first_text, size) - sans_fit_w(second_text, size))
            if score < best_score:
                best, best_score = [first, second], score
    return best


def fit_rich_lines(
    parts: list[dict], max_w: float, sizes: list[float], max_lines: int
) -> tuple[float, list[list[tuple[str, str]]]]:
    for size in sizes:
        lines = wrap_rich(parts, max_w, size)
        if len(lines) == 2 and max_lines >= 2:
            balanced = _balanced_rich_split(parts, max_w, size)
            if balanced is not None:
                lines = balanced
        if len(lines) <= max_lines and all(
            sans_fit_w(" ".join(word for word, _ in line), size) <= max_w for line in lines
        ):
            return size, lines
    raise ValueError(f"hero tagline is too long; keep it within {max_lines} line(s) at {max_w:g}px")


def rich_line(
    x: float,
    y: float,
    words: list[tuple[str, str]],
    t: dict,
    size: float,
    *,
    weight: int = 600,
) -> str:
    spans = []
    for index, (word, tone) in enumerate(words):
        suffix = " " if index < len(words) - 1 else ""
        spans.append(f'<tspan fill="{t[tone]}">{esc(word + suffix)}</tspan>')
    return (
        f'<text x="{x:.1f}" y="{y:.1f}" font-family="{FONT_SANS}" font-size="{size:g}" '
        f'font-weight="{weight}" text-anchor="start">{"".join(spans)}</text>'
    )


def pack_joined(items: list[str], sep: str, max_w: float, size: float, spacing: float) -> list[str]:
    lines: list[str] = []
    current = ""
    for item in items:
        trial = item if not current else current + sep + item
        if current and mono_w(trial, size, spacing) > max_w:
            lines.append(current)
            current = item
        else:
            current = trial
    if current:
        lines.append(current)
    return lines


def layout_pill_rows(
    specs: list[tuple[str, str | None]],
    max_w: float,
    *,
    size: float,
    spacing: float,
    pad: float,
    gap: float = 8,
) -> list[list[tuple[str, str | None, float]]]:
    rows: list[list[tuple[str, str | None, float]]] = []
    current: list[tuple[str, str | None, float]] = []
    current_w = 0.0
    for label, dot in specs:
        width = pad * 2 + mono_w(label, size, spacing) + (12 if dot else 0)
        if current and current_w + gap + width > max_w:
            rows.append(current)
            current = []
            current_w = 0.0
        current.append((label, dot, width))
        current_w += (gap if current_w else 0) + width
    if current:
        rows.append(current)
    return rows


def tx(
    x: float,
    y: float,
    text: str,
    size: float,
    fill: str,
    *,
    font: str = "sans",
    weight: int = 500,
    anchor: str = "start",
    spacing: float = 0.0,
    opacity: float | None = None,
    extra: str = "",
) -> str:
    family = FONT_SANS if font == "sans" else FONT_MONO
    attrs = [
        f'x="{x:.1f}"',
        f'y="{y:.1f}"',
        f'font-family="{family}"',
        f'font-size="{size:g}"',
        f'font-weight="{weight}"',
        f'fill="{fill}"',
        f'text-anchor="{anchor}"',
    ]
    if spacing:
        attrs.append(f'letter-spacing="{spacing:g}"')
    if opacity is not None:
        attrs.append(f'opacity="{opacity:g}"')
    if extra:
        attrs.append(extra)
    return f"<text {' '.join(attrs)}>{esc(text)}</text>"


def rich_tx(
    x: float,
    y: float,
    parts: list[tuple[str, str]],
    size: float,
    *,
    weight: int = 600,
    anchor: str = "start",
    spacing: float = 0.0,
    extra: str = "",
) -> str:
    attrs = [
        f'x="{x:.1f}"',
        f'y="{y:.1f}"',
        f'font-family="{FONT_SANS}"',
        f'font-size="{size:g}"',
        f'font-weight="{weight}"',
        f'text-anchor="{anchor}"',
    ]
    if spacing:
        attrs.append(f'letter-spacing="{spacing:g}"')
    if extra:
        attrs.append(extra)
    spans = "".join(f'<tspan fill="{fill}">{esc(text)}</tspan>' for text, fill in parts)
    return f"<text {' '.join(attrs)}>{spans}</text>"


def fmt_k(value: int) -> str:
    if value < 1000:
        return str(value)
    scaled = value / 1000
    if scaled >= 100:
        return f"{scaled:.0f}K"
    return f"{scaled:.1f}K"


def fmt_day(day: date) -> str:
    return f"{MONTHS[day.month - 1]} {day.day:02d}"


def fmt_long(day: date) -> str:
    return f"{MONTHS[day.month - 1]} {day.day:02d}, {day.year}"


def plural(count: int, word: str) -> str:
    return word if count == 1 else word + "s"


# --------------------------------------------------------------------------- fonts
_FONT_CACHE: dict[tuple[str, frozenset[int]], str] = {}


def subset_font_b64(kind: str, chars: set[str]) -> str:
    codepoints = frozenset(ord(ch) for ch in chars if ch not in "\r\n\t")
    key = (kind, codepoints)
    cached = _FONT_CACHE.get(key)
    if cached is not None:
        return cached
    options = font_subset.Options()
    options.flavor = "woff2"
    options.layout_features = ["kern", "liga", "locl", "ccmp", "mark", "mkmk"]
    font = font_subset.load_font(str(FONT_SOURCES[kind]), options)
    subsetter = font_subset.Subsetter(options=options)
    subsetter.populate(unicodes=sorted(codepoints))
    subsetter.subset(font)
    buffer = io.BytesIO()
    font.flavor = "woff2"
    font.save(buffer)
    encoded = base64.b64encode(buffer.getvalue()).decode("ascii")
    _FONT_CACHE[key] = encoded
    return encoded


def embed_fonts(raw_svg: str) -> str:
    chars = set(BASE_CHARS)
    for chunk in re.findall(r"<text\b[^>]*>(.*?)</text>", raw_svg, flags=re.S):
        plain = html.unescape(re.sub(r"<[^>]+>", "", chunk))
        chars.update(plain)
    sans_b64 = subset_font_b64("sans", chars)
    mono_b64 = subset_font_b64("mono", chars)
    return raw_svg.replace(FONT_TOKEN_SANS, sans_b64).replace(FONT_TOKEN_MONO, mono_b64)


def document(t: dict, width: int, height: int, title: str, desc: str, body: str, css: str = "") -> str:
    style = (
        "@font-face{font-family:'Archivo';font-style:normal;font-weight:100 900;"
        f"src:url(data:font/woff2;base64,{FONT_TOKEN_SANS}) format('woff2');}}"
        "@font-face{font-family:'JetBrains Mono';font-style:normal;font-weight:100 800;"
        f"src:url(data:font/woff2;base64,{FONT_TOKEN_MONO}) format('woff2');}}"
        f"{css}\n"
        "@media (prefers-reduced-motion:reduce){*{animation:none!important;transition:none!important}}"
    )
    raw = (
        f'<svg xmlns="http://www.w3.org/2000/svg" width="{width}" height="{height}" '
        f'viewBox="0 0 {width} {height}" role="img" aria-labelledby="t d">'
        f'<title id="t">{esc(title)}</title><desc id="d">{esc(desc)}</desc>'
        f"<style>{style}</style>{body}</svg>\n"
    )
    return embed_fonts(raw)


# --------------------------------------------------------------------------- svg primitives
def panel_open(width: int, height: int, t: dict, radius: int = 16, fill: str | None = None) -> str:
    return (
        '<defs><clipPath id="clip">'
        f'<rect x="0" y="0" width="{width}" height="{height}" rx="{radius}"/>'
        "</clipPath></defs>"
        f'<rect x="0.5" y="0.5" width="{width - 1}" height="{height - 1}" rx="{radius}" '
        f'fill="{fill or t["panel"]}" stroke="{t["rule"]}"/>'
    )


def plus_mark(x: float, y: float, t: dict, size: float = 3.5) -> str:
    return (
        f'<path d="M{x - size} {y}H{x + size}M{x} {y - size}V{y + size}" '
        f'stroke="{t["dim"]}" stroke-width="1" opacity=".65"/>'
    )


def pill(
    x: float,
    y: float,
    label: str,
    t: dict,
    *,
    size: float = 9.5,
    dot: str | None = None,
    fill: str = "none",
    stroke: str | None = None,
    color: str | None = None,
    spacing: float = 1.15,
    height: float = 26,
    pad: float = 12,
    dot_class: str = "",
) -> tuple[str, float]:
    text_w = mono_w(label, size, spacing)
    dot_w = 12 if dot else 0
    width = pad * 2 + text_w + dot_w
    markup = (
        f'<rect x="{x:.1f}" y="{y:.1f}" width="{width:.1f}" height="{height:g}" rx="{height / 2:g}" '
        f'fill="{fill}" stroke="{stroke or t["rule"]}"/>'
    )
    if dot:
        cls = f' class="{dot_class}"' if dot_class else ""
        markup += f'<circle{cls} cx="{x + pad + 2:.1f}" cy="{y + height / 2:.1f}" r="3" fill="{dot}"/>'
    markup += tx(
        x + pad + dot_w,
        y + height / 2 + size * 0.36,
        label,
        size,
        color or t["muted"],
        font="mono",
        weight=500,
        spacing=spacing,
    )
    return markup, width


def stat_cell(
    x: float,
    y_num: float,
    value: str,
    label: str,
    t: dict,
    *,
    num_size: float = 36,
    label_size: float = 9,
    num_fill: str | None = None,
    anchor: str = "start",
) -> str:
    return (
        tx(x, y_num, value, num_size, num_fill or t["ink"], weight=800, anchor=anchor, spacing=-0.8)
        + tx(x, y_num + label_size + 8, label, label_size, t["muted"], font="mono", anchor=anchor, spacing=1.35)
    )


# --------------------------------------------------------------------------- data preparation
def clip_for_display(title: str, max_chars: int = 58) -> str:
    title = re.sub(r"^(?:\[[^\]]+\]\s*)+", "", title).strip()
    if len(title) <= max_chars:
        return title
    return title[: max_chars - 1].rstrip() + "…"


def validate_snapshot(snapshot: dict) -> None:
    if snapshot.get("schema") != 1:
        raise ValueError("unsupported snapshot schema")
    for key in ("owner", "profile", "stats", "pinned", "merged_prs", "merged_repositories", "own_repos"):
        if key not in snapshot:
            raise ValueError(f"snapshot missing {key}")
    stats = snapshot["stats"]
    merged = snapshot["merged_prs"]
    if stats["merged_prs"] != len(merged):
        raise ValueError("stats.merged_prs does not match merged_prs list")
    repo_counts = Counter(pr["repo"] for pr in merged)
    listed = {item["repo"]: item["count"] for item in snapshot["merged_repositories"]}
    if dict(repo_counts) != listed:
        raise ValueError("merged_repositories does not match merged_prs")
    if sum(listed.values()) != len(merged):
        raise ValueError("repository counts do not sum to merged PR total")
    if not snapshot["pinned"]:
        raise ValueError("at least one pinned repository is required")


def build_trace(dated: list[tuple[date, int, str]], n_cats: int) -> dict:
    """Bucket merged PRs into days (short spans) or a rolling weeks window (long spans)."""
    if not dated:
        raise ValueError("no merged pull requests available for the trace")
    dated = sorted(dated, key=lambda item: (item[0], item[1], item[2]))
    first_day, last_day = dated[0][0], dated[-1][0]
    span_days = (last_day - first_day).days + 1
    bucket = "day" if span_days <= DAILY_MAX_SPAN_DAYS else "week"
    bins: list[dict] = []
    if bucket == "day":
        window_start, window_end = first_day, last_day
        for offset in range(span_days):
            current = first_day + timedelta(days=offset)
            bins.append({"date": current, "end": current, "counts": [0] * n_cats, "total": 0})
        window_items = dated

        def bucket_start(day: date) -> date:
            return day
    else:

        def bucket_start(day: date) -> date:
            return day - timedelta(days=day.weekday())

        first_week, last_week = bucket_start(first_day), bucket_start(last_day)
        window_start = max(first_week, last_week - timedelta(weeks=WEEKLY_WINDOW_WEEKS - 1))
        window_end = last_day
        cursor = window_start
        while cursor <= last_week:
            bins.append(
                {
                    "date": cursor,
                    "end": cursor + timedelta(days=6),
                    "counts": [0] * n_cats,
                    "total": 0,
                }
            )
            cursor += timedelta(weeks=1)
        window_items = [item for item in dated if bucket_start(item[0]) >= window_start]
    by_bucket = {entry["date"]: entry for entry in bins}
    for day, idx, _repo in window_items:
        entry = by_bucket[bucket_start(day)]
        entry["counts"][idx] += 1
        entry["total"] += 1
    window_total = sum(entry["total"] for entry in bins)
    if window_total != len(window_items):
        raise ValueError("trace aggregation mismatch")
    totals = [sum(entry["counts"][i] for entry in bins) for i in range(n_cats)]
    if sum(totals) != window_total:
        raise ValueError("trace category mismatch")
    max_bin = max(entry["total"] for entry in bins)
    peak = next(entry for entry in reversed(bins) if entry["total"] == max_bin)
    for entry in bins:
        entry["is_peak"] = entry is peak
    window_repos = {repo for _day, _idx, repo in window_items}
    all_repos = {repo for _day, _idx, repo in dated}
    return {
        "bucket": bucket,
        "bins": bins,
        "totals": totals,
        "first": window_start,
        "last": window_end,
        "merged_last": last_day,
        "span_days": span_days,
        "window_days": (window_end - window_start).days + 1,
        "window_bins": len(bins),
        "window_total": window_total,
        "all_time_total": len(dated),
        "older_total": len(dated) - window_total,
        "max_day": max_bin,
        "peak": peak,
        "repo_count": len(window_repos),
        "apache_repos": sum(1 for repo in window_repos if repo.startswith("apache/")),
        "all_time_repo_count": len(all_repos),
        "all_time_apache_repos": sum(1 for repo in all_repos if repo.startswith("apache/")),
    }


def prepare(snapshot: dict, content: dict) -> dict:
    validate_snapshot(snapshot)
    stats = snapshot["stats"]
    merged = snapshot["merged_prs"]
    repo_stats = {item["repo"]: item for item in snapshot["merged_repositories"]}
    pinned_meta = content.get("pinned", {})
    owner = snapshot["owner"]
    hero_parts = normalize_tagline_parts(content["hero"])

    projects = []
    for index, pin in enumerate(snapshot["pinned"][:4]):
        full_name = pin["full_name"]
        meta = pinned_meta.get(full_name, {})
        repo = repo_stats.get(
            full_name,
            {"count": 0, "stars": pin["stars"], "forks": pin["forks"], "is_apache": full_name.startswith("apache/")},
        )
        repo_prs = sorted(
            (pr for pr in merged if pr["repo"] == full_name),
            key=lambda pr: pr["merged_at"],
            reverse=True,
        )
        selected = []
        for item in meta.get("selected", []):
            match = next((pr for pr in repo_prs if pr["number"] == item["number"]), None)
            if match:
                selected.append(
                    {
                        "number": match["number"],
                        "text": item["text"],
                        "title": match["title"],
                        "url": match["url"],
                    }
                )
        if len(selected) < 2:
            for pr in repo_prs:
                if all(item["number"] != pr["number"] for item in selected):
                    selected.append(
                        {
                            "number": pr["number"],
                            "text": clip_for_display(pr["title"], 50),
                            "title": pr["title"],
                            "url": pr["url"],
                        }
                    )
                if len(selected) >= 3:
                    break
        org = full_name.split("/")[0]
        display = meta.get("display") or pin["name"]
        language = pin.get("language") or "Open source"
        accent_key = meta.get("accent") or ("amber" if index == 0 else "accent")
        if accent_key == "mint":
            accent_key = "accent"
        if accent_key not in ("amber", "accent", "blue", "coral"):
            accent_key = "accent"
        projects.append(
            {
                "repo": full_name,
                "repo_url": pin["url"],
                "prs_url": f"https://github.com/{full_name}/pulls?q=is%3Apr+is%3Amerged+author%3A{owner}",
                "display": display,
                "eyebrow": meta.get("eyebrow") or f"PINNED {index + 1:02d} · {org.upper()} / CONTRIBUTOR",
                "subtitle": meta.get("subtitle") or f"{language.upper()} · OPEN SOURCE",
                "blurb": meta.get("blurb") or (pin.get("description") or f"Contributions to {full_name}."),
                "accent": accent_key,
                "selected": selected[:3],
                "merged_count": repo["count"],
                "stars": pin["stars"],
                "forks": pin["forks"],
                "stars_text": fmt_k(pin["stars"]),
                "forks_text": fmt_k(pin["forks"]),
                "language": language,
                "is_apache": full_name.startswith("apache/"),
            }
        )

    if len(projects) < 2:
        raise ValueError("the visual system expects at least two pinned repositories")

    pinned_two = projects[:2]
    cat_meta = [
        {
            "label": ("APACHE " if p["is_apache"] else "") + p["display"].upper(),
            "short": p["display"].upper(),
            "color_key": "amber" if i == 0 else "accent",
        }
        for i, p in enumerate(pinned_two)
    ]
    cat_meta.append({"label": "OTHER APACHE", "short": "OTHER APACHE", "color_key": "blue"})
    cat_meta.append({"label": "COMMUNITY", "short": "COMMUNITY", "color_key": "coral"})
    cat_repos = [p["repo"] for p in pinned_two]

    def cat_index(repo: str) -> int:
        if repo in cat_repos:
            return cat_repos.index(repo)
        return 2 if repo.startswith("apache/") else 3

    dated = [
        (date.fromisoformat(pr["merged_at"][:10]), cat_index(pr["repo"]), pr["repo"])
        for pr in merged
    ]
    trace = build_trace(dated, len(cat_meta))
    trace["cats"] = cat_meta

    more_upstream = []
    for repo_name, focus in content.get("more_upstream", {}).items():
        if repo_name in repo_stats:
            more_upstream.append(
                {
                    "repo": repo_name,
                    "count": repo_stats[repo_name]["count"],
                    "stars_text": fmt_k(repo_stats[repo_name]["stars"]),
                }
            )

    own_by_name = {repo["full_name"]: repo for repo in snapshot["own_repos"]}
    builds = []
    for item in content.get("builds", []):
        repo = own_by_name.get(item["repo"])
        if repo:
            builds.append(
                {
                    "repo": item["repo"],
                    "url": repo["url"],
                    "name": item["name"],
                    "summary": item["summary"],
                    "stars": repo["stars"],
                    "language": repo["language"] or "Code",
                }
            )

    sync_day = date.fromisoformat(snapshot["fetched_at"][:10])
    return {
        "snapshot": snapshot,
        "content": content,
        "stats": stats,
        "projects": projects,
        "trace": trace,
        "hero_parts": hero_parts,
        "more_upstream": more_upstream,
        "builds": builds,
        "sync_day": sync_day,
        "owner": owner,
    }


# --------------------------------------------------------------------------- hero
def render_hero(t: dict, ctx: dict, compact: bool = False) -> str:
    stats = ctx["stats"]
    hero = ctx["content"]["hero"]
    sync = fmt_day(ctx["sync_day"])
    stat_items = [
        (str(stats["merged_prs"]), "MERGED PRs"),
        (str(stats["apache_repos"]), "APACHE REPOS"),
        (str(stats["issues_opened"]), "ISSUES OPENED"),
        (str(stats["contributions_12mo"]), "CONTRIBUTIONS · 12 MO"),
    ]
    title = f"{hero['name']} — {hero['tagline']}"
    desc = (
        f"{hero['name']}: {hero['tagline']} "
        f"{stats['merged_prs']} merged pull requests, {stats['apache_repos']} Apache repositories, "
        f"{stats['issues_opened']} issues opened, {stats['contributions_12mo']} contributions in the last 12 months."
    )
    hero_name = hero["name"]
    if "-" in hero_name:
        name_left, name_right = hero_name.split("-", 1)
        name_markup = f'{esc(name_left)}<tspan fill="{t["accent"]}">-</tspan>{esc(name_right)}'
    else:
        name_markup = esc(hero_name)
    chip_specs: list[tuple[str, str | None]] = []
    for index, label in enumerate(hero["chips"]):
        dot = t["amber"] if index == 0 else (t["accent"] if index == 1 else None)
        chip_specs.append((label, dot))
    css = """
.pulse{animation:pulse 2.6s ease-in-out infinite}
.flow{stroke-dasharray:2 15;animation:flow 2.4s linear infinite}
.draw{stroke-dasharray:150;stroke-dashoffset:0;animation:draw 1.6s .25s ease-out both}
@keyframes pulse{0%,100%{opacity:1}50%{opacity:.35}}
@keyframes flow{to{stroke-dashoffset:-68}}
@keyframes draw{from{stroke-dashoffset:150}to{stroke-dashoffset:0}}
"""
    if not compact:
        w, h = 960, 332
        body = [panel_open(w, h, t, 16)]
        # background grid + faint glow
        grid = []
        for gx in range(0, w + 1, 80):
            grid.append(f'<path d="M{gx} 0V{h}" stroke="{t["grid"]}" stroke-width="1"/>')
        for gy in range(0, h + 1, 55):
            grid.append(f'<path d="M0 {gy}H{w}" stroke="{t["grid"]}" stroke-width="1"/>')
        body.append(
            '<defs><radialGradient id="glow" cx="50%" cy="50%" r="50%">'
            f'<stop offset="0%" stop-color="{t["accent"]}" stop-opacity=".17"/>'
            f'<stop offset="100%" stop-color="{t["accent"]}" stop-opacity="0"/>'
            "</radialGradient></defs>"
        )
        body.append(f'<g clip-path="url(#clip)">{"".join(grid)}<circle cx="810" cy="122" r="190" fill="url(#glow)"/></g>')
        body.append(plus_mark(616, 56, t))
        body.append(plus_mark(936, 212, t))
        # top bar
        pill_markup, _ = pill(
            32, 24, hero["status"], t, size=9.5, dot=t["accent"], color=t["ink"], spacing=1.5, dot_class="pulse"
        )
        body.append(pill_markup)
        body.append(tx(928, 40, f"SYNC {sync} · UTC", 9, t["dim"], font="mono", anchor="end", spacing=1.35))
        # signal graphic
        cx, cy = 790, 138
        for radius, dash in ((100, None), (72, "2 8"), (44, None)):
            extra = f' stroke-dasharray="{dash}"' if dash else ""
            opacity = ".55" if dash else "1"
            body.append(
                f'<circle cx="{cx}" cy="{cy}" r="{radius}" fill="none" stroke="{t["accent"] if dash else t["rule"]}" '
                f'stroke-width="1.2" opacity="{opacity}"{extra}/>'
            )
        body.append(f'<circle cx="{cx}" cy="{cy}" r="132" fill="none" stroke="{t["rule2"]}" stroke-width="1"/>')
        body.append(tx(654, 60, "SIGNAL PATH", 9.2, t["dim"], font="mono", spacing=1.8))
        body.append(tx(928, 60, "INGRESS → TRACE", 9.2, t["dim"], font="mono", anchor="end", spacing=1.35))
        p1 = "M688 104 Q736 138 790 138"
        p2 = "M790 138 Q838 102 890 96"
        for path in (p1, p2):
            body.append(f'<path d="{path}" fill="none" stroke="{t["rule"]}" stroke-width="2.2" stroke-linecap="round"/>')
            body.append(f'<path class="flow" d="{path}" fill="none" stroke="{t["accent"]}" stroke-width="2.2" stroke-linecap="round"/>')
        body.append(f'<path class="draw" d="M652 208H776" stroke="{t["accent"]}" stroke-width="1.4" stroke-linecap="round" opacity=".7"/>')
        # nodes
        body.append(f'<circle cx="688" cy="104" r="11" fill="{t["panel"]}" stroke="{t["amber"]}" stroke-width="1.8"/>')
        body.append(f'<circle cx="688" cy="104" r="4" fill="{t["amber"]}"/>')
        body.append(f'<circle cx="790" cy="138" r="16" fill="{t["panel"]}" stroke="{t["accent"]}" stroke-width="2"/>')
        body.append(f'<circle cx="790" cy="138" r="6" fill="{t["accent"]}"/>')
        body.append(f'<circle cx="890" cy="96" r="11" fill="{t["panel"]}" stroke="{t["blue"]}" stroke-width="1.8"/>')
        body.append(f'<circle cx="890" cy="96" r="4" fill="{t["blue"]}"/>')
        body.append(
            f'<circle cx="688" cy="82" r="2.2" fill="{t["amber"]}"/>'
            + tx(696, 85, "REQUEST", 8.8, t["muted"], font="mono", spacing=1.2)
            + f'<circle cx="744" cy="186" r="2.2" fill="{t["accent"]}"/>'
            + tx(752, 189, "GATEWAY", 8.8, t["muted"], font="mono", spacing=1.2)
            + f'<circle cx="836" cy="82" r="2.2" fill="{t["blue"]}"/>'
            + tx(844, 85, "TRACE", 8.8, t["muted"], font="mono", spacing=1.2)
        )
        # name
        name_size = fit_size(hero_name, 88, 560, 52)
        body.append(
            f'<text x="31" y="132" font-family="{FONT_SANS}" font-size="{name_size:g}" font-weight="800" '
            f'letter-spacing="-2.4" fill="{t["ink"]}">{name_markup}</text>'
        )
        tag_size, tag_lines = fit_rich_lines(
            ctx["hero_parts"], 590, [20.5, 20, 19.5, 19, 18.5, 18, 17.5, 17], max_lines=1
        )
        body.append(rich_line(33, 171, tag_lines[0], t, tag_size, weight=600))
        # chips
        pill_rows = layout_pill_rows(chip_specs, 896, size=9.3, spacing=1.05, pad=12, gap=8)
        if len(pill_rows) > 1:
            raise ValueError("hero.chips do not fit on one desktop row; shorten or remove a chip")
        x = 32
        for label, dot, _width in pill_rows[0]:
            markup, cw = pill(x, 190, label, t, size=9.3, dot=dot, color=t["muted"], spacing=1.05, height=27)
            body.append(markup)
            x += cw + 8
        body.append(f'<path d="M32 238H928" stroke="{t["rule"]}" stroke-width="1"/>')
        # stats
        col_w = (928 - 32) / 4
        for i, (value, label) in enumerate(stat_items):
            sx = 32 + i * col_w + (16 if i else 0)
            if i:
                body.append(f'<path d="M{32 + i * col_w:.1f} 254V306" stroke="{t["rule2"]}" stroke-width="1"/>')
            body.append(stat_cell(sx, 281, value, label, t, num_size=35, label_size=8.8))
    else:
        w, h = 480, 408
        body = [panel_open(w, h, t, 16)]
        grid = []
        for gx in range(0, w + 1, 60):
            grid.append(f'<path d="M{gx} 0V{h}" stroke="{t["grid"]}" stroke-width="1"/>')
        for gy in range(0, h + 1, 51):
            grid.append(f'<path d="M0 {gy}H{w}" stroke="{t["grid"]}" stroke-width="1"/>')
        body.append(
            '<defs><radialGradient id="glow" cx="50%" cy="50%" r="50%">'
            f'<stop offset="0%" stop-color="{t["accent"]}" stop-opacity=".14"/>'
            f'<stop offset="100%" stop-color="{t["accent"]}" stop-opacity="0"/>'
            "</radialGradient></defs>"
        )
        body.append(f'<g clip-path="url(#clip)">{"".join(grid)}<circle cx="430" cy="70" r="150" fill="url(#glow)"/></g>')
        body.append(plus_mark(446, 48, t, 3))
        pill_markup, _ = pill(
            20, 20, hero["status"], t, size=8.8, dot=t["accent"], color=t["ink"], spacing=1.25, height=24, pad=10, dot_class="pulse"
        )
        body.append(pill_markup)
        body.append(tx(460, 36, f"SYNC {sync}", 8.2, t["dim"], font="mono", anchor="end", spacing=1.1))
        compact_name_size = fit_size(hero_name, 64, 440, 40)
        body.append(
            f'<text x="19" y="118" font-family="{FONT_SANS}" font-size="{compact_name_size:g}" font-weight="800" '
            f'letter-spacing="-1.8" fill="{t["ink"]}">{name_markup}</text>'
        )
        compact_tag_size, compact_tag_lines = fit_rich_lines(
            ctx["hero_parts"],
            440,
            [17.2, 16.8, 16.4, 16, 15.6, 15.2, 14.8, 14.4],
            max_lines=2,
        )
        tag_ys = [152, 175] if len(compact_tag_lines) == 2 else [163]
        for y, words in zip(tag_ys, compact_tag_lines):
            body.append(rich_line(21, y, words, t, compact_tag_size, weight=600))
        compact_rows = layout_pill_rows(chip_specs, 440, size=8.5, spacing=0.85, pad=10, gap=7)
        if len(compact_rows) > 2:
            raise ValueError("hero.chips need more than two rows on mobile; shorten or remove a chip")
        for row_index, row in enumerate(compact_rows):
            x = 20
            y = 192 + row_index * 32
            for label, dot, _width in row:
                markup, cw = pill(x, y, label, t, size=8.5, dot=dot, color=t["muted"], spacing=0.85, height=25, pad=10)
                body.append(markup)
                x += cw + 7
        body.append(f'<path d="M20 262H460" stroke="{t["rule"]}" stroke-width="1"/>')
        for i, (value, label) in enumerate(stat_items):
            col = i % 2
            row = i // 2
            sx = 20 + col * 228
            y_num = 305 + row * 62
            body.append(stat_cell(sx, y_num, value, label, t, num_size=31, label_size=8.2))
        body.append(f'<path d="M20 334H460" stroke="{t["rule2"]}" stroke-width="1"/>')
    return document(t, w, h, title, desc, "".join(body), css)


# --------------------------------------------------------------------------- pinned cards
def wrap_blurb(text: str, max_w: float, size: float) -> list[str]:
    lines = wrap_lines(text, max_w, size, max_lines=2)
    if len(lines) < 2:
        return lines
    # balance two lines when the greedy wrap is very lopsided
    words = text.split()
    best = lines
    best_score = abs(sans_w(lines[0], size) - sans_w(lines[1], size))
    for cut in range(1, len(words)):
        first = " ".join(words[:cut])
        second = " ".join(words[cut:])
        if sans_w(first, size) <= max_w and sans_w(second, size) <= max_w:
            score = abs(sans_w(first, size) - sans_w(second, size))
            if score < best_score:
                best, best_score = [first, second], score
    return best


def card_colors(t: dict, project: dict) -> dict:
    accent = t[project["accent"]]
    return {"accent": accent}


def render_card(t: dict, ctx: dict, project: dict, index: int, compact: bool = False) -> str:
    accent = t[project["accent"]]
    selected = project["selected"]
    blurb_lines = wrap_blurb(project["blurb"], 430 if compact else 552, 13.2 if compact else 15)
    title = f"Pinned work {index + 1}: {project['display']} — {project['subtitle']}"
    desc = (
        f"{project['display']}: {project['blurb']} {project['merged_count']} merged pull requests by {ctx['owner']}; "
        f"project has {project['stars']} stars and {project['forks']} forks. Selected merged work: "
        + "; ".join(f"#{item['number']} {item['title']}" for item in selected)
        + "."
    )
    css = """
.pulse{animation:pulse 2.6s ease-in-out infinite}
@keyframes pulse{0%,100%{opacity:1}50%{opacity:.35}}
"""
    if not compact:
        w, h = 960, 292
        body = [panel_open(w, h, t, 16)]
        grid = []
        for gx in (648, 720, 792, 864, 928):
            grid.append(f'<path d="M{gx} 0V{h}" stroke="{t["grid"]}" stroke-width="1"/>')
        for gy in (60, 140, 220):
            grid.append(f'<path d="M620 {gy}H{w}" stroke="{t["grid"]}" stroke-width="1"/>')
        body.append(f'<g clip-path="url(#clip)">{"".join(grid)}<path d="M24 1.5H124" stroke="{accent}" stroke-width="3"/></g>')
        body.append(plus_mark(612, 30, t, 3))
        # left column
        body.append(tx(32, 36, project["eyebrow"], 10.2, accent, font="mono", weight=600, spacing=1.7))
        body.append(tx(29, 100, project["display"], 64, t["ink"], weight=800, spacing=-0.7))
        body.append(tx(32, 127, project["subtitle"], 10.6, t["muted"], font="mono", spacing=1.35))
        for i, line in enumerate(blurb_lines[:2]):
            body.append(tx(32, 158 + i * 20, line, 15, t["text"], weight=500))
        body.append(f'<path d="M32 194H592" stroke="{t["rule2"]}" stroke-width="1"/>')
        body.append(tx(32, 213, "SELECTED MERGED WORK", 9.2, t["dim"], font="mono", spacing=1.55))
        for i, item in enumerate(selected[:3]):
            y = 238 + i * 20
            num = f"#{item['number']}"
            body.append(f'<circle cx="32" cy="{y - 4}" r="2" fill="{accent}"/>')
            body.append(tx(42, y, num, 10.6, accent, font="mono", weight=600))
            text = clip_text(item["text"], 592 - 86, 13.2)
            body.append(tx(86, y, text, 13.2, t["text"], weight=500))
        # divider
        body.append(f'<path d="M620 32V260" stroke="{t["rule"]}" stroke-width="1"/>')
        # right column
        body.append(tx(648, 52, "MERGED PULL REQUESTS", 9.8, t["muted"], font="mono", spacing=1.55))
        body.append(tx(644, 136, str(project["merged_count"]), 86, accent, weight=800, spacing=-2))
        body.append(tx(648, 160, f"BY {ctx['owner'].upper()}", 9.4, t["dim"], font="mono", spacing=1.45))
        # radar rings
        ccx, ccy = 882, 108
        body.append(f'<circle cx="{ccx}" cy="{ccy}" r="54" fill="none" stroke="{t["rule"]}" stroke-width="1"/>')
        body.append(f'<circle cx="{ccx}" cy="{ccy}" r="35" fill="none" stroke="{t["rule"]}" stroke-width="1"/>')
        body.append(f'<circle cx="{ccx}" cy="{ccy}" r="35" fill="none" stroke="{accent}" stroke-width="1.2" stroke-dasharray="22 100" transform="rotate(-116 {ccx} {ccy})" opacity=".85"/>')
        body.append(f'<circle cx="{ccx}" cy="{ccy - 54}" r="3.2" fill="{accent}" class="pulse"/>')
        body.append(f'<circle cx="{ccx + 35}" cy="{ccy}" r="2.4" fill="{t["amber"]}"/>')
        body.append(f'<path d="M648 188H928" stroke="{t["rule"]}" stroke-width="1"/>')
        body.append(tx(648, 240, project["stars_text"], 25, t["ink"], weight=700, spacing=-0.5))
        body.append(tx(648, 258, "PROJECT STARS", 9.0, t["muted"], font="mono", spacing=1.15))
        body.append(tx(790, 240, project["forks_text"], 25, t["ink"], weight=700, spacing=-0.5))
        body.append(tx(790, 258, "PROJECT FORKS", 9.0, t["muted"], font="mono", spacing=1.15))
    else:
        w, h = 480, 340
        body = [panel_open(w, h, t, 14)]
        body.append(f'<g clip-path="url(#clip)"><path d="M22 1.5H108" stroke="{accent}" stroke-width="3"/></g>')
        body.append(tx(22, 31, project["eyebrow"], 8.8, accent, font="mono", weight=600, spacing=1.25))
        body.append(tx(19, 86, project["display"], 46, t["ink"], weight=800, spacing=-0.5))
        body.append(tx(22, 110, project["subtitle"], 9.0, t["muted"], font="mono", spacing=1.0))
        for i, line in enumerate(blurb_lines[:2]):
            body.append(tx(22, 138 + i * 18, line, 13.2, t["text"], weight=500))
        body.append(f'<path d="M22 172H458" stroke="{t["rule2"]}" stroke-width="1"/>')
        body.append(tx(22, 190, "SELECTED MERGED WORK", 8.5, t["dim"], font="mono", spacing=1.3))
        for i, item in enumerate(selected[:2]):
            y = 214 + i * 22
            body.append(f'<circle cx="22" cy="{y - 4}" r="2" fill="{accent}"/>')
            body.append(tx(31, y, f"#{item['number']}", 9.8, accent, font="mono", weight=600))
            body.append(tx(73, y, clip_text(item["text"], 382, 12.2), 12.2, t["text"], weight=500))
        body.append(f'<path d="M22 252H458" stroke="{t["rule"]}" stroke-width="1"/>')
        body.append(tx(22, 274, "MERGED PULL REQUESTS", 8.2, t["muted"], font="mono", spacing=1.2))
        body.append(tx(18, 317, str(project["merged_count"]), 46, accent, weight=800, spacing=-1.4))
        body.append(tx(82, 309, f"BY {ctx['owner'].upper()}", 8.2, t["dim"], font="mono", spacing=1.2))
        body.append(tx(270, 292, project["stars_text"], 22, t["ink"], weight=700, spacing=-0.4))
        body.append(tx(270, 310, "PROJECT STARS", 8.2, t["muted"], font="mono", spacing=0.95))
        body.append(tx(368, 292, project["forks_text"], 22, t["ink"], weight=700, spacing=-0.4))
        body.append(tx(368, 310, "PROJECT FORKS", 8.2, t["muted"], font="mono", spacing=0.95))
    return document(t, w, h, title, desc, "".join(body), css)


def render_card_footer(t: dict, ctx: dict, project: dict, compact: bool = False) -> str:
    accent = t[project["accent"]]
    count = project["merged_count"]
    title = f"Open {count} merged pull requests by {ctx['owner']} in {project['repo']}"
    desc = f"Ledger link for {project['repo']}: {count} merged pull requests authored by {ctx['owner']}."
    if not compact:
        w, h = 960, 48
        body = [panel_open(w, h, t, 12, fill=t["panel2"])]
        body.append(f'<circle cx="26" cy="24" r="3" fill="{accent}"/>')
        body.append(tx(38, 28, f"MERGED PR LEDGER  /  {project['repo']}", 9.8, t["muted"], font="mono", spacing=1.15))
        body.append(
            f'<text x="936" y="28" font-family="{FONT_MONO}" font-size="9.8" font-weight="600" '
            f'letter-spacing="1.15" fill="{accent}" text-anchor="end">OPEN {count} MERGED PULL REQUESTS ↗</text>'
        )
    else:
        w, h = 480, 48
        body = [panel_open(w, h, t, 12, fill=t["panel2"])]
        body.append(f'<circle cx="22" cy="24" r="3" fill="{accent}"/>')
        body.append(tx(32, 28, project["repo"], 9.2, t["muted"], font="mono", spacing=0.75))
        body.append(
            f'<text x="460" y="28" font-family="{FONT_MONO}" font-size="9.2" font-weight="600" '
            f'letter-spacing="0.75" fill="{accent}" text-anchor="end">{count} MERGED PRs ↗</text>'
        )
    return document(t, w, h, title, desc, "".join(body))


# --------------------------------------------------------------------------- trace
def tick_indices(bins: list[dict], compact: bool, bucket: str = "day") -> list[int]:
    count = len(bins)
    if count <= 1:
        return [0]
    if compact:
        k = min(4, count)
        return sorted({round(i * (count - 1) / (k - 1)) for i in range(k)})
    if bucket == "week":
        k = min(6, count)
        return sorted({round(i * (count - 1) / (k - 1)) for i in range(k)})
    idx = list(range(0, count, 7))
    if count - 1 - idx[-1] < 5 and len(idx) > 1:
        idx[-1] = count - 1
    elif idx[-1] != count - 1:
        idx.append(count - 1)
    return idx


def nice_step(max_total: int) -> int:
    if max_total <= 4:
        return 1
    if max_total <= 10:
        return 2
    if max_total <= 25:
        return 5
    return 10


def trace_meta_line(trace: dict) -> str:
    if trace["bucket"] == "day":
        return f"{fmt_day(trace['first'])} — {fmt_long(trace['last'])} · {trace['span_days']}-DAY SPAN"
    weeks_word = "WEEK" if trace["window_bins"] == 1 else "WEEKS"
    return f"WEEKLY · LAST {trace['window_bins']} {weeks_word} · ENDING {fmt_long(trace['last'])}"


def trace_mobile_meta(trace: dict) -> str:
    if trace["bucket"] == "day":
        return f"{trace['apache_repos']} APACHE PROJECTS · {trace['span_days']} DAYS"
    return f"WEEKLY · {trace['apache_repos']} APACHE PROJECTS · LAST {trace['window_bins']} WKS"


def trace_footnote(trace: dict, compact: bool = False) -> str:
    if trace["bucket"] == "day":
        if compact:
            return "Each bar = merged PRs per day."
        return "Each bar = merged pull requests per day, stacked by repository."
    if compact:
        return f"Each bar = merged PRs per week · last {trace['window_bins']} wks"
    extra = f" · {trace['older_total']} older outside view" if trace["older_total"] else ""
    return f"Each bar = merged PRs per week · rolling {trace['window_bins']}-week window{extra}"


def trace_peak_label(trace: dict, compact: bool = False) -> str:
    prefix = "PEAK" if trace["bucket"] == "day" else "PEAK WK"
    if compact:
        return f"{prefix} · {trace['max_day']} · {fmt_day(trace['peak']['date'])}"
    return f"{prefix} · {trace['max_day']} MERGED · {fmt_day(trace['peak']['date'])}"


def trace_description(ctx: dict) -> str:
    trace = ctx["trace"]
    daily = trace["bucket"] == "day"
    chart_word = "daily" if daily else "weekly"
    window_note = "" if daily else f" over a rolling {trace['window_bins']}-week window"
    peak_when = (
        f"on {fmt_day(trace['peak']['date'])}"
        if daily
        else f"in the week of {fmt_day(trace['peak']['date'])}"
    )
    older = (
        f" {trace['older_total']} older merged {plural(trace['older_total'], 'PR')} are outside this window."
        if trace["older_total"]
        else ""
    )
    return (
        f"Open-source trace: {trace['window_total']} merged pull requests across {trace['repo_count']} repositories "
        f"and {trace['apache_repos']} Apache projects{window_note}, {fmt_long(trace['first'])} to {fmt_long(trace['last'])} "
        f"({trace['window_days']} days). Stacked {chart_word} chart by repository: "
        + ", ".join(f"{cat['label']} {count}" for cat, count in zip(trace["cats"], trace["totals"]))
        + f". Peak: {trace['max_day']} merged pull requests {peak_when}.{older}"
    )


def render_trace(t: dict, ctx: dict, compact: bool = False) -> str:
    trace = ctx["trace"]
    bins = trace["bins"]
    cats = trace["cats"]
    totals = trace["totals"]
    sync = fmt_day(ctx["sync_day"])
    first, last = trace["first"], trace["last"]
    accent = t["accent"]
    owner = ctx["owner"]
    window_total = str(trace["window_total"])
    bucket = trace["bucket"]
    title = "Open-source trace — merged pull request activity"
    desc = trace_description(ctx)
    css = """
.bar{transform-box:fill-box;transform-origin:50% 100%;animation:grow .6s cubic-bezier(.2,.8,.2,1) both}
@keyframes grow{from{transform:scaleY(0)}to{transform:scaleY(1)}}
"""
    if not compact:
        w, h = 960, 444
        body = [panel_open(w, h, t, 16)]
        grid = []
        for gx in range(0, w + 1, 80):
            grid.append(f'<path d="M{gx} 0V{h}" stroke="{t["grid"]}" stroke-width="1"/>')
        body.append(f'<g clip-path="url(#clip)">{"".join(grid)}</g>')
        body.append(plus_mark(930, 30, t, 3))
        body.append(tx(32, 36, "OPEN SOURCE TRACE", 10.5, accent, font="mono", weight=600, spacing=2.0))
        body.append(tx(928, 36, f"UPDATED {sync} · AUTO", 9, t["dim"], font="mono", anchor="end", spacing=1.3))
        # headline
        meta_x = max(150.0, 29 + sans_w(window_total, 76) + 18)
        body.append(tx(29, 119, window_total, 76, t["ink"], weight=800, spacing=-2.4))
        body.append(tx(meta_x, 82, "MERGED PULL REQUESTS", 11.2, t["ink"], font="mono", weight=600, spacing=1.5))
        body.append(
            tx(
                meta_x,
                109,
                f"across {trace['repo_count']} repositories · {trace['apache_repos']} Apache projects",
                18.5,
                t["text"],
                weight=600,
            )
        )
        body.append(
            tx(
                meta_x,
                131,
                trace_meta_line(trace),
                9.4,
                t["dim"],
                font="mono",
                spacing=1.2,
            )
        )
        # legend
        legend_xs = (642, 800)
        legend_ys = (66, 92)
        for i, (cat, count) in enumerate(zip(cats, totals)):
            lx = legend_xs[i % 2]
            ly = legend_ys[i // 2]
            color = t[cat["color_key"]]
            body.append(f'<circle cx="{lx}" cy="{ly - 3}" r="4" fill="{color}"/>')
            body.append(tx(lx + 12, ly, cat["label"], 8.6, t["muted"], font="mono", spacing=0.55))
            body.append(tx(lx + 142, ly, str(count), 8.8, t["ink"], font="mono", weight=600, anchor="end"))
        # chart geometry
        x0, x1 = 64, 928
        y_base, y_top = 358, 182
        slot = (x1 - x0) / len(bins)
        bar_w = min(14.0, max(3.5, slot * 0.58))
        unit = (y_base - y_top - 10) / trace["max_day"]
        step = nice_step(trace["max_day"])
        for value in range(step, trace["max_day"] + 1, step):
            gy = y_base - value * unit
            body.append(f'<path d="M{x0} {gy:.1f}H{x1}" stroke="{t["rule2"]}" stroke-width="1" stroke-dasharray="2 6"/>')
            body.append(tx(x0 - 10, gy + 3, str(value), 8.2, t["dim"], font="mono", anchor="end"))
        body.append(tx(x0 - 10, y_top - 12, f"PRs / {bucket.upper()}", 8.0, t["dim"], font="mono", anchor="end", spacing=0.9))
        body.append(f'<path d="M{x0} {y_base}H{x1}" stroke="{t["rule"]}" stroke-width="1.2"/>')
        ticks = tick_indices(bins, compact=False, bucket=bucket)
        for position, index in enumerate(ticks):
            entry = bins[index]
            gx = x0 + (index + 0.5) * slot
            body.append(f'<path d="M{gx:.1f} {y_top - 6}V{y_base}" stroke="{t["rule2"]}" stroke-width="1" stroke-dasharray="2 6"/>')
            body.append(f'<path d="M{gx:.1f} {y_base}V{y_base + 5}" stroke="{t["rule"]}" stroke-width="1"/>')
            anchor = "start" if position == 0 else ("end" if position == len(ticks) - 1 else "middle")
            body.append(tx(gx, y_base + 22, fmt_day(entry["date"]), 8.6, t["muted"], font="mono", anchor=anchor, spacing=0.9))
        # peak annotation
        body.append(tx(x1, y_top - 14, trace_peak_label(trace), 8.5, t["dim"], font="mono", anchor="end", spacing=1.1))
        # bars
        for i, entry in enumerate(bins):
            if entry["total"] == 0:
                continue
            bx = x0 + i * slot + (slot - bar_w) / 2
            cursor = y_base
            for cat_idx, count in enumerate(entry["counts"]):
                if count <= 0:
                    continue
                seg_h = count * unit - 1.2
                cursor -= count * unit
                color = t[cats[cat_idx]["color_key"]]
                delay = 0.12 + min(i, 40) * 0.012
                body.append(
                    f'<rect class="bar" x="{bx:.2f}" y="{cursor + 0.6:.2f}" width="{bar_w:.2f}" height="{seg_h:.2f}" '
                    f'rx="2" fill="{color}" style="animation-delay:{delay:.2f}s"/>'
                )
        # footer
        body.append(f'<path d="M32 396H928" stroke="{t["rule2"]}" stroke-width="1"/>')
        body.append(tx(32, 420, trace_footnote(trace), 8.8, t["dim"], font="mono", spacing=0.7))
        body.append(tx(928, 420, f"github.com/{owner}", 8.8, t["dim"], font="mono", anchor="end", spacing=0.9))
    else:
        w, h = 480, 596
        body = [panel_open(w, h, t, 14)]
        grid = []
        for gx in range(0, w + 1, 60):
            grid.append(f'<path d="M{gx} 0V{h}" stroke="{t["grid"]}" stroke-width="1"/>')
        body.append(f'<g clip-path="url(#clip)">{"".join(grid)}</g>')
        body.append(tx(20, 32, "OPEN SOURCE TRACE", 8.9, accent, font="mono", weight=600, spacing=1.5))
        body.append(tx(460, 32, f"SYNC {sync}", 8.2, t["dim"], font="mono", anchor="end", spacing=1.0))
        meta_x = max(128.0, 16 + sans_w(window_total, 66) + 14)
        body.append(tx(16, 108, window_total, 66, t["ink"], weight=800, spacing=-2.1))
        body.append(tx(meta_x, 76, "MERGED PULL REQUESTS", 9.6, t["ink"], font="mono", weight=600, spacing=1.1))
        body.append(tx(meta_x, 101, f"across {trace['repo_count']} repositories", 16.5, t["text"], weight=600))
        body.append(tx(meta_x, 122, trace_mobile_meta(trace), 8.4, t["muted"], font="mono", spacing=1.0))
        body.append(tx(meta_x, 141, f"{fmt_day(first)} — {fmt_long(last)}", 8.3, t["dim"], font="mono", spacing=1.0))
        # legend 2x2
        for i, (cat, count) in enumerate(zip(cats, totals)):
            lx = 20 + (i % 2) * 228
            ly = 174 + (i // 2) * 24
            color = t[cat["color_key"]]
            body.append(f'<circle cx="{lx}" cy="{ly - 3}" r="3.6" fill="{color}"/>')
            body.append(tx(lx + 11, ly, cat["label"], 8.3, t["muted"], font="mono", spacing=0.4))
            body.append(tx(lx + 214, ly, str(count), 8.4, t["ink"], font="mono", weight=600, anchor="end"))
        # chart
        x0, x1 = 44, 460
        y_base, y_top = 504, 256
        slot = (x1 - x0) / len(bins)
        bar_w = min(8.0, max(2.2, slot * 0.58))
        unit = (y_base - y_top - 10) / trace["max_day"]
        step = nice_step(trace["max_day"])
        for value in range(step, trace["max_day"] + 1, step):
            gy = y_base - value * unit
            body.append(f'<path d="M{x0} {gy:.1f}H{x1}" stroke="{t["rule2"]}" stroke-width="1" stroke-dasharray="2 6"/>')
            body.append(tx(x0 - 8, gy + 3, str(value), 7.5, t["dim"], font="mono", anchor="end"))
        body.append(f'<path d="M{x0} {y_base}H{x1}" stroke="{t["rule"]}" stroke-width="1.2"/>')
        ticks = tick_indices(bins, compact=True, bucket=bucket)
        for position, index in enumerate(ticks):
            entry = bins[index]
            gx = x0 + (index + 0.5) * slot
            body.append(f'<path d="M{gx:.1f} {y_top - 4}V{y_base}" stroke="{t["rule2"]}" stroke-width="1" stroke-dasharray="2 6"/>')
            body.append(f'<path d="M{gx:.1f} {y_base}V{y_base + 4}" stroke="{t["rule"]}" stroke-width="1"/>')
            anchor = "start" if position == 0 else ("end" if position == len(ticks) - 1 else "middle")
            body.append(tx(gx, y_base + 20, fmt_day(entry["date"]), 7.9, t["muted"], font="mono", anchor=anchor, spacing=0.7))
        body.append(tx(x1, y_top - 12, trace_peak_label(trace, compact=True), 8.0, t["dim"], font="mono", anchor="end", spacing=0.9))
        for i, entry in enumerate(bins):
            if entry["total"] == 0:
                continue
            bx = x0 + i * slot + (slot - bar_w) / 2
            cursor = y_base
            for cat_idx, count in enumerate(entry["counts"]):
                if count <= 0:
                    continue
                seg_h = count * unit - 1.1
                cursor -= count * unit
                color = t[cats[cat_idx]["color_key"]]
                delay = 0.1 + min(i, 40) * 0.011
                body.append(
                    f'<rect class="bar" x="{bx:.2f}" y="{cursor + 0.55:.2f}" width="{bar_w:.2f}" height="{seg_h:.2f}" '
                    f'rx="1.6" fill="{color}" style="animation-delay:{delay:.2f}s"/>'
                )
        body.append(f'<path d="M20 548H460" stroke="{t["rule2"]}" stroke-width="1"/>')
        body.append(tx(20, 572, trace_footnote(trace, compact=True), 8.1, t["dim"], font="mono", spacing=0.6))
        body.append(tx(460, 572, f"github.com/{owner}", 8.1, t["dim"], font="mono", anchor="end", spacing=0.7))
    return document(t, w, h, title, desc, "".join(body), css)


# --------------------------------------------------------------------------- cta
def render_cta(t: dict, ctx: dict, compact: bool = False) -> str:
    cta = ctx["content"]["cta"]
    accent = t["accent"]
    owner = ctx["owner"]
    headline = cta["headline"]
    chips = list(cta.get("chips", []))
    title = f"{cta['eyebrow']} — {headline}"
    desc = f"{cta['eyebrow']}. {headline} Focus areas: {', '.join(chips)}."
    css = """.pulse{animation:pulse 2.8s ease-in-out infinite}@keyframes pulse{0%,100%{opacity:1}50%{opacity:.4}}"""
    if not compact:
        head_size, head_lines = fit_wrap(
            headline, 700, [31, 30, 29, 28, 27, 26, 25, 24, 23], max_lines=3
        )
        count = len(head_lines)
        if count >= 2:
            line_gap = 36 if head_size >= 29 else 34
            line_ys = [80 + i * line_gap for i in range(count)]
            chips_y = line_ys[-1] + 29
            extra_rows = count - 2
        else:
            line_ys = [98]
            chips_y = 145
            extra_rows = 0
        chip_size, chip_spacing, chip_gap = 9.2, 1.35, 17
        chip_lines = pack_joined(chips, "   /   ", 700, chip_size, chip_spacing) if chips else []
        last_chip_y = chips_y + max(0, len(chip_lines) - 1) * chip_gap
        w, h = 960, max(164, int(last_chip_y + 19))
        body = [panel_open(w, h, t, 16)]
        grid = []
        for gx in (720, 800, 880, 960):
            grid.append(f'<path d="M{gx} 0V{h}" stroke="{t["grid"]}" stroke-width="1"/>')
        body.append(f'<g clip-path="url(#clip)">{"".join(grid)}<path d="M24 1.5H96" stroke="{accent}" stroke-width="3"/></g>')
        body.append(tx(32, 34, cta["eyebrow"], 10.2, accent, font="mono", weight=600, spacing=2.0))
        for y, line in zip(line_ys, head_lines):
            body.append(tx(30, y, line, head_size, t["ink"], weight=700, spacing=-0.5))
        for index, line in enumerate(chip_lines):
            body.append(tx(32, chips_y + index * chip_gap, line, chip_size, t["muted"], font="mono", spacing=chip_spacing))
        # right badge
        cx, cy = 856, 82 + extra_rows * 18
        body.append(f'<circle cx="{cx}" cy="{cy}" r="52" fill="none" stroke="{t["rule"]}" stroke-width="1.2"/>')
        body.append(f'<circle cx="{cx}" cy="{cy}" r="40" fill="none" stroke="{accent}" stroke-width="1.3" stroke-dasharray="4 9" class="pulse"/>')
        body.append(f'<path d="M{cx - 13} {cy + 13}L{cx + 14} {cy - 14}M{cx - 4} {cy - 14}H{cx + 14}V{cy + 4}" fill="none" stroke="{accent}" stroke-width="2.4" stroke-linecap="round" stroke-linejoin="round"/>')
        body.append(f'<circle cx="{cx + 58}" cy="{cy - 44}" r="3" fill="{t["amber"]}"/>')
        body.append(f'<circle cx="{cx - 62}" cy="{cy + 36}" r="2.4" fill="{t["blue"]}"/>')
    else:
        head_size, head_lines = fit_wrap(
            headline, 440, [23.5, 23, 22.5, 22, 21.5, 21, 20.5, 20, 19.5, 19, 18.5], max_lines=3
        )
        count = len(head_lines)
        if count >= 2:
            line_gap = 30 if head_size >= 21 else 27
            line_ys = [76 + i * line_gap for i in range(count)]
            chips_y = line_ys[-1] + 36
        else:
            line_ys = [92]
            chips_y = 142
        chip_size, chip_spacing, chip_gap = 8.5, 1.1, 18
        chip_lines = pack_joined(chips, "  /  ", 440, chip_size, chip_spacing) if chips else []
        last_chip_y = chips_y + max(0, len(chip_lines) - 1) * chip_gap
        w, h = 480, max(198, int(last_chip_y + 36))
        body = [panel_open(w, h, t, 14)]
        body.append(f'<g clip-path="url(#clip)"><path d="M20 1.5H84" stroke="{accent}" stroke-width="3"/></g>')
        body.append(tx(20, 32, cta["eyebrow"], 8.8, accent, font="mono", weight=600, spacing=1.6))
        body.append(tx(460, 32, f"{owner} ↗", 8.8, accent, font="mono", anchor="end", spacing=1.1))
        for y, line in zip(line_ys, head_lines):
            body.append(tx(19, y, line, head_size, t["ink"], weight=700, spacing=-0.4))
        for index, line in enumerate(chip_lines):
            body.append(tx(20, chips_y + index * chip_gap, line, chip_size, t["muted"], font="mono", spacing=chip_spacing))
    return document(t, w, h, title, desc, "".join(body), css)


# --------------------------------------------------------------------------- alt text & readme
def alt_hero(ctx: dict) -> str:
    stats = ctx["stats"]
    hero = ctx["content"]["hero"]
    return (
        f"{hero['name']} — {hero['tagline']} {stats['merged_prs']} merged PRs, "
        f"{stats['apache_repos']} Apache repositories, {stats['issues_opened']} issues opened, "
        f"{stats['contributions_12mo']} contributions in the last 12 months."
    )


def alt_card(project: dict, owner: str) -> str:
    work = "; ".join(f"#{item['number']} {item['title']}" for item in project["selected"])
    return (
        f"Pinned work: {project['display']} — {project['subtitle']}. {project['blurb']} "
        f"{project['merged_count']} merged pull requests by {owner}; project scale: "
        f"{project['stars']} stars and {project['forks']} forks. Selected merged work: {work}."
    )


def alt_footer(project: dict, owner: str) -> str:
    return f"Open the ledger of {project['merged_count']} merged pull requests by {owner} in {project['repo']}."


def alt_trace(ctx: dict) -> str:
    return trace_description(ctx)


def alt_cta(ctx: dict) -> str:
    cta = ctx["content"]["cta"]
    return f"{cta['eyebrow']}. {cta['headline']} Focus areas: {', '.join(cta.get('chips', []))}."


def image_html(name: str, alt: str, base: str, width: str, *, theme: str | None = None, compact: bool = False) -> str:
    base = base.rstrip("/")
    if theme:
        suffix = "-small" if compact else ""
        src = f"{base}/{name}{suffix}-{theme}.svg"
        return f'<img src="{src}" width="{width}" alt={quoteattr(alt)}>'
    small = (
        f'<source media="(max-width: 680px) and (prefers-color-scheme: dark)" srcset="{base}/{name}-small-dark.svg">'
        f'<source media="(max-width: 680px)" srcset="{base}/{name}-small-light.svg">'
    )
    return (
        f"<picture>{small}"
        f'<source media="(prefers-color-scheme: dark)" srcset="{base}/{name}-dark.svg">'
        f'<img src="{base}/{name}-light.svg" width="{width}" alt={quoteattr(alt)}>'
        "</picture>"
    )


def readme_body(ctx: dict, base: str, *, theme: str | None = None, compact: bool = False) -> str:
    width = "100%"
    intro = ctx["content"]["intro"]
    parts: list[str] = []
    parts.append('<div align="center">')
    parts.append(image_html("hero", alt_hero(ctx), base, width, theme=theme, compact=compact))
    parts.append("</div>")
    parts.append(f'<p align="center"><strong>{esc(intro["en"].split(". ")[0])}.</strong> {esc(". ".join(intro["en"].split(". ")[1:]))}</p>')
    parts.append(f'<p align="center"><sub>中文：{esc(intro["zh"])}</sub></p>')

    for index, project in enumerate(ctx["projects"], 1):
        card = image_html(
            f"card-{index}", alt_card(project, ctx["owner"]), base, width, theme=theme, compact=compact
        )
        footer = image_html(
            f"card-{index}-footer",
            alt_footer(project, ctx["owner"]),
            base,
            width,
            theme=theme,
            compact=compact,
        )
        parts.append(
            '<div align="center">\n\n'
            f'<a href="{project["repo_url"]}">{card}</a><br>'
            f'<a href="{project["prs_url"]}">{footer}</a>'
            "\n\n</div>"
        )

    parts.append('<div align="center">')
    parts.append(image_html("trace", alt_trace(ctx), base, width, theme=theme, compact=compact))
    parts.append("</div>")

    headings = ctx["content"].get("headings", {})
    if ctx["more_upstream"]:
        parts.append(f'<h3 align="center">{esc(headings.get("more_upstream", "More upstream work"))}</h3>')
        items = []
        for item in ctx["more_upstream"]:
            url = f"https://github.com/{item['repo']}"
            items.append(
                f'<li><a href="{url}"><code>{esc(item["repo"])}</code></a> — '
                f'<strong>{item["count"]} merged {plural(item["count"], "PR")}</strong><br>'
                f'{esc(ctx["content"]["more_upstream"][item["repo"]])}</li>'
            )
        parts.append("<ul>\n" + "\n".join(items) + "\n</ul>")

    if ctx["builds"]:
        parts.append(f'<h3 align="center">{esc(headings.get("also_building", "Also building"))}</h3>')
        items = []
        for item in ctx["builds"]:
            items.append(
                f'<li><a href="{item["url"]}"><strong>{esc(item["name"])}</strong></a> — '
                f'<code>{esc(item["language"])}</code> · ★&nbsp;{item["stars"]}<br>'
                f'{esc(item["summary"])}</li>'
            )
        parts.append("<ul>\n" + "\n".join(items) + "\n</ul>")

    parts.append('<div align="center">')
    parts.append(image_html("cta", alt_cta(ctx), base, width, theme=theme, compact=compact))
    parts.append("</div>")
    owner = ctx["owner"]
    links = ctx["content"].get("links", {})
    follow_label = str(links.get("follow", "Follow @{owner}")).replace("{owner}", owner)
    merged_label = links.get("merged_prs", "All merged PRs")
    conversation_label = links.get("conversation", "Start a conversation")
    parts.append(
        '<p align="center">'
        f'<a href="https://github.com/{owner}"><strong>{esc(follow_label)}</strong></a>'
        f' · <a href="https://github.com/pulls?q=is%3Apr+is%3Amerged+author%3A{owner}">{esc(merged_label)}</a>'
        f' · <a href="https://github.com/{owner}/{owner}/issues/new">{esc(conversation_label)}</a>'
        "</p>"
    )
    return "\n\n".join(parts) + "\n"


# --------------------------------------------------------------------------- build assets
def build_assets(ctx: dict, out_dir: Path) -> dict[str, str]:
    out_dir.mkdir(parents=True, exist_ok=True)
    # remove stale generated SVGs so deleted assets cannot linger
    for stale in out_dir.glob("*.svg"):
        stale.unlink()
    expected: dict[str, str] = {}
    card_builders = []
    for index, project in enumerate(ctx["projects"], 1):
        card_builders.append((f"card-{index}", lambda t, p=project, i=index: render_card(t, ctx, p, i, False)))
        card_builders.append((f"card-{index}-footer", lambda t, p=project: render_card_footer(t, ctx, p, False)))
        card_builders.append((f"card-{index}-small", lambda t, p=project, i=index: render_card(t, ctx, p, i, True)))
        card_builders.append((f"card-{index}-footer-small", lambda t, p=project: render_card_footer(t, ctx, p, True)))
    builders = {
        "hero": lambda t: render_hero(t, ctx, False),
        "hero-small": lambda t: render_hero(t, ctx, True),
        "trace": lambda t: render_trace(t, ctx, False),
        "trace-small": lambda t: render_trace(t, ctx, True),
        "cta": lambda t: render_cta(t, ctx, False),
        "cta-small": lambda t: render_cta(t, ctx, True),
    }
    for name, fn in card_builders:
        builders[name] = fn
    for theme_name, t in THEMES.items():
        for name, builder in builders.items():
            filename = f"{name}-{theme_name}.svg"
            svg = builder(t)
            (out_dir / filename).write_text(svg, encoding="utf-8")
            expected[name] = filename
    (out_dir / "data.json").write_text(
        json.dumps(
            {
                "generated_from": ctx["snapshot"]["fetched_at"],
                "stats": ctx["stats"],
                "pinned": [
                    {
                        "repo": p["repo"],
                        "display": p["display"],
                        "merged_prs": p["merged_count"],
                        "stars": p["stars"],
                        "forks": p["forks"],
                    }
                    for p in ctx["projects"]
                ],
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    return expected


# --------------------------------------------------------------------------- preview
PREVIEW_CSS = """
*{box-sizing:border-box}
html,body{margin:0;padding:0}
body{font-family:-apple-system,BlinkMacSystemFont,"Segoe UI","Noto Sans",Helvetica,Arial,sans-serif;background:var(--page-bg);color:var(--fg);-webkit-font-smoothing:antialiased}
a{color:var(--link);text-decoration:none}
.topbar{height:62px;background:var(--header-bg);border-bottom:1px solid var(--border);display:flex;align-items:center;gap:16px;padding:0 32px}
.topbar .mark{width:30px;height:30px;border-radius:50%;background:var(--fg);opacity:.9;display:flex;align-items:center;justify-content:center;color:var(--header-bg);font-weight:800;font-size:15px}
.search{flex:0 1 320px;height:30px;border:1px solid var(--border);border-radius:6px;background:var(--input-bg);color:var(--muted);font-size:13px;display:flex;align-items:center;padding:0 10px}
.topbar .spacer{flex:1}
.topbar .avatar-mini{width:28px;height:28px;border-radius:50%;border:1px solid var(--border)}
.layout{max-width:1280px;margin:0 auto;padding:24px 32px 64px;display:grid;grid-template-columns:296px minmax(0,1fr);gap:32px}
.sidebar{font-size:14px}
.avatar{width:100%;aspect-ratio:1;border-radius:50%;border:1px solid var(--border);display:block;object-fit:cover;background:var(--card-bg)}
.side-name{font-size:24px;font-weight:600;margin:16px 0 2px;letter-spacing:-.3px}
.side-login{font-size:19px;color:var(--muted);margin:0 0 14px;font-weight:300}
.bio{margin:0 0 14px;line-height:1.5;color:var(--fg)}
.side-note{margin:-8px 0 12px;font-size:11px;color:var(--muted);line-height:1.4}
.followers{display:flex;gap:14px;align-items:center;color:var(--muted);font-size:13px;margin-bottom:14px}
.side-links{list-style:none;padding:0;margin:0 0 18px;display:grid;gap:7px;font-size:14px;color:var(--muted)}
.side-links li::before{content:"◆";font-size:8px;margin-right:8px;color:var(--muted);vertical-align:2px}
.side-card{border-top:1px solid var(--border);padding-top:16px;margin-top:16px}
.side-card h4{font-size:13px;color:var(--muted);margin:0 0 8px;font-weight:600}
.side-card p{margin:0 0 8px;font-size:13px;color:var(--muted);line-height:1.5}
.side-card code{font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-size:12px;background:var(--code-bg);padding:2px 5px;border-radius:4px;color:var(--fg)}
.tabs{display:flex;gap:4px;border-bottom:1px solid var(--border);margin-bottom:16px;font-size:14px;color:var(--muted);flex-wrap:wrap}
.tabs span{padding:8px 12px;border-bottom:2px solid transparent}
.tabs span.on{color:var(--fg);font-weight:600;border-bottom-color:var(--accent-orange)}
.readme{border:1px solid var(--border);border-radius:8px;background:var(--card-bg);overflow:hidden}
.readme-head{height:44px;border-bottom:1px solid var(--border);display:flex;align-items:center;gap:8px;padding:0 16px;font-size:13px;color:var(--muted);background:var(--card-head)}
.readme-head strong{color:var(--fg);font-weight:600}
.readme-body{padding:30px 32px 28px;font-size:15px;line-height:1.55;overflow-wrap:break-word}
.readme-body img{display:inline-block;vertical-align:top;max-width:100%;height:auto}
.readme-body [align="center"]{text-align:center}
.readme-body p{margin:0 0 16px}
.readme-body h3{font-size:19px;margin:28px 0 12px;border-bottom:0}
.readme-body table{border-collapse:collapse;width:100%;margin:0 0 20px;font-size:14px;display:table}
.readme-body th{background:var(--table-head);border:1px solid var(--border);padding:8px 12px;font-weight:600;text-align:left}
.readme-body td{border:1px solid var(--border);padding:8px 12px;vertical-align:top}
.readme-body td[align="right"],.readme-body th[align="right"]{white-space:nowrap}
.readme-body tr:nth-child(2n) td{background:var(--row-alt)}
.readme-body code{font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-size:12.5px;background:var(--code-bg);padding:2px 5px;border-radius:4px}
.readme-body sub{font-size:12.5px;color:var(--muted);line-height:1.7}
.readme-body ul{padding-left:24px;margin:0 0 20px}
.readme-body li{margin:0 0 12px;line-height:1.55}
.readme-body li code{font-size:12.5px}
.pinned-title{font-size:16px;font-weight:600;margin:28px 0 12px;padding-bottom:8px;border-bottom:1px solid var(--border)}
.pinned{display:grid;grid-template-columns:1fr 1fr;gap:16px}
.pin{border:1px solid var(--border);border-radius:6px;padding:16px;background:var(--card-bg)}
.pin h4{margin:0 0 8px;font-size:14px;font-weight:600}
.pin h4 code{font-family:ui-monospace,SFMono-Regular,Consolas,monospace;font-weight:400;color:var(--muted);font-size:12px}
.pin p{margin:0 0 14px;font-size:12.5px;color:var(--muted);line-height:1.5}
.pin .meta{display:flex;gap:14px;font-size:12px;color:var(--muted)}
.dot{width:10px;height:10px;border-radius:50%;display:inline-block;margin-right:5px;vertical-align:-1px}
.preview-bar{position:sticky;top:0;z-index:9;display:flex;gap:8px;align-items:center;padding:8px 32px;font-size:12px;background:var(--bar-bg);border-bottom:1px solid var(--border);color:var(--muted)}
.preview-bar a{color:var(--fg);padding:3px 8px;border:1px solid var(--border);border-radius:5px}
.preview-bar a.on{background:var(--fg);color:var(--page-bg);border-color:var(--fg)}
body.mobile{background:#11161d;overflow-x:hidden}
body.mobile .topbar,body.mobile .layout{max-width:430px;margin:0 auto;width:430px}
body.mobile .topbar{padding:0 16px;height:52px}
body.mobile .layout{display:block;padding:14px 12px 40px}
body.mobile .sidebar{display:none}
body.mobile .tabs{display:none}
body.mobile .readme-body{padding:16px 14px 18px}
body.mobile .pinned{grid-template-columns:1fr}
body.mobile .readme-body table{font-size:12px;width:100%}
body.mobile .readme-body th,body.mobile .readme-body td{padding:6px 7px;word-break:break-word}
body.mobile .readme-body th:first-child,body.mobile .readme-body td:first-child{width:37%}
body.mobile .readme-body code{word-break:break-word}
body.mobile .preview-bar{max-width:430px;width:430px;margin:0 auto;padding:6px 10px;flex-wrap:wrap}
.theme-dark{--page-bg:#0d1117;--header-bg:#010409;--card-bg:#0d1117;--card-head:#161b22;--input-bg:#0d1117;--fg:#e6edf3;--muted:#8b949e;--border:#30363d;--link:#4493f8;--code-bg:rgba(110,118,129,.4);--table-head:#161b22;--row-alt:#0d1117;--bar-bg:#161b22;--accent-orange:#f78166}
.theme-light{--page-bg:#ffffff;--header-bg:#f6f8fa;--card-bg:#ffffff;--card-head:#f6f8fa;--input-bg:#f6f8fa;--fg:#1f2328;--muted:#59636e;--border:#d1d9e0;--link:#0969da;--code-bg:rgba(175,184,193,.2);--table-head:#f6f8fa;--row-alt:#f6f8fa;--bar-bg:#f6f8fa;--accent-orange:#fd8c73}
"""


def build_preview(ctx: dict, out_dir: Path, assets_dir: Path | None = None) -> list[Path]:
    out_dir.mkdir(parents=True, exist_ok=True)
    # Preview pages use animation-free copies so screenshots and first paint show final states.
    static_dir = out_dir / "static"
    static_dir.mkdir(parents=True, exist_ok=True)
    dist_dir = assets_dir or (ROOT / "dist")
    for stale in static_dir.glob("*.svg"):
        stale.unlink()
    for svg_path in dist_dir.glob("*.svg"):
        static_svg = svg_path.read_text(encoding="utf-8").replace(
            "</style>", "*{animation:none!important}</style>", 1
        )
        (static_dir / svg_path.name).write_text(static_svg, encoding="utf-8")
    dist_base = "static"
    # download avatar for offline preview if missing
    avatar_path = out_dir / "avatar.png"
    if not avatar_path.exists():
        try:
            import urllib.request

            req = urllib.request.Request(ctx["snapshot"]["profile"]["avatar_url"], headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=30) as response:
                avatar_path.write_bytes(response.read())
        except Exception:  # noqa: BLE001 - preview still works without avatar file
            avatar_path = None  # type: ignore[assignment]
    owner = ctx["owner"]
    profile = ctx["snapshot"]["profile"]
    profile_copy = ctx["content"].get("profile", {})
    display_name = profile.get("name") or profile_copy.get("name") or owner
    bio = profile.get("bio") or profile_copy.get("bio") or ""
    bio_pending = not profile.get("bio") and bool(bio)
    highlights = profile_copy.get("highlights", [])
    focus_label = profile_copy.get("focus_label", "FOCUS REPOS")
    generated: list[Path] = []
    for view in ("desktop", "mobile"):
        for theme in ("dark", "light"):
            compact = view == "mobile"
            body = readme_body(ctx, dist_base, theme=theme, compact=compact)
            pins = []
            for project in ctx["projects"]:
                pins.append(
                    f'<div class="pin"><h4><a href="{project["repo_url"]}"><code>{esc(project["repo"])}</code></a></h4>'
                    f'<p>{esc(project["blurb"])}</p>'
                    f'<div class="meta"><span><span class="dot" style="background:{THEMES[theme]["amber"] if project["accent"] == "amber" else THEMES[theme]["accent"]}"></span>{esc(project["language"])}</span>'
                    f'<span>★ {project["stars"]}</span><span>Forks {project["forks"]}</span></div></div>'
                )
            sidebar = ""
            if view == "desktop":
                avatar_html = f'<img class="avatar" src="avatar.png" alt="{esc(owner)} avatar">' if avatar_path else '<div class="avatar"></div>'
                login = owner if display_name == owner else f"@{owner}"
                note = '<div class="side-note">Bio 文案来自 content.json，待同步到 GitHub 账号资料</div>' if bio_pending else ""
                highlights_html = "".join(f"<li>{esc(item)}</li>" for item in highlights)
                sidebar = (
                    '<aside class="sidebar">'
                    f"{avatar_html}"
                    f'<div class="side-name">{esc(display_name)}</div>'
                    f'<div class="side-login">{esc(login)}</div>'
                    f'<p class="bio">{esc(bio)}</p>'
                    f"{note}"
                    f'<div class="followers"><span><strong>{profile["followers"]}</strong> followers</span>'
                    f'<span>·</span><span><strong>{profile["following"]}</strong> following</span></div>'
                    f'<ul class="side-links">{highlights_html}</ul>'
                    f'<div class="side-card"><h4>{esc(focus_label)}</h4>'
                    + "".join(f'<p><code>{esc(p["repo"])}</code></p>' for p in ctx["projects"])
                    + '</div></aside>'
                )
            bar = (
                f'<div class="preview-bar"><span>本地预览（非 GitHub 实机）</span>'
                f'<a class="{"on" if theme == "dark" else ""}" href="{view}-dark.html">Dark</a>'
                f'<a class="{"on" if theme == "light" else ""}" href="{view}-light.html">Light</a>'
                f'<a class="{"on" if view == "desktop" else ""}" href="desktop-{theme}.html">Desktop</a>'
                f'<a class="{"on" if view == "mobile" else ""}" href="mobile-{theme}.html">Mobile</a></div>'
            )
            page = f"""<!doctype html>
<html lang="en" class="theme-{theme}">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>{esc(owner)} · Profile README preview ({view}, {theme})</title>
<style>{PREVIEW_CSS}</style>
</head>
<body class="{'mobile' if compact else 'desktop'}">
{bar}
<header class="topbar"><div class="mark">G</div><div class="search">Type / to search</div><div class="spacer"></div><img class="avatar-mini" src="avatar.png" alt=""></header>
<div class="layout">
{sidebar}
<main>
<div class="tabs"><span class="on">Overview</span><span>Repositories</span><span>Projects</span><span>Packages</span><span>Stars</span></div>
<section class="readme">
<div class="readme-head"><strong>{esc(owner)}</strong> / README.md</div>
<div class="readme-body">
{body}
</div>
</section>
<div class="pinned-title">Pinned</div>
<div class="pinned">
{''.join(pins)}
</div>
</main>
</div>
</body>
</html>
"""
            path = out_dir / f"{view}-{theme}.html"
            path.write_text(page, encoding="utf-8")
            generated.append(path)
    return generated


# --------------------------------------------------------------------------- cli
def load_inputs() -> tuple[dict, dict]:
    snapshot = json.loads(SNAPSHOT_PATH.read_text(encoding="utf-8"))
    content = json.loads(CONTENT_PATH.read_text(encoding="utf-8"))
    return snapshot, content


def write_readme(ctx: dict, base: str) -> Path:
    readme = ROOT / "README.md"
    readme.write_text(readme_body(ctx, base), encoding="utf-8")
    return readme


def extract_image_base(text: str) -> str | None:
    match = re.search(r'<img src="([^"]+)/hero-light\.svg"', text)
    return match.group(1) if match else None


def check_readme(ctx: dict, readme_path: Path | None = None) -> list[str]:
    path = readme_path or (ROOT / "README.md")
    if not path.exists():
        return [f"{path} is missing"]
    text = path.read_text(encoding="utf-8")
    base = extract_image_base(text)
    if not base:
        return ["README.md has no <img .../hero-light.svg> image base"]
    expected = readme_body(ctx, base)
    if text == expected:
        return []
    actual_lines = text.splitlines()
    expected_lines = expected.splitlines()
    for number, (left, right) in enumerate(zip(actual_lines, expected_lines), 1):
        if left != right:
            return [
                "README.md is out of date with data/snapshot.json and data/content.json "
                f"(first difference at line {number}); regenerate it with --readme-base {base}"
            ]
    return [
        "README.md is out of date with data/snapshot.json and data/content.json "
        f"(line count {len(actual_lines)} != {len(expected_lines)}); regenerate it with --readme-base {base}"
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", help="Directory for generated SVG assets")
    parser.add_argument("--readme-base", help="Base URL/path used for image references in README.md")
    parser.add_argument("--preview", action="store_true", help="Build local preview HTML pages")
    parser.add_argument(
        "--check-readme",
        action="store_true",
        help="Exit non-zero unless README.md matches the current snapshot, content and its image base",
    )
    args = parser.parse_args()

    snapshot, content = load_inputs()
    ctx = prepare(snapshot, content)
    if args.out:
        out_dir = Path(args.out)
        if not out_dir.is_absolute():
            out_dir = ROOT / out_dir
        build_assets(ctx, out_dir)
        print(f"assets: {out_dir} ({len(list(out_dir.glob('*.svg')))} svg)")
    if args.readme_base:
        path = write_readme(ctx, args.readme_base)
        print(f"README: {path} (base={args.readme_base})")
    if args.preview:
        if not args.out:
            build_assets(ctx, ROOT / "dist")
        preview_dir = ROOT / "preview"
        pages = build_preview(ctx, preview_dir)
        print(f"preview: {len(pages)} pages in {preview_dir}")
    if args.check_readme:
        errors = check_readme(ctx)
        if errors:
            for error in errors:
                print(f"README check failed: {error}", file=sys.stderr)
            return 1
        print(f"README verified against snapshot fetched at {snapshot['fetched_at']}")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:  # noqa: BLE001 - concise error for local and CI
        print(f"generate failed: {exc}", file=sys.stderr)
        raise
