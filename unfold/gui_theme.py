"""画面の見た目の材料係（#70）。tkinter には触らない。

ここに在るのは、画面（gui.py）が使う材料だけ:
- 配色と、色を混ぜる道具
- 文言（日本語・英語）。訳すのは画面の縁の言葉だけで、道具の出力（manifest・注記・分解結果）は
  道具自身の言葉のまま（そこを変えるかは別の相談）
- 設定の読み書き（gui_settings.json。壊れていれば既定に落ちる。リポジトリには入れない）
- 空の仕様: いまの時刻から季節・時間帯・天候を決める。天候は通信せず、日付から決める作り物
  （「通信する部品を入れない」の決めごとのため。本物の天気ではない）
- 空の描き手: なめらかなグラデーション・光・雲をピクセル単位で描く（Canvas の図形の直描きは
  輪郭がギザつくため。K の感想「お絵描きになってる」への答え）
"""

import datetime
import json
import math
import os
import random
import sys
from pathlib import Path

# ---- 配色（夜の基調。画面の板やボタンはこの色のまま、空の帯だけが時刻で変わる） ----
NIGHT = "#0a0f2b"      # 空の底・窓の下地
PANEL = "#151d44"      # ガラス板（欄の下地）
FIELD = "#101735"      # 文字の下地
INK = "#e3ebff"        # 文字
DIM = "#93a4d8"        # 控えめな文字
ACCENT = "#a9c8ff"     # 月明かりの青（ボタン・きらめき）
MOON = "#d9e9ff"       # 青い月
MOON_GLOW = "#5b82e8"  # 月のまわりの光
SELECT = "#2c3a76"     # 選択
EDGE = "#36468c"       # ガラスの縁取り
MUTE = "#55608a"       # 使えないボタンの文字
STAR_COLORS = ("#ffffff", "#cfdcff", "#9fb6ff", ACCENT)

# ガラス片の浮き彫り(氷ガラスの参照から質感だけ。配色は夜のまま)
CHIP = {
    "base": "#1c2650",         # ガラス片の地
    "gloss": "#273363",        # 上半分のほのかな光
    "shine": "#7287cc",        # 上の縁のハイライト線
    "edge": "#45569f",         # 縁取り
    "base_hover": "#2c3a76",   # 指を乗せたとき
    "gloss_hover": "#39498c",
}

# 曇りガラスの濃さ。「窓全体の透明度」と「青い膜」は別の物差し（K の指摘、2026-12-10）:
# 窓全体を薄くすると前面の文字まで薄くなるので、文字のくっきりは透明度を高く保って守り、
# 透け具合は裏に敷く和紙の濃さで出す（重ね順は K の決め: ガラス → 文字 → 和紙 → 背面）。
# ここに在るのは語彙だけで、実体（和紙のアルファと膜の色）は gui_frost.PRESETS が持つ。
FROST_PRESETS = ("light", "medium", "heavy")

SEASONS = ("spring", "summer", "autumn", "winter")
TIMES = ("dawn", "day", "dusk", "night")
WEATHERS = ("clear", "cloudy", "precip")

# 季節ごとの空（昼の上端・下端、夜の上端・下端）と、雲の色味
_SEASON_SKY = {
    "spring": ("#9fc0e8", "#dce8f5", "#1a2150", "#0a0f2b", "#f2dce8"),
    "summer": ("#4a7fd0", "#b0d0ec", "#0a1030", "#070c22", "#ffffff"),
    "autumn": ("#90a4cc", "#e0d4c4", "#161838", "#0b0e28", "#e8dcd0"),
    "winter": ("#b8cce0", "#eef2f8", "#0e1430", "#090e26", "#ffffff"),
}
_DARKNESS = {"dawn": 0.55, "day": 0.0, "dusk": 0.6, "night": 1.0}


def blend(a, b, t):
    """二つの色 #rrggbb を t（0..1）で混ぜる。"""
    ar, ag, ab = int(a[1:3], 16), int(a[3:5], 16), int(a[5:7], 16)
    br, bg, bb = int(b[1:3], 16), int(b[3:5], 16), int(b[5:7], 16)
    return "#{:02x}{:02x}{:02x}".format(
        round(ar + (br - ar) * t), round(ag + (bg - ag) * t), round(ab + (bb - ab) * t)
    )


