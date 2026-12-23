#!/usr/bin/env python3
"""Generate pure-Chinese GitHub org profile SVGs and README sections for 抄了么.

Visual identity follows https://www.chaoleme.cn:
- Crisp light paper canvas (#F6F8FB) with ultra-fine architectural gridlines
- Official dark-square + orange (#FF9200) brand mark from /favicon.svg
- Oversized watermark character 「抄」 softly tinted in rose-blush
- Two-tone editorial headline + clean floating showcase card + 4-column bottom ledger
- Content-hashed SVG filenames to bypass GitHub raw CDN 300s cache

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
    "Inter, 'SF Pro Display', 'SF Pro Text', -apple-system, BlinkMacSystemFont, "
    "'Segoe UI', 'PingFang SC', 'Hiragino Sans GB', 'Microsoft YaHei', sans-serif"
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


def render_brand_logo(x: int, y: int, size: int = 34) -> str:
    """Official 抄了么 logo mark from https://www.chaoleme.cn/favicon.svg."""
    scale = size / 64.0
    return (
        f'<g transform="translate({x} {y}) scale({scale:.4f})">'
        '<rect width="64" height="64" rx="16" fill="#111111"/>'
        '<path d="M14 42 28 18h12L26 42H14Zm18 0 8-14h11l-8 14H32Z" fill="#FF9200"/>'
        '<circle cx="48" cy="16" r="5" fill="#FF9200"/>'
        "</g>"
    )


