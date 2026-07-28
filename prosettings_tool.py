# -*- coding: utf-8 -*-
"""
ProSettings 抓取工具（单文件版）
=================================
同时支持两种用法：

1) 命令行（CLI）：
   python prosettings_tool.py s1mple
   python prosettings_tool.py donk --save
   python prosettings_tool.py TenZ --json

2) 网页界面（Web）：
   python prosettings_tool.py
   然后浏览器打开 http://localhost:5000
"""
import re
import json
import sys
import requests
from bs4 import BeautifulSoup, Tag
from urllib.parse import urljoin
from flask import Flask, render_template_string, request, jsonify

BASE_URL = "https://prosettings.net"
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36",
    "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
    "Accept-Language": "en-US,en;q=0.9",
}

GAME_NAME_MAP = {
    "cs2": "CS2 Settings",
    "csgo": "CS:GO Settings",
    "valorant": "Valorant Settings",
    "overwatch": "Overwatch2 Settings",
    "fortnite": "Fortnite Settings",
    "apex-legends": "Apex Legends Settings",
    "rainbow-six-siege": "Rainbow Six Siege Settings",
    "call-of-duty": "Call of Duty Settings",
    "cod-warzone": "CoD Warzone Settings",
    "pubg": "PUBG Settings",
    "rocket-league": "Rocket League Settings",
}


def search_players(query: str, limit: int = 10) -> list:
    """Search for players on ProSettings.net by trying common URL patterns."""
    results = []
    for variant in [query.lower(), query.replace(" ", "").lower(), query.replace(" ", "_").lower()]:
        slug = variant.replace(" ", "-")
        direct_url = f"{BASE_URL}/players/{slug}"
        try:
            resp = requests.get(direct_url, headers=HEADERS, timeout=15)
            if resp.status_code == 200:
                soup = BeautifulSoup(resp.text, "html.parser")
                title = soup.title.string if soup.title else ""
                if "settings" in title.lower():
                    r = {"name": query, "url": direct_url, "slug": slug}
                    if r not in results:
                        results.append(r)
        except Exception:
            pass
    return results[: max(limit, 1)]


