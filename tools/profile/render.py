"""Render the dan-cun profile console into assets/ (reduced-noise terminal edition).

Adapted from George Kobaidze's MIT-licensed profile template
(https://github.com/georgekobaidze/georgekobaidze). Every slice is 880px wide and a
multiple of 40px tall; only the first slice draws the top edge and only the last closes it.
Run fetch.py first to refresh data/*.json; this script only reads data files and content.json.
"""
from __future__ import annotations

import base64
import datetime
import hashlib
import html
import io
import json
import math
import pathlib
import re
import textwrap

from fontTools import subset
from fontTools.ttLib import TTFont

HERE = pathlib.Path(__file__).resolve().parent
ROOT = HERE.parent.parent
DATA = HERE / "data"
OUT = ROOT / "assets"
FONT_DIR = HERE / "fonts"
CONTENT = json.loads((HERE / "content.json").read_text(encoding="utf-8"))
ICONS = json.loads((HERE / "icons.json").read_text(encoding="utf-8"))

BG = "#05080f"
CYAN, BLUE, GREEN, AMBER, VIOLET = "#5ad6ee", "#6ea8fe", "#57d68a", "#e3b341", "#b392f0"
FG, WH, DIM, MUTED = "#c9d1d9", "#eef7fa", "#8b949e", "#6e7681"
ACCENTS = {"cyan": CYAN, "blue": BLUE, "green": GREEN, "amber": AMBER, "violet": VIOLET}
W, M = 880, 16
FL, FR = M, W - M
X = 52
e = html.escape
USER = CONTENT.get("user", "dan-cun")
PINS = CONTENT.get("pinned", [])
LINKS = CONTENT.get("links", [])
STACK = CONTENT.get("stack", [])
REPO_DISPLAY = CONTENT.get("repo_display", {})


def visible(markup):
    return html.unescape(re.sub(r"<[^>]+>", "", markup))


def clip_chars(text, limit):
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


def fmt(n):
    return "—" if n is None else f"{n:,}"


def fmt_short(n):
    if n is None:
        return "—"
    if n < 1000:
        return str(n)
    scaled = n / 1000
    return f"{scaled:.0f}K" if scaled >= 100 else f"{scaled:.1f}K"


def merged_count(stats, repo):
    for item in stats.get("merged_by_repo", []):
        if item.get("repo") == repo:
            return int(item.get("count", 0))
    return 0


def accent_color(key):
    return ACCENTS.get(key or "", CYAN)


def faces(text, weights=(400, 700)):
    text += "0123456789"
    out = []
    for weight in weights:
        font = TTFont(FONT_DIR / f"jetbrains-mono-latin-{weight}-normal.woff2", recalcTimestamp=False)
        options = subset.Options()
        options.flavor = "woff2"
        options.layout_features = []
        subsetter = subset.Subsetter(options=options)
        subsetter.populate(text=text)
        subsetter.subset(font)
        buf = io.BytesIO()
        font.flavor = "woff2"
        font.save(buf)
        out.append(
            f"@font-face{{font-family:'JBM';font-weight:{weight};src:url(data:font/woff2;base64,"
            f"{base64.b64encode(buf.getvalue()).decode()}) format('woff2')}}"
        )
    return "".join(out)


BASE_CSS = f"""text{{font-family:'JBM',ui-monospace,SFMono-Regular,Menlo,Consolas,monospace;font-size:15px}}
.dim{{fill:{DIM}}}.cy{{fill:{CYAN}}}.fg{{fill:{FG}}}.gr{{fill:{GREEN}}}.wh{{fill:{WH}}}.am{{fill:{AMBER}}}.bl{{fill:{BLUE}}}
@keyframes fadein{{from{{opacity:0;transform:translateX(-6px)}}to{{opacity:1;transform:none}}}}
@keyframes blink{{0%,49%{{opacity:1}}50%,100%{{opacity:0}}}}
@keyframes pulse{{0%,100%{{opacity:1}}50%{{opacity:.35}}}}
.ln{{animation:fadein .35s ease-out both}}
.cursor{{animation:blink 1.05s step-end infinite}}
.dot{{animation:pulse 2s ease-in-out infinite}}"""

DEFS = f"""<pattern id="grid" width="40" height="40" patternUnits="userSpaceOnUse"><path d="M40 0H0V40" fill="none" stroke="{CYAN}" stroke-opacity=".055"/></pattern>"""