def render_hero_svg(
    mode: str, repos: list[dict[str, Any]], cfg: dict[str, Any], sync_date: str
) -> str:
    dark = mode == "dark"
    if dark:
        canvas_bg = "#0E1116"
        border = "#28303B"
        grid_color = "#FFFFFF"
        grid_op = "0.045"
        watermark_fg = "#F472A0"
        watermark_op = "0.11"
        watermark_stroke = "#F9A8C6"
        watermark_stroke_op = "0.08"
        ink_main = "#F3F6FA"
        ink_sub = "#9DA7B4"
        ink_muted = "#7D8794"
        accent = "#F472A0"
        accent_soft_bg = "#2C1824"
        accent_btn_fg = "#1A0B12"
        card_bg = "#161B22"
        card_border = "#2B333E"
        row_bg = "#1D232B"
        row_border = "#2D3540"
        header_bg = "#11151B"
        dot_ok = "#4ADE80"
        c_rose, c_blue, c_amber = "#F472A0", "#60A5FA", "#FFB04D"
        ind_idle = "#303844"
    else:
        canvas_bg = "#F6F8FB"
        border = "#E1E6EE"
        grid_color = "#18212F"
        grid_op = "0.045"
        watermark_fg = "#DF7C9E"
        watermark_op = "0.13"
        watermark_stroke = "#C83E6B"
        watermark_stroke_op = "0.10"
        ink_main = "#18212F"
        ink_sub = "#5A6577"
        ink_muted = "#7B8595"
        accent = "#C83E6B"
        accent_soft_bg = "#FCEEF3"
        accent_btn_fg = "#FFFFFF"
        card_bg = "#FFFFFF"
        card_border = "#DFE5EE"
        row_bg = "#F8FAFC"
        row_border = "#E8EDF3"
        header_bg = "#FFFFFF"
        dot_ok = "#1B7F5C"
        c_rose, c_blue, c_amber = "#C83E6B", "#2C6AA0", "#D97706"
        ind_idle = "#DCE2EA"

    repo_count = len(repos)
    releases = [r for r in repos if r["release_tag"]]
    release_count = len(releases)
    total_stars = sum(r["stars"] for r in repos)
    latest = repos[0] if repos else None

    rel_summary = (
        " · ".join(r["release_tag"] for r in releases[:3])
        if releases
        else "暂无发行版"
    )
    rel_summary = truncate_text(rel_summary, 20)
    latest_sub = (
        f"最新：{truncate_text(latest['display_name'], 12)} · {latest['date_short']}"
        if latest
        else "暂无近期动态"
    )

    org_name = cfg.get("org_name", "抄了么")
    org_badge = cfg.get("org_badge", "抄了么 · 独立软件工作室")
    website_label = cfg.get("website_label", "www.chaoleme.cn")
    h1 = cfg.get("headline_line1", "把复杂，做成")
    h2 = cfg.get("headline_line2", "顺手的工具。")
    d1 = cfg.get("desc_line1", "想借就借，不问就借，上来就借。")
    d2 = cfg.get("desc_line2", "从真实工作流里找麻烦，做成克制、好用、信得过的工具。")
    focus = cfg.get("focus_label", "桌面 · 同步 · 复盘 · 插件")
    approach = cfg.get("approach_label", "本地优先 · 顺手直接")
    status = cfg.get("status_label", "持续迭代中")

    return f"""<svg width="1200" height="500" viewBox="0 0 1200 500" fill="none" xmlns="http://www.w3.org/2000/svg">
  <defs>
    <pattern id="grid-{mode}" width="64" height="64" patternUnits="userSpaceOnUse">
      <path d="M64 0H0V64" fill="none" stroke="{grid_color}" stroke-opacity="{grid_op}" stroke-width="1"/>
    </pattern>
    <clipPath id="hero-frame-{mode}">
      <rect x="4" y="4" width="1192" height="492" rx="18"/>
    </clipPath>
    <filter id="card-shadow-{mode}" x="-6%" y="-6%" width="112%" height="122%">
      <feDropShadow dx="0" dy="10" stdDeviation="14" flood-color="#18212F" flood-opacity="{ '0.45' if dark else '0.09' }"/>
    </filter>
  </defs>

  <g clip-path="url(#hero-frame-{mode})">
    <!-- Crisp paper canvas + fine architectural grid (chaoleme.cn DNA) -->
    <rect x="4" y="4" width="1192" height="492" fill="{canvas_bg}"/>
    <rect x="4" y="68" width="1192" height="360" fill="url(#grid-{mode})"/>

    <!-- Signature oversized 「抄」 watermark (hand-copy 抄, NOT 超) -->
    <text
      x="828"
      y="418"
      text-anchor="middle"
      fill="{watermark_fg}"
      fill-opacity="{watermark_op}"
      stroke="{watermark_stroke}"
      stroke-opacity="{watermark_stroke_op}"
      stroke-width="2"
      font-size="470"
      font-weight="900"
      font-family="'PingFang SC', 'Hiragino Sans GB', 'Microsoft YaHei', 'Noto Sans SC', sans-serif"
    >抄</text>

    <!-- Subtle top nav bar -->
    <rect x="4" y="4" width="1192" height="64" fill="{header_bg}" fill-opacity="0.92"/>
    <line x1="4" y1="68" x2="1196" y2="68" stroke="{border}" stroke-width="1"/>

    <!-- Bottom 4-column editorial ledger bar -->
    <rect x="4" y="428" width="1192" height="68" fill="{header_bg}" fill-opacity="0.88"/>
    <line x1="4" y1="428" x2="1196" y2="428" stroke="{border}" stroke-width="1"/>
  </g>

  <rect x="4" y="4" width="1192" height="492" rx="18" stroke="{border}" stroke-width="1.2"/>

  <!-- Official brand mark + wordmark -->
  {render_brand_logo(48, 19, 34)}
  <text x="94" y="36" fill="{ink_main}" font-size="18" font-weight="800" font-family="{FONT_SANS}">{esc(org_name)}</text>
  <text x="94" y="51" fill="{ink_muted}" font-size="10.5" font-weight="600" letter-spacing="0.8" font-family="{FONT_MONO}">{esc(website_label)}</text>

  <!-- Subtle top right tag -->
  <rect x="974" y="21" width="178" height="30" rx="6" fill="none" stroke="{border}" stroke-width="1"/>
  <circle cx="992" cy="36" r="3.5" fill="{accent}"/>
  <text x="1004" y="40.5" fill="{ink_sub}" font-size="12" font-weight="600" font-family="{FONT_SANS}">活跃排序 · 每日更新一次</text>

  <!-- Left two-tone headline block -->
  <circle cx="52" cy="128" r="4" fill="{accent}"/>
  <text x="64" y="132.5" fill="{accent}" font-size="12.5" font-weight="700" letter-spacing="0.8" font-family="{FONT_SANS}">{esc(org_badge)}</text>

  <text x="48" y="206" fill="{ink_main}" font-size="58" font-weight="800" letter-spacing="-0.8" font-family="{FONT_SANS}">{esc(h1)}</text>
  <text x="48" y="276" fill="{accent}" font-size="58" font-weight="800" letter-spacing="-0.8" font-family="{FONT_SANS}">{esc(h2)}</text>

  <text x="48" y="318" fill="{ink_sub}" font-size="15.5" font-weight="500" font-family="{FONT_SANS}">{esc(d1)}</text>
  <text x="48" y="343" fill="{ink_sub}" font-size="15.5" font-weight="400" font-family="{FONT_SANS}">{esc(d2)}</text>

  <!-- Editorial rectangular action chips (matching chaoleme.cn buttons) -->
  <rect x="48" y="366" width="166" height="38" rx="6" fill="{accent}"/>
  <text x="131" y="390" text-anchor="middle" fill="{accent_btn_fg}" font-size="13.5" font-weight="700" font-family="{FONT_SANS}">{repo_count} 个项目 · 活跃排列</text>

  <rect x="226" y="366" width="168" height="38" rx="6" fill="{card_bg}" stroke="{border}" stroke-width="1"/>
  <text x="310" y="390" text-anchor="middle" fill="{ink_main}" font-size="13" font-weight="600" font-family="{FONT_MONO}">{esc(website_label)} ↗</text>

  <!-- Right floating showcase card over the giant 「抄」 watermark -->
  <circle cx="718" cy="128" r="3.5" fill="{accent}"/>
  <text x="730" y="132" fill="{accent}" font-size="12" font-weight="700" letter-spacing="0.6" font-family="{FONT_SANS}">实时动态</text>
  <text x="1152" y="132" text-anchor="end" fill="{ink_muted}" font-size="12" font-weight="600" font-family="{FONT_MONO}">{esc(sync_date)}</text>

  <g filter="url(#card-shadow-{mode})">
    <rect x="714" y="146" width="438" height="232" rx="16" fill="{card_bg}" stroke="{card_border}" stroke-width="1"/>
  </g>

  <!-- Card mini header -->
  {render_brand_logo(736, 166, 26)}
  <text x="772" y="185" fill="{ink_main}" font-size="14.5" font-weight="800" font-family="{FONT_SANS}">{esc(latest['display_name'] if latest else org_name)}</text>
  <text x="1130" y="184" text-anchor="end" fill="{ink_muted}" font-size="11.5" font-weight="600" font-family="{FONT_SANS}">近期最活跃</text>
  <line x1="736" y1="204" x2="1130" y2="204" stroke="{row_border}" stroke-width="1"/>

  <!-- 3 crisp metric rows -->
  <rect x="736" y="218" width="394" height="42" rx="8" fill="{row_bg}" stroke="{row_border}" stroke-width="1"/>
  <rect x="736" y="226" width="3.5" height="26" rx="1.75" fill="{c_rose}"/>
  <text x="752" y="244" fill="{c_rose}" font-size="14" font-weight="800" font-family="{FONT_SANS}">{repo_count} 个项目</text>
  <text x="1114" y="244" text-anchor="end" fill="{ink_sub}" font-size="12" font-family="{FONT_SANS}">按最近推送自动排序</text>

  <rect x="736" y="268" width="394" height="42" rx="8" fill="{row_bg}" stroke="{row_border}" stroke-width="1"/>
  <rect x="736" y="276" width="3.5" height="26" rx="1.75" fill="{c_blue}"/>
  <text x="752" y="294" fill="{c_blue}" font-size="14" font-weight="800" font-family="{FONT_SANS}">{release_count} 条发布线</text>
  <text x="1114" y="294" text-anchor="end" fill="{ink_sub}" font-size="11.5" font-family="{FONT_MONO}">{esc(rel_summary)}</text>

  <rect x="736" y="318" width="394" height="42" rx="8" fill="{row_bg}" stroke="{row_border}" stroke-width="1"/>
  <rect x="736" y="326" width="3.5" height="26" rx="1.75" fill="{c_amber}"/>
  <text x="752" y="344" fill="{c_amber}" font-size="14" font-weight="800" font-family="{FONT_SANS}">{total_stars} 颗星标</text>
  <text x="1114" y="344" text-anchor="end" fill="{ink_sub}" font-size="12" font-family="{FONT_SANS}">{esc(latest_sub)}</text>

  <!-- Carousel-style minimal indicator bars (chaoleme.cn signature) -->
  <rect x="714" y="394" width="28" height="4" rx="2" fill="{accent}"/>
  <rect x="750" y="394" width="18" height="4" rx="2" fill="{ind_idle}"/>
  <rect x="776" y="394" width="18" height="4" rx="2" fill="{ind_idle}"/>
  <rect x="802" y="394" width="18" height="4" rx="2" fill="{ind_idle}"/>

  <!-- Bottom 4-column editorial ledger -->
  <text x="48" y="454" fill="{ink_muted}" font-size="11" font-weight="700" letter-spacing="0.8" font-family="{FONT_SANS}">方向</text>
  <text x="48" y="476" fill="{ink_main}" font-size="13.5" font-weight="700" font-family="{FONT_SANS}">{esc(focus)}</text>

  <line x1="340" y1="444" x2="340" y2="482" stroke="{border}" stroke-width="1"/>
  <text x="364" y="454" fill="{ink_muted}" font-size="11" font-weight="700" letter-spacing="0.8" font-family="{FONT_SANS}">理念</text>
  <text x="364" y="476" fill="{ink_main}" font-size="13.5" font-weight="700" font-family="{FONT_SANS}">{esc(approach)}</text>

  <line x1="650" y1="444" x2="650" y2="482" stroke="{border}" stroke-width="1"/>
  <text x="674" y="454" fill="{ink_muted}" font-size="11" font-weight="700" letter-spacing="0.8" font-family="{FONT_SANS}">状态</text>
  <circle cx="680" cy="471" r="4" fill="{dot_ok}"/>
  <text x="692" y="476" fill="{ink_main}" font-size="13.5" font-weight="700" font-family="{FONT_SANS}">{esc(status)}</text>

  <line x1="920" y1="444" x2="920" y2="482" stroke="{border}" stroke-width="1"/>
  <text x="944" y="454" fill="{ink_muted}" font-size="11" font-weight="700" letter-spacing="0.8" font-family="{FONT_SANS}">最近同步</text>
  <text x="944" y="476" fill="{ink_main}" font-size="13.5" font-weight="700" font-family="{FONT_MONO}">{esc(sync_date)}</text>
</svg>
"""


