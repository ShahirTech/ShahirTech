#!/usr/bin/env python3
"""Render ShahirTech's data-driven animated GitHub dashboard.

Live mode reads public profile/repository/contribution data from GitHub GraphQL.
Demo mode is only for visual QA and is visibly watermarked as sample data.
"""
from __future__ import annotations

import argparse
import json
import math
import os
import sys
from collections import Counter
from datetime import date, datetime, timedelta, timezone
from pathlib import Path
from typing import Any

import requests
from PIL import Image, ImageDraw, ImageFont, ImageFilter

ROOT = Path(__file__).resolve().parents[1]
ASSETS = ROOT / "assets"
PREVIEW = ROOT / "preview"
LOGIN = os.getenv("GITHUB_USERNAME", "ShahirTech")
GRAPHQL_URL = "https://api.github.com/graphql"
W, H = 1440, 900
FRAME_COUNT = 56
FRAME_DURATION_MS = 95

QUERY = """
query CyberDashboard($login: String!, $from: DateTime!, $to: DateTime!, $after: String) {
  user(login: $login) {
    login
    name
    url
    followers { totalCount }
    repositories(first: 100, after: $after, ownerAffiliations: [OWNER], privacy: PUBLIC, isFork: false, orderBy: {field: UPDATED_AT, direction: DESC}) {
      totalCount
      pageInfo { hasNextPage endCursor }
      nodes {
        stargazerCount
        forkCount
        languages(first: 10, orderBy: {field: SIZE, direction: DESC}) {
          edges { size node { name color } }
        }
      }
    }
    contributionsCollection(from: $from, to: $to) {
      totalCommitContributions
      totalIssueContributions
      totalPullRequestContributions
      totalPullRequestReviewContributions
      contributionCalendar {
        totalContributions
        weeks { contributionDays { date contributionCount } }
      }
    }
  }
}
"""

PALETTE = {
    "bg": "#080D17", "panel": "#0D1522", "panel2": "#101B2B", "line": "#243449",
    "muted": "#7D91A8", "text": "#E8F0F8", "cyan": "#54D6D0", "blue": "#6EA8FE",
    "violet": "#A78BFA", "amber": "#E7B96A", "green": "#75C9A5", "red": "#E58A8A",
}


def graphql(token: str, variables: dict[str, Any]) -> dict[str, Any]:
    r = requests.post(
        GRAPHQL_URL,
        headers={"Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json", "User-Agent": "ShahirTech-Live-Dashboard"},
        json={"query": QUERY, "variables": variables}, timeout=45,
    )
    if r.status_code != 200:
        raise RuntimeError(f"GitHub GraphQL HTTP {r.status_code}: {r.text[:400]}")
    body = r.json()
    if body.get("errors"):
        raise RuntimeError("GitHub GraphQL: " + "; ".join(e.get("message", "Unknown error") for e in body["errors"]))
    user = (body.get("data") or {}).get("user")
    if not user:
        raise RuntimeError(f"GitHub user '{LOGIN}' was not found")
    return user


def fetch_github_data(token: str, login: str) -> dict[str, Any]:
    now = datetime.now(timezone.utc)
    start = now - timedelta(days=365)
    variables = {
        "login": login,
        "from": start.isoformat(timespec="seconds").replace("+00:00", "Z"),
        "to": now.isoformat(timespec="seconds").replace("+00:00", "Z"),
        "after": None,
    }
    first_user = graphql(token, variables)
    repo_total = int(first_user["repositories"]["totalCount"])
    all_repos = list(first_user["repositories"]["nodes"])
    page = first_user["repositories"]["pageInfo"]
    # Fetch every owned public non-fork repository so stars/languages are not silently undercounted.
    while page["hasNextPage"]:
        variables["after"] = page["endCursor"]
        next_user = graphql(token, variables)
        all_repos.extend(next_user["repositories"]["nodes"])
        page = next_user["repositories"]["pageInfo"]
    first_user["repositories"]["nodes"] = all_repos
    first_user["repositories"]["totalCount"] = repo_total
    return normalize_data(first_user)


