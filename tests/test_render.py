"""表示（render）の試験。"""

import re
from pathlib import Path

from unfold import render


def _item(tmp_path, parts):
    copy = tmp_path / "001.md"
    copy.write_text("dummy", encoding="utf-8")
    return {"source": str(tmp_path / "a.md"), "copy": str(copy), "kind": "文書", "note": "", "parts": parts}


def test_行番号つきの素のtextになり写しの隣に書き出される(tmp_path):
    item = _item(tmp_path, [
        {"type": "見出し", "level": 2, "line": 1, "text": "題", "chars": 1},
        {"type": "文", "line": 3, "text": "本文。", "chars": 3},
    ])

    out = render.to_text(item)

    assert "L   1 見出し2: 題" in out["text"]
    assert "L   3 文: 本文。" in out["text"]
    saved = Path(out["text_file"])
    assert saved.name == "001.text.txt"
    assert saved.read_text(encoding="utf-8") == out["text"]


def test_部品の中の制御文字は可視化される(tmp_path):
    item = _item(tmp_path, [{"type": "文", "line": 1, "text": "a\x1b[31m悪", "chars": 7}])

    out = render.to_text(item)

    assert "\x1b" not in out["text"]
    assert "\\u001b" in out["text"]


def test_エスケープ記号自体もエスケープされ偽装と本物が区別できる():
    fake = render.visible("\\u001b")  # 最初から文字として書かれた偽装
    real = render.visible("\x1b")  # 本物の制御文字
    assert real == "\\u001b"
    assert fake == "\\\\u001b"
    assert fake != real


def _visible_spec(s):
    """visible() の仕様（速くする前の書き方）。速さのための書き直しは、結果を変えない約束。"""
    out = []
    for ch in s:
        if ch == "\\":
            out.append("\\\\")
        elif ch.isprintable():
            out.append(ch)
        else:
            out.append("\\u{:04x}".format(ord(ch)))
    return "".join(out)


def test_可視化は一文字ずつの仕様と同じ結果を返す():
    import random

    every = "".join(chr(cp) for cp in range(0x110000) if not 0xD800 <= cp <= 0xDFFF)  # 全部の文字を一度ずつ
    assert render.visible(every) == _visible_spec(every)

    rng = random.Random(7)
    alphabet = "aあ\\ \t\n\x1b\x00\x7f\x9b\u00a0\u00ad\u200b\u202e\u2028　\ufeff�😀\U000e0068\U0010ffff"
    for _ in range(2000):
        s = "".join(rng.choice(alphabet) for _ in range(rng.randrange(0, 30)))
        assert render.visible(s) == _visible_spec(s)
    assert render.visible("") == ""


def test_変える所の無い大きな文字列は可視化で時間を使わない():
    import time

    # 細工の無い 10MB 級の文字列。速くする前は一文字ずつ回して約 0.8 秒（text と HTML で二度通る）。
    # 細工入り（変える所がある文字列）は今までどおり一文字ずつで、速さは変えていない
    for s in ("あ" * 10_000_000, "plain text, 123. " * 600_000, "<!--" * 2_400_000):
        start = time.monotonic()
        out = render.visible(s)
        elapsed = time.monotonic() - start

        assert out == s
        assert elapsed < 0.3, s[:8]


def test_長い落とし物は頭だけ表示され全文は出さない(tmp_path):
    item = _item(tmp_path, [])
    item["dropped"] = [{"type": "空白", "line": 1, "col": 1, "chars": 100, "text": " " * 100}]
    item["reconciled"] = True

    out = render.to_text(item)

    assert "…" in out["text"]
    assert " " * 100 not in out["text"]
    assert "（100 文字）" in out["text"]  # 量は必ず出る


def test_動くはずだったものの欄が行と量と抜粋つきで出る(tmp_path):
    item = _item(tmp_path, [])
    item["notes"] = [
        {"type": "スクリプト", "text": "<script src=\"evil.js\"", "line": 3, "chars": 22},
        {"type": "リンク", "text": "[t](https://example.com/aaaaaaaaaaaaaaaa", "line": 5, "chars": 60},
    ]

    out = render.to_text(item)

    assert "この文書をネイティブで開いたら動いたはずのもの: 2 件・82 文字" in out["text"]
    assert "L   3 スクリプト: " in out["text"]
    assert "…（60 文字）" in out["text"]  # 抜粋より長いものは … と全長が付く


def test_動くはずだったものが無くても欄は出る(tmp_path):
    out = render.to_text(_item(tmp_path, []))
    assert "動いたはずのもの: なし（パターン照合の範囲で）" in out["text"]


def test_畳まれた観察も件数と文字数は欄に出る(tmp_path):
    item = _item(tmp_path, [])
    item["notes"] = [{"type": "リンク", "text": "x", "line": 1, "chars": 1}]
    item["notes_overflow"] = {"観察": {"count": 9, "chars": 500}}
    # 欄が数えるのは自分の種類のぶんだけ。同じ階層の他の種類（ここでは見えない文字 2 件）は混ぜない
    item["notes_overflow_types"] = {
        "リンク": {"count": 7, "chars": 420},
        "見えない文字": {"count": 2, "chars": 80},
    }

    out = render.to_text(item)

    assert "ほか 7 件（計 420 文字）" in out["text"]


def test_欄の抜粋の制御文字も可視化される(tmp_path):
    item = _item(tmp_path, [])
    item["notes"] = [{"type": "リンク", "text": "https://x/\x1b[31m", "line": 1, "chars": 14}]

    out = render.to_text(item)

    assert "\x1b" not in out["text"]
    assert "\\u001b" in out["text"]


