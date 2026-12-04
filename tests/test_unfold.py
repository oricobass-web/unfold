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


def test_活性は観察の注記になり行と量と抜粋が付く(tmp_path):
    md = "# 題\n[案内](https://example.com/page)\n<script src=\"evil.js\">\n![図](http://x/y.png)\n"
    out = unfold.parse(_item(tmp_path, "a.md", md.encode("utf-8")))

    notes = out["notes"]
    assert [(n["type"], n["line"]) for n in notes] == [
        ("リンク", 2),
        ("スクリプト", 3),
        ("外部参照", 4),
    ]
    link = notes[0]
    assert link["text"].startswith("[案内](https://example.com")  # 頭の抜粋
    assert link["chars"] == len("[案内](https://example.com/page)")  # 量は全長


def test_重なった当たりは危険な側で一度だけ数える(tmp_path):
    md = "[押して](javascript:alert(1))\n"
    out = unfold.parse(_item(tmp_path, "a.md", md.encode("utf-8")))

    types = [n["type"] for n in out["notes"]]
    assert types == ["スクリプト"]  # リンクと二重には数えない


def test_リンクの中の素のURLは二重に数えない(tmp_path):
    out = unfold.parse(_item(tmp_path, "a.md", b"[t](https://example.com) end\n"))
    assert [n["type"] for n in out["notes"]] == ["リンク"]


def test_リンクを何万個並べても時間内に畳んで数える(tmp_path):
    import time

    import pipeline

    md = "[t](x)" * 40000 + "\n"  # 240KB・1 行。レビュー指摘 F1 の再現（修正前は約 10 秒で時間切れ）
    start = time.monotonic()
    out = unfold.parse(_item(tmp_path, "a.txt", md.encode("utf-8")))
    elapsed = time.monotonic() - start

    assert elapsed < 5
    assert len(out["notes"]) == pipeline.MAX_NOTES_PER_LEVEL  # 保持は上限まで
    o = out["notes_overflow"]["観察"]
    assert o["count"] == 40000 - pipeline.MAX_NOTES_PER_LEVEL  # 畳んだ分も件数と
    assert o["chars"] == (40000 - pipeline.MAX_NOTES_PER_LEVEL) * len("[t](x)")  # 文字数は必ず出る


def test_抜粋は頭だけで全文は注記に入らない(tmp_path):
    url = "https://example.com/" + "a" * 100
    out = unfold.parse(_item(tmp_path, "a.txt", url.encode("utf-8")))

    n = out["notes"][0]
    assert len(n["text"]) == unfold.HEAD_CHARS
    assert n["chars"] == len(url)