def fetch_player_settings(player_name: str) -> dict:
    """Fetch ALL settings for a specific player from prosettings.net."""
    slug = player_name.lower().replace(" ", "-")
    url = f"{BASE_URL}/players/{slug}"

    resp = requests.get(url, headers=HEADERS, timeout=15)
    resp.raise_for_status()

    soup = BeautifulSoup(resp.text, "html.parser")
    result = {
        "player": player_name,
        "url": url,
        "overview": {},
        "settings": {},
        "equipment": {},
        "teammates": [],
        "social_links": {},
    }

    # ── 1. Overview ──
    intro_data = soup.find("div", class_="intro_data")
    if intro_data:
        table = intro_data.find("table")
        if table:
            overview = parse_keyvalue_table(table)
            if overview:
                result["overview"] = overview

    # ── 2. Game Settings ──
    games_div = soup.find("div", class_="games")
    if games_div:
        for game_div in games_div.find_all("div", recursive=False):
            game_class_raw = " ".join(game_div.get("class", [])).strip()
            if not game_class_raw:
                continue

            display_name = GAME_NAME_MAP.get(
                game_class_raw, f"{game_class_raw.replace('-', ' ').title()} Settings"
            )
            game_settings = {}

            for section in game_div.find_all("section", recursive=False):
                h3 = section.find("h3")
                if not h3:
                    continue
                h3_text = h3.get_text(strip=True)

                table = section.find("table")
                pre = section.find("pre")
                download_link = section.find("a", class_=lambda c: c and "download" in str(c).lower())
                format_groups = section.find_all("div", class_="format-group")

                # ── format-group (Video Settings with tabs; check FIRST) ──
                if format_groups:
                    sub_data = {}
                    for fg in format_groups:
                        h4 = fg.find("h4")
                        fg_table = fg.find("table")
                        if h4 and fg_table:
                            sub_data[h4.get_text(strip=True)] = parse_keyvalue_table(fg_table)
                    if sub_data:
                        game_settings[h3_text] = sub_data
                    continue

                # ── Section has BOTH table and pre (Crosshair, Viewmodel) ──
                if table and pre:
                    data = parse_keyvalue_table(table)
                    pre_text = pre.get_text(strip=True)
                    if data:
                        if pre_text:
                            data["_code"] = pre_text
                        game_settings[h3_text] = data
                    continue

                # ── Pre-only text (Launch Options) ──
                if pre:
                    game_settings[h3_text] = pre.get_text(strip=True)
                    continue

                # ── Download link (Config) ──
                if download_link and download_link.get("href"):
                    game_settings[h3_text] = download_link["href"]
                    continue

                # ── Standard table ──
                if table:
                    data = parse_keyvalue_table(table)
                    if data:
                        game_settings[h3_text] = data
                    continue

                # ── Skins (cta-boxes with promo cards) ──
                skins_data = parse_skins_section(section)
                if skins_data:
                    game_settings[h3_text] = skins_data

            if game_settings:
                result["settings"][display_name] = game_settings

    # ── 3. Crosshair History (in modal) ──
    crosshair_modal = soup.find("div", class_="crosshair-history-modal")
    if crosshair_modal:
        table = crosshair_modal.find("table")
        if table:
            data = parse_keyvalue_table(table)
            if data:
                first_game = next(iter(result["settings"]), None)
                if first_game and data:
                    result["settings"][first_game]["Crosshair History"] = data

    # ── 4. Equipment ──
    equip_div = soup.find("div", class_="equipment")
    if equip_div:
        equipment = {}
        for section in equip_div.find_all("section", recursive=False):
            h3 = section.find("h3")
            if not h3:
                for sub in section.find_all("section", recursive=False):
                    sub_h3 = sub.find("h3")
                    if sub_h3:
                        table = sub.find("table")
                        if table:
                            data = parse_keyvalue_table(table)
                            if data:
                                equipment[sub_h3.get_text(strip=True)] = data
                continue

            h3_text = h3.get_text(strip=True)

            format_groups = section.find_all("div", class_="format-group")
            if format_groups:
                sub_data = {}
                for fg in format_groups:
                    h4 = fg.find("h4")
                    table = fg.find("table")
                    if h4 and table:
                        sub_data[h4.get_text(strip=True)] = parse_keyvalue_table(table)
                if sub_data:
                    equipment[h3_text] = sub_data
                continue

            tables = section.find_all("table")
            if len(tables) > 1:
                equipment[h3_text] = [parse_keyvalue_table(t) for t in tables if parse_keyvalue_table(t)]
            elif len(tables) == 1:
                data = parse_keyvalue_table(tables[0])
                if data:
                    equipment[h3_text] = data

            cta = section.find("div", class_="cta-boxes--list")
            if cta and not tables:
                specs = parse_hardware_links(cta)
                if specs:
                    equipment[h3_text] = specs

        if equipment:
            result["equipment"]["Equipment"] = equipment

    # ── 5. Teammates ──
    teammates = parse_teammates(soup)
    if teammates:
        result["teammates"] = teammates

    # ── 6. Social Links ──
    for a in soup.select("a[href]"):
        href = a.get("href", "")
        for platform, domain in [
            ("twitter", "twitter.com"),
            ("twitch", "twitch.tv"),
            ("instagram", "instagram.com"),
            ("steam", "steamcommunity.com"),
            ("youtube", "youtube.com"),
        ]:
            if domain in href and platform not in result["social_links"]:
                result["social_links"][platform] = href

    for key in ["settings", "equipment", "teammates", "social_links"]:
        if not result.get(key):
            del result[key]

    return result


def parse_keyvalue_table(table_element) -> dict:
    """Parse key-value HTML table (th=key, td=value per row)."""
    result = {}
    rows = table_element.find_all("tr")
    for row in rows:
        th = row.find("th")
        tds = row.find_all("td")
        if th:
            key = th.get_text(strip=True)
            if len(tds) == 1:
                result[key] = tds[0].get_text(strip=True)
            elif len(tds) > 1:
                result[key] = [td.get_text(strip=True) for td in tds]
    return result if result else None


def parse_skins_section(section) -> list:
    """Extract skin names from cta-boxes, cleaning up noise text."""
    skins = []
    for box in section.find_all("div", class_="cta-box"):
        text = box.get_text(strip=True)
        text = re.sub(r"(Check price|Check Price|₽|\$|€)", "", text)
        text = re.sub(r"(Knives|Gloves|Assault Rifles|Sniper Rifles|Pistols|SMGs|Shotguns|Machine Guns)$", "", text)
        text = re.sub(r"\s+", " ", text).strip()
        if text:
            skins.append(text)
    return skins if skins else None


