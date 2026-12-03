"""照合（reconcile）の試験。「部品＋落としたもの＝元のファイル」を芯にする。"""

from pathlib import Path

import reconcile
import unfold


def _doc_item(tmp_path, name, content: bytes):
    copy = tmp_path / "001"
    copy.write_bytes(content)
    item = {"source": str(tmp_path / name), "copy": str(copy), "bytes": len(content), "kind": "文書", "notes": []}
    return unfold.parse(item)


def _rebuild_from(dropped, parts, text):
    """落としたものと部品から元の各行を作り直す（試験用の逆演算）。"""
    lines = text.splitlines()
    rebuilt_lines = []
    for lineno, _ in enumerate(lines, start=1):
        pieces = []
        for p in parts:
            if p["line"] == lineno:
                pieces.append((None, reconcile._rebuild(p)))
        line_drops = [(d["col"] - 1, d["text"]) for d in dropped if d["line"] == lineno and d["type"] not in ("空行",)]
        # 部品を部分列として歩き直し、落とした文字を位置に差し戻す
        rebuilt = "".join(x for _, x in pieces)
        out = list(rebuilt)
        for col0, run in sorted(line_drops):
            out[col0:col0] = list(run)
        rebuilt_lines.append("".join(out))
    return rebuilt_lines


def test_分解して組み直したら元と同じになる(tmp_path):
    md = "# 題\n\n一つ目。 二つ目！\n"
    out = reconcile.check(_doc_item(tmp_path, "a.md", md.encode("utf-8")))

    assert out["reconciled"] is True
    assert _rebuild_from(out["dropped"], out["parts"], md) == md.splitlines()


def test_見出しの後の空白が落としたものに載る(tmp_path):
    out = reconcile.check(_doc_item(tmp_path, "a.md", "# 題".encode("utf-8")))

    spaces = [d for d in out["dropped"] if d["type"] == "空白"]
    assert len(spaces) == 1
    assert spaces[0]["line"] == 1
    assert spaces[0]["col"] == 2  # 「#」と「題」の間


def test_空行と文間の空白が載る(tmp_path):
    out = reconcile.check(_doc_item(tmp_path, "a.txt", "一つ。 二つ。\n\nおわり。".encode("utf-8")))

    types = [d["type"] for d in out["dropped"]]
    assert "空行" in types
    assert "空白" in types
    assert out["reconciled"] is True


def test_BOMと改行が量つきで載る(tmp_path):
    out = reconcile.check(_doc_item(tmp_path, "a.txt", "﻿はい。\r\n".encode("utf-8")))

    bom = next(d for d in out["dropped"] if d["type"] == "BOM")
    assert bom["chars"] == 1
    newline = next(d for d in out["dropped"] if d["type"] == "改行")
    assert "CRLF×1" in newline["text"]
    assert newline["chars"] == 2


def test_分解が中身を変えていたら不一致として報告する(tmp_path):
    item = _doc_item(tmp_path, "a.txt", "本当の中身。".encode("utf-8"))
    item["parts"][0]["text"] = "違う中身。"  # 分解が壊れたことにする

    out = reconcile.check(item)

    assert out["reconciled"] is False
    import pipeline

    assert pipeline.has_note(out, "照合不一致")
    assert any(d["type"] == "不一致" for d in out["dropped"])


def test_何も落ちていなければ落としたものは改行だけ(tmp_path):
    out = reconcile.check(_doc_item(tmp_path, "a.txt", "ぴったり。\n".encode("utf-8")))

    assert [d["type"] for d in out["dropped"]] == ["改行"]
    assert out["reconciled"] is True


def test_落としたものの一覧は上限で畳まれる(tmp_path):
    content = " a\n" * (reconcile.MAX_DROPPED + 200)  # 行頭の空白一つ＝落とし物一つ

    out = reconcile.check(_doc_item(tmp_path, "a.txt", content.encode("utf-8")))

    dropped = out["dropped"]
    assert len(dropped) == reconcile.MAX_DROPPED + 1  # 上限＋「省略」のまとめ一件
    summary = dropped[-1]
    assert summary["type"] == "省略"
    assert summary["chars"] == 201  # 畳んだ分の合計文字数（黙って消さない）
    assert "201 件" in summary["text"]


def test_分解されていない項目は素通し(tmp_path):
    item = {"source": "a.bin", "copy": str(tmp_path / "x"), "kind": "不明", "notes": []}
    assert reconcile.check(item) == item
