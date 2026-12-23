#!/usr/bin/env python3
"""Generate pure-Chinese GitHub org profile SVGs and README sections.

Safety guarantees:
- Strictly queries PUBLIC, non-archived repositories via a single GraphQL call.
- Never reads, stores, or mentions private repositories or private members.
- Snake usernames come strictly from the explicit whitelist in profile/config.json
  and are hard-capped at `max_snake_members` (max 4).
- Zero third-party Python dependencies.
"""

from __future__ import annotations

import argparse
import html
import json
import os
import re
import sys
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
PROFILE_DIR = ROOT / "profile"
CONFIG_PATH = PROFILE_DIR / "config.json"
README_PATH = PROFILE_DIR / "README.md"

FONT_SANS = (
    "-apple-system, BlinkMacSystemFont, 'Segoe UI', 'PingFang SC', "
    "'Hiragino Sans GB', 'Microsoft YaHei', sans-serif"
)
FONT_MONO = (
    "ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, 'PingFang SC', sans-serif"
)

HARD_MAX_SNAKE_MEMBERS = 4
USER_RE = re.compile(r"^[A-Za-z0-9](?:[A-Za-z0-9-]{0,37}[A-Za-z0-9])?$")

GRAPHQL_QUERY = """
query($org: String!) {
  organization(login: $org) {
    repositories(
      first: 100
      privacy: PUBLIC
      isArchived: false
      orderBy: { field: PUSHED_AT, direction: DESC }
    ) {
      nodes {
        name
        description
        url
        isPrivate
        isArchived
        stargazerCount
        forkCount
        pushedAt
        updatedAt
        primaryLanguage {
          name
        }
        latestRelease {
          tagName
          url
          publishedAt
        }
      }
    }
  }
}
"""

START_PROJECTS = "<!-- AUTO-PROJECTS:START -->"
END_PROJECTS = "<!-- AUTO-PROJECTS:END -->"
START_ROADMAP = "<!-- AUTO-ROADMAP:START -->"
END_ROADMAP = "<!-- AUTO-ROADMAP:END -->"
START_SNAKES = "<!-- AUTO-SNAKES:START -->"
END_SNAKES = "<!-- AUTO-SNAKES:END -->"
START_FOOTER = "<!-- AUTO-FOOTER-LINKS:START -->"
END_FOOTER = "<!-- AUTO-FOOTER-LINKS:END -->"

CST = timezone(timedelta(hours=8))


def load_config() -> dict[str, Any]:
    return json.loads(CONFIG_PATH.read_text(encoding="utf-8"))


def validate_snake_members(cfg: dict[str, Any]) -> list[str]:
    configured_cap = int(cfg.get("max_snake_members", HARD_MAX_SNAKE_MEMBERS))
    cap = max(0, min(configured_cap, HARD_MAX_SNAKE_MEMBERS))
    result: list[str] = []
    seen: set[str] = set()
    for raw in cfg.get("snake_members", []):
        name = str(raw).strip()
        if not name or not USER_RE.match(name):
            continue
        key = name.lower()
        if key in seen:
            continue
        seen.add(key)
        result.append(name)
        if len(result) >= cap:
            break
    return result


