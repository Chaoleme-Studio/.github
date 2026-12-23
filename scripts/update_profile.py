#!/usr/bin/env python3
"""Generate pure-Chinese GitHub org profile SVGs and README sections.

Visual language: airy white editorial canvas + vibrant strawberry-berry hero card
+ crisp color-coded elevated cards (Berry / Sky / Peach) + bottom capsule bar.

Safety guarantees:
- Strictly queries PUBLIC, non-archived repositories via GraphQL (privacy: PUBLIC).
- Never reads, stores, or mentions private repositories or private members.
- Snake usernames come strictly from the explicit whitelist in profile/config.json
  and are hard-capped at `max_snake_members` (max 4).
- Zero third-party Python dependencies.
"""

from __future__ import annotations

import argparse
import hashlib
import html
import json
import os
import re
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

START_HERO = "<!-- AUTO-HERO:START -->"
END_HERO = "<!-- AUTO-HERO:END -->"
START_TRACKS = "<!-- AUTO-TRACKS:START -->"
END_TRACKS = "<!-- AUTO-TRACKS:END -->"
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
                "subtitle": meta.get("subtitle") or "实用工具",
                "description": meta.get("description")
                or (raw.get("description") or "").strip()
                or "持续迭代中的实用工具。",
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
    mode: str, repos: list[dict[str, Any]], cfg: dict[str, Any], sync_date: str
) -> str:
    dark = mode == "dark"
    if dark:
        outer_bg = "#0D1117"
        outer_border = "#2E222A"
        corner_blue = "#16243A"
        corner_pink = "#2B1723"
        ink_main = "#FFF5F8"
        ink_sub = "#BFA8B4"
        divider = "#3B2D35"
        top_pill_bg = "#1D1720"
        top_pill_border = "#442636"
        top_pill_fg = "#FF8FB6"
        hero_g0, hero_g1, hero_g2 = "#F45C8D", "#DE2969", "#C2185B"
        hero_shadow = "#000000"
        hero_shadow_op = "0.42"
        panel_bg = "#191318"
        panel_border = "#3E2633"
        panel_pill_bg = "#351A28"
        panel_pill_fg = "#FF99BC"
        panel_ink = "#FFF5F8"
        row_bg = "#231B22"
        row_border = "#362733"
        icon_bg = "#181217"
        c_pink, c_blue, c_peach = "#FF7AA8", "#60A5FA", "#FDBA74"
        row_sub = "#BFA8B4"
        foot_pill_bg = "#2A1822"
        foot_pill_border = "#5A2941"
        foot_pill_fg = "#FF95BA"
        badge_fg = "#D62462"
        white_pill_bg = "#FFFFFF"
    else:
        outer_bg = "#FFFFFF"
        outer_border = "#F2DDE5"
        corner_blue = "#EEF5FF"
        corner_pink = "#FFF0F5"
        ink_main = "#261820"
        ink_sub = "#6E5A63"
        divider = "#E8D5DD"
        top_pill_bg = "#FFF2F6"
        top_pill_border = "#F9C8DA"
        top_pill_fg = "#D62462"
        hero_g0, hero_g1, hero_g2 = "#FF6594", "#F43F75", "#E11D60"
        hero_shadow = "#E11D60"
        hero_shadow_op = "0.22"
        panel_bg = "#FFFFFF"
        panel_border = "#FBE2EB"
        panel_pill_bg = "#FFF0F5"
        panel_pill_fg = "#D62462"
        panel_ink = "#261820"
        row_bg = "#FAF5F7"
        row_border = "#F0E2E8"
        icon_bg = "#FFFFFF"
        c_pink, c_blue, c_peach = "#E11D60", "#2563EB", "#EA580C"
        row_sub = "#6E5A63"
        foot_pill_bg = "#FFF1F5"
        foot_pill_border = "#F9C4D6"
        foot_pill_fg = "#D62462"
        badge_fg = "#E11D60"
        white_pill_bg = "#FFFFFF"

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
    latest_sub = (
        f"最新：{truncate_text(latest['display_name'], 10)} · {latest['date_short']}"
        if latest
        else "暂无近期动态"
    )

    h1 = cfg.get("headline_line1", "把日常痛点")
    h2 = cfg.get("headline_line2", "做成锋利的软件")
    org_name = cfg.get("org_name", "超了么")
    org_badge = cfg.get("org_badge", "超了么工作室")
    subline = cfg.get("subline", "桌面效率 · 跨端同步 · 实用工具 · 写完就上")
    slogan = cfg.get("slogan", "想借就借 · 不问就借")
    footer_note = cfg.get("footer_note", "直接 · 实用 · 有活力 · 写完就上")

    return f"""<svg width="1200" height="476" viewBox="0 0 1200 476" fill="none" xmlns="http://www.w3.org/2000/svg">
  <defs>
    <linearGradient id="hero-grad-{mode}" x1="44" y1="84" x2="1156" y2="398" gradientUnits="userSpaceOnUse">
      <stop offset="0%" stop-color="{hero_g0}"/>
      <stop offset="52%" stop-color="{hero_g1}"/>
      <stop offset="100%" stop-color="{hero_g2}"/>
    </linearGradient>
    <linearGradient id="brand-icon-{mode}" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="#FF7AA8"/>
      <stop offset="100%" stop-color="#E11D60"/>
    </linearGradient>
    <clipPath id="outer-clip-{mode}">
      <rect x="4" y="4" width="1192" height="468" rx="26"/>
    </clipPath>
    <clipPath id="banner-clip-{mode}">
      <rect x="44" y="84" width="1112" height="314" rx="28"/>
    </clipPath>
    <filter id="shadow-hero-{mode}" x="-4%" y="-6%" width="108%" height="122%">
      <feDropShadow dx="0" dy="10" stdDeviation="12" flood-color="{hero_shadow}" flood-opacity="{hero_shadow_op}"/>
    </filter>
    <filter id="shadow-card-{mode}" x="-8%" y="-8%" width="116%" height="124%">
      <feDropShadow dx="0" dy="6" stdDeviation="10" flood-color="#3B0B20" flood-opacity="{ '0.30' if dark else '0.13' }"/>
    </filter>
    <filter id="shadow-soft-{mode}" x="-8%" y="-12%" width="116%" height="136%">
      <feDropShadow dx="0" dy="3" stdDeviation="4" flood-color="#261820" flood-opacity="{ '0.24' if dark else '0.08' }"/>
    </filter>
  </defs>

  <!-- Outer airy canvas with soft peeking corner circles (PPTX Slide 1 rhythm) -->
  <g clip-path="url(#outer-clip-{mode})">
    <rect x="4" y="4" width="1192" height="468" fill="{outer_bg}"/>
    <circle cx="1118" cy="36" r="186" fill="{corner_blue}"/>
    <circle cx="1160" cy="456" r="144" fill="{corner_pink}"/>
  </g>
  <rect x="4" y="4" width="1192" height="468" rx="26" stroke="{outer_border}" stroke-width="1.5"/>

  <!-- Top bar -->
  <rect x="48" y="29" width="30" height="30" rx="9" fill="url(#brand-icon-{mode})"/>
  <path d="M63 35.5l2.2 6 6 2.2-6 2.2-2.2 6-2.2-6-6-2.2 6-2.2 2.2-6z" fill="#FFFFFF"/>
  <text x="88" y="51" fill="{ink_main}" font-size="22" font-weight="800" font-family="{FONT_SANS}">{esc(org_name)}</text>
  <rect x="171" y="34" width="1.5" height="20" rx="0.75" fill="{divider}"/>
  <text x="187" y="50" fill="{ink_sub}" font-size="14.5" font-weight="500" font-family="{FONT_SANS}">桌面与效率工具</text>

  <g filter="url(#shadow-soft-{mode})">
    <rect x="946" y="27" width="206" height="34" rx="17" fill="{top_pill_bg}" stroke="{top_pill_border}" stroke-width="1.2"/>
    <text x="1049" y="49" text-anchor="middle" fill="{top_pill_fg}" font-size="12.5" font-weight="700" font-family="{FONT_SANS}">活跃排序 · 每日更新一次</text>
  </g>

  <!-- Main Strawberry-Berry Hero Banner -->
  <g filter="url(#shadow-hero-{mode})">
    <rect x="44" y="84" width="1112" height="314" rx="28" fill="url(#hero-grad-{mode})"/>
  </g>

  <g clip-path="url(#banner-clip-{mode})">
    <!-- Subtle diagonal editorial ribbons (PPTX Slide 1 texture) -->
    <g transform="rotate(-14 600 240)" fill="#FFFFFF">
      <rect x="80" y="-120" width="96" height="720" fill-opacity="0.055"/>
      <rect x="260" y="-120" width="118" height="720" fill-opacity="0.045"/>
      <rect x="468" y="-120" width="84" height="720" fill-opacity="0.06"/>
      <rect x="650" y="-120" width="128" height="720" fill-opacity="0.04"/>
    </g>
    <!-- Layered soft translucent circles behind the floating white card -->
    <circle cx="965" cy="182" r="218" fill="#FFFFFF" fill-opacity="0.075"/>
    <circle cx="1012" cy="368" r="154" fill="#FFFFFF" fill-opacity="0.065"/>
  </g>

  <!-- Left headline block -->
  <g filter="url(#shadow-soft-{mode})">
    <rect x="92" y="130" width="136" height="34" rx="17" fill="{white_pill_bg}"/>
    <text x="160" y="152" text-anchor="middle" fill="{badge_fg}" font-size="13.5" font-weight="800" letter-spacing="0.4" font-family="{FONT_SANS}">{esc(org_badge)}</text>
  </g>

  <text x="92" y="220" fill="#FFFFFF" font-size="50" font-weight="800" letter-spacing="0.5" font-family="{FONT_SANS}">{esc(h1)}</text>
  <text x="92" y="280" fill="#FFFFFF" font-size="50" font-weight="800" letter-spacing="0.5" font-family="{FONT_SANS}">{esc(h2)}</text>

  <rect x="92" y="304" width="104" height="6" rx="3" fill="#FFFFFF" fill-opacity="0.95"/>
  <text x="92" y="346" fill="#FFFFFF" fill-opacity="0.95" font-size="17" font-weight="500" letter-spacing="0.6" font-family="{FONT_SANS}">{esc(subline)}</text>

  <!-- Right floating summary card (PPTX Slide 1 signature) -->
  <g filter="url(#shadow-card-{mode})">
    <rect x="784" y="108" width="330" height="266" rx="22" fill="{panel_bg}" stroke="{panel_border}" stroke-width="1"/>
  </g>

  <rect x="854" y="128" width="190" height="30" rx="15" fill="{panel_pill_bg}"/>
  <text x="949" y="148" text-anchor="middle" fill="{panel_pill_fg}" font-size="12.5" font-weight="700" font-family="{FONT_SANS}">最近同步 · {esc(sync_date)}</text>

  <text x="949" y="185" text-anchor="middle" fill="{panel_ink}" font-size="18.5" font-weight="800" font-family="{FONT_SANS}">{esc(slogan)}</text>

  <!-- Row 1: Projects -->
  <rect x="810" y="200" width="278" height="48" rx="13" fill="{row_bg}" stroke="{row_border}" stroke-width="1"/>
  <circle cx="838" cy="224" r="15" fill="{icon_bg}" stroke="{row_border}" stroke-width="1"/>
  <g transform="translate(830 216)" stroke="{c_pink}" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" fill="none">
    <path d="M2 11l4.2-4.2 3 3L14 4"/>
    <path d="M10.5 4H14v3.5"/>
  </g>
  <text x="864" y="222" fill="{c_pink}" font-size="16" font-weight="800" font-family="{FONT_SANS}">{repo_count} 个项目</text>
  <text x="864" y="239" fill="{row_sub}" font-size="11.5" font-family="{FONT_SANS}">按近期代码活跃自动排列</text>

  <!-- Row 2: Releases -->
  <rect x="810" y="256" width="278" height="48" rx="13" fill="{row_bg}" stroke="{row_border}" stroke-width="1"/>
  <circle cx="838" cy="280" r="15" fill="{icon_bg}" stroke="{row_border}" stroke-width="1"/>
  <g transform="translate(830 272)" stroke="{c_blue}" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" fill="none">
    <path d="M8 2L14 5.2 8 8.4 2 5.2 8 2z"/>
    <path d="M2 8.4l6 3.2 6-3.2"/>
    <path d="M2 11.4l6 3.2 6-3.2"/>
  </g>
  <text x="864" y="278" fill="{c_blue}" font-size="16" font-weight="800" font-family="{FONT_SANS}">{release_count} 条发布线</text>
  <text x="864" y="295" fill="{row_sub}" font-size="11.5" font-family="{FONT_MONO}">{esc(rel_summary)}</text>

  <!-- Row 3: Stars -->
  <rect x="810" y="312" width="278" height="48" rx="13" fill="{row_bg}" stroke="{row_border}" stroke-width="1"/>
  <circle cx="838" cy="336" r="15" fill="{icon_bg}" stroke="{row_border}" stroke-width="1"/>
  <g transform="translate(830 328)" stroke="{c_peach}" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" fill="none">
    <path d="M8 2l1.85 3.75 4.15.6-3 2.92.71 4.13L8 11.45 4.29 13.4l.71-4.13-3-2.92 4.15-.6L8 2z"/>
  </g>
  <text x="864" y="334" fill="{c_peach}" font-size="16" font-weight="800" font-family="{FONT_SANS}">{total_stars} 颗星标</text>
  <text x="864" y="351" fill="{row_sub}" font-size="11.5" font-family="{FONT_SANS}">{esc(latest_sub)}</text>

  <!-- Bottom strip (PPTX Slide 1 clean footer bar) -->
  <text x="48" y="431" fill="{ink_main}" font-size="15.5" font-weight="800" font-family="{FONT_SANS}">{esc(org_name)}</text>
  <rect x="108" y="418" width="1.5" height="14" rx="0.75" fill="{divider}"/>
  <text x="122" y="431" fill="{ink_main}" font-size="14.5" font-weight="700" font-family="{FONT_SANS}">{esc(cfg.get('org', 'Chaoleme-Studio'))}</text>
  <text x="48" y="452" fill="{ink_sub}" font-size="12" font-family="{FONT_SANS}">按近期活跃度自动排列 · 每日最多同步一次</text>

  <g filter="url(#shadow-soft-{mode})">
    <rect x="868" y="416" width="284" height="36" rx="18" fill="{foot_pill_bg}" stroke="{foot_pill_border}" stroke-width="1.2"/>
    <text x="1010" y="439" text-anchor="middle" fill="{foot_pill_fg}" font-size="13" font-weight="700" letter-spacing="0.4" font-family="{FONT_SANS}">{esc(footer_note)}</text>
  </g>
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
    outer_border = "#2E222A" if dark else "#F2DDE5"
    card_bg = "#191318" if dark else "#FFFFFF"
    title_fg = "#FFF5F8" if dark else "#261820"
    sub_fg = "#BFA8B4" if dark else "#6E5A63"
    strip_bg = "#231B22" if dark else "#FAF6F8"
    strip_border = "#362733" if dark else "#EFE3E8"
    item_fg = "#FFF0F5" if dark else "#261820"
    rule_color = "#FF6B9A" if dark else "#F43F75"
    eyebrow_fg = "#FF85B0" if dark else "#E11D60"
    pill_top_bg = "#2A1822" if dark else "#FFF1F5"
    pill_top_border = "#5A2941" if dark else "#F9C4D6"
    pill_top_fg = "#FF95BA" if dark else "#D62462"
    sum_bg = "#2A1F26" if dark else "#2B1E25"
    sum_fg = "#FFF5F8"

    buckets: dict[str, list[dict[str, Any]]] = {t["id"]: [] for t in cfg["tracks"]}
    default_track = cfg["tracks"][0]["id"]
    for repo in repos:
        tid = repo["track"] if repo["track"] in buckets else default_track
        buckets[tid].append(repo)

    tracks_ordered = sorted(
        cfg["tracks"],
        key=lambda t: buckets[t["id"]][0]["pushed_at"] if buckets[t["id"]] else "",
        reverse=True,
    )[:3]

    grad_defs: list[str] = []
    cards_svg: list[str] = []
    col_w = 356
    gap = 22

    for idx, track in enumerate(tracks_ordered):
        x = 44 + idx * (col_w + gap)
        t_repos = buckets[track["id"]]
        accent = track["accent_dark"] if dark else track["accent_light"]
        g0 = track.get("grad_start", accent)
        g1 = track.get("grad_end", accent)
        p_bg = track["pill_bg_dark"] if dark else track["pill_bg_light"]
        p_fg = track["pill_fg_dark"] if dark else track["pill_fg_light"]
        grad_id = f"tr-g-{mode}-{idx}"
        grad_defs.append(
            f"""    <linearGradient id="{grad_id}" x1="0" y1="0" x2="1" y2="1">
      <stop offset="0%" stop-color="{g0}"/>
      <stop offset="100%" stop-color="{g1}"/>
    </linearGradient>"""
        )

        # Up to 2 tactile mini strips per card (PPTX Slide 2/7 style)
        strips_svg: list[str] = []
        for r_idx, repo in enumerate(t_repos[:2]):
            sy = 198 + r_idx * 44
            label = truncate_text(repo["display_name"], 19)
            right_info = (
                f"{repo['release_tag']} · {repo['date_short']}"
                if repo["release_tag"]
                else repo["date_short"]
            )
            strips_svg.append(
                f"""  <rect x="{x + 20}" y="{sy}" width="{col_w - 40}" height="36" rx="10" fill="{strip_bg}" stroke="{strip_border}" stroke-width="1"/>
  <text x="{x + 34}" y="{sy + 23}" fill="{item_fg}" font-size="13" font-weight="700" font-family="{FONT_MONO}">{esc(label)}</text>
  <text x="{x + col_w - 34}" y="{sy + 23}" text-anchor="end" fill="{p_fg}" font-size="11.5" font-weight="700" font-family="{FONT_MONO}">{esc(right_info)}</text>"""
            )
        if not t_repos:
            strips_svg.append(
                f"""  <rect x="{x + 20}" y="198" width="{col_w - 40}" height="36" rx="10" fill="{strip_bg}" stroke="{strip_border}" stroke-width="1"/>
  <text x="{x + 34}" y="221" fill="{sub_fg}" font-size="12.5" font-family="{FONT_SANS}">暂无项目</text>"""
            )
        elif len(t_repos) == 1:
            desc_short = truncate_text(t_repos[0]["subtitle"], 26)
            strips_svg.append(
                f"""  <rect x="{x + 20}" y="242" width="{col_w - 40}" height="36" rx="10" fill="{strip_bg}" stroke="{strip_border}" stroke-width="1"/>
  <text x="{x + 34}" y="265" fill="{sub_fg}" font-size="12.5" font-family="{FONT_SANS}">{esc(desc_short)}</text>"""
            )

        tags: list[str] = []
        for repo in t_repos:
            for tag in repo["tags"]:
                if tag not in tags:
                    tags.append(tag)
        if not tags:
            tags = list(track.get("fallback_tags", []))

        chips_svg: list[str] = []
        cx = x + 20
        for tag in tags[:3]:
            tw = int(sum(12.2 if ord(ch) > 127 else 7.0 for ch in tag) + 20)
            if cx + tw > x + col_w - 16:
                break
            chips_svg.append(
                f'  <rect x="{cx}" y="294" width="{tw}" height="22" rx="11" fill="{p_bg}"/>'
                f'\n  <text x="{cx + tw / 2:.1f}" y="309" text-anchor="middle" fill="{p_fg}" font-size="11" font-weight="700" font-family="{FONT_SANS}">{esc(tag)}</text>'
            )
            cx += tw + 8

        cards_svg.append(
            f"""  <g filter="url(#tr-shadow-{mode})">
    <rect x="{x}" y="114" width="{col_w}" height="218" rx="18" fill="{card_bg}" stroke="{accent}" stroke-width="1.3"/>
  </g>
  <rect x="{x + 20}" y="134" width="46" height="46" rx="13" fill="url(#{grad_id})"/>
  <text x="{x + 43}" y="164" text-anchor="middle" fill="#FFFFFF" font-size="19" font-weight="800" font-family="{FONT_MONO}">0{idx + 1}</text>
  <text x="{x + 78}" y="155" fill="{title_fg}" font-size="18.5" font-weight="800" font-family="{FONT_SANS}">{esc(track['title'])}</text>
  <rect x="{x + 78}" y="163" width="66" height="19" rx="9.5" fill="{p_bg}"/>
  <text x="{x + 111}" y="176.5" text-anchor="middle" fill="{p_fg}" font-size="10.5" font-weight="700" font-family="{FONT_SANS}">{len(t_repos)} 个项目</text>
{chr(10).join(strips_svg)}
{chr(10).join(chips_svg)}"""
        )

    # Bottom proportional capsule navigation strip (PPTX Slide 2 signature!)
    total = max(len(repos), 1)
    bar_x = 44
    bar_y = 354
    sum_w = 108
    seg_gap = 10
    avail_w = 1112 - sum_w - seg_gap * 3  # 974px shared across 3 capsules
    weights = [max(len(buckets[t["id"]]), 0.65) for t in tracks_ordered]
    w_sum = sum(weights)
    seg_widths = [max(190, int(avail_w * (w / w_sum))) for w in weights]
    diff = avail_w - sum(seg_widths)
    seg_widths[-1] += diff

    segs_svg: list[str] = []
    sx = bar_x
    for idx, (track, sw) in enumerate(zip(tracks_ordered, seg_widths)):
        count = len(buckets[track["id"]])
        label = f"0{idx + 1}  {track['title']} · {count}"
        segs_svg.append(
            f'  <rect x="{sx}" y="{bar_y}" width="{sw}" height="32" rx="16" fill="url(#tr-g-{mode}-{idx})"/>'
            f'\n  <text x="{sx + sw / 2:.1f}" y="{bar_y + 20.5}" text-anchor="middle" fill="#FFFFFF" font-size="12.5" font-weight="700" font-family="{FONT_SANS}">{esc(label)}</text>'
        )
        sx += sw + seg_gap

    segs_svg.append(
        f'  <rect x="{sx}" y="{bar_y}" width="{sum_w}" height="32" rx="16" fill="{sum_bg}"/>'
        f'\n  <text x="{sx + sum_w / 2:.1f}" y="{bar_y + 20.5}" text-anchor="middle" fill="{sum_fg}" font-size="12" font-weight="700" font-family="{FONT_SANS}">共 {len(repos)} 个项目</text>'
    )

    return f"""<svg width="1200" height="410" viewBox="0 0 1200 410" fill="none" xmlns="http://www.w3.org/2000/svg">
  <defs>
{chr(10).join(grad_defs)}
    <linearGradient id="tr-bar-{mode}" x1="0" y1="0" x2="0" y2="1">
      <stop offset="0%" stop-color="#FF6594"/>
      <stop offset="100%" stop-color="#E11D60"/>
    </linearGradient>
    <filter id="tr-shadow-{mode}" x="-5%" y="-8%" width="110%" height="124%">
      <feDropShadow dx="0" dy="5" stdDeviation="7" flood-color="#3B1024" flood-opacity="{ '0.32' if dark else '0.08' }"/>
    </filter>
  </defs>

  <rect x="4" y="4" width="1192" height="402" rx="26" fill="{outer_bg}" stroke="{outer_border}" stroke-width="1.5"/>

  <!-- PPTX-style section header -->
  <rect x="44" y="30" width="7" height="46" rx="3.5" fill="url(#tr-bar-{mode})"/>
  <text x="64" y="44" fill="{eyebrow_fg}" font-size="12" font-weight="800" letter-spacing="1" font-family="{FONT_SANS}">板块一览</text>
  <text x="64" y="72" fill="{title_fg}" font-size="25" font-weight="800" font-family="{FONT_SANS}">项目矩阵</text>

  <rect x="976" y="37" width="180" height="32" rx="16" fill="{pill_top_bg}" stroke="{pill_top_border}" stroke-width="1.2"/>
  <text x="1066" y="57.5" text-anchor="middle" fill="{pill_top_fg}" font-size="12" font-weight="700" font-family="{FONT_SANS}">最近同步：{esc(sync_date)}</text>

  <rect x="44" y="90" width="1112" height="2.2" rx="1.1" fill="{rule_color}" fill-opacity="0.85"/>