def slice_svg(h, body, *, title, desc, text="", top=False, bottom=False, css="", defs="", weights=(400, 700)):
    assert h % 40 == 0, h
    y0 = M if top else 0
    y1 = h - M if bottom else h
    rails = f"M{FL} {y0}V{y1}M{FR} {y0}V{y1}"
    if top:
        rails += f"M{FL} {y0}H{FR}"
    if bottom:
        rails += f"M{FL} {y1}H{FR}"
    corners = ""
    if top:
        corners += f'<path d="M{FL-7} {y0+18}V{y0-7}H{FL+18}"/><path d="M{FR-18} {y0-7}H{FR+7}V{y0+18}"/>'
    if bottom:
        corners += f'<path d="M{FL-7} {y1-18}V{y1+7}H{FL+18}"/><path d="M{FR-18} {y1+7}H{FR+7}V{y1-18}"/>'
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{W}" height="{h}" viewBox="0 0 {W} {h}" role="img" aria-labelledby="t d">
<title id="t">{e(title)}</title>
<desc id="d">{e(desc)}</desc>
<style>
{faces(text + visible(body), weights)}
{BASE_CSS}
{css}
@media (prefers-reduced-motion:reduce){{*{{animation:none!important}}}}
</style>
<defs>
{DEFS}
{defs}
</defs>
<rect x="{FL}" y="{y0}" width="{FR-FL}" height="{y1-y0}" fill="{BG}"/>
<rect x="{FL}" y="{y0}" width="{FR-FL}" height="{y1-y0}" fill="url(#grid)"/>
{body}
<path d="{rails}" fill="none" stroke="{CYAN}" stroke-width="1.2"/>
<g fill="none" stroke="{CYAN}" stroke-width="2">{corners}</g>
</svg>
'''


def heading(y, name, counter):
    return f'''<text x="{X}" y="{y}" font-weight="700" style="font-size:20px"><tspan class="cy">~/</tspan><tspan class="wh">{e(name)}</tspan></text>
<text x="{FR-36}" y="{y}" text-anchor="end" letter-spacing="2" fill="{MUTED}" style="font-size:12px">{e(counter)}</text>
<line x1="{X}" y1="{y+14}" x2="{FR-36}" y2="{y+14}" stroke="{CYAN}" stroke-opacity=".35"/>
<line x1="{X}" y1="{y+14}" x2="{X+120}" y2="{y+14}" stroke="{CYAN}" stroke-width="2"/>'''


def stagger(rows, y0, lh, delay0=0.15, step=0.12):
    out, y, i = [], y0, 0
    for row in rows:
        if row is None:
            y += 14
            continue
        i += 1
        out.append(f'<g class="ln" style="animation-delay:{delay0 + i*step:.2f}s">' + row.replace("{y}", str(y)) + "</g>")
        y += lh
    return "\n".join(out), y


def up40(value):
    return int(math.ceil(value / 40) * 40)


# ─────────────────────────────── header ───────────────────────────────
def build_header():
    header = CONTENT["header"]
    bar_left, bar_right, name = header["bar_left"], header["bar_right"], header["name"]
    lines = header["lines"]
    line_texts = ["".join(segment["text"] for segment in line) for line in lines]
    desc = f"{name}: " + " ".join(line_texts)
    h = 360
    name_size = 68 if len(name) <= 7 else max(36, int(680 / (len(name) * 0.62)))
    css = f"""@keyframes type{{from{{width:0}}}}
.typing{{animation:type .8s steps(7) .25s both}}
.name{{animation:fadein .6s .45s both}}"""
    defs = f'<clipPath id="typeclip"><rect class="typing" x="{X}" y="80" width="76" height="26"/></clipPath>'
    dotx = FR - 20 - len(bar_right) * 8.2 - 16

    def segments_markup(segments):
        return "".join(
            f'<tspan class="{e(segment.get("tone", "fg"))}">{e(segment["text"])}</tspan>' for segment in segments
        )

    rows = [
        f'<text class="fg" x="{X}" y="{{y}}"><tspan class="cy">&gt;&gt;</tspan> {segments_markup(line)}</text>'
        for line in lines
    ]
    desc_lines, _ = stagger(rows, 218, 24, delay0=0.85, step=0.22)
    body = f'''<rect x="{FL}" y="{M}" width="{FR-FL}" height="34" fill="{CYAN}" fill-opacity=".07"/>
<line x1="{FL}" y1="{M+34}" x2="{FR}" y2="{M+34}" stroke="{CYAN}" stroke-opacity=".45"/>
<text x="{FL+16}" y="{M+22}" letter-spacing="1" class="cy" style="font-size:12px">{e(bar_left)}</text>
<text x="{FR-20}" y="{M+22}" letter-spacing="1" class="dim" text-anchor="end" style="font-size:12px">{e(bar_right)}</text>
<circle class="dot" cx="{dotx:.1f}" cy="{M+18}" r="4" fill="{GREEN}"/>
<g clip-path="url(#typeclip)"><text x="{X}" y="98" class="dim"><tspan class="gr">$</tspan> whoami</text></g>
<text class="name" x="{X}" y="172" font-weight="800" letter-spacing="2" fill="{WH}" style="font-size:{name_size}px">{e(name)}</text>
{desc_lines}
<g class="ln" style="animation-delay:1.65s">
<text x="{X}" y="302" class="gr">$</text>
<rect class="cursor" x="{X+18}" y="290" width="10" height="17" fill="{CYAN}"/>
</g>'''
    return slice_svg(
        h, body, title=f"{name} — profile header", desc=desc, top=True, css=css, defs=defs, weights=(400, 700, 800)
    )


# ─────────────────────────────── footer ───────────────────────────────
def build_footer():
    h = 80
    body = f'''<text x="{X}" y="30" class="dim"><tspan class="gr">$</tspan> exit</text>