def streaks(days: list[dict[str, Any]]) -> tuple[int, int]:
    parsed = []
    for item in days:
        try:
            parsed.append((date.fromisoformat(item["date"]), int(item["contributionCount"])))
        except (ValueError, KeyError, TypeError):
            continue
    parsed.sort()
    longest = run = 0
    prev = None
    lookup = dict(parsed)
    for d, count in parsed:
        if count > 0:
            run = run + 1 if prev == d - timedelta(days=1) else 1
            longest = max(longest, run)
            prev = d
        else:
            run, prev = 0, d
    current = 0
    cursor = datetime.now(timezone.utc).date()
    if lookup.get(cursor, 0) == 0:
        cursor -= timedelta(days=1)
    while lookup.get(cursor, 0) > 0:
        current += 1
        cursor -= timedelta(days=1)
    return current, longest


def normalize_data(user: dict[str, Any]) -> dict[str, Any]:
    repos = user["repositories"]
    nodes = repos.get("nodes", []) or []
    contrib = user.get("contributionsCollection") or {}
    calendar = contrib.get("contributionCalendar") or {}
    days = [day for week in calendar.get("weeks", []) for day in week.get("contributionDays", [])]
    current_streak, longest_streak = streaks(days)

    lang_bytes: Counter[str] = Counter()
    lang_colors: dict[str, str] = {}
    for repo in nodes:
        for edge in ((repo.get("languages") or {}).get("edges") or []):
            language = (edge.get("node") or {}).get("name")
            if language:
                lang_bytes[language] += int(edge.get("size") or 0)
                lang_colors[language] = (edge.get("node") or {}).get("color") or PALETTE["cyan"]
    total_bytes = sum(lang_bytes.values()) or 1
    languages = [{"name": n, "bytes": b, "percent": b * 100 / total_bytes, "color": lang_colors.get(n, PALETTE["cyan"])} for n, b in lang_bytes.most_common(6)]

    stars = sum(int(r.get("stargazerCount", 0)) for r in nodes)
    forks = sum(int(r.get("forkCount", 0)) for r in nodes)
    weekly = []
    day_map = {x.get("date"): int(x.get("contributionCount", 0)) for x in days}
    today = datetime.now(timezone.utc).date()
    for w in range(11, -1, -1):
        end = today - timedelta(days=w * 7)
        start = end - timedelta(days=6)
        weekly.append(sum(day_map.get((start + timedelta(days=i)).isoformat(), 0) for i in range(7)))

    return {
        "login": user.get("login", LOGIN), "name": user.get("name") or user.get("login", LOGIN),
        "profile_url": user.get("url") or f"https://github.com/{LOGIN}",
        "followers": int((user.get("followers") or {}).get("totalCount", 0)),
        "public_repos": int(repos.get("totalCount", len(nodes))), "stars": stars, "forks": forks,
        "commits_365d": int(contrib.get("totalCommitContributions", 0)),
        "issues_365d": int(contrib.get("totalIssueContributions", 0)),
        "prs_365d": int(contrib.get("totalPullRequestContributions", 0)),
        "reviews_365d": int(contrib.get("totalPullRequestReviewContributions", 0)),
        "contributions_365d": int(calendar.get("totalContributions", 0)),
        "current_streak": current_streak, "longest_streak": longest_streak,
        "days": days, "weekly": weekly, "languages": languages,
        "updated_at": datetime.now(timezone.utc).strftime("%d %b %Y · %H:%M UTC"),
        "data_label": "PUBLIC GITHUB DATA · LAST 365 DAYS",
        "repo_scope": "ALL OWNED PUBLIC NON-FORK REPOSITORIES",
    }


