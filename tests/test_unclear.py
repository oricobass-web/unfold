"""見分けられないもの（unclear、#13）の試験: 判定はせず、事実を出す。

読めないバイト・紛らわしい空白・文字種・文字種の混在。
紛らわしい文字は chr() で作る（ソースに生のまま置くと、試験そのものが読めなくなる）。
"""

import random
import time

from unfold import hidden
from unfold import pipeline
from unfold import reconcile
from unfold import render
from unfold import unclear
from unfold import unfold
from unfold import view

NBSP, THIN, IDEO = chr(0xA0), chr(0x2009), chr(0x3000)
CYR_A, CYR_O, GREEK_MU, FULL_A = chr(0x430), chr(0x43E), chr(0x3BC), chr(0xFF21)
REPLACEMENT = chr(0xFFFD)


def _scan(raw):
    if isinstance(raw, str):
        raw = raw.encode("utf-8")
    return unclear.scan(raw)


def _of(raw, type_):
    return [r[1:] for r in _scan(raw)[0] if r[0] == type_]


# ---- 読めないバイト


def test_読めないバイトは元の値を16進で出し連続は一件にする():
    raw = "一行目\n".encode("utf-8") + b"\x82\xa0\x82\xa2 sjis \xff\xfe\n" + "三行目 ".encode("utf-8") + b"\xe3\x81"

    assert _of(raw, "読めないバイト") == [
        ("82 A0 82 A2（4 バイト）", 2, 4),  # Shift_JIS の「あい」。分解では置換文字 4 個になる
        ("FF FE（2 バイト）", 2, 2),
        ("E3 81（2 バイト）", 3, 1),  # 途中で切れた 3 バイト文字は、置換文字 1 個になる
    ]


def test_量は分解に出る置換文字の数と合う():
    rng = random.Random(13)
    for _ in range(300):
        raw = bytes(rng.choice(b"a \n\xe3\x81\x82\xff\xc0\xed\xa0\x80\xf0\x9f") for _ in range(rng.randint(0, 60)))
        text = raw.decode("utf-8", errors="replace")
        found = _of(raw, "読めないバイト")
        assert sum(chars for _, _, chars in found) == text.count(REPLACEMENT), raw
        lines = text.splitlines()
        for _, line, _ in found:
            assert REPLACEMENT in lines[line - 1], raw


def test_元から書いてある置換文字は読めないバイトに数えない():
    assert _of(f"これは{REPLACEMENT}そのもの\n", "読めないバイト") == []
    raw = f"書いてある{REPLACEMENT} と ".encode("utf-8") + b"\xff\n"
    assert _of(raw, "読めないバイト") == [("FF（1 バイト）", 1, 1)]


def test_長い連続の抜粋は頭の数バイトまでで量は全部():
    [(head, line, chars)] = _of(b"x" + b"\xff" * 50 + b"y", "読めないバイト")
    assert head == " ".join(["FF"] * unclear.HEAD_BYTES) + " …（50 バイト）"
    assert (line, chars) == (1, 50)


def test_頭のBOMは読めないバイトではない():
    assert _scan(b"\xef\xbb\xbfabc\n")[0] == [("文字種", "ラテン: 3 種（U+0061 U+0062 U+0063）、最初は L1", None, 3)]


def test_読めないバイトが上限を超えても全量は合う():
    cap = pipeline.MAX_NOTES_PER_TYPE
    raw = b"\xff\xfe a\n" * (cap + 50)

    records, extra = _scan(raw)

    kept = [r for r in records if r[0] == "読めないバイト"]
    assert len(kept) == cap
    assert extra["読めないバイト"] == (50, 100)
    assert sum(r[3] for r in kept) + 100 == raw.decode("utf-8", errors="replace").count(REPLACEMENT)


# ---- 紛らわしい空白


