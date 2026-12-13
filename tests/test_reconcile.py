"""照合（reconcile）の試験。「部品＋落としたもの＝元のファイル」を芯にする。"""

from pathlib import Path

from unfold import reconcile
from unfold import unfold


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
    out = reconcile.check(_doc_item(tmp_path, "a.txt", "\ufeffはい。\r\n".encode("utf-8")))

    bom = next(d for d in out["dropped"] if d["type"] == "BOM")
    assert bom["chars"] == 1
    newline = next(d for d in out["dropped"] if d["type"] == "改行")
    assert "CRLF×1" in newline["text"]
    assert newline["chars"] == 2


def _accounted(out, content: bytes):
    """部品に残った文字数＋落としたものの文字数。元の文字数と等しいはず（総量の検算）。"""
    kept = sum(len(reconcile._rebuild(p)) for p in out["parts"])
    return kept + sum(d["chars"] for d in out["dropped"])


def _original_chars(content: bytes):
    return len(content.decode("utf-8", errors="replace"))  # BOM も 1 文字として数える


def test_CRだけの区切りも落としたものに載る(tmp_path):
    # issue #33 の再現: 元 3 文字・部品 2 文字なのに「落としたもの 0 件」だった
    content = "A\rB".encode("utf-8")
    out = reconcile.check(_doc_item(tmp_path, "a.txt", content))

    newline = next(d for d in out["dropped"] if d["type"] == "改行")
    assert "CR×1" in newline["text"]
    assert newline["chars"] == 1
    assert out["reconciled"] is True
    assert _accounted(out, content) == 3


def test_Unicodeの行区切りも落としたものに載る(tmp_path):
    content = "A\u2028B\u2029C".encode("utf-8")
    out = reconcile.check(_doc_item(tmp_path, "a.txt", content))

    newline = next(d for d in out["dropped"] if d["type"] == "改行")
    assert "U+2028×1" in newline["text"]
    assert "U+2029×1" in newline["text"]
    assert newline["chars"] == 2
    assert _accounted(out, content) == 5


def test_splitlinesが切る区切りは全種類数える(tmp_path):
    # SEPARATORS の表が splitlines の実際の挙動から漏れていないことも、ここで確かめる
    for sep, name in reconcile.SEPARATORS.items():
        content = f"前{sep}後".encode("utf-8")
        assert len(content.decode("utf-8").splitlines()) == 2, name

        out = reconcile.check(_doc_item(tmp_path, "a.txt", content))

        newline = next(d for d in out["dropped"] if d["type"] == "改行")
        assert f"{name}×1" in newline["text"], name
        assert newline["chars"] == len(sep), name
        assert out["reconciled"] is True, name
        assert _accounted(out, content) == _original_chars(content), name


def test_SEPARATORSの表にsplitlinesの区切りが全部ある():
    # 表に無い区切りで行が切れるなら、その区切りは黙って消える。全 1 文字を総当たりで確かめる
    import sys

    for cp in range(sys.maxunicode + 1):
        ch = chr(cp)
        if len(f"a{ch}b".splitlines()) == 2:
            assert ch in reconcile.SEPARATORS, f"U+{cp:04X}"


def test_部品と落としたものの文字数を足すと元の文字数になる(tmp_path):
    docs = [
        "# 題\n\n一つ目。 二つ目！\n",
        "\ufeffはい。\r\nいいえ。\r\n",
        "混ざり\r\n改行\rいろいろ\n  字下げ\x0c次\u2028終わり",
        "\n\n\n",
        "",
    ]
    for doc in docs:
        content = doc.encode("utf-8")
        out = reconcile.check(_doc_item(tmp_path, "a.md", content))

        assert out["reconciled"] is True, repr(doc)
        assert _accounted(out, content) == _original_chars(content), repr(doc)


def test_畳んだあとも文字数の検算が合う(tmp_path):
    content = (" a\r" * (reconcile.MAX_DROPPED + 200)).encode("utf-8")

    out = reconcile.check(_doc_item(tmp_path, "a.txt", content))

    assert out["dropped"][-1]["type"] == "省略"
    assert out["reconciled"] is True
    assert _accounted(out, content) == _original_chars(content)