def render_tracks_svg(
    mode: str,
    repos: list[dict[str, Any]],
    cfg: dict[str, Any],
    sync_date: str,
) -> str:
    dark = mode == "dark"
    canvas_bg = "#0E1116" if dark else "#F6F8FB"
    border = "#28303B" if dark else "#E1E6EE"
    card_bg = "#161B22" if dark else "#FFFFFF"
    card_border = "#2B333E" if dark else "#DFE5EE"
    strip_bg = "#1D232B" if dark else "#F8FAFC"
    strip_border = "#2D3540" if dark else "#E8EDF3"
    ink_main = "#F3F6FA" if dark else "#18212F"
    ink_sub = "#9DA7B4" if dark else "#5A6577"
    ink_muted = "#7D8794" if dark else "#7B8595"
    accent_main = "#F472A0" if dark else "#C83E6B"
    watermark_fg = "#F472A0" if dark else "#DF7C9E"
    grid_color = "#FFFFFF" if dark else "#18212F"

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

    cards_svg: list[str] = []
    col_w = 356
    gap = 18

    for idx, track in enumerate(tracks_ordered):
        x = 48 + idx * (col_w + gap)
        t_repos = buckets[track["id"]]
        accent = track["accent_dark"] if dark else track["accent_light"]
        p_bg = track["pill_bg_dark"] if dark else track["pill_bg_light"]
        p_fg = track["pill_fg_dark"] if dark else track["pill_fg_light"]

        strips_svg: list[str] = []
        for r_idx, repo in enumerate(t_repos[:2]):
            sy = 200 + r_idx * 44
            label = truncate_text(repo["display_name"], 19)
            right_info = (
                f"{repo['release_tag']} · {repo['date_short']}"
                if repo["release_tag"]
                else repo["date_short"]
            )
            strips_svg.append(
                f"""  <rect x="{x + 20}" y="{sy}" width="{col_w - 40}" height="36" rx="8" fill="{strip_bg}" stroke="{strip_border}" stroke-width="1"/>
  <text x="{x + 32}" y="{sy + 23}" fill="{ink_main}" font-size="13" font-weight="700" font-family="{FONT_MONO}">{esc(label)}</text>
  <text x="{x + col_w - 32}" y="{sy + 23}" text-anchor="end" fill="{p_fg}" font-size="11.5" font-weight="700" font-family="{FONT_MONO}">{esc(right_info)}</text>"""
            )
        if not t_repos:
            strips_svg.append(
                f"""  <rect x="{x + 20}" y="200" width="{col_w - 40}" height="36" rx="8" fill="{strip_bg}" stroke="{strip_border}" stroke-width="1"/>
  <text x="{x + 32}" y="223" fill="{ink_sub}" font-size="12.5" font-family="{FONT_SANS}">暂无项目</text>"""
            )
        elif len(t_repos) == 1:
            desc_short = truncate_text(t_repos[0]["subtitle"], 26)
            strips_svg.append(
                f"""  <rect x="{x + 20}" y="244" width="{col_w - 40}" height="36" rx="8" fill="{strip_bg}" stroke="{strip_border}" stroke-width="1"/>
  <text x="{x + 32}" y="267" fill="{ink_sub}" font-size="12.5" font-family="{FONT_SANS}">{esc(desc_short)}</text>"""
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
            tw = int(sum(12.2 if ord(ch) > 127 else 7.0 for ch in tag) + 18)
            if cx + tw > x + col_w - 16:
                break
            chips_svg.append(
                f'  <rect x="{cx}" y="294" width="{tw}" height="22" rx="5" fill="{p_bg}"/>'
                f'\n  <text x="{cx + tw / 2:.1f}" y="309" text-anchor="middle" fill="{p_fg}" font-size="11" font-weight="700" font-family="{FONT_SANS}">{esc(tag)}</text>'
            )
            cx += tw + 8

        cards_svg.append(
            f"""  <rect x="{x}" y="118" width="{col_w}" height="214" rx="12" fill="{card_bg}" stroke="{card_border}" stroke-width="1"/>
  <rect x="{x + 20}" y="118" width="52" height="3.5" rx="1.75" fill="{accent}"/>
  <text x="{x + 20}" y="150" fill="{accent}" font-size="12" font-weight="800" letter-spacing="0.8" font-family="{FONT_MONO}">0{idx + 1}</text>
  <rect x="{x + col_w - 86}" y="135" width="66" height="20" rx="5" fill="{p_bg}"/>
  <text x="{x + col_w - 53}" y="149" text-anchor="middle" fill="{p_fg}" font-size="10.5" font-weight="700" font-family="{FONT_SANS}">{len(t_repos)} 个项目</text>
  <text x="{x + 20}" y="182" fill="{ink_main}" font-size="19" font-weight="800" font-family="{FONT_SANS}">{esc(track['title'])}</text>
{chr(10).join(strips_svg)}
{chr(10).join(chips_svg)}"""
        )

    # Slim editorial distribution bar at the bottom
    bar_x = 48
    bar_y = 362
    total = max(len(repos), 1)
    bar_total_w = 1104 - 160
    seg_x = bar_x
    bar_segs: list[str] = []
    for idx, track in enumerate(tracks_ordered):
        count = len(buckets[track["id"]])
        sw = max(8, int(bar_total_w * (count / total)))
        if idx == len(tracks_ordered) - 1:
            sw = (bar_x + bar_total_w) - seg_x
        accent = track["accent_dark"] if dark else track["accent_light"]
        bar_segs.append(
            f'  <rect x="{seg_x}" y="{bar_y}" width="{sw}" height="5" fill="{accent}"/>'
        )
        seg_x += sw + 3

    return f"""<svg width="1200" height="396" viewBox="0 0 1200 396" fill="none" xmlns="http://www.w3.org/2000/svg">
  <defs>
    <pattern id="tr-grid-{mode}" width="64" height="64" patternUnits="userSpaceOnUse">
      <path d="M64 0H0V64" fill="none" stroke="{grid_color}" stroke-opacity="0.035" stroke-width="1"/>
    </pattern>
    <clipPath id="tr-frame-{mode}">
      <rect x="4" y="4" width="1192" height="388" rx="18"/>
    </clipPath>
    <clipPath id="tr-bar-clip-{mode}">
      <rect x="{bar_x}" y="{bar_y}" width="{bar_total_w + 6}" height="5" rx="2.5"/>
    </clipPath>
  </defs>

  <g clip-path="url(#tr-frame-{mode})">
    <rect x="4" y="4" width="1192" height="388" fill="{canvas_bg}"/>
    <rect x="4" y="4" width="1192" height="388" fill="url(#tr-grid-{mode})"/>
    <!-- Subtle echo of the signature 「抄」 character -->
    <text
      x="1106"
      y="196"
      text-anchor="middle"
      fill="{watermark_fg}"
      fill-opacity="0.05"
      font-size="230"
      font-weight="900"
      font-family="'PingFang SC', 'Hiragino Sans GB', 'Microsoft YaHei', sans-serif"
    >抄</text>
  </g>
  <rect x="4" y="4" width="1192" height="388" rx="18" stroke="{border}" stroke-width="1.2"/>

  <!-- Editorial section header (chaoleme.cn style) -->
  <circle cx="52" cy="40" r="3.5" fill="{accent_main}"/>
  <text x="63" y="44" fill="{accent_main}" font-size="12" font-weight="700" letter-spacing="0.8" font-family="{FONT_SANS}">01 / 项目矩阵</text>
  <text x="48" y="80" fill="{ink_main}" font-size="28" font-weight="800" letter-spacing="-0.4" font-family="{FONT_SANS}">三类工具，来自真实的问题。</text>
  <text x="1152" y="80" text-anchor="end" fill="{ink_muted}" font-size="12.5" font-weight="600" font-family="{FONT_SANS}">最近同步：{esc(sync_date)}</text>
  <line x1="48" y1="98" x2="1152" y2="98" stroke="{border}" stroke-width="1"/>

{chr(10).join(cards_svg)}

  <!-- Minimal proportional distribution strip -->
  <g clip-path="url(#tr-bar-clip-{mode})">
{chr(10).join(bar_segs)}
  </g>
  <text x="1152" y="369" text-anchor="end" fill="{ink_sub}" font-size="12" font-weight="700" font-family="{FONT_SANS}">共 {len(repos)} 个项目 · 按活跃排序</text>
</svg>
"""


def render_signature_svg() -> str:
    return """<?xml version="1.0" encoding="UTF-8"?>
<svg viewBox="0 0 320 120" fill="none" xmlns="http://www.w3.org/2000/svg">
  <style>
    svg { color: #C83E6B; }
    @media (prefers-color-scheme: dark) {
      svg { color: #F472A0; }
    }
    @keyframes draw-text {
      0%, 12% { stroke-dashoffset: 760; opacity: 0.25; }
      35%, 88% { stroke-dashoffset: 0; opacity: 1; }
      100% { stroke-dashoffset: -40; opacity: 0.92; }
    }
    @keyframes draw-tail {
      0%, 20% { stroke-dashoffset: 240; opacity: 0; }
      38%, 90% { stroke-dashoffset: 0; opacity: 1; }
      100% { stroke-dashoffset: -12; opacity: 0.95; }
    }
    @keyframes blink {
      0%, 42% { opacity: 0; transform: scale(0.6); }
      48%, 92% { opacity: 1; transform: scale(1); }
      100% { opacity: 0.8; transform: scale(0.96); }
    }
    .sig {
      fill: none;
      stroke: currentColor;
      stroke-width: 2.5;
      stroke-linecap: round;
      stroke-linejoin: round;
      stroke-dasharray: 760;
      stroke-dashoffset: 760;
      animation: draw-text 5s ease-in-out infinite;
    }
    .tail {
      fill: none;
      stroke: currentColor;
      stroke-width: 2.8;
      stroke-linecap: round;
      stroke-dasharray: 240;
      stroke-dashoffset: 240;
      animation: draw-tail 5s ease-in-out infinite;
    }
    .dot {
      fill: #FF9200;
      opacity: 0;
      transform-origin: center;
      animation: blink 5s ease-in-out infinite;
    }
  </style>
  <text
    x="18"
    y="76"
    class="sig"
    font-family="'Brush Script MT', 'Segoe Script', 'Snell Roundhand', cursive"
    font-size="54"
    font-style="italic"
    letter-spacing="1"
  >
    Chaoleme
  </text>
  <path class="tail" d="M28 95 C112 118, 220 116, 302 86" />
  <circle class="dot" cx="294" cy="87" r="3.4" />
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
    items = []
    if cfg.get("website"):
        items.append(f'<a href="{esc(cfg["website"])}">官网</a>')
    items.append(f'<a href="https://github.com/{esc(cfg["org"])}">组织主页</a>')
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
    """Write `<prefix>-<sha8>.svg` and remove stale files with the same prefix."""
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
    sig_url = write_hashed_svg("signature", render_signature_svg())

    readme = README_PATH.read_text(encoding="utf-8")
    readme = replace_block(
        readme,
        START_HERO,
        END_HERO,
        render_picture_block(hero_dark_url, hero_light_url, "抄了么"),
    )
    readme = replace_block(
        readme,
        START_TRACKS,
        END_TRACKS,
        render_picture_block(tracks_dark_url, tracks_light_url, "抄了么项目矩阵"),
    )
    readme = replace_block(readme, START_PROJECTS, END_PROJECTS, render_projects_html(repos))
    readme = replace_block(readme, START_ROADMAP, END_ROADMAP, render_roadmap_md(repos))
    readme = replace_block(readme, START_SNAKES, END_SNAKES, render_snakes_md(cfg))
    readme = replace_block(readme, START_FOOTER, END_FOOTER, render_footer_links(repos, cfg))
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
    parser = argparse.ArgumentParser(description="更新抄了么组织主页数据与 SVG")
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