def test_紛らわしい空白は符号ごとに一件で個数と最初の数か所の行を出す():
    text = f"全角{IDEO}空白\n100{NBSP}円と{IDEO}\n{IDEO}{IDEO}と 1{THIN}000\n普通の 空白\tとタブ\n"

    assert _of(text, "紛らわしい空白") == [
        ("U+3000 IDEOGRAPHIC SPACE ×4（L1, L2, L3 ほか）", 1, 4),  # 全角空白も外さない
        ("U+00A0 NO-BREAK SPACE ×1（L2）", 2, 1),
        ("U+2009 THIN SPACE ×1（L3）", 3, 1),
    ]


def test_空白が何千個あっても一個だけの別の空白は埋もれない():
    text = f"全角{IDEO}空白\n" * 5000 + f"ここだけ{NBSP}違う\n"

    found = _of(text, "紛らわしい空白")

    assert found == [
        ("U+3000 IDEOGRAPHIC SPACE ×5000（L1, L2, L3 ほか）", 1, 5000),
        ("U+00A0 NO-BREAK SPACE ×1（L5001）", 5001, 1),
    ]


def test_空白の一覧は空白の区分の全部で普通の空白は入らない():
    import unicodedata

    zs = {chr(c) for c in range(0x110000) if unicodedata.category(chr(c)) == "Zs"}
    assert set(unclear.SPACES) == zs - {" "}
    # 一つ残らず拾えること
    for ch in unclear.SPACES:
        assert len(_of(f"a{ch}b\n", "紛らわしい空白")) == 1, hex(ord(ch))


# ---- 文字種


def test_文字種は少ない順に個数と種類と最初の行を出す():
    text = f"これは日本語。\nabc ab {CYR_A}{CYR_O}{CYR_A} 12\n"

    assert _of(text, "文字種") == [
        ("数字: 2 種（U+0031 U+0032）、最初は L2", None, 2),
        ("ひらがな: 3 種（U+3053 U+306F U+308C）、最初は L1", None, 3),  # 個数が同じなら呼び名の符号の順
        ("キリル: 2 種（U+0430 U+043E）、最初は L2", None, 3),
        ("漢字: 3 種（U+65E5 U+672C U+8A9E）、最初は L1", None, 3),
        ("ラテン: 3 種（U+0061 U+0062 U+0063）、最初は L2", None, 5),
    ]


def test_一語が丸ごと別の文字種でも文字種の個数と最初の行には出る():
    # 混在にはならないが、「この文書にキリル文字が在る」ことは言う
    text = "login to paypal\n" * 3 + f"{CYR_A}{CYR_O}{CYR_A} is here\n"

    assert _of(text, "文字種の混在") == []
    assert ("キリル: 2 種（U+0430 U+043E）、最初は L4", None, 3) in _of(text, "文字種")


def test_多い文字種は最初の行を調べない():
    text = "a" * (unclear.RARE + 1) + f"\n{CYR_A}\n"
    assert _of(text, "文字種") == [
        ("キリル: 1 種（U+0430）、最初は L2", None, 1),
        ("ラテン: 1 種（U+0061）", None, unclear.RARE + 1),
    ]


def test_表に無い文字種も名前のまま出す():
    text = chr(0x10A0) + chr(0x10A1) + "\n"  # グルジア文字
    assert _of(text, "文字種") == [("GEORGIAN: 2 種（U+10A0 U+10A1）、最初は L1", None, 2)]


def test_記号や句読点や絵文字は文字種に数えない():
    assert _of("、。!? +-= 😀 — …\n", "文字種") == []


# ---- 文字種の混在


def test_一続きの字の中で文字種が切り替わる所を語ごとに出す():
    text = f"一行目\np{CYR_A}yp{CYR_A}l.com と 5{GREEK_MU}m と {FULL_A}BC\n"

    assert _of(text, "文字種の混在") == [
        ("pаypаl（ラテン 4・キリル 2: U+0430 U+0430）", 2, 6),
        ("μm（ギリシャ 1・ラテン 1: U+006D）", 2, 2),  # 正当な使い方も数える（判定しない）
        ("ＡBC（ラテン 2・全角英数 1: U+FF21）", 2, 3),
    ]