<text x="{X}" y="52" class="dim">connection to <tspan class="cy">{e(USER)}</tspan> closed. <tspan fill="#484f58">// EOF</tspan></text>'''
    return slice_svg(h, body, title="End of profile", desc=f"Connection to {USER} closed.", bottom=True)


# ─────────────────────────────── links ────────────────────────────────
BUBBLE = "M1.5 1.5h13v9h-7l-3.5 3v-3h-2.5z"
SEG = W // max(1, len(LINKS))
BTN_W, BTN_GAP = 124, 39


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


def icon_markup(key, x, y, size=18):
    if key == "bubble":
        return (
            f'<g transform="translate({x} {y}) scale({size / 16:.3f})">'
            f'<path d="{BUBBLE}" fill="none" stroke="{CYAN}" stroke-width="1.7" stroke-linejoin="round"/></g>'
        )
    if key not in ICONS:
        raise ValueError(f"unknown icon: {key!r}")
    return f'<path transform="translate({x} {y}) scale({size/24:.3f})" d="{ICONS[key]}" fill="{CYAN}"/>'


def build_links_head():
    body = heading(44, "links", "// 01") + f'''
<g class="ln" style="animation-delay:.15s"><text x="{X}" y="96" class="dim"><tspan class="gr">$</tspan> ping {e(USER)} --all-channels</text></g>'''
    return slice_svg(120, body, title="Links", desc=f"Where to find {USER}", text="")


def build_link_button(k, stats):
    link = LINKS[k]
    label = clip_chars(link["label"], 10)
    handle = clip_chars(format_handle(link["handle"], stats), 15)
    url = link["url"]
    h = 80
    x0 = SEG * k
    lx = X + k * (BTN_W + BTN_GAP) - x0
    first, last = k == 0, k == len(LINKS) - 1
    bg0 = FL - x0 if first else 0
    bg1 = FR - x0 if last else SEG
    rails = (f"M{FL - x0} 0V{h}" if first else "") + (f"M{FR - x0} 0V{h}" if last else "")
    by, bh, cut = 12, 56, 12
    box = f"M{lx} {by}H{lx+BTN_W-cut}L{lx+BTN_W} {by+cut}V{by+bh}H{lx}Z"
    body = f'''<g class="ln" style="animation-delay:{.25 + k*.08:.2f}s">
<path d="{box}" fill="{CYAN}" fill-opacity=".045"/>
<path d="{box}" fill="none" stroke="{CYAN}" stroke-opacity=".5"/>
<path d="M{lx+BTN_W-cut} {by}L{lx+BTN_W} {by+cut}" stroke="{CYAN}" stroke-width="2"/>
{icon_markup(link["icon"], lx+12, by+11)}
<text x="{lx+38}" y="{by+25}" font-weight="700" class="cy" style="font-size:13px">{e(label)}</text>
<text x="{lx+12}" y="{by+46}" class="dim" style="font-size:11px">{e(handle)}</text>
</g>'''
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{SEG}" height="{h}" viewBox="0 0 {SEG} {h}" role="img" aria-labelledby="t d">
<title id="t">{e(link["label"])}</title>
<desc id="d">{e(link["label"])}: {e(handle)} — {e(url)}</desc>
<style>
{faces(visible(body))}
{BASE_CSS}
@media (prefers-reduced-motion:reduce){{*{{animation:none!important}}}}
</style>
<defs>
<pattern id="grid" x="{(-x0) % 40}" width="40" height="40" patternUnits="userSpaceOnUse"><path d="M40 0H0V40" fill="none" stroke="{CYAN}" stroke-opacity=".055"/></pattern>
</defs>
<rect x="{bg0}" y="0" width="{bg1-bg0}" height="{h}" fill="{BG}"/>
<rect x="{bg0}" y="0" width="{bg1-bg0}" height="{h}" fill="url(#grid)"/>
{body}
{f'<path d="{rails}" fill="none" stroke="{CYAN}" stroke-width="1.2"/>' if rails else ""}
</svg>
'''


# ─────────────────────────────── stats ────────────────────────────────
def tile(x, y, w, h, label, value, sub, delay, color=CYAN):
    return f'''<g class="ln" style="animation-delay:{delay:.2f}s">
