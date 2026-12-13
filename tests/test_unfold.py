"""分解（unfold）の試験。"""

from pathlib import Path

from unfold import unfold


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
    out = unfold.parse(_item(tmp_path, "a.md", "\ufeff# 題".encode("utf-8")))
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

    from unfold import pipeline

    md = "[t](x)" * 40000 + "\n"  # 240KB・1 行。レビュー指摘 F1 の再現（修正前は約 10 秒で時間切れ）
    start = time.monotonic()
    out = unfold.parse(_item(tmp_path, "a.txt", md.encode("utf-8")))
    elapsed = time.monotonic() - start

    assert elapsed < 5
    assert len(out["notes"]) == pipeline.MAX_NOTES_PER_TYPE  # 保持は上限まで
    o = out["notes_overflow"]["観察"]
    assert o["count"] == 40000 - pipeline.MAX_NOTES_PER_TYPE  # 畳んだ分も件数と
    assert o["chars"] == (40000 - pipeline.MAX_NOTES_PER_TYPE) * len("[t](x)")  # 文字数は必ず出る


def test_閉じ括弧の無い書き出しを何万個並べても時間内に終わる(tmp_path):
    # レビュー指摘 F5（#40）の再現。どれも 240KB・1 行。修正前は 7〜31 秒かかり、
    # 一番下の形は worker で「未完（時間切れ）」になっていた
    import time

    for line in ("[" * 240000, "[a](" * 60000, "![a](" * 48000):
        start = time.monotonic()
        out = unfold.parse(_item(tmp_path, "a.txt", (line + "\n").encode("utf-8")))
        elapsed = time.monotonic() - start

        assert elapsed < 5, line[:10]
        assert out["notes"] == [], line[:10]  # 閉じていないので、リンクにも外部参照にも当たらない


def test_リンクと画像の探し手は元の正規表現と同じ当たりを返す():
    # 探し手は速さのための書き直しで、当たりは変えない約束（#40）。元の正規表現を仕様として突き合わせる
    import random
    import re

    spec = {
        "[": re.compile(r"\[[^\]]*\]\([^)]*\)"),
        "![": re.compile(r"!\[[^\]]*\]\([^)]*\)"),
    }
    rng = random.Random(40)
    for _ in range(20000):
        line = "".join(rng.choice("[]()!ax ") for _ in range(rng.randint(0, 24)))
        for opener, pattern in spec.items():
            assert list(unfold._md_link(opener)(line)) == [m.span() for m in pattern.finditer(line)], (opener, line)


def test_長い埋め込み画像も外部参照として量ごと載る(tmp_path):
    # 当たりの長さに上限を付けると、data: の埋め込みが黙って一覧から消える。上限は付けない
    md = "![図](data:image/png;base64," + "A" * 50000 + ")\n"
    out = unfold.parse(_item(tmp_path, "a.md", md.encode("utf-8")))

    assert [(n["type"], n["chars"]) for n in out["notes"]] == [("外部参照", len(md) - 1)]


def test_抜粋は頭だけで全文は注記に入らない(tmp_path):
    url = "https://example.com/" + "a" * 100
    out = unfold.parse(_item(tmp_path, "a.txt", url.encode("utf-8")))

    n = out["notes"][0]
    assert len(n["text"]) == unfold.HEAD_CHARS
    assert n["chars"] == len(url)


# --- #59: 速くした書き直しを、元の書き方（仕様）と突き合わせる。結果は一文字も変えない ---


def _sentences_spec(line):
    """文に切る、元の書き方（一文字ずつ足していく）。仕様として残す。"""
    out, buf = [], ""
    for ch in line:
        buf += ch
        if ch in unfold.SENTENCE_ENDS:
            out.append(buf.strip())
            buf = ""
    if buf.strip():
        out.append(buf.strip())
    return out


def _actives_spec(line):
    """活性の当たり、元の書き方（目印を見ずに、どの行でも探し手を全部走らせる）。仕様として残す。"""
    selected = []
    for type_, _mark, find in unfold.ACTIVE_PATTERNS:
        picked = []
        i = 0
        for s, e in find(line):
            while i < len(selected) and selected[i][1] <= s:
                i += 1
            if i < len(selected) and selected[i][0] < e:
                continue
            picked.append((s, e, type_, line[s : min(e, s + unfold.HEAD_CHARS)]))
        if picked:
            selected = sorted(selected + picked)
    return [(type_, s, e - s, head) for s, e, type_, head in selected]


def test_文の切り方は元の書き方と同じ結果になる():
    import random

    fixed = ["", " ", "。", " 。 ", "あ。い！う", "a!?b", "  x  ", "。。。", "a。 　 ", "終わり無し", "\t！\t"]
    for line in fixed:
        assert unfold._sentences(line) == _sentences_spec(line), line

    rng = random.Random(59)
    letters = "aあ x" + unfold.SENTENCE_ENDS + " \t" + chr(0x3000) + chr(0xA0)  # 全角空白・NBSP も strip が落とす
    for _ in range(20000):
        line = "".join(rng.choice(letters) for _ in range(rng.randint(0, 30)))
        assert unfold._sentences(line) == _sentences_spec(line), line


def test_切れ目の無い長い一行も文ひとつになる():
    line = "a" * 300000
    assert unfold._sentences(line) == [line]
    assert unfold._sentences(line + "。" + line) == [line + "。", line]


def test_活性の当たりは目印で飛ばしても元の書き方と同じ結果になる():
    import random

    # 大文字小文字を無視する照合では、長い s（U+017F）やケルビンの記号（U+212A）も s・k に当たる。目印は
    # 大文字小文字の別が無い記号だけなので、こういう字でも取りこぼさないことを確かめる
    long_s, kelvin = chr(0x17F), chr(0x212A)
    pieces = [
        "<", ">", "[", "]", "(", ")", "!", ":", "//", "://", " ", "a", "x", '"',
        "script", "SCRIPT", "java" + long_s + "cript:", "javascript:", "JavaScript:",
        "http", "HTTPS", "https://e.x/", "img ", "iframe", "object", "embed", "A ", kelvin,
    ]
    rng = random.Random(59)
    hits = 0
    for _ in range(30000):
        line = "".join(rng.choice(pieces) for _ in range(rng.randint(0, 12)))
        want = _actives_spec(line)
        assert unfold._actives(line) == want, line
        hits += bool(want)
        # 文書ごとに外した列（目印が文書のどこにも無い探し手を除いたもの）でも同じ
        live = [p for p in unfold.ACTIVE_PATTERNS if p[1] in line]
        assert unfold._actives(line, live) == want, line
    assert hits > 5000  # 当たる行を十分に試している


def test_目印は探し手が当たるなら必ず行に在る():
    # 目印の決め方そのものの確かめ: 当たりの文字列の中に、目印が必ず含まれている
    samples = [
        "<script src=x>", "<SCRIPT>", "javascript:alert(1)", "JAVASCRIPT:x", "<iframe src=x>", "<object>",
        "<embed>", "![図](http://e.x/a.png)", "<img src=x>", "[a](b)", "<a href=x>", "http://e.x", "HTTPS://E.X",
    ]
    for line in samples:
        found = 0
        for _type, mark, find in unfold.ACTIVE_PATTERNS:
            for s, e in find(line):
                assert mark in line[s:e], (mark, line)
                found += 1
        assert found, line


def test_活性の無い文書は一件も生まない(tmp_path):
    out = unfold.parse(_item(tmp_path, "a.md", "ただの文。\n二行目！\n".encode("utf-8")))

    assert out["notes"] == []
    assert [p["text"] for p in out["parts"]] == ["ただの文。", "二行目！"]