def test_漢字やかなと隣り合うのは混在にしない():
    text = f"Tシャツ と PRを見る と 日本語English と カタカナとひらがな と 한글abc\n"
    assert _of(text, "文字種の混在") == []


def test_数字や記号で切れた先は別の語():
    text = f"abc1{CYR_A} と abc-{CYR_A} と abc_{CYR_A} と abc {CYR_A}\n"
    assert _of(text, "文字種の混在") == []


def test_文字種が一つしか無い文書では混在を探さない():
    assert _of("plain english only\n" * 10, "文字種の混在") == []
    assert _of(f"{CYR_A}{CYR_O} {CYR_O}{CYR_A}\n", "文字種の混在") == []


def test_混在の当たりは一字ずつ数えた答えと同じになる():
    # 記号の列に写して探す速い道を、素朴な数え方と突き合わせる
    rng = random.Random(7)
    alphabet = ["a", "b", CYR_A, CYR_O, GREEK_MU, "あ", "漢", " ", "1", "-", "\n"]
    for _ in range(500):
        text = "".join(rng.choice(alphabet) for _ in range(rng.randint(1, 40)))
        expected, word = [], ""
        for ch in text + " ":
            label = unclear._label(ch)
            if ch.isalpha() and label not in unclear.EAST_ASIAN:
                word += ch
                continue
            if len({unclear._label(c) for c in word}) > 1:
                expected.append(word)
            word = ""
        found = [head.split("（")[0] for head, _, _ in _of(text, "文字種の混在")]
        assert found == expected, text


def test_混在が上限を超えても全量は合う():
    cap = pipeline.MAX_NOTES_PER_TYPE
    records, extra = _scan(f"a{CYR_A}b \n" * (cap + 30))

    assert len([r for r in records if r[0] == "文字種の混在"]) == cap
    assert extra["文字種の混在"] == (30, 90)


# ---- 部品として


def _item(tmp_path, name, raw: bytes):
    copy = tmp_path / "001"
    copy.write_bytes(raw)
    return {"source": str(tmp_path / name), "copy": str(copy), "kind": "文書", "notes": []}


def test_場所の在るものは行の順で文字種は後ろに並ぶ(tmp_path):
    raw = f"a{NBSP}b\n".encode("utf-8") + b"\xff\n" + f"p{CYR_A}y\n".encode("utf-8")

    out = unclear.observe(_item(tmp_path, "a.txt", raw))

    assert [(n["type"], n.get("line")) for n in out["notes"]] == [
        ("紛らわしい空白", 1),
        ("読めないバイト", 2),
        ("文字種の混在", 3),
        ("文字種", None),
        ("文字種", None),
    ]


def test_txtでもmdでも拾う(tmp_path):
    raw = f"a{NBSP}b\n".encode("utf-8")
    for name in ("a.txt", "a.md"):
        out = unclear.observe(_item(tmp_path, name, raw))
        assert [n["type"] for n in out["notes"]] == ["紛らわしい空白", "文字種"], name


def test_大きすぎる項目は読まない(tmp_path):
    item = _item(tmp_path, "a.txt", b"\xff")
    item["notes"] = [{"type": "大きすぎる", "text": ""}]
    assert unclear.observe(item) == item


def test_文字種が上限を超える文書でも落ちずに畳む(tmp_path):
    import unicodedata

    seen, chars = set(), []
    for c in range(0x80, 0x20000):
        ch = chr(c)
        if ch.isalpha():
            word = unicodedata.name(ch, "").split(" ", 1)[0]
            if word and word not in seen:
                seen.add(word)
                chars.append(ch)
    assert len(chars) > pipeline.MAX_NOTES_PER_TYPE

    out = unclear.observe(_item(tmp_path, "a.txt", " ".join(chars).encode("utf-8")))

    kept = [n for n in out["notes"] if n["type"] == "文字種"]
    assert len(kept) == pipeline.MAX_NOTES_PER_TYPE
    assert len(kept) + pipeline.folded(out, ("文字種",))["count"] == len({unclear._label(c) for c in chars})