<rect x="{x}" y="{y}" width="{w}" height="{h}" fill="{color}" fill-opacity=".035" stroke="{color}" stroke-opacity=".32"/>
<path d="M{x} {y+12}V{y}H{x+12}" fill="none" stroke="{color}" stroke-width="2"/>
<text x="{x+16}" y="{y+22}" letter-spacing="1.5" class="dim" style="font-size:10.5px">{e(label)}</text>
<text x="{x+16}" y="{y+52}" font-weight="700" fill="{color}" style="font-size:31px">{e(value)}</text>
<text x="{x+16}" y="{y+h-12}" fill="{MUTED}" style="font-size:12px">{e(sub)}</text>
</g>'''


def spread_items(stats):
    merged = stats.get("merged_by_repo", [])
    total = sum(int(item.get("count", 0)) for item in merged)
    if total <= 0:
        return [], 0
    top = merged[:5]
    other = total - sum(int(item.get("count", 0)) for item in top)
    items = []
    for item in top:
        repo = item["repo"]
        label = REPO_DISPLAY.get(repo, repo.split("/")[-1])
        items.append((clip_chars(label, 18), int(item["count"]) / total))
    if other > 0:
        items.append(("Other", other / total))
    return items[:6], total


def build_stats(stats):
    merged = stats.get("merged_by_repo", [])
    merged = merged if isinstance(merged, list) else []
    sky = merged_count(stats, "apache/skywalking")
    shenyu = merged_count(stats, "apache/shenyu")
    parts = [heading(44, "stats", "// 02")]
    parts.append(
        f'<g class="ln" style="animation-delay:.15s"><text x="{X}" y="96" class="dim"><tspan class="gr">$</tspan> gh stats --user {e(USER)}</text></g>'
    )
    tw, gap, ty, th = 182, 16, 118, 92
    tiles = [
        ("MERGED PRs", fmt(stats.get("merged_prs")), f"across {stats.get('merged_repo_count', len(merged))} public repos", CYAN),
        ("APACHE REPOS", fmt(stats.get("apache_repos")), "with merged PRs", BLUE),
        ("SKYWALKING", fmt(sky), "apache/skywalking", AMBER),
        ("SHENYU", fmt(shenyu), "apache/shenyu", GREEN),
    ]
    for i, (label, value, sub, color) in enumerate(tiles):
        parts.append(tile(X + i * (tw + gap), ty, tw, th, label, value, sub, 0.25 + i * 0.08, color))

    ry, rh = ty + th + 16, 150
    lw = 300
    streak = f"{stats.get('streak_current', 0)}d" if stats.get("streak_current") else "—"
    kv = [
        ("issues opened", fmt(stats.get("issues_opened"))),
        ("contributions 12mo", fmt(stats.get("contributions_12mo"))),
        ("current streak", streak),
        ("public repos", fmt(stats.get("public_repos"))),
    ]
    rows = []
    for i, (key, value) in enumerate(kv):
        dots = "." * max(2, 30 - len(key) - len(value))
        rows.append(
            f'<text x="{X+16}" y="{ry+38+i*28}" xml:space="preserve"><tspan class="cy">{e(key)}</tspan>'
            f'<tspan class="dim">{dots}</tspan> <tspan class="fg">{e(value)}</tspan></text>'
        )
    parts.append(
        f'''<g class="ln" style="animation-delay:.6s">
<rect x="{X}" y="{ry}" width="{lw}" height="{rh}" fill="{CYAN}" fill-opacity=".03" stroke="{CYAN}" stroke-opacity=".32"/>
<path d="M{X} {ry+12}V{ry}H{X+12}" fill="none" stroke="{CYAN}" stroke-width="2"/>
{"".join(rows)}
</g>'''
    )

    lx = X + lw + gap
    lwid = (FR - 36) - lx
    items, total = spread_items(stats)
    bx, by, bw = lx + 16, ry + 42, lwid - 32
    colors = [CYAN, GREEN, BLUE, AMBER, VIOLET, MUTED]
    segs, cx = [], bx
    for (_, share), color in zip(items, colors):
        width = bw * share
        segs.append(f'<rect x="{cx:.1f}" y="{by}" width="{max(width-2, 1):.1f}" height="8" fill="{color}"/>')
        cx += width
    legend = []
    col_w = bw / 2
    for i, ((label, share), color) in enumerate(zip(items, colors)):
        col, row = i % 2, i // 2
        lxx = bx + col * col_w
        lyy = by + 36 + row * 25
        legend.append(
            f'<rect x="{lxx:.1f}" y="{lyy-9}" width="9" height="9" fill="{color}"/>'
            f'<text x="{lxx+16:.1f}" y="{lyy}" class="fg" style="font-size:12.5px">{e(label)}</text>'
            f'<text x="{lxx+col_w-10:.1f}" y="{lyy}" text-anchor="end" class="dim" style="font-size:12.5px">{share*100:.1f}%</text>'
        )
    parts.append(
        f'''<g class="ln" style="animation-delay:.7s">