# ---- 文言（画面の縁だけ。キーは日英で同じ集合に保ち、試験が見張る） ----
STRINGS = {
    "ja": {
        "tagline": "開く前に、ほどいて読む",
        "pick_file": "ファイルを選ぶ",
        "pick_dir": "フォルダを選ぶ",
        "run": "✧ ほどく",
        "pick_hint": "（ファイルかフォルダを選ぶ）",
        "open_view": "☾ ビューをブラウザで開く",
        "settings": "⚙ 設定",
        "col_no": "番号", "col_kind": "種類", "col_bytes": "bytes", "col_notes": "注記", "col_source": "元のパス",
        "working": "確認中…",
        "checking": "{i:03d} / {n:03d} を確認中（{b} bytes、最大 {s:g} 秒）…",
        "done": "終わった（{n} 件）。写し先: {d}",
        "error": "unfold: {e}",
        "no_text": "（この項目に分解結果は無い。種類と注記は一覧のとおり）\n",
        "set_title": "設定",
        "set_lang": "言語",
        "set_font": "フォント（分解結果の欄）",
        "set_size": "文字の大きさ",
        "set_frost": "透け具合",
        "set_sky": "空",
        "frost_light": "淡い", "frost_medium": "標準", "frost_heavy": "濃い",
        "sky_auto": "自動（時刻と季節で変わる）",
        "season_spring": "春", "season_summer": "夏", "season_autumn": "秋", "season_winter": "冬",
        "font_default": "（既定の等幅）",
        "set_save": "保存",
        "set_note": "設定は gui_settings.json に残る",
    },
    "en": {
        "tagline": "Unfold it before you open it",
        "pick_file": "Choose file",
        "pick_dir": "Choose folder",
        "run": "✧ Unfold",
        "pick_hint": "(choose a file or folder)",
        "open_view": "☾ Open view in browser",
        "settings": "⚙ Settings",
        "col_no": "No.", "col_kind": "Kind", "col_bytes": "bytes", "col_notes": "Notes", "col_source": "Source",
        "working": "Checking...",
        "checking": "Checking {i:03d} / {n:03d} ({b} bytes, up to {s:g} s)...",
        "done": "Done ({n} items). Copies at: {d}",
        "error": "unfold: {e}",
        "no_text": "(No unfolded text for this item. Kind and notes are in the list above.)\n",
        "set_title": "Settings",
        "set_lang": "Language",
        "set_font": "Font (unfolded text pane)",
        "set_size": "Font size",
        "set_frost": "Frost",
        "set_sky": "Sky",
        "frost_light": "Light", "frost_medium": "Medium", "frost_heavy": "Deep",
        "sky_auto": "Auto (follows time and season)",
        "season_spring": "Spring", "season_summer": "Summer", "season_autumn": "Autumn", "season_winter": "Winter",
        "font_default": "(default monospace)",
        "set_save": "Save",
        "set_note": "Saved to gui_settings.json",
    },
}


def tr(lang, key, **kw):
    """文言を引く。無い言語は日本語に落ちる。"""
    table = STRINGS.get(lang, STRINGS["ja"])
    text = table.get(key, STRINGS["ja"][key])
    return text.format(**kw) if kw else text


# ---- 設定 ----
def _settings_home():
    """設定の置き場所: 使い手ごとの設定フォルダ（pip で入れた場合、パッケージの中は置き場にならない）。"""
    if sys.platform == "win32":
        base = os.environ.get("APPDATA") or str(Path.home())
    else:
        base = os.environ.get("XDG_CONFIG_HOME") or str(Path.home() / ".config")
    return Path(base) / "unfold"


SETTINGS_PATH = _settings_home() / "gui_settings.json"
DEFAULT_SETTINGS = {
    "language": "ja",        # "ja" | "en"
    "font_family": "",       # 空 = 既定の等幅（TkFixedFont）
    "font_size": 10,
    "frost": "medium",       # FROST_PRESETS のどれか
    "sky": "auto",           # "auto" | SEASONS のどれか（季節を固定）
}


def load_settings(path=None):
    """設定を読む。無い・壊れている・知らない値は、黙って既定に落ちる（設定で道具が止まらない）。"""
    s = dict(DEFAULT_SETTINGS)
    try:
        raw = json.loads(Path(path or SETTINGS_PATH).read_text(encoding="utf-8"))
    except Exception:
        return s
    if isinstance(raw, dict):
        if raw.get("language") in STRINGS:
            s["language"] = raw["language"]
        if isinstance(raw.get("font_family"), str):
            s["font_family"] = raw["font_family"]
        if isinstance(raw.get("font_size"), int) and 6 <= raw["font_size"] <= 32:
            s["font_size"] = raw["font_size"]
        if raw.get("frost") in FROST_PRESETS:
            s["frost"] = raw["frost"]
        if raw.get("sky") == "auto" or raw.get("sky") in SEASONS:
            s["sky"] = raw["sky"]
    return s