def parse_hardware_links(cta_div) -> dict:
    """Extract hardware component names from cta-boxes."""
    specs = {}
    for box in cta_div.find_all("div", class_="cta-box"):
        text = box.get_text(strip=True)
        text = re.sub(r"(Check price|Check Price|₽|\$|€|Processor|Graphics Card|Motherboard)", "", text).strip()
        text = re.sub(r"\s+", " ", text).strip()
        if text:
            category = detect_hardware_category(box)
            if category:
                specs[category] = text
    return specs if specs else None


def detect_hardware_category(element) -> str:
    """Detect hardware category from element classes or nearby text."""
    classes = " ".join(element.get("class", []))
    text = element.get_text(strip=True).lower()
    if any(w in text for w in ["ryzen", "core i", "intel", "amd", "cpu", "processor"]):
        return "CPU"
    if any(w in text for w in ["rtx", "geforce", "radeon", "gpu", "graphics"]):
        return "GPU"
    if any(w in text for w in ["ddr", "ram", "memory", "trident", "vengeance"]):
        return "RAM"
    if any(w in text for w in ["samsung", "wd_black", "ssd", "nvme", "hdd"]):
        return "Storage"
    if any(w in text for w in ["asus", "msi", "gigabyte", "asrock", "motherboard"]):
        return "Motherboard"
    if any(w in text for w in ["corsair", "evga", "seasonic", "psu", "power"]):
        return "PSU"
    if "case" in text.lower():
        return "Case"
    return None


def parse_teammates(soup) -> list:
    """Extract teammates from the dedicated teammates section."""
    teammate_h2 = None
    for h2 in soup.find_all("h2"):
        if "teammate" in h2.get_text(strip=True).lower():
            teammate_h2 = h2
            break

    if not teammate_h2:
        return []

    next_h2 = teammate_h2.find_next("h2")
    seen = set()
    teammates = []
    skip_words = {"check", "view", "settings", "config", "crosshair", "gear",
                  "analysis", "news", "review", "see all", "all players", "profile"}

    current = teammate_h2.find_next()
    while current and current != next_h2:
        if isinstance(current, Tag):
            for link in current.find_all("a", href=True):
                href = link["href"]
                name = link.get_text(strip=True)
                name_lower = name.lower()
                if (name and name not in seen and len(name) > 1
                        and "/players/" in href
                        and not any(w in name_lower for w in skip_words)):
                    seen.add(name)
                    teammates.append({"name": name, "url": urljoin(BASE_URL, href)})
        current = current.find_next()

    return teammates


def format_settings_text(result: dict) -> str:
    """Format settings as a clean text report."""
    lines = []
    player = result.get("player", "Unknown")
    url = result.get("url", "")
    w = 74

    lines.append("╔" + "═" * (w - 2) + "╗")
    lines.append(f"║  ProSettings.net 选手设置" + " " * (w - 35) + "║")
    lines.append(f"║  选手: {player}" + " " * max(0, w - len(player) - 12) + "║")
    lines.append(f"║  链接: {url}" + " " * max(0, w - len(url) - 9) + "║")
    lines.append("╚" + "═" * (w - 2) + "╝")

    overview = result.get("overview", {})
    if overview:
        lines.append(f"\n{'─' * w}")
        lines.append("  概览")
        lines.append(f"{'─' * w}")
        for key, value in overview.items():
            lines.append(f"  {key:<18} │ {value}")

    social = result.get("social_links", {})
    if social:
        lines.append(f"\n{'─' * w}")
        lines.append("  社交链接")
        lines.append(f"{'─' * w}")
        for platform, link in social.items():
            lines.append(f"  {platform:<12} {link}")

    for section_name, data in result.get("settings", {}).items():
        lines.append("")
        lines.append("=" * w)
        lines.append(f"  {section_name.upper()}")
        lines.append("=" * w)
        format_section_content(lines, data, w)

    for section_name, data in result.get("equipment", {}).items():
        lines.append("")
        lines.append("=" * w)
        lines.append(f"  {section_name.upper()}")
        lines.append("=" * w)
        format_section_content(lines, data, w)

    teammates = result.get("teammates", [])
    if teammates:
        lines.append("")
        lines.append("=" * w)
        lines.append("  队友")
        lines.append("=" * w)
        col_w = max(len(t["name"]) for t in teammates) + 3
        cols_per_row = max(1, (w - 4) // col_w)
        for i in range(0, len(teammates), cols_per_row):
            row = "  " + "".join(f"• {t['name']:<{col_w}}" for t in teammates[i:i + cols_per_row])
            lines.append(row)

    lines.append("")
    lines.append("=" * w)
    return "\n".join(lines)


def format_section_content(lines, data, w, indent=2):
    """Format section content recursively."""
    if isinstance(data, str):
        if data.startswith("http"):
            lines.append(f"{' ' * indent}下载: {data}")
        else:
            lines.append(f"{' ' * indent}{data}")
    elif isinstance(data, dict):
        for key, value in data.items():
            lines.append(f"\n{' ' * indent}▸ {key}")
            if isinstance(value, str):
                if value.startswith("http"):
                    lines.append(f"{' ' * (indent + 2)}下载: {value}")
                else:
                    lines.append(f"{' ' * (indent + 2)}{value}")
            elif isinstance(value, dict):
                regular = {k: v for k, v in value.items() if not k.startswith("_")}
                code_keys = {k: v for k, v in value.items() if k.startswith("_")}
                max_k = max((len(str(k)) for k in regular), default=0)
                for k, v in regular.items():
                    if isinstance(v, list):
                        lines.append(f"{' ' * (indent + 2)}{k:<{max_k}} : {', '.join(v)}")
                    elif isinstance(v, dict):
                        lines.append(f"{' ' * (indent + 2)}  [{k}]")
                        for sk, sv in v.items():
                            lines.append(f"{' ' * (indent + 4)}{sk:<20} : {sv}")
                    else:
                        lines.append(f"{' ' * (indent + 2)}{k:<{max_k}} : {v}")
                for code_key, code_val in code_keys.items():
                    label = code_key.lstrip("_").replace("_", " ").title()
                    lines.append(f"{' ' * (indent + 2)}{label}: {code_val}")
            elif isinstance(value, list):
                for item in value:
                    if isinstance(item, dict):
                        for k, v in item.items():
                            lines.append(f"{' ' * (indent + 2)}{k:<20} : {v}")
                    elif isinstance(item, str):
                        lines.append(f"{' ' * (indent + 2)}• {item}")


def save_settings_json(result: dict, filepath: str = None) -> str:
    """Save settings as JSON file."""
    if filepath is None:
        player = result.get("player", "unknown")
        safe_name = re.sub(r"[^\w\-_]", "_", player)
        filepath = f"{safe_name}_settings.json"
    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=2)
    return filepath