<rect x="{lx}" y="{ry}" width="{lwid}" height="{rh}" fill="{CYAN}" fill-opacity=".03" stroke="{CYAN}" stroke-opacity=".32"/>
<path d="M{lx} {ry+12}V{ry}H{lx+12}" fill="none" stroke="{CYAN}" stroke-width="2"/>
<text x="{lx+16}" y="{ry+24}" letter-spacing="1.5" class="dim" style="font-size:10.5px">OPEN-SOURCE SPREAD</text>
<rect x="{bx}" y="{by}" width="{bw}" height="8" fill="#11161d"/>
{"".join(segs)}
{"".join(legend)}
</g>'''
    )

    fy = ry + rh + 30
    parts.append(f'<text x="{FR-36}" y="{fy}" text-anchor="end" fill="#484f58" style="font-size:11px">// last sync {e(stats["updated"])}</text>')
    h = up40(fy + 16)
    desc = (
        f"GitHub stats: {stats.get('merged_prs', 0)} public merged pull requests across {stats.get('apache_repos', 0)} Apache projects "
        f"and {stats.get('merged_repo_count', len(merged))} public repositories; {sky} in Apache SkyWalking, {shenyu} in Apache ShenYu; "
        f"{stats.get('issues_opened', 0)} issues opened; {stats.get('contributions_12mo', 0)} contributions in the last 12 months; "
        f"current streak {stats.get('streak_current', 0)} days; {stats.get('public_repos', 0)} public repositories. "
        "Open-source spread: " + ", ".join(f"{label} {share*100:.1f}%" for label, share in items) + "."
    )
    return slice_svg(h, "\n".join(parts), title="Stats", desc=desc, text="")


# ─────────────────────────────── pinned work ──────────────────────────
CARD_H = 280
HW = W // 2


def half_slice(h, side, body, *, title, desc, text="", weights=(400, 700)):
    assert h % 40 == 0
    rx = FL if side == "L" else HW - M
    bx0, bx1 = (FL, HW) if side == "L" else (0, HW - M)
    return f'''<svg xmlns="http://www.w3.org/2000/svg" width="{HW}" height="{h}" viewBox="0 0 {HW} {h}" role="img" aria-labelledby="t d">
<title id="t">{e(title)}</title>
<desc id="d">{e(desc)}</desc>
<style>
{faces(text + visible(body), weights)}
{BASE_CSS}
@media (prefers-reduced-motion:reduce){{*{{animation:none!important}}}}
</style>
<defs>
{DEFS}
</defs>
<rect x="{bx0}" y="0" width="{bx1-bx0}" height="{h}" fill="{BG}"/>
<rect x="{bx0}" y="0" width="{bx1-bx0}" height="{h}" fill="url(#grid)"/>
{body}
<path d="M{rx} 0V{h}" fill="none" stroke="{CYAN}" stroke-width="1.2"/>
</svg>
'''


def build_projects_head():
    h = 120
    body = heading(44, "pinned", "// 04") + f'''
<g class="ln" style="animation-delay:.2s"><text x="{X}" y="96" class="dim"><tspan class="gr">$</tspan> gh repo list {e(USER)} --pinned</text></g>'''
    return slice_svg(h, body, title="Pinned work", desc="Pinned open-source work: Apache SkyWalking and Apache ShenYu.", text="")


def pinned_meta(stats, repo):
    entry = next((item for item in stats.get("pinned", []) if item.get("full_name") == repo), None)
    if entry:
        return int(entry.get("merged_prs", 0)), int(entry.get("stars", 0)), int(entry.get("forks", 0))
    return merged_count(stats, repo), 0, 0


def build_pinned_card(project, stats, side, delay):
    repo = project["repo"]
    merged, stars, forks = pinned_meta(stats, repo)
    accent = accent_color(project.get("accent"))
    display = project["display"]
    work = project.get("work", [])[:3]
    x0 = 52 if side == "L" else 10
    cw, y0, ch, pad, cut = 378, 12, 256, 18, 16
    tx = x0 + pad
    box = f"M{x0} {y0}H{x0+cw-cut}L{x0+cw} {y0+cut}V{y0+ch}H{x0+cut}L{x0} {y0+ch-cut}Z"
    title = clip_chars(display, 22)
    title_w = len(title) * 11.4
    tag = project["tag"]
    tag_w = len(tag) * 6.6 + 16
    desc_lines = textwrap.wrap(project["desc"], 43)[:3] or [""]
    desc_svg = "\n".join(
        f'<text x="{tx}" y="{104 + i*18}" class="fg" style="font-size:13px">{e(line)}</text>'
        for i, line in enumerate(desc_lines)
    )
    desc_end = 104 + (len(desc_lines) - 1) * 18
    label_y = desc_end + 28
    items_y = label_y + 20
    work_svg = []
    for i, item in enumerate(work):
        line = clip_chars(item["text"], 46)
        y = items_y + i * 19
        work_svg.append(
            f'<text x="{tx}" y="{y}" font-weight="700" fill="{accent}" style="font-size:10.4px">#{item["number"]}</text>'
            f'<text x="{tx+52}" y="{y}" class="fg" style="font-size:10.4px">{e(line)}</text>'
        )
    bottom_y = y0 + ch - 14
    star_text = f"★ {fmt_short(stars)}"
    merged_text = f"{merged} merged"
    char_w = 11 * 0.6
    sx = x0 + cw - pad
    merged_x = sx - len(star_text) * char_w - 10
    left_max = merged_x - len(merged_text) * char_w - tx - 10
    stack_show = clip_chars(project["stack"], max(4, int(left_max / char_w)))
    body = f'''<g class="ln" style="animation-delay:{delay:.2f}s">