{chr(10).join(cards_svg)}

  <!-- Bottom segmented capsule bar -->
{chr(10).join(segs_svg)}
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
    return "\n".join(f"- [ ] **{r['name']}** — {r['roadmap']}" for r in repos)


def render_snakes_md(cfg: dict[str, Any]) -> str:
    members = validate_snake_members(cfg)
    org = cfg["org"]
    cap = min(
        int(cfg.get("max_snake_members", HARD_MAX_SNAKE_MEMBERS)),
        HARD_MAX_SNAKE_MEMBERS,
    )
    if not members:
        return "_暂未配置要展示的维护者账号。_"

    blocks: list[str] = [
        f"每日最多生成一次（上限 **{cap}** 人，在 `profile/config.json` 中增减名单），自动适配深浅色主题。"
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


def write_hashed_svg(prefix: str, content: str) -> str:
    """Write `<prefix>-<sha8>.svg` and remove stale files with the same prefix.

    GitHub strips query strings (`?v=...`) from relative `<picture>` URLs and
    serves raw SVGs with `Cache-Control: max-age=300`, so content-hashed
    filenames ensure updates appear immediately in both CDN and browsers.
    """
    encoded = content.encode("utf-8")
    digest = hashlib.sha256(encoded).hexdigest()[:8]
    filename = f"{prefix}-{digest}.svg"
    target = PROFILE_DIR / filename
    for old in PROFILE_DIR.glob(f"{prefix}-*.svg"):
        if old.name != filename:
            old.unlink()
    unhashed = PROFILE_DIR / f"{prefix}.svg"
    if unhashed.exists():
        unhashed.unlink()
    if not target.exists() or target.read_bytes() != encoded:
        target.write_bytes(encoded)
    return f"./{filename}"


def render_picture_block(dark_url: str, light_url: str, alt: str) -> str:
    return f"""<p align="center">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="{esc(dark_url)}" />
    <source media="(prefers-color-scheme: light)" srcset="{esc(light_url)}" />
    <img alt="{esc(alt)}" src="{esc(light_url)}" width="100%" />
  </picture>
</p>"""


def update_outputs(data: dict[str, Any], cfg: dict[str, Any]) -> None:
    repos = normalize_repos(data, cfg)
    sync_date = fmt_date(data.get("fetched_at", ""), short=False)

    hero_dark_url = write_hashed_svg("hero-dark", render_hero_svg("dark", repos, cfg, sync_date))
    hero_light_url = write_hashed_svg("hero-light", render_hero_svg("light", repos, cfg, sync_date))
    tracks_dark_url = write_hashed_svg("tracks-dark", render_tracks_svg("dark", repos, cfg, sync_date))
    tracks_light_url = write_hashed_svg("tracks-light", render_tracks_svg("light", repos, cfg, sync_date))

    readme = README_PATH.read_text(encoding="utf-8")
    readme = replace_block(
        readme,
        START_HERO,
        END_HERO,
        render_picture_block(hero_dark_url, hero_light_url, "超了么工作室"),
    )
    readme = replace_block(
        readme,
        START_TRACKS,
        END_TRACKS,
        render_picture_block(tracks_dark_url, tracks_light_url, "超了么项目矩阵"),
    )
    readme = replace_block(readme, START_PROJECTS, END_PROJECTS, render_projects_html(repos))
    readme = replace_block(readme, START_ROADMAP, END_ROADMAP, render_roadmap_md(repos))
    readme = replace_block(readme, START_SNAKES, END_SNAKES, render_snakes_md(cfg))
    readme = replace_block(readme, START_FOOTER, END_FOOTER, render_footer_links(repos, cfg))
    if (PROFILE_DIR / "signature.svg").exists():
        sig_content = (PROFILE_DIR / "signature.svg").read_text(encoding="utf-8")
        sig_url = write_hashed_svg("signature", sig_content)
        readme = re.sub(
            r'\./signature(?:-[0-9a-f]{8})?\.svg(?:\?v=[0-9a-f]+)?',
            sig_url,
            readme,
        )
    else:
        existing_sigs = sorted(PROFILE_DIR.glob("signature-*.svg"))
        if existing_sigs:
            sig_url = f"./{existing_sigs[0].name}"
            readme = re.sub(
                r'\./signature(?:-[0-9a-f]{8})?\.svg(?:\?v=[0-9a-f]+)?',
                sig_url,
                readme,
            )
    README_PATH.write_text(readme, encoding="utf-8")

    print(f"已更新 {len(repos)} 个项目，同步日期：{sync_date}")
    for i, r in enumerate(repos, 1):
        print(
            f"  {i}. {r['name']} | ★{r['stars']} | {r['release_tag'] or '无发行版'} | {r['date_full']}"
        )


def main() -> int:
    parser = argparse.ArgumentParser(description="更新超了么组织主页数据与 SVG")
    parser.add_argument("--fetch", action="store_true", help="调用 1 次 GitHub GraphQL 拉取数据")
    parser.add_argument("--data", type=Path, help="读取本地 JSON 快照文件")
    parser.add_argument("--save", type=Path, help="将 --fetch 拉取的快照写入文件")
    parser.add_argument("--list-snakes", action="store_true", help="输出受上限控制的维护者贪吃蛇名单")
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