def test_元に無い行を指す部品は不一致として報告する(tmp_path):
    item = _doc_item(tmp_path, "a.txt", "一行だけ。".encode("utf-8"))
    item["parts"].append({"type": "文", "line": 99, "text": "幽霊。", "chars": 3})

    out = reconcile.check(item)

    from unfold import pipeline

    assert out["reconciled"] is False
    assert pipeline.has_note(out, "照合不一致")


def test_分解が中身を変えていたら不一致として報告する(tmp_path):
    item = _doc_item(tmp_path, "a.txt", "本当の中身。".encode("utf-8"))
    item["parts"][0]["text"] = "違う中身。"  # 分解が壊れたことにする

    out = reconcile.check(item)

    assert out["reconciled"] is False
    from unfold import pipeline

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


# --- #59: 速くした書き直しを、元の書き方（仕様）と突き合わせる。結果は一文字も変えない ---


def _diff_line_spec(original, rebuilt):
    """行の突き合わせ、元の書き方（一文字ずつ、いちばん手前に当てる）。仕様として残す。"""
    drops = []
    i = 0
    for ch in rebuilt:
        j = original.find(ch, i)
        if j < 0:
            return None
        if j > i:
            drops.append((i, original[i:j]))
        i = j + 1
    if i < len(original):
        drops.append((i, original[i:]))
    return drops


def test_行の突き合わせは元の書き方と同じ結果になる():
    import random

    fixed = [
        ("", ""), ("a", "a"), ("a", ""), ("", "a"), (" a ", "a"), ("a ab", "ab"), ("abab", "bb"),
        ("# 題", "#題"), ("x。 y", "x。y"), ("abc", "abd"), ("abc", "abcd"), ("aaa", "aaaa"), ("ab", "ba"),
    ]
    for original, rebuilt in fixed:
        assert reconcile._diff_line(original, rebuilt) == _diff_line_spec(original, rebuilt), (original, rebuilt)

    rng = random.Random(59)
    for n in range(30000):
        original = "".join(rng.choice("ab #。" + chr(0x3000)) for _ in range(rng.randint(0, 40)))
        # 元の行から、一続きずつ残したり落としたりして作る（分解が実際に作る形）
        rebuilt, keep = [], True
        for ch in original:
            if rng.random() < 0.2:
                keep = not keep
            if keep:
                rebuilt.append(ch)
        rebuilt = "".join(rebuilt)
        if n % 5 == 0 and rebuilt:  # 部分列でなくなる形も混ぜる（一文字を差し替える・足す）
            at = rng.randrange(len(rebuilt))
            rebuilt = rebuilt[:at] + rng.choice("abZ") + rebuilt[at + rng.randint(0, 1) :]
        assert reconcile._diff_line(original, rebuilt) == _diff_line_spec(original, rebuilt), (original, rebuilt)


def test_まとまりの境目をまたぐ行でも元の書き方と同じ結果になる():
    import random

    # まとめて比べる幅（_BLOCK）の前後の長さと、境目ちょうどに切れ目が来る形を重点的に試す
    rng = random.Random(590)
    block = reconcile._BLOCK
    for _ in range(4000):
        pieces = []
        for _ in range(rng.randint(1, 5)):
            pieces.append(rng.choice((" ", "  ", "#", "")))
            pieces.append("".join(rng.choice("ab") for _ in range(rng.choice((1, block - 1, block, block + 1, 2 * block, 150)))))
        pieces.append(rng.choice(("", " ", "   ")))
        original = "".join(pieces)
        rebuilt = "".join(p for p in pieces if p.strip() and p != "#")
        if rng.random() < 0.2 and rebuilt:  # 部分列でなくなる形
            at = rng.randrange(len(rebuilt))
            rebuilt = rebuilt[:at] + "Z" + rebuilt[at + 1 :]
        assert reconcile._diff_line(original, rebuilt) == _diff_line_spec(original, rebuilt), (original, rebuilt)


def test_長い行でも結果は同じで落としたものの場所も合う():
    body = "あ" * 200000
    original = "  " + body + "。  " + body + "  "
    rebuilt = body + "。" + body

    drops = reconcile._diff_line(original, rebuilt)

    assert drops == [(0, "  "), (200003, "  "), (400005, "  ")]
    assert reconcile._diff_line(body, body) == []
    assert reconcile._diff_line(body, body + "い") is None