<path d="{box}" fill="{accent}" fill-opacity=".035"/>
<path d="{box}" fill="none" stroke="{accent}" stroke-opacity=".42"/>
<path d="M{x0+cw-cut} {y0}L{x0+cw} {y0+cut}" stroke="{accent}" stroke-width="2"/>
<text x="{tx}" y="{y0+34}" font-weight="700" class="wh" style="font-size:19px">{e(title)}</text>
<path d="M{tx+title_w+11} {y0+31}l8-8M{tx+title_w+13} {y0+23}h6v6" fill="none" stroke="{accent}" stroke-width="1.6"/>
<rect x="{tx}" y="{y0+46}" width="{tag_w}" height="18" fill="none" stroke="{accent}" stroke-opacity=".8"/>
<text x="{tx+8}" y="{y0+59}" letter-spacing="1" fill="{accent}" style="font-size:11px">{e(tag)}</text>
{desc_svg}
<text x="{tx}" y="{label_y}" letter-spacing="1.2" fill="{DIM}" style="font-size:10px">SELECTED MERGED WORK</text>
{"".join(work_svg)}
<text x="{tx}" y="{bottom_y}" class="dim" style="font-size:11px">{e(stack_show)}</text>
<text x="{merged_x:.1f}" y="{bottom_y}" text-anchor="end" font-weight="700" fill="{accent}" style="font-size:11px">{e(merged_text)}</text>
<text x="{sx}" y="{bottom_y}" text-anchor="end" fill="{AMBER}" style="font-size:11px">{e(star_text)}</text>
</g>'''
    works_alt = "; ".join(f"#{item['number']} {item['text']}" for item in work)
    desc = (
        f"{display}: {project['desc']} Selected merged work: {works_alt}. "
        f"{merged} merged pull requests by {USER}; project scale {stars} stars and {forks} forks; stack: {project['stack']}."
    )
    return half_slice(CARD_H, side, body, title=f"{display} — pinned work", desc=desc, text="")


# ─────────────────────────────── stack ────────────────────────────────
def build_stack():
    parts = [
        heading(44, "stack", "// 05"),
        f'<g class="ln" style="animation-delay:.15s"><text x="{X}" y="96" class="dim"><tspan class="gr">$</tspan> scan --loadout --top-level</text></g>',
    ]
    y, rowh = 126, 44
    cw = 0.6 * 13
    for r, (category, items) in enumerate(STACK):
        parts.append(f'<g class="ln" style="animation-delay:{.25 + r*.1:.2f}s">')
        parts.append(f'<text x="{X}" y="{y+20}" class="dim" style="font-size:13px">{e(category)}</text>')
        parts.append(f'<text x="{X+104}" y="{y+20}" class="cy" style="font-size:13px">›</text>')
        x = X + 124
        for item in items:
            width = len(item) * cw + 26
            parts.append(
                f'<rect x="{x:.1f}" y="{y}" width="{width:.1f}" height="30" fill="{CYAN}" fill-opacity=".055" stroke="{CYAN}" stroke-opacity=".5"/>'
            )
            parts.append(f'<path d="M{x:.1f} {y+8}V{y}H{x+8:.1f}" fill="none" stroke="{CYAN}" stroke-width="2"/>')
            parts.append(f'<text x="{x+13:.1f}" y="{y+20}" font-weight="700" class="cy" style="font-size:13px">{e(item)}</text>')
            x += width + 10
        parts.append("</g>")
        y += rowh
    h = up40(y + 10)
    desc = "Tech stack. " + " ".join(f"{category}: {', '.join(items)}." for category, items in STACK)
    return slice_svg(h, "\n".join(parts), title="Tech stack", desc=desc, text="")


# ─────────────────────────── contribution city ────────────────────────

CITY_TW, CITY_TH = 25, 12.5                  # iso tile width / height
CITY_OX, CITY_OY = 152.5, 262                # grid origin inside the 880-wide slice
CITY_HMAX = 118                              # tallest building, px
ROOFS = ["#0c2d6b", "#1554c0", "#2f81f7", "#1fd5ff"]   # navy → electric blue, matching the neon console
WIN_ON, WIN_ON_SIDE, WIN_OFF = "#7df9ff", "#4cc9f0", "#111827"


def _shade(hexc, f):
    r, g, b = (int(hexc[i:i + 2], 16) for i in (1, 3, 5))
    return "#%02x%02x%02x" % tuple(max(0, min(255, int(c * f))) for c in (r, g, b))


def _p(x, y):
    return f"{x:.1f},{y:.1f}"


def _rng(seed):
    """Tiny deterministic PRNG, so the same data always draws the same windows."""
    state = int(hashlib.sha256(seed.encode()).hexdigest()[:16], 16)
    while True:
        state = (state * 6364136223846793005 + 1442695040888963407) % 2**64
        yield (state >> 11) / 2**53


def _levels(counts):
    """GitHub-style quartile thresholds over the non-zero days."""
    nz = sorted(c for c in counts if c > 0)
    if not nz:
        return [1, 1, 1]
    q = lambda f: nz[min(len(nz) - 1, int(len(nz) * f))]
    return [q(.25), q(.5), q(.75)]


def build_city(calendar, updated):
    days = [(datetime.date.fromisoformat(d), n) for d, n in calendar]
    counts = [n for _, n in days]
    total, peak = sum(counts), max(counts) if counts else 0
    lv = _levels(counts)
    rnd = _rng(f"{updated}-{total}")
    start = days[0][0]

    cells = []
    for d, n in days:
        idx = (d - start).days
        cells.append((idx // 7, (d.weekday() + 1) % 7, n))      # week column, Sunday = 0
    cells.sort(key=lambda c: (c[0] + c[1], c[0]))                 # back to front

    shapes, flick = [], 0
    for w, dow, n in cells:
        cx = CITY_OX + (w - dow) * CITY_TW / 2
        cy = CITY_OY + (w + dow) * CITY_TH / 2
        L, R = (cx - CITY_TW / 2, cy), (cx + CITY_TW / 2, cy)
        T, B = (cx, cy - CITY_TH / 2), (cx, cy + CITY_TH / 2)
        if n == 0:
            shapes.append(f'<path d="M{_p(*T)}L{_p(*R)}L{_p(*B)}L{_p(*L)}Z" fill="#161b22" stroke="#0d1117" stroke-width=".6"/>')
            continue
        h = 8 + (CITY_HMAX - 8) * math.sqrt(n / peak)
        level = sum(n > t for t in lv)
        Tu, Ru, Bu, Lu = [(x, y - h) for x, y in (T, R, B, L)]
        shapes.append(f'<path d="M{_p(*L)}L{_p(*B)}L{_p(*Bu)}L{_p(*Lu)}Z" fill="#1a2440"/>'
                      f'<path d="M{_p(*B)}L{_p(*R)}L{_p(*Ru)}L{_p(*Bu)}Z" fill="#111831"/>'
                      f'<path d="M{_p(*Tu)}L{_p(*Ru)}L{_p(*Bu)}L{_p(*Lu)}Z" fill="{ROOFS[level]}"/>')
        on, side, off, fl = [], [], [], []
        for face, (a, b) in (("l", (L, B)), ("r", (B, R))):
            for r in range(int((h - 6) // 7)):
                v0 = 5 + r * 7
                for u0 in (.18, .58):
                    lit = next(rnd) < .55
                    if not lit and next(rnd) < .5:
                        continue
                    pts = [(a[0] + (b[0] - a[0]) * u, a[1] + (b[1] - a[1]) * u - v)
                           for u, v in ((u0, v0), (u0 + .26, v0), (u0 + .26, v0 + 3.2), (u0, v0 + 3.2))]
                    seg = "M" + "L".join(_p(*q) for q in pts) + "Z"
                    if not lit:
                        off.append(seg)
                    elif next(rnd) < .03:
                        fl.append((seg, face))
                    else:
                        (on if face == "l" else side).append(seg)
        if off:
            shapes.append(f'<path d="{"".join(off)}" fill="{WIN_OFF}"/>')
        if on:
            shapes.append(f'<path d="{"".join(on)}" fill="{WIN_ON}"/>')
        if side:
            shapes.append(f'<path d="{"".join(side)}" fill="{WIN_ON_SIDE}"/>')
        for seg, face in fl:
            flick += 1
            shapes.append(f'<path class="f{flick % 3}" d="{seg}" fill="{WIN_ON if face == "l" else WIN_ON_SIDE}"/>')

    # night sky in the empty top-right corner: stars, moon, a plane crossing
    stars = []
    for i in range(46):
        x, y = 470 + next(rnd) * 350, 118 + next(rnd) * 150
        if x > 700 and y < 215:           # keep the moon clear
            continue
        cls = f' class="s{i % 3}"' if i % 3 == 0 else ""
        stars.append(f'<circle{cls} cx="{x:.1f}" cy="{y:.1f}" r="{(.6, .8, 1.1)[i % 3]}" fill="#c9d1d9" opacity="{.35 + next(rnd) * .5:.2f}"/>')
    busiest_d, busiest_n = max(days, key=lambda t: t[1]) if days else (None, 0)
    info = [f'<tspan class="cy" font-weight="700">{total:,}</tspan> contributions · last 365 days',
            f'busiest day <tspan class="fg">{busiest_d:%b} {busiest_d.day}</tspan> · {busiest_n}' if busiest_n else "",
            f'{sum(1 for n in counts if n)} active days']
    info_svg = "".join(f'<text x="{FR-36}" y="{300 + i*20}" text-anchor="end" class="dim" style="font-size:12px">{t}</text>'
                       for i, t in enumerate(info) if t)
    legend = "".join(f'<rect x="{X + 52 + i*16}" y="{642}" width="11" height="11" fill="{c}"/>'
                     for i, c in enumerate(["#161b22"] + ROOFS))
    body = heading(44, "contribution-city", "// 03") + f'''
