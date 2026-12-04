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


def test_分解されていない項目は素通し(tmp_path):
    item = {"source": "a.bin", "copy": str(tmp_path / "001"), "kind": "不明", "notes": []}
    assert render.to_text(item) == item