def test_分解されていない項目は素通し(tmp_path):
    item = {"source": "a.bin", "copy": str(tmp_path / "001"), "kind": "不明", "notes": []}
    assert render.to_text(item) == item


# --- 端末の装飾（#7 段階 1） ---

_OURS = re.compile(r"\x1b\[(?:0|1|2|31|33|35|36|1;31)m")  # render が書いてよいエスケープの全部


def _decorated(tmp_path, parts, **extra):
    item = _item(tmp_path, parts)
    item.update(extra)
    text = render.to_text(item)["text"]
    return text, render.decorate(text)


def test_装飾は見出しを太字にし取り除けば元のtextに戻る(tmp_path):
    text, shown = _decorated(tmp_path, [
        {"type": "見出し", "level": 2, "line": 1, "text": "題", "chars": 1},
        {"type": "文", "line": 3, "text": "本文。", "chars": 3},
    ])

    assert "見出し2:\x1b[1m 題\x1b[0m" in shown
    assert "文: 本文。" in shown  # 文は装飾しない
    assert "\x1b[2mL   3\x1b[0m" in shown  # 行番号は薄く
    assert _OURS.sub("", shown) == text  # 文字は足しも引きもしない


def test_装飾に使うエスケープは固定のものだけで入力からは作られない(tmp_path):
    nasty = "\x1b]52;c;ZXZpbA==\x07\x1b[2J\x1b[31m赤\x9b0m\x1b]8;;https://example.com\x1b\\"
    text, shown = _decorated(
        tmp_path,
        [
            {"type": "見出し", "level": 1, "line": 1, "text": nasty, "chars": len(nasty)},
            {"type": "文", "line": 2, "text": nasty, "chars": len(nasty)},
        ],
        dropped=[{"type": "記号など", "line": 1, "col": 1, "chars": 5, "text": nasty[:18]}],
        reconciled=False,
        notes=[{"type": "スクリプト", "text": nasty[:40], "line": 1, "chars": len(nasty)}],
    )

    rest = _OURS.sub("", shown)
    assert "\x1b" not in rest and "\x9b" not in rest and "\x07" not in rest
    assert rest == text  # 入力の制御文字は可視化された文字のまま残っている
    assert "\\u001b]52;c;" in rest


def test_子が生の制御文字を返してきても装飾は潰してから出す():
    lying = "## a.md の分解（1 部品）\nL   1 見出し1: \x1b]52;c;ZXZpbA==\x07題\x9b2J\n"

    shown = render.decorate(lying)

    rest = _OURS.sub("", shown)
    assert "\x1b" not in rest and "\x9b" not in rest and "\x07" not in rest
    assert "\\u001b]52;c;ZXZpbA==\\u0007題\\u009b2J" in rest


def test_中身が見出しや欄のふりをしても装飾は奪えない(tmp_path):
    _, shown = _decorated(tmp_path, [
        {"type": "文", "line": 1, "text": "見出し1: にせの見出し", "chars": 11},
        {"type": "文", "line": 2, "text": "照合: 不一致あり。", "chars": 10},
        {"type": "文", "line": 3, "text": "スクリプト: にせの警告", "chars": 11},
    ])

    assert "\x1b[2mL   1\x1b[0m 文: 見出し1: にせの見出し" in shown  # 太字にならない
    assert "\x1b[2mL   2\x1b[0m 文: 照合: 不一致あり。" in shown  # 赤い欄見出しにならない
    assert "\x1b[31m" not in shown and "\x1b[1;31m" not in shown


def test_動くはずだったものは種類ごとの色で不一致は赤で出る(tmp_path):
    _, shown = _decorated(
        tmp_path,
        [],
        dropped=[{"type": "不一致", "line": 4, "col": 1, "chars": 2, "text": "ab"}],
        reconciled=False,
        notes=[
            {"type": "スクリプト", "text": "<script", "line": 3, "chars": 7},
            {"type": "外部参照", "text": "![図](x)", "line": 4, "chars": 7},
            {"type": "リンク", "text": "https://example.com/", "line": 5, "chars": 20},
            {"type": "見えない文字", "text": "U+202E", "line": 6, "chars": 1},
        ],
    )

    assert "\x1b[1mネイティブ表示では見えないもの: 1 件・1 文字" in shown
    assert "\x1b[35m見えない文字\x1b[0m: U+202E" in shown  # 隠れた部位（#13）は紫
    assert "\x1b[1;31m照合: 不一致あり" in shown
    assert "\x1b[31m不一致\x1b[0m:" in shown
    assert "\x1b[31mスクリプト\x1b[0m: <script" in shown
    assert "\x1b[33m外部参照\x1b[0m:" in shown
    assert "\x1b[36mリンク\x1b[0m:" in shown
    assert "\x1b[1mこの文書をネイティブで開いたら動いたはずのもの: 3 件" in shown


class _Stream:
    def __init__(self, tty):
        self._tty = tty

    def isatty(self):
        return self._tty


def test_装飾するのは端末に出すときだけでNO_COLORに従う(monkeypatch):
    monkeypatch.delenv("NO_COLOR", raising=False)
    assert render.wants_color("auto", _Stream(True))
    assert not render.wants_color("auto", _Stream(False))  # ファイルやパイプには素のまま
    assert render.wants_color("always", _Stream(False))
    assert not render.wants_color("never", _Stream(True))
    monkeypatch.setenv("NO_COLOR", "1")
    assert not render.wants_color("auto", _Stream(True))