def demo_data() -> dict[str, Any]:
    # Visual QA values only. Never used by the scheduled live workflow.
    today = datetime.now(timezone.utc).date()
    days = []
    for i in range(364, -1, -1):
        d = today - timedelta(days=i)
        count = ((i * 7 + d.day) % 8) if (i % 5 not in (0, 1)) else 0
        days.append({"date": d.isoformat(), "contributionCount": count})
    current, longest = streaks(days)
    weekly = []
    mapping = {d["date"]: d["contributionCount"] for d in days}
    for w in range(11, -1, -1):
        end = today - timedelta(days=w * 7)
        start = end - timedelta(days=6)
        weekly.append(sum(mapping.get((start + timedelta(days=i)).isoformat(), 0) for i in range(7)))
    return {
        "login": "ShahirTech", "name": "Shahir Ahmed", "profile_url": "https://github.com/ShahirTech",
        "followers": 42, "public_repos": 21, "stars": 86, "forks": 24,
        "commits_365d": 238, "issues_365d": 19, "prs_365d": 31, "reviews_365d": 12,
        "contributions_365d": sum(x["contributionCount"] for x in days),
        "current_streak": current, "longest_streak": longest, "days": days, "weekly": weekly,
        "languages": [
            {"name": "JavaScript", "percent": 38.2, "color": "#F1E05A"},
            {"name": "HTML", "percent": 27.4, "color": "#E34C26"},
            {"name": "CSS", "percent": 18.1, "color": "#563D7C"},
            {"name": "Python", "percent": 10.5, "color": "#3572A5"},
            {"name": "Other", "percent": 5.8, "color": "#54D6D0"},
        ],
        "updated_at": "PREVIEW SNAPSHOT", "data_label": "DESIGN PREVIEW · SAMPLE DATA",
        "repo_scope": "VISUAL QA ONLY",
    }


def load_font(size: int, bold: bool = False, mono: bool = False) -> ImageFont.FreeTypeFont:
    paths = []
    if mono:
        paths = ["/usr/share/fonts/truetype/dejavu/DejaVuSansMono-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSansMono.ttf"]
    else:
        paths = ["/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"]
    for p in paths:
        try:
            return ImageFont.truetype(p, size)
        except OSError:
            pass
    return ImageFont.load_default()


def ease(t: float) -> float:
    t = max(0.0, min(1.0, t))
    return 1 - (1 - t) ** 3


def hex_rgba(value: str, alpha: int = 255) -> tuple[int, int, int, int]:
    v = value.lstrip("#")
    return int(v[0:2], 16), int(v[2:4], 16), int(v[4:6], 16), alpha


def draw_text(d: ImageDraw.ImageDraw, xy: tuple[int, int], text: str, font: ImageFont.ImageFont, color: str, anchor=None):
    d.text(xy, text, font=font, fill=color, anchor=anchor)


def round_panel(d: ImageDraw.ImageDraw, box, fill="#0D1522", outline="#243449", radius=18, width=1):
    d.rounded_rectangle(box, radius=radius, fill=fill, outline=outline, width=width)


def gradient_line(overlay: Image.Image, y: int, x1: int, x2: int, color: tuple[int,int,int], max_alpha: int = 90):
    od = ImageDraw.Draw(overlay, "RGBA")
    for thick in range(16):
        alpha = int(max_alpha * (1 - thick / 16) ** 2)
        od.line((x1, y + thick, x2, y + thick), fill=(*color, alpha), width=1)


