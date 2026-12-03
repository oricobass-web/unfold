"""分解（unfold）の試験。"""

from pathlib import Path

import unfold


def _item(tmp_path, name, content: bytes, notes=None):
    copy = tmp_path / "001"
    copy.write_bytes(content)
    return {
        "source": str(tmp_path / name),
        "copy": str(copy),
        "bytes": len(content),
        "kind": "文書",
        "notes": notes or [],
    }


def test_mdは見出しと文に分かれ行番号が元と合う(tmp_path):
    md = "# 題\n\n一つ目。二つ目。\n三行目の文\n"
    out = unfold.parse(_item(tmp_path, "a.md", md.encode("utf-8")))

    parts = out["parts"]
    assert [(p["type"], p["line"]) for p in parts] == [
        ("見出し", 1),
        ("文", 3),
        ("文", 3),
        ("文", 4),
    ]
    assert parts[0]["text"] == "題"
    assert parts[0]["level"] == 1
    assert parts[1]["text"] == "一つ目。"
    assert parts[2]["text"] == "二つ目。"


def test_txtでは行頭の記号も文として扱う(tmp_path):
    out = unfold.parse(_item(tmp_path, "a.txt", "# これは見出しではない\n".encode("utf-8")))
    assert out["parts"][0]["type"] == "文"


def test_札には文字数が付く(tmp_path):
    out = unfold.parse(_item(tmp_path, "a.txt", "あいう。".encode("utf-8")))
    assert out["parts"][0]["chars"] == 4


def test_大きすぎる項目は分解しない(tmp_path):
    out = unfold.parse(
        _item(tmp_path, "a.txt", b"x" * 10, notes=[{"type": "大きすぎる", "text": ""}])
    )
    assert "parts" not in out


def test_文字に直せないバイトは置換文字になる(tmp_path):
    out = unfold.parse(_item(tmp_path, "a.txt", b"ok \xff\xfe end"))
    assert "�" in out["parts"][0]["text"]


def test_頭のBOMは外して見出しを見出しとして読む(tmp_path):
    out = unfold.parse(_item(tmp_path, "a.md", "﻿# 題".encode("utf-8")))
    assert out["parts"][0]["type"] == "見出し"


def test_空の文書は部品ゼロ(tmp_path):
    out = unfold.parse(_item(tmp_path, "a.txt", b""))
    assert out["parts"] == []
