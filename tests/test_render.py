"""表示（render）の試験。"""

from pathlib import Path

import render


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
    item["notes_overflow"] = {"観察": {"count": 7, "chars": 420}}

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