# ══════════════════════════════════════════════════════════════════
# 中文 Web 界面
# ══════════════════════════════════════════════════════════════════

HTML_TEMPLATE = r"""<!DOCTYPE html>
<html lang="zh-CN">
<head>
<meta charset="UTF-8">
<meta name="viewport" content="width=device-width, initial-scale=1.0">
<title>ProSettings 抓取工具 - 职业选手设置查询</title>
<style>
  :root {
    --bg: #0d1117; --card-bg: #161b22; --border: #30363d;
    --text: #e6edf3; --text-dim: #8b949e; --accent: #58a6ff;
    --accent-hover: #79c0ff; --green: #3fb950; --orange: #d29922;
    --red: #f85149; --input-bg: #0d1117;
  }
  * { box-sizing: border-box; margin: 0; padding: 0; }
  body {
    font-family: -apple-system, BlinkMacSystemFont, 'Segoe UI', Roboto, sans-serif;
    background: var(--bg); color: var(--text); min-height: 100vh; line-height: 1.6;
  }
  .container { max-width: 960px; margin: 0 auto; padding: 24px 16px; }
  header { text-align: center; padding: 40px 0 32px; }
  header h1 {
    font-size: 2rem; font-weight: 700; margin-bottom: 8px;
    background: linear-gradient(135deg, var(--accent), #a371f7);
    -webkit-background-clip: text; -webkit-text-fill-color: transparent;
    background-clip: text;
  }
  header p { color: var(--text-dim); font-size: 0.95rem; }
  .search-box {
    display: flex; gap: 10px; margin-bottom: 32px; background: var(--card-bg);
    padding: 16px; border-radius: 12px; border: 1px solid var(--border);
  }
  .search-box input {
    flex: 1; padding: 12px 16px; font-size: 1rem; background: var(--input-bg);
    border: 1px solid var(--border); border-radius: 8px; color: var(--text); outline: none;
  }
  .search-box input:focus { border-color: var(--accent); }
  .search-box button {
    padding: 12px 28px; font-size: 1rem; font-weight: 600; background: var(--accent);
    color: #fff; border: none; border-radius: 8px; cursor: pointer; white-space: nowrap;
  }
  .search-box button:hover { background: var(--accent-hover); }
  .search-box button:disabled { opacity: 0.6; cursor: not-allowed; }
  .loading { display: none; text-align: center; padding: 32px; }
  .loading.active { display: block; }
  .spinner {
    width: 40px; height: 40px; margin: 0 auto 16px; border: 3px solid var(--border);
    border-top-color: var(--accent); border-radius: 50%; animation: spin 0.8s linear infinite;
  }
  @keyframes spin { to { transform: rotate(360deg); } }
  .error {
    display: none; padding: 16px; margin-bottom: 20px; background: rgba(248,81,73,0.1);
    border: 1px solid rgba(248,81,73,0.3); border-radius: 8px; color: var(--red);
  }
  .error.active { display: block; }
  .results { display: none; }
  .results.active { display: block; }
  .overview-card {
    background: var(--card-bg); border: 1px solid var(--border);
    border-radius: 12px; padding: 24px; margin-bottom: 24px;
  }
  .player-name { font-size: 1.5rem; font-weight: 700; margin-bottom: 16px; display: flex; align-items: center; gap: 12px; }
  .player-name .flag { font-size: 1.2rem; }
  .info-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 12px; }
  .info-item .label { color: var(--text-dim); font-size: 0.8rem; text-transform: uppercase; letter-spacing: 0.05em; }
  .info-item .value { font-size: 1rem; font-weight: 500; }
  .social-links { display: flex; gap: 12px; margin-top: 16px; flex-wrap: wrap; }
  .social-link {
    padding: 6px 14px; font-size: 0.85rem; border-radius: 20px; background: var(--input-bg);
    border: 1px solid var(--border); color: var(--accent); text-decoration: none;
  }
  .social-link:hover { background: rgba(88,166,255,0.1); border-color: var(--accent); }
  .section { margin-bottom: 24px; }
  .section-title {
    font-size: 1.15rem; font-weight: 700; padding: 12px 16px; background: var(--card-bg);
    border: 1px solid var(--border); border-radius: 10px 10px 0 0; display: flex; align-items: center; gap: 8px;
  }
  .section-body { background: var(--card-bg); border: 1px solid var(--border); border-top: none; border-radius: 0 0 10px 10px; }
  .subsection { border-bottom: 1px solid var(--border); padding: 16px; }
  .subsection:last-child { border-bottom: none; }
  .subsection-header { font-weight: 600; font-size: 0.95rem; margin-bottom: 12px; color: var(--accent); }
  .setting-row {
    display: flex; justify-content: space-between; padding: 6px 0;
    border-bottom: 1px solid rgba(48,54,61,0.5); font-size: 0.9rem;
  }
  .setting-row:last-child { border-bottom: none; }
  .setting-key { color: var(--text-dim); }
  .setting-value { font-weight: 500; text-align: right; }
  .pre-block {
    background: var(--input-bg); padding: 12px 16px; border-radius: 6px;
    font-family: 'SF Mono', 'Fira Code', monospace; font-size: 0.85rem;
    color: var(--green); overflow-x: auto; white-space: pre-wrap; word-break: break-all;
  }
  .download-link {
    display: inline-block; padding: 8px 16px; background: var(--accent); color: #fff;
    text-decoration: none; border-radius: 6px; font-size: 0.85rem; font-weight: 500;
  }
  .skins-list { list-style: none; }
  .skin-item { padding: 5px 0; font-size: 0.85rem; border-bottom: 1px solid rgba(48,54,61,0.3); }
  .skin-item:before { content: '★ '; color: var(--orange); }
  .teammates { display: flex; flex-wrap: wrap; gap: 12px; padding: 16px; }
  .teammate-tag {
    padding: 6px 14px; background: var(--input-bg); border: 1px solid var(--border);
    border-radius: 20px; font-size: 0.85rem; font-weight: 500;
  }
  @media (max-width: 640px) {
    .search-box { flex-direction: column; }
    .info-grid { grid-template-columns: 1fr 1fr; }
    header h1 { font-size: 1.5rem; }
  }
</style>
</head>
<body>
<div class="container">
  <header>
    <h1>ProSettings 抓取工具</h1>
    <p>获取职业选手的所有游戏设置、硬件设备与外设信息</p>
  </header>

  <div class="search-box">
    <input type="text" id="playerInput" placeholder="输入选手名称，例如：s1mple, donk, TenZ..."
           onkeydown="if(event.key==='Enter')fetchPlayer()">
    <button onclick="fetchPlayer()" id="searchBtn">查 询</button>
  </div>

  <div class="loading" id="loading">
    <div class="spinner"></div>
    <div>正在从 ProSettings.net 获取数据，请稍候...</div>
  </div>

  <div class="error" id="error"></div>
  <div class="results" id="results"></div>
</div>

<script>
const OVERVIEW_LABELS = {
  'Name': '姓名', 'Country': '国家', 'Birthday': '生日', 'Team': '战队',
  'Game': '游戏', 'Status': '状态', 'Total Winnings': '总奖金',
  'Years Active': '活跃年份', 'Signature Agent': '招牌英雄', 'Role': '位置',
};
const SOCIAL_LABELS = {
  'twitter': 'Twitter', 'twitch': 'Twitch', 'instagram': 'Instagram',
  'steam': 'Steam', 'youtube': 'YouTube', 'facebook': 'Facebook',
};
const SECTION_LABELS = {
  'Equipment': '硬件设备', 'Teammates': '队友',
  'CS2 Settings': 'CS2 设置', 'CS:GO Settings': 'CS:GO 设置',
  'Valorant Settings': 'Valorant 设置', 'Overwatch2 Settings': '守望先锋 2 设置',
  'Fortnite Settings': 'Fortnite 设置', 'Apex Legends Settings': 'Apex Legends 设置',
  'Rainbow Six Siege Settings': '彩虹六号 设置', 'Call of Duty Settings': '使命召唤 设置',
  'CoD Warzone Settings': '战区 设置', 'PUBG Settings': 'PUBG 设置',
  'Rocket League Settings': '火箭联盟 设置',
};
const SUBSECTION_LABELS = {
  'Mouse': '鼠标', 'Crosshair': '准星', 'Viewmodel': '视角模型',
  'Video Settings': '视频设置', 'Audio Settings': '音频设置', 'Launch Options': '启动选项',
  'Config': '配置文件', 'Radar': '雷达', 'HUD': 'HUD', 'Game Settings': '游戏设置',
  'Sensitivity': '灵敏度', 'Keybinds': '按键绑定', 'Gear': '装备', 'Monitor': '显示器',
  'Keyboard': '键盘', 'Headset': '耳机', 'Mousepad': '鼠标垫', 'Chair': '椅子',
  'PC Specs': '电脑配置', 'Crosshair History': '准星历史', 'Skins': '皮肤',
  'Peripherals': '外设', 'Display': '显示设置', 'GPU Settings': '显卡设置',
  'Monitor Settings': '显示器设置', 'Map Settings': '地图设置',
};
const SETTING_LABELS = {
  'DPI': 'DPI', 'Sensitivity': '灵敏度', 'eDPI': 'eDPI', 'Zoom Sensitivity': '开镜灵敏度',
  'Hz': '刷新率', 'Windows Sensitivity': 'Windows 灵敏度', 'Raw Input': '原始输入',
  'Polling Rate': '回报率', 'Resolution': '分辨率', 'Aspect Ratio': '宽高比',
  'Scaling Mode': '缩放模式', 'Display Mode': '显示模式', 'Refresh Rate': '刷新率',
  'Brightness': '亮度', 'Digital Vibrance': '数字震动', 'FOV': '视野',
  'Gap': '间距', 'Thickness': '粗细', 'Size': '大小', 'Color': '颜色', 'Style': '样式',
  'Outline': '轮廓', 'Dot': '中心点', 'Alpha': '透明度', 'Length': '长度',
  'Drawoutline': '绘制轮廓', 'Follow Recoil': '跟随后坐力', 'Sniper Width': '狙击宽度',
  'Offset X': '水平偏移', 'Offset Y': '垂直偏移', 'Offset Z': '深度偏移',
  'Presetpos': '预设位置', 'Bob': '晃动', 'Shift Left Amt': '左移幅度',
  'Shift Right Amt': '右移幅度', 'Recoil': '后坐力', 'Righthand': '右手持枪',
  'Boost Player Contrast': '玩家对比度增强', 'Global Shadow Quality': '全局阴影质量',
  'Model / Texture Detail': '模型/纹理细节', 'Texture Filtering Mode': '纹理过滤模式',
  'Shader Detail': '着色器细节', 'Particle Detail': '粒子细节', 'Ambient Occlusion': '环境光遮蔽',
  'High Dynamic Range': '高动态范围', 'FidelityFX Super Resolution': 'FidelityFX 超分辨率',
  'NVIDIA Reflex Low Latency': 'NVIDIA Reflex 低延迟',
  'Multisampling Anti-Aliasing Mode': '多重采样抗锯齿模式',
  'Wait for Vertical Sync': '垂直同步', 'Texture Streaming': '纹理流送',
  'Effect Detail': '特效细节', 'Shadow Quality': '阴影质量',
  'Grenade': '手雷', 'Smoke': '烟雾', 'Fire': '火焰', 'CSO': 'CSO',
  'Search All': '搜索全部', 'Alive': '存活', 'Dead': '死亡', 'Enemy': '敌人',
};
function tLabel(map, key) { return map[key] || key; }

async function fetchPlayer() {
  const input = document.getElementById('playerInput').value.trim();
  if (!input) return;
  document.getElementById('loading').classList.add('active');
  document.getElementById('results').classList.remove('active');
  document.getElementById('error').classList.remove('active');
  document.getElementById('searchBtn').disabled = true;
  try {
    const resp = await fetch('/api/fetch?player=' + encodeURIComponent(input));
    const data = await resp.json();
    if (data.error) {
      document.getElementById('error').textContent = '❌ ' + data.error;
      document.getElementById('error').classList.add('active');
    } else {
      renderResults(data);
      document.getElementById('results').classList.add('active');
    }
  } catch (e) {
    document.getElementById('error').textContent = '❌ 网络错误：' + e.message;
    document.getElementById('error').classList.add('active');
  } finally {
    document.getElementById('loading').classList.remove('active');
    document.getElementById('searchBtn').disabled = false;
  }
}

function renderResults(data) {
  let html = '';
  if (data.overview && Object.keys(data.overview).length) {
    html += '<div class="overview-card">';
    html += `<div class="player-name"><span class="flag">${getFlag(data.overview.Country)}</span>${data.player}</div>`;
    html += '<div class="info-grid">';
    for (const [k, v] of Object.entries(data.overview)) {
      html += `<div class="info-item"><div class="label">${tLabel(OVERVIEW_LABELS, k)}</div><div class="value">${escapeHtml(v)}</div></div>`;
    }
    html += '</div>';
    if (data.social_links) {
      html += '<div class="social-links">';
      for (const [platform, url] of Object.entries(data.social_links)) {
        html += `<a class="social-link" href="${url}" target="_blank">${tLabel(SOCIAL_LABELS, platform)}</a>`;
      }
      html += '</div>';
    }
    html += '</div>';
  }
  if (data.settings) {
    for (const [sectionName, subsections] of Object.entries(data.settings)) {
      html += `<div class="section"><div class="section-title">🎮 ${escapeHtml(tLabel(SECTION_LABELS, sectionName))}</div><div class="section-body">`;
      html += renderSubsections(subsections);
      html += `</div></div>`;
    }
  }
  if (data.equipment) {
    for (const [sectionName, subsections] of Object.entries(data.equipment)) {
      html += `<div class="section"><div class="section-title">🖥️ ${escapeHtml(tLabel(SECTION_LABELS, sectionName))}</div><div class="section-body">`;
      html += renderSubsections(subsections);
      html += `</div></div>`;
    }
  }
  if (data.teammates && data.teammates.length) {
    html += `<div class="section"><div class="section-title">👥 队友</div><div class="section-body"><div class="teammates">`;
    for (const tm of data.teammates) {
      html += `<span class="teammate-tag">${escapeHtml(tm.name)}</span>`;
    }
    html += `</div></div></div>`;
  }
  document.getElementById('results').innerHTML = html;
}

function renderSubsections(data) {
  let html = '';
  if (typeof data === 'string') {
    if (data.startsWith('http')) {
      html += `<div class="subsection"><a class="download-link" href="${data}" target="_blank">⬇ 下载配置文件</a></div>`;
    } else {
      html += `<div class="subsection"><div class="pre-block">${escapeHtml(data)}</div></div>`;
    }
    return html;
  }
  if (typeof data !== 'object' || data === null) return html;
  for (const [key, value] of Object.entries(data)) {
    if (key.startsWith('_')) continue;
    html += `<div class="subsection"><div class="subsection-header">▸ ${escapeHtml(tLabel(SUBSECTION_LABELS, key))}</div>`;
    html += renderValue(value);
    html += `</div>`;
    if (typeof value === 'object' && value !== null) {
      for (const [codeKey, codeVal] of Object.entries(value)) {
        if (codeKey.startsWith('_') && codeVal) {
          html += `<div class="subsection"><div class="pre-block">${escapeHtml(codeVal)}</div></div>`;
        }
      }
    }
  }
  return html;
}

function renderValue(value) {
  let html = '';
  if (typeof value === 'string') {
    if (value.startsWith('http')) {
      html += `<a class="download-link" href="${value}" target="_blank">⬇ 下载配置文件</a>`;
    } else {
      html += `<div class="pre-block">${escapeHtml(value)}</div>`;
    }
  } else if (Array.isArray(value)) {
    html += `<ul class="skins-list">`;
    for (const item of value) {
      if (typeof item === 'object' && item !== null) {
        for (const [k, v] of Object.entries(item)) {
          html += `<div class="setting-row"><span class="setting-key">${escapeHtml(tLabel(SETTING_LABELS, k))}</span><span class="setting-value">${escapeHtml(String(v))}</span></div>`;
        }
      } else {
        html += `<li class="skin-item">${escapeHtml(String(item))}</li>`;
      }
    }
    html += `</ul>`;
  } else if (typeof value === 'object' && value !== null) {
    for (const [k, v] of Object.entries(value)) {
      if (k.startsWith('_')) continue;
      html += `<div class="setting-row"><span class="setting-key">${escapeHtml(tLabel(SETTING_LABELS, k))}</span><span class="setting-value">${escapeHtml(String(v))}</span></div>`;
    }
  }
  return html;
}

function escapeHtml(str) {
  const div = document.createElement('div');
  div.textContent = str;
  return div.innerHTML;
}
function getFlag(country) {
  if (!country) return '';
  const flags = {
    'Ukraine': '🇺🇦', 'Russia': '🇷🇺', 'United States': '🇺🇸', 'France': '🇫🇷',
    'Denmark': '🇩🇰', 'Sweden': '🇸🇪', 'Finland': '🇫🇮', 'Norway': '🇳🇴',
    'Germany': '🇩🇪', 'Netherlands': '🇳🇱', 'Canada': '🇨🇦', 'Brazil': '🇧🇷',
    'Australia': '🇦🇺', 'United Kingdom': '🇬🇧', 'Poland': '🇵🇱', 'Turkey': '🇹🇷',
    'Serbia': '🇷🇸', 'Spain': '🇪🇸', 'Portugal': '🇵🇹', 'Romania': '🇷🇴',
    'China': '🇨🇳', 'Korea': '🇰🇷', 'South Korea': '🇰🇷', 'Japan': '🇯🇵',
  };
  return flags[country] || '';
}
</script>
</body>
</html>"""