<g class="ln" style="animation-delay:.15s"><text x="{X}" y="96" class="dim"><tspan class="gr">$</tspan> render-city --last 365d <tspan fill="#484f58"># one building per day</tspan></text></g>
<g>{"".join(stars)}</g>
<circle cx="{FR-80}" cy="{160}" r="40" fill="url(#moonglow)"/>
<circle cx="{FR-80}" cy="{160}" r="14" fill="#e6edf3"/>
<circle cx="{FR-74}" cy="{155}" r="12.5" fill="#05080f"/>
<g class="plane"><g transform="translate(0 132)"><rect x="0" y="0" width="14" height="2" rx="1" fill="#484f58"/><circle class="bl" cx="0" cy="1" r="1.6" fill="#ff7b72"/><circle class="bl" cx="14" cy="1" r="1.6" fill="#f0f6fc" style="animation-delay:.7s"/></g></g>
{info_svg}
{"".join(shapes)}
<text x="{X}" y="{652}" class="dim" style="font-size:11px">quiet</text>{legend}<text x="{X + 52 + 5*16 + 6}" y="{652}" class="dim" style="font-size:11px">skyscraper</text>'''
    css = f"""@keyframes tw{{0%,100%{{opacity:.9}}50%{{opacity:.15}}}}
@keyframes fl{{0%,40%,100%{{opacity:1}}45%,60%{{opacity:.1}}}}
@keyframes blink{{0%,90%,100%{{opacity:0}}93%{{opacity:1}}}}
@keyframes fly{{from{{transform:translate({FL - 40}px,0)}}to{{transform:translate({FR + 40}px,-30px)}}}}
.s0{{animation:tw 3s infinite}}
.f0{{animation:fl 5s infinite}}.f1{{animation:fl 7s infinite 2s}}.f2{{animation:fl 9s infinite 4s}}
.plane{{animation:fly 26s linear infinite}}.bl{{animation:blink 1.4s infinite}}"""
    defs = f'<radialGradient id="moonglow"><stop offset="0" stop-color="#f0f6fc" stop-opacity=".22"/><stop offset="1" stop-color="#f0f6fc" stop-opacity="0"/></radialGradient>'
    desc = (f"Contribution city: an isometric night skyline with one building per day of the last year, "
            f"taller and brighter for busier days. {total:,} contributions"
            + (f", busiest day {busiest_d:%B} {busiest_d.day} with {busiest_n}" if busiest_n else "") + ".")
    return slice_svg(680, body, title="Contribution city", desc=desc,
                     text="~/contribution-city// 03$ render-city --last 365d # one building per dayquietskyscraper",
                     css=css, defs=defs)



def write(rel, svg):
    path = OUT / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(svg, encoding="utf-8")


def main():
    global OUT
    import argparse

    parser = argparse.ArgumentParser(description="Render the profile SVGs from data/*.json and content.json.")
    parser.add_argument("--data", type=pathlib.Path, default=DATA, help="folder with stats.json and calendar.json")
    parser.add_argument("--out", type=pathlib.Path, default=OUT, help="folder to write the SVGs into")
    args = parser.parse_args()
    if len(PINS) != 2:
        raise SystemExit("content.json must define exactly two pinned cards")
    if len(LINKS) != 5:
        raise SystemExit("content.json must define exactly five link buttons")
    OUT = args.out
    stats = json.loads((args.data / "stats.json").read_text(encoding="utf-8"))
    if OUT.exists():
        for stale in OUT.rglob("*.svg"):
            stale.unlink()
    write("header.svg", build_header())
    write("links.svg", build_links_head())
    for index, link in enumerate(LINKS):
        write(f"links/{link['id']}.svg", build_link_button(index, stats))
    write("stats.svg", build_stats(stats))
    calendar_path = args.data / "calendar.json"
    if calendar_path.exists():
        write("contribution-city.svg", build_city(json.loads(calendar_path.read_text(encoding="utf-8")), stats["updated"]))
    write("projects.svg", build_projects_head())
    for index, project in enumerate(PINS):
        write(f"card-{project['slug']}.svg", build_pinned_card(project, stats, "L" if index % 2 == 0 else "R", 0.3 + index * 0.12))
    write("stack.svg", build_stack())
    write("footer.svg", build_footer())
    print("rendered", len(list(OUT.rglob("*.svg"))), "SVGs into", OUT)


if __name__ == "__main__":
    main()