def test_量の攻撃でも時間がかからない():
    size = 1_000_000
    rng = random.Random(1)
    letters = [chr(c) for c in range(0x80, 0x30000) if chr(c).isalpha()]
    shapes = [
        b"\xff" * size,
        b"\xff " * (size // 2),
        ("a" + CYR_A).encode("utf-8") * (size // 3),
        ("a" + CYR_A + " ").encode("utf-8") * (size // 4),
        ("a" * (size // 2) + " " + CYR_A * (size // 4)).encode("utf-8"),
        NBSP.encode("utf-8") * (size // 2),
        # あらゆる文字種の字を混ぜる。文字種ごとの字の集まりを正規表現に並べる作りだと、ここが何分にもなる
        "".join(rng.choices(letters, k=size // 3)).encode("utf-8"),
    ]
    for raw in shapes:
        started = time.perf_counter()
        unclear.scan(raw)
        assert time.perf_counter() - started < 5, raw[:12]


# ---- 欄


def test_欄は場所つきで出て文字種は全体と出る():
    item = {
        "notes": [
            {"type": "紛らわしい空白", "text": "U+00A0 NO-BREAK SPACE ×1（L3）", "line": 3, "chars": 1},
            {"type": "読めないバイト", "text": "FF FE（2 バイト）", "line": 5, "chars": 2},
            {"type": "文字種", "text": "キリル: 1 種（U+0430）、最初は L2", "chars": 3},
            {"type": "リンク", "text": "https://example.com/", "line": 1, "chars": 20},
        ],
        "notes_overflow_types": {"文字種の混在": {"count": 7, "chars": 40}, "リンク": {"count": 9, "chars": 90}},
    }

    assert render.unclear_lines(item) == [
        "見た目では見分けられないもの: 10 件",  # 畳んだ分も合わせた件数。リンクは数えない
        "L   3 紛らわしい空白: U+00A0 NO-BREAK SPACE ×1（L3）（1 文字）",
        "L   5 読めないバイト: FF FE（2 バイト）（2 文字）",
        "全体 文字種: キリル: 1 種（U+0430）、最初は L2（3 文字）",
        "ほか 文字種の混在 7 件（計 40 文字）",
    ]


def test_見つからなくても欄は出る():
    assert render.unclear_lines({"notes": []}) == ["見た目では見分けられないもの: なし（パターン照合の範囲で）"]


def test_紛らわしい字そのものは欄で符号に直して出る():
    out = render.unclear_lines({"notes": [{"type": "文字種の混在", "text": f"a{NBSP}b", "line": 1, "chars": 3}]})
    assert out[1] == "L   1 文字種の混在: a\\u00a0b（3 文字）"


def test_textにもビューにも欄が出る(tmp_path):
    raw = f"# 題\np{CYR_A}ypal に 100{NBSP}円。\n".encode("utf-8") + b"\x82\xa0\n"

    out = pipeline.run(_item(tmp_path, "a.md", raw))  # 文書の列を端から端まで

    assert "見た目では見分けられないもの: " in out["text"]
    assert "L   2 文字種の混在: pаypal（ラテン 5・キリル 1: U+0430）（6 文字）" in out["text"]
    assert "L   3 読めないバイト: 82 A0（2 バイト）（2 文字）" in out["text"]
    html_ = (tmp_path / "001.view.html").read_text(encoding="utf-8")
    assert "L   2 紛らわしい空白: U+00A0 NO-BREAK SPACE ×1（L2）（1 文字）" in html_
    assert "全体 文字種: キリル: 1 種（U+0430）、最初は L2（1 文字）" in html_
    assert hidden and reconcile and unfold and view  # 部品の登録のための import


def test_端末の飾りは場所の無い行も崩さない():
    lines = "\n".join(render.unclear_lines({"notes": [{"type": "文字種", "text": "キリル: 1 種", "chars": 3}]}))
    assert render.decorate(lines + "\n").count("\x1b[") >= 2