app = Flask(__name__)


@app.route("/")
def index():
    return render_template_string(HTML_TEMPLATE)


@app.route("/api/fetch")
def api_fetch():
    player = request.args.get("player", "").strip()
    if not player:
        return jsonify({"error": "请输入选手名称"}), 400
    try:
        result = fetch_player_settings(player)
        return jsonify(result)
    except Exception as e:
        error_msg = str(e)
        if "404" in error_msg:
            error_msg = f"未找到选手 '{player}'，请检查名称拼写是否正确"
        return jsonify({"error": error_msg}), 404


def run_cli():
    if len(sys.argv) < 2:
        print("=" * 60)
        print("  ProSettings.net 选手设置抓取工具 v2.0")
        print("=" * 60)
        print()
        print("  用法: python prosettings_tool.py <选手名> [选项]")
        print()
        print("  选项:")
        print("    --json       以 JSON 格式输出")
        print("    --save       保存结果到 JSON 文件")
        print()
        print("  示例:")
        print("    python prosettings_tool.py s1mple")
        print("    python prosettings_tool.py donk")
        print("    python prosettings_tool.py NiKo --json --save")
        print("    python prosettings_tool.py TenZ --save")
        sys.exit(1)

    player = sys.argv[1]
    output_json = "--json" in sys.argv
    save_file = "--save" in sys.argv

    print(f"正在获取 '{player}' 的设置...\n")

    try:
        result = fetch_player_settings(player)
        if output_json:
            print(json.dumps(result, ensure_ascii=False, indent=2))
        else:
            print(format_settings_text(result))
        if save_file:
            filepath = save_settings_json(result)
            print(f"\n设置已保存到: {filepath}")
    except requests.HTTPError as e:
        print(f"错误: 未找到选手 '{player}' (HTTP {e.response.status_code})")
        print("请检查拼写或尝试其他名称格式。")
    except Exception as e:
        print(f"错误: {e}")


if __name__ == "__main__":
    if len(sys.argv) > 1:
        run_cli()
    else:
        print("=" * 55)
        print("  ProSettings 抓取工具 - Web 界面")
        print("  在浏览器中打开 http://127.0.0.1:5000")
        print("  (局域网其他设备访问 http://<本机IP>:5000)")
        print("=" * 55)
        app.run(host="0.0.0.0", port=5000, debug=True)
