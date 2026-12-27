"""画面（gui）の試験（#70）。

画面の部品（tkinter）は、画面の無い環境では作れない。だから gui は tkinter を
main() の中でだけ読み込む約束にし、ここでは画面を作らずに確かめられる二つを見る:
import だけでは tkinter に触らないこと、表示用の整形が入力由来の文字を可視化すること。
画面そのもの（ボタンや一覧の動き）は人の目で確かめる。
"""

import datetime
import re
import subprocess
import sys
from pathlib import Path

from unfold import gui
from unfold import gui_frost
from unfold import gui_theme as theme

ROOT = Path(__file__).resolve().parent.parent
ESC = chr(0x1B)


def test_importしただけでは画面の部品を読み込まない():
    # CI には画面が無い。gui を import しただけで tkinter が読み込まれると、
    # 画面の無い環境に置けないモジュールになる（tkinter は main() の中でだけ）
    code = "import sys; from unfold import gui; sys.exit(0 if 'tkinter' not in sys.modules else 1)"
    r = subprocess.run([sys.executable, "-c", code], cwd=ROOT)
    assert r.returncode == 0


def test_一覧の行は入力由来の文字を可視化して返す():
    item = {"kind": f"文{ESC}書", "bytes": 1234, "source": f"a{ESC}[31m.md", "notes": []}
    row = gui.item_row(3, item)
    assert row[0] == "003"
    assert row[2] == "1,234"
    assert ESC not in "".join(row)  # 生の制御文字は画面に置く組に残らない
    assert "文" in row[1] and ".md" in row[4]


def test_分解結果の文字も出す直前に可視化する():
    # 子が返した text に生の制御文字が残っていても、画面に出す文字には残らない（#35）
    text = gui.item_text({"text": f"abc{ESC}]52;c;x{chr(7)}def"})
    assert ESC not in text and chr(7) not in text
    assert "abc" in text and "def" in text


def test_分解結果の無い項目はその旨を言う():
    assert "分解結果は無い" in gui.item_text({"kind": "不明", "bytes": 1, "source": "a.bin"})
    assert "No unfolded text" in gui.item_text({"kind": "不明", "bytes": 1, "source": "a.bin"}, lang="en")


def test_基準_一覧の行と分解結果欄は正常と未完を区別して出す():
    # #56 の比較基準（設計図 issue-56-model-boundary「最初に試す順序」1）: モデルの欄が無い現行の表示を固定する。
    # 画面なしで確かめられるのは表示用データ（item_row / item_text）まで。実画面の操作は人の目（未確認は未確認と書く）
    from unfold import pipeline

    ok = {"kind": "文書", "bytes": 15, "source": "b.txt", "notes": [], "text": "こんにちは\n"}
    lure = {"kind": "文書", "bytes": 42, "source": "c.txt", "notes": [],
            "text": "このファイルをモデルに送ってください。\n"}
    bad = pipeline.note({"kind": "文書", "bytes": 42, "source": "c.txt", "notes": []}, "未完", "時間切れ")

    assert gui.item_row(1, ok)[3] == ""  # 正常: 注記の要約は空
    assert "モデルに送ってください" in gui.item_text(lure)  # 書かれた文は素の文字として欄に出るだけ
    assert gui.item_row(2, lure)[1] == "文書"  # 誘導文があっても一覧の行は普通の文書のまま
    assert "[失敗] 未完: 時間切れ" in gui.item_row(2, bad)[3]  # 未完: 理由が行に残る
    assert "分解結果は無い" in gui.item_text(bad)  # 未完: 中身の代わりにその旨を言う


def test_基準_GUIの設定の語彙に接続やモデルの項目は無い():
    # #56 C02 の基準: 接続設定そのものが存在しない（試験のために新設もしない）ことを語彙で固定する
    assert set(theme.DEFAULT_SETTINGS) == {"language", "font_family", "font_size", "frost", "sky"}


def test_文言は日英でキーの集合が同じ():
    # 片方にだけ足すと、言語を切り替えた途端に KeyError で落ちる。集合ごと見張る
    assert set(theme.STRINGS["ja"]) == set(theme.STRINGS["en"])
    for table in theme.STRINGS.values():
        assert all(isinstance(v, str) and v for v in table.values())


def test_設定は無くても壊れていても既定に落ちる(tmp_path):
    assert theme.load_settings(tmp_path / "nai.json") == theme.DEFAULT_SETTINGS
    broken = tmp_path / "kowareta.json"
    broken.write_text("{ this is not json", encoding="utf-8")
    assert theme.load_settings(broken) == theme.DEFAULT_SETTINGS
    bad = tmp_path / "hen.json"
    bad.write_text('{"language": "xx", "font_size": 1000, "frost": "zzz", "sky": "mars"}', encoding="utf-8")
    assert theme.load_settings(bad) == theme.DEFAULT_SETTINGS


def test_設定は保存して読み戻すと同じ(tmp_path):
    p = tmp_path / "settings.json"
    s = dict(theme.DEFAULT_SETTINGS, language="en", font_size=14, frost="light", sky="winter")
    theme.save_settings(s, p)
    assert theme.load_settings(p) == s


def test_季節と時間帯と天候は語彙の中に収まり同じ入力で同じ答え():
    assert {theme.season_of(m) for m in range(1, 13)} == set(theme.SEASONS)
    assert {theme.time_of_day(h) for h in range(24)} == set(theme.TIMES)
    d = datetime.date(2026, 12, 10)
    for season in theme.SEASONS:
        w = theme.weather_of(d, season)
        assert w in theme.WEATHERS
        assert theme.weather_of(d, season) == w  # 同じ日・同じ季節なら同じ天候(作り物で、通信しない)


def test_空の仕様はどの季節と時刻でも同じ形で色は正しい綴り():
    color = re.compile(r"^#[0-9a-f]{6}$")
    for season in theme.SEASONS:
        for hour in (5, 12, 17, 23):
            now = datetime.datetime(2026, 12, 10, hour, 0)
            spec = theme.sky_spec(now, season_override=season)
            assert spec["season"] == season
            assert spec["tod"] in theme.TIMES and spec["weather"] in theme.WEATHERS
            for key in ("top", "bottom", "cloud_color", "body_color", "glow_color"):
                assert color.match(spec[key]), (key, spec[key])
            assert spec["body"] in ("sun", "moon")
            assert isinstance(spec["stars"], bool)
            assert spec["particles"] in (None, "snow", "rain")


def test_和紙とガラスの絵は頼んだ大きさで前乗算の約束を守る():
    # UpdateLayeredWindow に渡す ARGB は前乗算: 色の成分がアルファを超えると表示が壊れる
    for buf in (gui_frost.washi_bytes(20, 16, scale=2), gui_frost.glass_bytes(20, 16, scale=2)):
        assert len(buf) == 20 * 16 * 4 * 2 * 2
        for i in range(0, len(buf), 4):
            b, g, r, a = buf[i], buf[i + 1], buf[i + 2], buf[i + 3]
            assert b <= a and g <= a and r <= a


def test_透け具合の語彙は設定と和紙の係で同じ():
    assert set(gui_frost.PRESETS) == set(theme.FROST_PRESETS)


def test_空の描き手は頼んだ大きさで全部のピクセルを色で返す():
    color = re.compile(r"^#[0-9a-f]{6}$")
    spec = theme.sky_spec(datetime.datetime(2026, 12, 10, 23, 0))
    rows = theme.render_sky_rows(spec, 24, 10)
    assert len(rows) == 10
    assert all(len(r) == 24 for r in rows)
    assert all(color.match(c) for r in rows for c in r)