def save_settings(settings, path=None):
    target = Path(path or SETTINGS_PATH)
    target.parent.mkdir(parents=True, exist_ok=True)  # 設定フォルダは初回に作る
    target.write_text(
        json.dumps(settings, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


# ---- 空の仕様（時刻 → 季節・時間帯・天候 → 色と置き物） ----
def season_of(month):
    return {12: "winter", 1: "winter", 2: "winter",
            3: "spring", 4: "spring", 5: "spring",
            6: "summer", 7: "summer", 8: "summer"}.get(month, "autumn")


def time_of_day(hour):
    if 4 <= hour <= 6:
        return "dawn"
    if 7 <= hour <= 15:
        return "day"
    if 16 <= hour <= 18:
        return "dusk"
    return "night"


def weather_of(date, season):
    """日付から決める作り物の天候（本物の天気ではない。通信しないための決めごと）。同じ日は同じ空。"""
    r = random.Random(date.toordinal() * 7 + SEASONS.index(season))
    return r.choices(WEATHERS, weights=(5, 3, 2))[0]


def sky_spec(now=None, season_override=None):
    """いまの空の仕様をひとつの dict で返す。描き方は知らない（描くのは画面の側）。"""
    now = now or datetime.datetime.now()
    season = season_override if season_override in SEASONS else season_of(now.month)
    tod = time_of_day(now.hour)
    weather = weather_of(now.date(), season)
    day_top, day_bottom, night_top, night_bottom, cloud = _SEASON_SKY[season]
    dark = _DARKNESS[tod]
    top = blend(day_top, night_top, dark)
    bottom = blend(day_bottom, night_bottom, dark)
    if tod == "dawn":
        top, bottom = blend(top, "#e8b0a8", 0.30), blend(bottom, "#f4d0b0", 0.35)
    if tod == "dusk":
        top, bottom = blend(top, "#c87850", 0.25), blend(bottom, "#e8a070", 0.35)
    bottom = blend(bottom, NIGHT, 0.55)  # 帯の下端は窓の下地の夜色へ寄せてつなぐ
    body = "moon" if tod == "night" else "sun"
    r = random.Random(now.date().toordinal())
    n_clouds = {"clear": 1, "cloudy": 5, "precip": 6}[weather]
    clouds = [(r.uniform(0.05, 0.95), r.uniform(0.15, 0.75), r.uniform(0.10, 0.22),
               r.uniform(0.10, 0.28), r.uniform(0.35, 0.8)) for _ in range(n_clouds)]
    particles = None
    if weather == "precip":
        particles = "snow" if season == "winter" else "rain"
    return {
        "season": season, "tod": tod, "weather": weather,
        "top": top, "bottom": bottom, "cloud_color": blend(cloud, top, 0.25 if dark < 0.5 else 0.7),
        "body": body,
        "body_color": MOON if body == "moon" else ("#ffe8b8" if tod == "day" else "#ffc890"),
        "glow_color": MOON_GLOW if body == "moon" else ("#f0c878" if tod == "day" else "#e89860"),
        "body_y": {"dawn": 0.72, "day": 0.34, "dusk": 0.72, "night": 0.42}[tod],
        "stars": tod == "night",
        "clouds": clouds,
        "particles": particles,
    }


def render_sky_rows(spec, w, h):
    """空を幅 w × 高さ h のピクセルの列（各行は #rrggbb の list）で描く。

    図形の直描き（ギザギザ）を避けるための、純粋な描き手。遅くならないよう、
    画面側は半分の大きさで呼んで 2 倍に伸ばして使う（ふわっとした written ぼけも兼ねる）。
    月や太陽の円の縁・光・雲は、距離に応じた混ぜ合わせでなめらかに出す。
    """
    top, bottom = spec["top"], spec["bottom"]
    bx, by, br = 0.86 * w, spec["body_y"] * h, 0.17 * h
    glow_c, body_c, cloud_c = spec["glow_color"], spec["body_color"], spec["cloud_color"]
    clouds = [(cx * w, cy * h, rx * w, ry * h, s) for cx, cy, rx, ry, s in spec["clouds"]]
    rows = []
    for y in range(h):
        base = blend(top, bottom, y / max(h - 1, 1))
        row = []
        for x in range(w):
            c = base
            for cx, cy, rx, ry, s in clouds:
                d = ((x - cx) / rx) ** 2 + ((y - cy) / ry) ** 2
                if d < 6:
                    c = blend(c, cloud_c, min(s * math.exp(-d), 0.85))
            d2 = ((x - bx) ** 2 + (y - by) ** 2) / (br * br)
            if d2 < 25:
                c = blend(c, glow_c, min(0.75 * math.exp(-d2 * 0.8), 0.9))
            if d2 < 1.3:  # 円の縁は 1 ピクセルぶんの距離でなだらかに
                edge = min(max((1.0 - math.sqrt(d2)) * br, 0.0), 1.0)
                c = blend(c, body_c, edge)
            row.append(c)
        rows.append(row)
    return rows