def render_dashboard(data: dict[str, Any], output: Path, preview: bool = False) -> None:
    """Render a restrained editorial analytics console with true frame animation."""
    f = {
        "brand": load_font(22, True), "hero": load_font(38, True), "value": load_font(43, True),
        "section": load_font(17, True), "body": load_font(15), "small": load_font(13),
        "tiny": load_font(11, mono=True), "mono": load_font(13, mono=True),
        "mono_b": load_font(13, True, True), "label": load_font(12, True),
    }
    bg = Image.new("RGB", (W, H), "#080D15")
    px = bg.load()
    top, bottom = (8, 13, 21), (10, 17, 27)
    for y in range(H):
        t = y / (H - 1)
        c = tuple(int(top[k] * (1-t) + bottom[k] * t) for k in range(3))
        for x in range(W): px[x, y] = c
    d = ImageDraw.Draw(bg, "RGBA")

    # Fine architectural rules, no full-screen grid or oversized neon frame.
    d.line((48, 88, W-48, 88), fill=(74, 98, 123, 120), width=1)
    d.line((48, 330, W-48, 330), fill=(74, 98, 123, 90), width=1)
    d.line((48, 625, W-48, 625), fill=(74, 98, 123, 90), width=1)
    d.line((48, 855, W-48, 855), fill=(74, 98, 123, 90), width=1)

    # Header / identity.
    d.rounded_rectangle((49, 34, 81, 66), radius=8, fill=PALETTE["cyan"])
    draw_text(d, (65, 50), "S", f["mono_b"], "#08111C", anchor="mm")
    draw_text(d, (95, 33), "SHAHIRTECH", f["brand"], PALETTE["text"])
    draw_text(d, (96, 61), "GITHUB PROFILE / PUBLIC TELEMETRY", f["tiny"], PALETTE["muted"])
    draw_text(d, (W-49, 36), "DATA SNAPSHOT", f["tiny"], PALETTE["cyan"], anchor="ra")
    draw_text(d, (W-49, 60), f"UPDATED  {data['updated_at']}", f["tiny"], PALETTE["muted"], anchor="ra")
    if preview:
        draw_text(d, (W-49, 105), "DESIGN REVIEW  /  SAMPLE VALUES", f["tiny"], PALETTE["amber"], anchor="ra")

    # Editorial heading.
    draw_text(d, (49, 112), "Developer activity", f["hero"], PALETTE["text"])
    draw_text(d, (52, 166), "A year of public contributions, collaboration and repository activity.", f["body"], PALETTE["muted"])
    draw_text(d, (W-49, 170), "365 DAY WINDOW", f["tiny"], PALETTE["cyan"], anchor="ra")

    # Four high-impact metrics in one clean horizontal band.
    metrics = [
        ("CONTRIBUTIONS", "contributions_365d", PALETTE["cyan"], "LAST 365 DAYS"),
        ("COMMITS", "commits_365d", PALETTE["violet"], "LAST 365 DAYS"),
        ("PULL REQUESTS", "prs_365d", PALETTE["green"], "OPENED BY YOU"),
        ("STARS EARNED", "stars", PALETTE["amber"], "OWNED PUBLIC REPOS"),
    ]
    metric_x = [50, 390, 730, 1070]
    for i, (label, key, accent, note) in enumerate(metrics):
        x = metric_x[i]
        draw_text(d, (x, 220), label, f["tiny"], PALETTE["muted"])
        draw_text(d, (x, 246), f"{int(data[key]):,}", f["value"], PALETTE["text"])
        draw_text(d, (x, 302), note, f["tiny"], accent)
        if i:
            d.line((x-23, 215, x-23, 315), fill=(74, 98, 123, 100), width=1)

    # Main chart panel.
    chart_box = (48, 356, 900, 600)
    d.rounded_rectangle(chart_box, radius=15, fill="#0C1420", outline="#26384B", width=1)
    draw_text(d, (76, 380), "CONTRIBUTION RHYTHM", f["mono_b"], PALETTE["text"])
    draw_text(d, (76, 406), "WEEKLY TOTALS  /  TRAILING 12 WEEKS", f["tiny"], PALETTE["muted"])
    chart_left, chart_top, chart_right, chart_bottom = 78, 450, 868, 555
    for n in range(4):
        y = chart_top + n * ((chart_bottom-chart_top)/3)
        d.line((chart_left, int(y), chart_right, int(y)), fill=(67, 88, 111, 75), width=1)
    weekly = data.get("weekly", [])[-12:]
    if not weekly: weekly = [0] * 12
    max_week = max(1, max(weekly))
    points = []
    for i, value in enumerate(weekly):
        x = chart_left + i * ((chart_right-chart_left) / max(1, len(weekly)-1))
        y = chart_bottom - (value / max_week) * (chart_bottom-chart_top-8)
        points.append((int(x), int(y)))
    # X labels.
    for i, label in enumerate(["W-12", "W-9", "W-6", "W-3", "NOW"]):
        x = chart_left + i * ((chart_right-chart_left)/4)
        draw_text(d, (int(x), 570), label, f["tiny"], PALETTE["muted"], anchor="ma")

    # Language panel with an animated donut and calm legend.
    lang_box = (972, 356, 1392, 600)
    d.rounded_rectangle(lang_box, radius=15, fill="#0C1420", outline="#26384B", width=1)
    draw_text(d, (999, 380), "LANGUAGE MIX", f["mono_b"], PALETTE["text"])
    draw_text(d, (999, 406), "BY SOURCE SIZE  /  PUBLIC REPOSITORIES", f["tiny"], PALETTE["muted"])
    langs = data.get("languages", [])[:5]
    # Donut track.
    d.ellipse((1000, 443, 1148, 591), outline="#1C2B3B", width=15)
    draw_text(d, (1074, 506), f"{len(langs):02d}", load_font(28, True), PALETTE["text"], anchor="mm")
    draw_text(d, (1074, 535), "LANGS", f["tiny"], PALETTE["muted"], anchor="mm")
    legend_x = 1180
    if not langs:
        draw_text(d, (1180, 470), "No public language data", f["small"], PALETTE["muted"])
    for idx, item in enumerate(langs):
        y = 449 + idx * 29
        col = item.get("color") or PALETTE["cyan"]
        d.ellipse((legend_x, y+3, legend_x+8, y+11), fill=col)
        draw_text(d, (legend_x+17, y), str(item["name"])[:15], f["small"], PALETTE["text"])
        draw_text(d, (1360, y), f"{float(item.get('percent',0)):.1f}%", f["tiny"], PALETTE["muted"], anchor="ra")

    # Contribution heatmap across the full dashboard width.
    heat_box = (48, 646, 1392, 830)
    d.rounded_rectangle(heat_box, radius=15, fill="#0C1420", outline="#26384B", width=1)
    draw_text(d, (76, 669), "CONTRIBUTION CALENDAR", f["mono_b"], PALETTE["text"])
    draw_text(d, (1360, 674), "DAILY ACTIVITY  /  LAST 365 DAYS", f["tiny"], PALETTE["muted"], anchor="ra")
    day_map = {it.get("date"): int(it.get("contributionCount",0)) for it in data.get("days", [])}
    dates = sorted(day_map)
    heat_cells: list[tuple[int,int,str,int]] = []
    if dates:
        start_day = date.fromisoformat(dates[0])
        grid_start = start_day - timedelta(days=start_day.weekday())
        max_count = max(day_map.values()) if day_map else 1
        cell_w, cell_h, gap_x, gap_y = 18, 10, 6, 4
        for i in range(371):
            day = grid_start + timedelta(days=i)
            iso = day.isoformat()
            if iso not in day_map:
                continue
            count = day_map[iso]
            x = 78 + (i // 7) * (cell_w + gap_x)
            y = 710 + day.weekday() * (cell_h + gap_y)
            ratio = count / max(1, max_count)
            color = "#1B2938" if count == 0 else ("#24555A" if ratio < .25 else "#338A86" if ratio < .5 else "#54D6D0" if ratio < .75 else "#A78BFA")
            heat_cells.append((x, y, color, i // 7))
    # Legend and supporting data.
    draw_text(d, (78, 810), f"CURRENT STREAK  {data['current_streak']} DAYS", f["tiny"], PALETTE["cyan"])
    draw_text(d, (335, 810), f"LONGEST STREAK  {data['longest_streak']} DAYS", f["tiny"], PALETTE["violet"])
    draw_text(d, (1360, 810), "LESS", f["tiny"], PALETTE["muted"], anchor="ra")
    for i, col in enumerate(["#1B2938", "#24555A", "#338A86", "#54D6D0", "#A78BFA"]):
        x = 1300 + i*12
        d.rounded_rectangle((x, 809, x+8, 817), radius=2, fill=col)

    # Footer metrics.
    draw_text(d, (50, 870), f"FOLLOWERS  {int(data['followers']):,}", f["tiny"], PALETTE["muted"])
    draw_text(d, (300, 870), f"PUBLIC REPOS  {int(data['public_repos']):,}", f["tiny"], PALETTE["muted"])
    draw_text(d, (590, 870), f"ISSUES  {int(data['issues_365d']):,}", f["tiny"], PALETTE["muted"])
    draw_text(d, (810, 870), f"PR REVIEWS  {int(data['reviews_365d']):,}", f["tiny"], PALETTE["muted"])
    draw_text(d, (W-49, 870), "SHAHIRTECH  /  PUBLIC PROFILE", f["tiny"], PALETTE["cyan"], anchor="ra")

    base = bg.convert("RGBA")
    frames: list[Image.Image] = []
    total = len(points)
    # Language ring data.
    ring_start = -90.0
    ring_parts = []
    for item in langs:
        sweep = 360 * max(0.0, min(100.0, float(item.get("percent",0)))) / 100
        ring_parts.append((ring_start, ring_start+sweep, item.get("color") or PALETTE["cyan"]))
        ring_start += sweep

    for frame_no in range(FRAME_COUNT):
        phase = frame_no / (FRAME_COUNT - 1)
        frame = base.copy()
        ov = Image.new("RGBA", (W,H), (0,0,0,0))
        od = ImageDraw.Draw(ov, "RGBA")

        # Activity line is traced from historical weeks toward the present.
        chart_progress = min(1.0, max(0.0, (phase - .03) / .56))
        visible_points = max(2, int(1 + (total-1)*chart_progress))
        visible_points = min(total, visible_points)
        partial = points[:visible_points]
        if len(partial) >= 2:
            glow_layer = Image.new("RGBA", (W,H), (0,0,0,0))
            gd = ImageDraw.Draw(glow_layer, "RGBA")
            gd.line(partial, fill=(84,214,208,115), width=11, joint="curve")
            ov = Image.alpha_composite(ov, glow_layer.filter(ImageFilter.GaussianBlur(10)))
            od = ImageDraw.Draw(ov, "RGBA")
            od.line(partial, fill=(84,214,208,255), width=3, joint="curve")
            px, py = partial[-1]
            pulse = (math.sin(phase*math.tau*2)+1)/2
            r = 5 + int(2*pulse)
            od.ellipse((px-r-7,py-r-7,px+r+7,py+r+7), fill=(84,214,208,30))
            od.ellipse((px-r,py-r,px+r,py+r), fill=(167,139,250,255), outline=(232,240,248,240), width=1)

        # Language donut assembles in a smooth clockwise reveal, then remains complete.
        ring_progress = min(1.0, max(0.0, (phase - .08) / .52))
        for a0, a1, color in ring_parts:
            end = a0 + (a1-a0)*ring_progress
            if end > a0 + 1:
                od.arc((1000,443,1148,591), start=int(a0), end=int(end), fill=hex_rgba(color), width=15)

        # Heatmap reveals chronologically by week; the leading edge emits a soft pulse.
        heat_progress = min(1.0, max(0.0, (phase - .12) / .68))
        visible_weeks = int(53 * heat_progress)
        for x,y,color,col in heat_cells:
            if col < visible_weeks:
                od.rounded_rectangle((x,y,x+18,y+10), radius=3, fill=hex_rgba(color,245))
        if visible_weeks < 53:
            sx = 78 + visible_weeks*24
            alpha = int(90 + 100*((math.sin(phase*math.tau*2)+1)/2))
            od.line((sx,706,sx,804), fill=(84,214,208,alpha), width=2)

        # Narrow scanning light traverses the dashboard without obscuring data.
        scan_x = int(48 + phase*(W-96))
        for spread in range(9):
            alpha = int(13*(1-spread/9)**2)
            od.line((scan_x-spread, 90, scan_x-spread, 850), fill=(84,214,208,alpha), width=1)

        frame = Image.alpha_composite(frame, ov)
        frames.append(frame.convert("P", palette=Image.Palette.ADAPTIVE, colors=192))

    output.parent.mkdir(parents=True, exist_ok=True)
    frames[0].save(output, save_all=True, append_images=frames[1:], duration=FRAME_DURATION_MS,
                   loop=0, optimize=True, disposal=2)
    print(f"Wrote {output} · {FRAME_COUNT} frames · {output.stat().st_size:,} bytes")

def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--demo", action="store_true", help="Use visibly watermarked sample data for a design preview")
    args = ap.parse_args()
    if args.demo:
        data = demo_data()
    else:
        token = os.getenv("GH_STATS_TOKEN")
        if not token:
            print("ERROR: GH_STATS_TOKEN secret is missing", file=sys.stderr)
            return 2
        data = fetch_github_data(token, LOGIN)
        (ASSETS / "cyber-dashboard-data.json").parent.mkdir(parents=True, exist_ok=True)
        (ASSETS / "cyber-dashboard-data.json").write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    if args.demo:
        output = PREVIEW / "cyber-dashboard-v2-demo.gif"
    else:
        output = ASSETS / "cyber-dashboard.gif"
    render_dashboard(data, output, preview=args.demo)
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