def fetch_public_repos(org: str, token: str) -> dict[str, Any]:
    payload = json.dumps(
        {"query": GRAPHQL_QUERY, "variables": {"org": org}}
    ).encode("utf-8")
    req = urllib.request.Request(
        "https://api.github.com/graphql",
        data=payload,
        method="POST",
        headers={
            "Authorization": f"Bearer {token}",
            "Content-Type": "application/json",
            "User-Agent": "Chaoleme-Studio-Profile-Updater/1.0",
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            body = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as exc:
        detail = exc.read().decode("utf-8", errors="replace")[:400]
        raise SystemExit(f"GitHub GraphQL 请求失败 ({exc.code}): {detail}") from exc

    if body.get("errors"):
        raise SystemExit(f"GitHub GraphQL 返回错误: {body['errors']}")

    nodes = (
        body.get("data", {})
        .get("organization", {})
        .get("repositories", {})
        .get("nodes", [])
    )
    return {
        "fetched_at": datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
        "org": org,
        "repositories": nodes,
    }


def normalize_repos(data: dict[str, Any], cfg: dict[str, Any]) -> list[dict[str, Any]]:
    excluded = {name.lower() for name in cfg.get("exclude_repos", [".github"])}
    project_meta = cfg.get("projects", {})
    repos: list[dict[str, Any]] = []
    for raw in data.get("repositories", []):
        if raw.get("isPrivate") or raw.get("isArchived"):
            continue
        name = str(raw.get("name", "")).strip()
        if not name or name.lower() in excluded:
            continue
        meta = project_meta.get(name, {})
        primary_lang = (raw.get("primaryLanguage") or {}).get("name") or ""
        tags = list(meta.get("tags") or ([primary_lang] if primary_lang else []))
        release = raw.get("latestRelease") or None
        pushed_at = str(raw.get("pushedAt") or raw.get("updatedAt") or "")
        repos.append(
            {
                "name": name,
                "display_name": meta.get("display_name") or name,
                "url": raw.get("url") or f"https://github.com/{cfg['org']}/{name}",
                "track": meta.get("track") or "desktop",
                "subtitle": meta.get("subtitle") or "开源项目",
                "description": meta.get("description")
                or (raw.get("description") or "").strip()
                or "持续迭代中的开源工具。",
                "tags": tags[:4],
                "roadmap": meta.get("roadmap") or "持续维护与体验优化",
                "stars": int(raw.get("stargazerCount") or 0),
                "forks": int(raw.get("forkCount") or 0),
                "pushed_at": pushed_at,
                "date_full": fmt_date(pushed_at, short=False),
                "date_short": fmt_date(pushed_at, short=True),
                "release_tag": (release or {}).get("tagName") or "",
                "release_url": (release or {}).get("url") or "",
            }
        )
    # Sort strictly by latest push activity descending, then stars, then name
    repos.sort(key=lambda r: (r["pushed_at"], r["stars"], r["name"]), reverse=True)
    return repos


def fmt_date(iso_str: str, *, short: bool) -> str:
    if not iso_str:
        return "—"
    try:
        dt = datetime.fromisoformat(iso_str.replace("Z", "+00:00")).astimezone(CST)
        return dt.strftime("%m-%d" if short else "%Y-%m-%d")
    except ValueError:
        return iso_str[:10] if not short else iso_str[5:10]


def esc(text: Any) -> str:
    return html.escape(str(text), quote=True)


def truncate_text(text: str, max_units: float) -> str:
    """Rough display-width truncation (CJK=1.0, ASCII=0.58)."""
    units = 0.0
    out: list[str] = []
    for ch in text:
        w = 1.0 if ord(ch) > 127 else 0.58
        if units + w > max_units:
            return "".join(out).rstrip() + "…"
        out.append(ch)
        units += w
    return text


def render_hero_svg(
    mode: str, repos: list[dict[str, Any]], cfg: dict[str, Any]
) -> str:
    dark = mode == "dark"
    if dark:
        bg0, bg1, bg2 = "#0D1117", "#0F172A", "#0B1120"
        bar0, bar1, bar2 = "#10B981", "#38BDF8", "#818CF8"
        glow1, glow1_op = "#10B981", "0.22"
        glow2, glow2_op = "#6366F1", "0.18"
        dot_color = "#94A3B8"
        ring1, ring2 = "#38BDF8", "#10B981"
        border = "#30363D"
        pill_bg = "#161B22"
        pill_fg = "#E6EDF3"
        pill_muted = "#94A3B8"
        title_fg = "#F0F6FC"
        sub_fg = "#94A3B8"
        slogan_fg = "#34D399"
        card_bg = "#161B22"
        card_op = "0.92"
        kpi_num = "#F0F6FC"
        kpi_unit = "#CBD5E1"
        kpi_sub = "#8B949E"
        lbl_colors = ["#34D399", "#38BDF8", "#818CF8", "#FBBF24"]
        dot_left, dot_right = "#10B981", "#38BDF8"
    else:
        bg0, bg1, bg2 = "#FFFFFF", "#F8FAFC", "#F1F5F9"
        bar0, bar1, bar2 = "#059669", "#0284C7", "#4F46E5"
        glow1, glow1_op = "#10B981", "0.13"
        glow2, glow2_op = "#6366F1", "0.09"
        dot_color = "#64748B"
        ring1, ring2 = "#0284C7", "#059669"
        border = "#D0D7DE"
        pill_bg = "#FFFFFF"
        pill_fg = "#0F172A"
        pill_muted = "#475569"
        title_fg = "#0F172A"
        sub_fg = "#475569"
        slogan_fg = "#047857"
        card_bg = "#FFFFFF"
        card_op = "0.95"
        kpi_num = "#0F172A"
        kpi_unit = "#334155"
        kpi_sub = "#64748B"
        lbl_colors = ["#059669", "#0284C7", "#4F46E5", "#B45309"]
        dot_left, dot_right = "#059669", "#0284C7"

    repo_count = len(repos)
    releases = [r for r in repos if r["release_tag"]]
    release_count = len(releases)
    total_stars = sum(r["stars"] for r in repos)
    latest = repos[0] if repos else None

    rel_summary = (
        " · ".join(r["release_tag"] for r in releases[:3])
        if releases
        else "暂无正式发行版"
    )
    rel_summary = truncate_text(rel_summary, 18)

    latest_date = latest["date_short"] if latest else "—"
    latest_sub = (
        f"最近活跃：{truncate_text(latest['display_name'], 12)}"
        if latest
        else "暂无公开更新"
    )

    kpis = [
        ("开源项目", f"{repo_count:02d}", "个", "按近期活跃度自动排序", 104),
        ("发布版本", f"{release_count:02d}", "条", rel_summary, 104),
        ("累计星标", f"{total_stars:02d}", "颗", "全部公开仓库合计", 104),
        ("最近更新", latest_date, "", latest_sub, 0),
    ]

    # Compute dynamic unit offset based on numeric text width
    def num_unit_x(base_x: int, num_str: str) -> int:
        width = 0.0
        for ch in num_str:
            width += 21.0 if ch.isdigit() else 12.0
        return int(base_x + width + 10)

    cards_svg: list[str] = []
    for idx, (label, num_str, unit, sub, _) in enumerate(kpis):
        x = 48 + idx * 280
        unit_el = ""
        if unit:
            ux = num_unit_x(x + 20, num_str)
            unit_el = (
                f'<text x="{ux}" y="305" fill="{kpi_unit}" font-size="15" '
                f'font-weight="600" font-family="{FONT_SANS}">{esc(unit)}</text>'
            )
        cards_svg.append(
            f"""  <rect x="{x}" y="242" width="264" height="102" rx="16" fill="{card_bg}" fill-opacity="{card_op}" stroke="{border}" stroke-width="1"/>
  <text x="{x + 20}" y="270" fill="{lbl_colors[idx]}" font-size="12.5" font-weight="700" letter-spacing="0.8" font-family="{FONT_SANS}">{esc(label)}</text>
  <text x="{x + 20}" y="308" fill="{kpi_num}" font-size="32" font-weight="800" font-family="{FONT_MONO}">{esc(num_str)}</text>
  {unit_el}
  <text x="{x + 20}" y="330" fill="{kpi_sub}" font-size="12.5" font-family="{FONT_SANS}">{esc(sub)}</text>"""
        )

    return f"""<svg width="1200" height="384" viewBox="0 0 1200 384" fill="none" xmlns="http://www.w3.org/2000/svg">
  <defs>
    <linearGradient id="bg-{mode}" x1="0" y1="0" x2="1200" y2="384" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="{bg0}"/>
      <stop offset="55%" stop-color="{bg1}"/>
      <stop offset="100%" stop-color="{bg2}"/>
    </linearGradient>
    <linearGradient id="accent-{mode}" x1="0" y1="0" x2="1200" y2="0" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="{bar0}"/>
      <stop offset="48%" stop-color="{bar1}"/>
      <stop offset="100%" stop-color="{bar2}"/>
    </linearGradient>
    <radialGradient id="g1-{mode}" cx="0" cy="0" r="1" gradientUnits="userSpaceOnUse" gradientTransform="translate(1040 70) rotate(140) scale(460 280)">
      <stop offset="0%" stop-color="{glow1}" stop-opacity="{glow1_op}"/>
      <stop offset="100%" stop-color="{glow1}" stop-opacity="0"/>
    </radialGradient>
    <radialGradient id="g2-{mode}" cx="0" cy="0" r="1" gradientUnits="userSpaceOnUse" gradientTransform="translate(180 340) rotate(-18) scale(420 260)">
      <stop offset="0%" stop-color="{glow2}" stop-opacity="{glow2_op}"/>
      <stop offset="100%" stop-color="{glow2}" stop-opacity="0"/>
    </radialGradient>
    <pattern id="dots-{mode}" x="0" y="0" width="24" height="24" patternUnits="userSpaceOnUse">
      <circle cx="2" cy="2" r="1" fill="{dot_color}" fill-opacity="0.16"/>
    </pattern>
    <clipPath id="hero-clip-{mode}">
      <rect x="8" y="8" width="1184" height="368" rx="24"/>
    </clipPath>
  </defs>

  <g clip-path="url(#hero-clip-{mode})">
    <rect x="8" y="8" width="1184" height="368" fill="url(#bg-{mode})"/>
    <rect x="8" y="8" width="1184" height="368" fill="url(#dots-{mode})"/>
    <rect x="8" y="8" width="1184" height="368" fill="url(#g1-{mode})"/>
    <rect x="8" y="8" width="1184" height="368" fill="url(#g2-{mode})"/>
    <rect x="8" y="8" width="1184" height="4" fill="url(#accent-{mode})"/>
    <circle cx="1096" cy="112" r="118" stroke="{ring1}" stroke-opacity="0.13" stroke-width="1"/>
    <circle cx="1096" cy="112" r="76" stroke="{ring2}" stroke-opacity="0.17" stroke-width="1" stroke-dasharray="4 6"/>
    <circle cx="1096" cy="112" r="6" fill="{ring2}" fill-opacity="0.72"/>
    <circle cx="1042" cy="58" r="3" fill="{ring1}" fill-opacity="0.72"/>
    <circle cx="1150" cy="158" r="3" fill="{bar2}" fill-opacity="0.72"/>
  </g>

  <rect x="8" y="8" width="1184" height="368" rx="24" stroke="{border}" stroke-width="1.5"/>

  <rect x="48" y="42" width="186" height="32" rx="16" fill="{pill_bg}" stroke="{border}" stroke-width="1"/>
  <circle cx="68" cy="58" r="4.5" fill="{dot_left}"/>
  <text x="82" y="63" fill="{pill_fg}" font-size="13" font-weight="600" letter-spacing="0.6" font-family="{FONT_SANS}">{esc(cfg['org_badge'])}</text>

  <rect x="978" y="42" width="174" height="32" rx="16" fill="{pill_bg}" stroke="{border}" stroke-width="1"/>
  <circle cx="998" cy="58" r="4" fill="{dot_right}"/>
  <text x="1012" y="63" fill="{pill_muted}" font-size="12.5" font-weight="500" font-family="{FONT_SANS}">每日最多同步一次</text>

  <text x="48" y="138" fill="{title_fg}" font-size="44" font-weight="800" letter-spacing="-0.5" font-family="{FONT_SANS}">{esc(cfg['headline'])}</text>
  <text x="48" y="176" fill="{sub_fg}" font-size="18" font-weight="400" font-family="{FONT_SANS}">{esc(cfg['subline'])}</text>
  <text x="48" y="210" fill="{slogan_fg}" font-size="14.5" font-weight="600" letter-spacing="0.4" font-family="{FONT_SANS}">{esc(cfg['slogan'])}  ·  务实、直接、按近期活跃排序。</text>

{chr(10).join(cards_svg)}
</svg>
"""


def render_tracks_svg(
    mode: str,
    repos: list[dict[str, Any]],
    cfg: dict[str, Any],
    sync_date: str,
) -> str:
    dark = mode == "dark"
    outer_bg = "#0D1117" if dark else "#FFFFFF"
    card_bg = "#161B22" if dark else "#F8FAFC"
    border = "#30363D" if dark else "#D0D7DE"
    title_fg = "#F0F6FC" if dark else "#0F172A"
    sub_fg = "#8B949E" if dark else "#64748B"
    item_fg = "#E6EDF3" if dark else "#1E293B"
    meta_fg = "#8B949E" if dark else "#64748B"
    chip_bg = "#0D1117" if dark else "#FFFFFF"
    chip_border = "#30363D" if dark else "#CBD5E1"
    chip_fg = "#94A3B8" if dark else "#475569"

    # Group repos into tracks, ordered by each track's latest activity
    buckets: dict[str, list[dict[str, Any]]] = {t["id"]: [] for t in cfg["tracks"]}
    default_track = cfg["tracks"][0]["id"]
    for repo in repos:
        tid = repo["track"] if repo["track"] in buckets else default_track
        buckets[tid].append(repo)

    tracks_ordered = sorted(
        cfg["tracks"],
        key=lambda t: buckets[t["id"]][0]["pushed_at"] if buckets[t["id"]] else "",
        reverse=True,
    )

    # 3 equal columns inside 1104px (x=48..1152), gap 21px -> width 354px
    clip_defs: list[str] = []
    cards_svg: list[str] = []
    col_w = 354
    gap = 21

    for idx, track in enumerate(tracks_ordered[:3]):
        x = 48 + idx * (col_w + gap)
        t_repos = buckets[track["id"]]
        accent = track["accent_dark"] if dark else track["accent_light"]
        pill_bg = track["pill_bg_dark"] if dark else track["pill_bg_light"]
        pill_fg = track["pill_fg_dark"] if dark else track["pill_fg_light"]
        pill_op = ' fill-opacity="0.72"' if dark else ""
        clip_id = f"tr-clip-{mode}-{idx}"
        clip_defs.append(
            f'    <clipPath id="{clip_id}"><rect x="{x}" y="108" width="{col_w}" height="190" rx="16"/></clipPath>'
        )

        # Render up to 2 repos per card cleanly; show "+N 个" if more
        lines_svg: list[str] = []
        for r_idx, repo in enumerate(t_repos[:2]):
            y = 208 + r_idx * 28
            label = truncate_text(repo["display_name"], 19)
            right_info = (
                f"{repo['release_tag']} · {repo['date_short']}"
                if repo["release_tag"]
                else repo["date_short"]
            )
            lines_svg.append(
                f'  <text x="{x + 22}" y="{y}" fill="{item_fg}" font-size="13.5" font-weight="600" font-family="{FONT_MONO}">{esc(label)}</text>'
                f'\n  <text x="{x + col_w - 22}" y="{y}" text-anchor="end" fill="{meta_fg}" font-size="12" font-family="{FONT_MONO}">{esc(right_info)}</text>'
            )
        if not t_repos:
            lines_svg.append(
                f'  <text x="{x + 22}" y="208" fill="{meta_fg}" font-size="13" font-family="{FONT_SANS}">暂无公开项目</text>'
            )
        elif len(t_repos) == 1:
            desc_short = truncate_text(t_repos[0]["subtitle"], 26)
            lines_svg.append(
                f'  <text x="{x + 22}" y="236" fill="{meta_fg}" font-size="12.5" font-family="{FONT_SANS}">{esc(desc_short)}</text>'
            )

        # Collect distinct tags for this track
        tags: list[str] = []
        for repo in t_repos:
            for tag in repo["tags"]:
                if tag not in tags:
                    tags.append(tag)
        if not tags:
            tags = list(track.get("fallback_tags", []))
        chips_svg: list[str] = []
        cx = x + 22
        for tag in tags[:3]:
            tw = int(sum(13.0 if ord(ch) > 127 else 7.2 for ch in tag) + 18)
            if cx + tw > x + col_w - 18:
                break
            chips_svg.append(
                f'  <rect x="{cx}" y="256" width="{tw}" height="24" rx="6" fill="{chip_bg}" stroke="{chip_border}" stroke-width="1"/>'
                f'\n  <text x="{cx + tw / 2:.1f}" y="272" text-anchor="middle" fill="{chip_fg}" font-size="11.5" font-family="{FONT_SANS}">{esc(tag)}</text>'
            )
            cx += tw + 8

        cards_svg.append(
            f"""  <rect x="{x}" y="108" width="{col_w}" height="190" rx="16" fill="{card_bg}" stroke="{border}" stroke-width="1"/>
  <g clip-path="url(#{clip_id})">
    <rect x="{x}" y="108" width="{col_w}" height="4" fill="{accent}"/>
  </g>
  <rect x="{x + 22}" y="128" width="76" height="22" rx="11" fill="{pill_bg}"{pill_op} stroke="{accent}" stroke-width="0.8"/>
  <text x="{x + 60}" y="143" text-anchor="middle" fill="{pill_fg}" font-size="11" font-weight="700" font-family="{FONT_SANS}">{len(t_repos)} 个项目</text>
  <text x="{x + col_w - 22}" y="143" text-anchor="end" fill="{meta_fg}" font-size="12" font-weight="600" font-family="{FONT_MONO}">0{idx + 1}</text>
  <text x="{x + 22}" y="180" fill="{title_fg}" font-size="18.5" font-weight="700" font-family="{FONT_SANS}">{esc(track['title'])}</text>
{chr(10).join(lines_svg)}
{chr(10).join(chips_svg)}"""
        )

    return f"""<svg width="1200" height="338" viewBox="0 0 1200 338" fill="none" xmlns="http://www.w3.org/2000/svg">
  <defs>
{chr(10).join(clip_defs)}
  </defs>
  <rect x="8" y="8" width="1184" height="322" rx="24" fill="{outer_bg}" stroke="{border}" stroke-width="1.5"/>

  <text x="48" y="56" fill="{title_fg}" font-size="22" font-weight="700" font-family="{FONT_SANS}">开源项目矩阵</text>
  <text x="48" y="82" fill="{sub_fg}" font-size="13.5" font-family="{FONT_SANS}">按近期代码活跃度自动排序，仅展示当前公开且未归档的仓库。</text>
  <text x="1152" y="56" text-anchor="end" fill="{meta_fg}" font-size="12.5" font-family="{FONT_SANS}">最近同步：{esc(sync_date)}</text>

{chr(10).join(cards_svg)}
</svg>
"""


def render_project_card_cell(repo: dict[str, Any], colspan: int = 1) -> str:
    col_attr = f'colspan="{colspan}"' if colspan > 1 else 'width="50%"'
    tags_html = " ".join(f"<code>{esc(t)}</code>" for t in repo["tags"])
    stats: list[str] = [
        f'<a href="{esc(repo["url"])}/stargazers">⭐ {repo["stars"]}</a>',
    ]
    if repo["forks"] > 0:
        stats.append(f'<a href="{esc(repo["url"])}/forks">🍴 {repo["forks"]}</a>')
    if repo["release_tag"]:
        rel_href = repo["release_url"] or f'{repo["url"]}/releases/latest'
        stats.append(f'<a href="{esc(rel_href)}">📦 {esc(repo["release_tag"])}</a>')
    stats.append(f'<a href="{esc(repo["url"])}/commits">🕒 {esc(repo["date_full"])}</a>')
    stats_line = " &nbsp;·&nbsp; ".join(stats)

    return f"""    <td {col_attr} valign="top">
      <a href="{esc(repo['url'])}"><strong>{esc(repo['name'])}</strong></a><br />
      <sub>{esc(repo['subtitle'])}</sub>
      <p>{esc(repo['description'])}</p>
      <p>{tags_html}</p>
      <p><sub>{stats_line}</sub></p>
    </td>"""


def render_projects_html(repos: list[dict[str, Any]]) -> str:
    rows: list[str] = []
    i = 0
    while i < len(repos):
        if i + 1 < len(repos):
            rows.append(
                "  <tr>\n"
                + render_project_card_cell(repos[i])
                + "\n"
                + render_project_card_cell(repos[i + 1])
                + "\n  </tr>"
            )
            i += 2
        else:
            rows.append(
                "  <tr>\n"
                + render_project_card_cell(repos[i], colspan=2)
                + "\n  </tr>"
            )
            i += 1
    return "<table>\n" + "\n".join(rows) + "\n</table>"


def render_roadmap_md(repos: list[dict[str, Any]]) -> str:
    lines = [f"- [ ] **{r['name']}** — {r['roadmap']}" for r in repos]
    return "\n".join(lines)


def render_snakes_md(cfg: dict[str, Any]) -> str:
    members = validate_snake_members(cfg)
    org = cfg["org"]
    cap = min(int(cfg.get("max_snake_members", HARD_MAX_SNAKE_MEMBERS)), HARD_MAX_SNAKE_MEMBERS)
    if not members:
        return "_暂未配置要展示的维护者账号。_"

    blocks: list[str] = [
        f"以下动画由定时任务**每日最多生成一次**（当前上限 **{cap}** 人，可在 `profile/config.json` 中按需增减名单），自动适配深 / 浅色主题。"
    ]
    for user in members:
        if user == members[0] and len(members) == 1:
            dark_url = f"https://raw.githubusercontent.com/{org}/.github/output/github-contribution-grid-snake-dark.svg"
            light_url = f"https://raw.githubusercontent.com/{org}/.github/output/github-contribution-grid-snake.svg"
        else:
            dark_url = f"https://raw.githubusercontent.com/{org}/.github/output/snake-{user}-dark.svg"
            light_url = f"https://raw.githubusercontent.com/{org}/.github/output/snake-{user}.svg"
        blocks.append(
            f"""
<p align="center">
  <sub>维护者：<a href="https://github.com/{esc(user)}">@{esc(user)}</a></sub><br />
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="{esc(dark_url)}" />
    <source media="(prefers-color-scheme: light)" srcset="{esc(light_url)}" />
    <img alt="@{esc(user)} 的贡献贪吃蛇" src="{esc(light_url)}" width="100%" />
  </picture>
</p>""".rstrip()
        )
    return "\n".join(blocks)


def render_footer_links(repos: list[dict[str, Any]], cfg: dict[str, Any]) -> str:
    items = [f'<a href="https://github.com/{esc(cfg["org"])}">组织主页</a>']
    for r in repos:
        items.append(f'<a href="{esc(r["url"])}">{esc(r["display_name"])}</a>')
    return " ·\n  ".join(items)


def replace_block(content: str, start: str, end: str, body: str) -> str:
    pattern = re.compile(
        re.escape(start) + r".*?" + re.escape(end), flags=re.DOTALL
    )
    replacement = f"{start}\n{body}\n{end}"
    if not pattern.search(content):
        raise SystemExit(f"README 中缺少标记块: {start} ... {end}")
    return pattern.sub(replacement, content, count=1)


def update_outputs(data: dict[str, Any], cfg: dict[str, Any]) -> None:
    repos = normalize_repos(data, cfg)
    sync_date = fmt_date(data.get("fetched_at", ""), short=False)

    (PROFILE_DIR / "hero-dark.svg").write_text(
        render_hero_svg("dark", repos, cfg), encoding="utf-8"
    )
    (PROFILE_DIR / "hero-light.svg").write_text(
        render_hero_svg("light", repos, cfg), encoding="utf-8"
    )
    (PROFILE_DIR / "tracks-dark.svg").write_text(
        render_tracks_svg("dark", repos, cfg, sync_date), encoding="utf-8"
    )
    (PROFILE_DIR / "tracks-light.svg").write_text(
        render_tracks_svg("light", repos, cfg, sync_date), encoding="utf-8"
    )

    readme = README_PATH.read_text(encoding="utf-8")
    readme = replace_block(readme, START_PROJECTS, END_PROJECTS, render_projects_html(repos))
    readme = replace_block(readme, START_ROADMAP, END_ROADMAP, render_roadmap_md(repos))
    readme = replace_block(readme, START_SNAKES, END_SNAKES, render_snakes_md(cfg))
    readme = replace_block(readme, START_FOOTER, END_FOOTER, render_footer_links(repos, cfg))
    README_PATH.write_text(readme, encoding="utf-8")

    print(f"已更新 {len(repos)} 个公开项目，同步日期：{sync_date}")
    for i, r in enumerate(repos, 1):
        print(
            f"  {i}. {r['name']} | ★{r['stars']} | {r['release_tag'] or '无发行版'} | {r['date_full']}"
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="更新超了么组织主页公开数据与 SVG")
    parser.add_argument("--fetch", action="store_true", help="调用 1 次 GitHub GraphQL 拉取公开仓库")
    parser.add_argument("--data", type=Path, help="读取本地 JSON 快照文件")
    parser.add_argument("--save", type=Path, help="将 --fetch 拉取的快照写入文件")
    parser.add_argument("--list-snakes", action="store_true", help="输出受上限控制的维护者贪吃蛇名单（GitHub Actions output 格式）")
    args = parser.parse_args()

    cfg = load_config()

    if args.list_snakes:
        members = validate_snake_members(cfg)
        print(f"count={len(members)}")
        for idx in range(HARD_MAX_SNAKE_MEMBERS):
            val = members[idx] if idx < len(members) else ""
            print(f"m{idx + 1}={val}")
        return 0

    if args.fetch:
        token = os.environ.get("GITHUB_TOKEN") or os.environ.get("GH_TOKEN")
        if not token:
            raise SystemExit("缺少 GITHUB_TOKEN 或 GH_TOKEN 环境变量")
        data = fetch_public_repos(cfg["org"], token)
        if args.save:
            args.save.parent.mkdir(parents=True, exist_ok=True)
            args.save.write_text(
                json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8"
            )
    elif args.data:
        data = json.loads(args.data.read_text(encoding="utf-8"))
    else:
        parser.error("请指定 --fetch 或 --data 或 --list-snakes")
        return 2

    update_outputs(data, cfg)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
