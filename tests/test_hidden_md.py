"""隠れた部位（hidden、#13）のうち、Markdown でだけ拾うものの試験。

文字参照・フロントマター・参照定義・隠す指定・タグの属性。どれも描画すると姿が変わるか消える。
見えない文字は chr() で作る（ソースに生のまま置かない。tests/test_sources.py が見張る）。
"""

import html
import html.entities
import random
import time

from unfold import hidden
from unfold import pipeline
from unfold import render

NEL = chr(0x85)
LS = chr(0x2028)


def _item(tmp_path, name, content: str):
    copy = tmp_path / "001"
    copy.write_bytes(content.encode("utf-8"))
    return {"source": str(tmp_path / name), "copy": str(copy), "kind": "文書", "notes": []}


def _found(tmp_path, content, name="a.md"):
    out = hidden.observe(_item(tmp_path, name, content))
    return [(n["type"], n["text"], n["line"], n["chars"]) for n in out["notes"]]


def _of(found, type_):
    return [f[1:] for f in found if f[0] == type_]


# ---- 文字参照


def test_文字参照は書かれた形と描画したときの文字で出る(tmp_path):
    text = "一行目\n請求書&#8238;gnp.exe と &#x6a;&#97;&#118;&#97;script: と &amp; と &copy 2026\n"

    assert _found(tmp_path, text) == [
        ("文字参照", "&#8238; → U+202E", 2, 7),  # 描画すると表示順を逆にする文字になる
        ("文字参照", "&#x6a;&#97;&#118;&#97; → java", 2, 22),  # 普通の字を参照で書いて照合をすり抜ける形
        ("文字参照", "&amp; → &", 2, 5),  # 正当な使い方も数える（判定しない）
        ("文字参照", "&copy → ©", 2, 5),  # ; が無くても通じる古い名前
    ]


def test_見えない文字や空白や範囲外になる参照は符号の名前で出る(tmp_path):
    [(type_, head, line, chars)] = _found(tmp_path, "x&zwj;&nbsp;&#0;&#x110000;&#xD800;y\n")

    assert (type_, line, chars) == ("文字参照", 1, 33)
    assert head == "&zwj;&nbsp;&#0;&#x110000;&#xD800; → U+200D U+00A0 U+FFFD U+FFFD U+FFFD"
    assert head.isprintable()


def test_文字にならない参照も空のまま出さない(tmp_path):
    assert _of(_found(tmp_path, "a&#1;b\n"), "文字参照") == [("&#1; → （文字にならない）", 1, 4)]


def test_参照でないものは数えない(tmp_path):
    text = "AT&T と R&D と & と &; と &# と &#x と &#xg; と &nosuchname; と a&&b\n"
    assert _found(tmp_path, text) == []


def test_古い名前は後ろに字が続いても頭の一致で通じる(tmp_path):
    # ブラウザも html.unescape も、&notit; を「¬it;」にする。&notin; は一つの名前
    assert _of(_found(tmp_path, "&notit; &notin; &ampere\n"), "文字参照") == [
        ("&not → ¬", 1, 4),
        ("&notin; → ∉", 1, 7),
        ("&amp → &", 1, 4),
    ]


def test_長い連続の抜粋は頭の数個までで量は全部を数える(tmp_path):
    run = "&#97;" * 50

    [(_, head, _, chars)] = _found(tmp_path, f"x{run}y\n")

    assert chars == 250
    assert head == "&#97;" * hidden.HEAD_REFS + "… → " + "a" * hidden.HEAD_REFS


def _unescape_by_pattern(text):
    one, _ = hidden._ref_patterns()
    return one.sub(lambda m: html.unescape(m.group()), text)


def test_何が文字参照かはhtml_unescapeと同じ答えになる():
    # 元の書き方（html.unescape）を仕様として突き合わせる: 当たりだけを解いた結果が、全体を解いた結果と同じ
    names = list(html.entities.html5)
    cases = ["&" + n for n in names]
    cases += ["&" + n.rstrip(";") for n in names]  # ; を取った形（古い名前だけが通じる）
    cases += ["&" + n.rstrip(";") + tail for n in names[::7] for tail in ("x", "1;", "it;", ";;", "&amp;")]
    cases += ["&#0;", "&#1;", "&#9;", "&#128;", "&#159;", "&#xD800;", "&#x10FFFF;", "&#x110000;", "&#99999999999;", "&#x41", "&#65", "&#X41;"]
    cases += ["&", "&&", "&;", "&#;", "&#x;", "&#xg;", "& amp;", "&a", "&am", "&amp", "&AMP", "&Amp;", "&x" * 40, "&" + "a" * 40 + ";"]
    for case in cases:
        assert _unescape_by_pattern(case) == html.unescape(case), case

    rng = random.Random(13)
    alphabet = "&&&##;;xXaAmpnotiglLtT01 "
    for _ in range(3000):
        text = "".join(rng.choice(alphabet) for _ in range(rng.randint(1, 30)))
        assert _unescape_by_pattern(text) == html.unescape(text), text


def test_連続の当たりは一つずつの当たりを隙間なく並べたものと同じ():
    one, runs = hidden._ref_patterns()
    rng = random.Random(7)
    alphabet = "&&&##;;xaAmpnot01 "
    for _ in range(2000):
        text = "".join(rng.choice(alphabet) for _ in range(rng.randint(1, 40)))
        singles = [m.span() for m in one.finditer(text)]
        merged = []
        for start, end in singles:
            if merged and merged[-1][1] == start:
                merged[-1] = (merged[-1][0], end)
            else:
                merged.append((start, end))
        assert [m.span() for m in runs.finditer(text)] == merged, text


# ---- フロントマター


def test_フロントマターは頭から閉じまでを一件で数える(tmp_path):
    text = "---\ntitle: 請求書\nnote: ここは本文に出ない\n---\n# 題\n"

    assert _of(_found(tmp_path, text), "フロントマター") == [("---\ntitle: 請求書\nnote: ここは本文に出ない\n---", 1, 34)]


def test_フロントマターの閉じ方と閉じない形(tmp_path):
    def front(text):
        return [chars for _, _, chars in _of(_found(tmp_path, text), "フロントマター")]

    assert front("---\na: 1\n...\n本文\n") == [12]  # YAML は ... でも閉じる
    assert front("+++\na = 1\n+++\n本文\n") == [13]  # TOML
    assert front("---\r\na: 1\r\n---\r\n本文\r\n") == [14]  # CRLF
    assert front("---\n---\n本文\n") == [7]  # 空
    assert front("--- \na: 1\n---\t\n") == [14]  # 後ろの空白は許す
    assert front("---\na: 1\n本文\n") == []  # 閉じが無ければ本文として出る（隠れない）
    assert front("+++\na = 1\n---\n") == []  # 開きと閉じの記号が合わない
    assert front("本文\n---\na: 1\n---\n") == []  # 頭でなければ区切り線
    assert front("----\na: 1\n----\n") == []
    assert front("") == []


def test_BOMつきでもフロントマターを拾う(tmp_path):
    copy = tmp_path / "001"
    copy.write_bytes(b"\xef\xbb\xbf---\na: 1\n---\n")
    out = hidden.observe({"source": "a.md", "copy": str(copy), "kind": "文書", "notes": []})
    assert [(n["type"], n["chars"]) for n in out["notes"]] == [("フロントマター", 12)]


# ---- 参照定義


def test_参照定義は行ごとに一件でコメント代わりの書き方も脚注も数える(tmp_path):
    text = '[id]: https://example.com "題"\n本文 [id] と [x]: 行の途中\n[//]: # (コメント代わり)\n   [^1]: 脚注\n    [code]: 字下げ 4 つはコード\n[]: 空\n'

    assert _of(_found(tmp_path, text), "参照定義") == [
        ('[id]: https://example.com "題"', 1, 29),  # 文書の頭の行
        ("[//]: # (コメント代わり)", 3, 17),
        ("   [^1]: 脚注", 4, 11),
    ]


def test_参照定義はどの行区切りの後でも拾い行番号は分解と同じ数え方(tmp_path):
    text = f"a\r[r]: 1\r\n[n]: 2{NEL}[e]: 3{LS}[u]: 4\x0c[f]: 5"

    found = _of(_found(tmp_path, text), "参照定義")

    assert found == [("[r]: 1", 2, 6), ("[n]: 2", 3, 6), ("[e]: 3", 4, 6), ("[u]: 4", 5, 6), ("[f]: 5", 6, 6)]
    lines = text.splitlines()
    for head, line, _ in found:
        assert lines[line - 1] == head


# ---- 隠す指定・タグの属性


def test_隠す指定は属性とタグの名前で拾いstyleの中身は読まない(tmp_path):
    text = (
        '<div style="font-size:0">a</div>\n'
        "<span hidden>b</span> <SPAN HIDDEN>c</SPAN>\n"
        "<input type=hidden value=x> <input type='hidden'>\n"
        "<details><summary>畳む</summary>中身</details> <Template>t</Template>\n"
        '<p style="color:red">色を付けるだけでも言う</p>\n'
    )

    assert _of(_found(tmp_path, text), "隠す指定") == [
        ('<div style="font-size:0">', 1, 25),
        ("<span hidden>", 2, 13),
        ("<SPAN HIDDEN>", 2, 13),
        ("<input type=hidden value=x>", 3, 27),
        ("<input type='hidden'>", 3, 21),
        ("<details>", 4, 9),
        ("<Template>", 4, 10),
        ('<p style="color:red">', 5, 21),  # 判定しない。白い文字かどうかは見ない
    ]


def test_属性を持つタグは属性の値が見えないので数え属性の無いタグは数えない(tmp_path):
    text = '<a href="https://example.com" title="画面に出ない文">a</a> <b>太字</b> <br /> <br/> <hr>\n<span data-x="ここに指示を置ける">y</span> <https://example.com> 1 < 2 > 0 <3\n'

    found = _found(tmp_path, text)

    assert _of(found, "タグの属性") == [
        ('<a href="https://example.com" title="画面に', 1, 46),  # 抜粋は頭の 40 文字、量は全部
        ('<span data-x="ここに指示を置ける">', 2, 25),
    ]
    assert _of(found, "隠す指定") == []


def test_行をまたぐタグも一件で始まりの行に付く(tmp_path):
    assert _of(_found(tmp_path, "一\n<div\n  hidden\n>x</div>\n"), "隠す指定") == [("<div\n  hidden\n>", 2, 15)]


def test_hiddenという字が値や本文に在るだけでは隠す指定にしない(tmp_path):
    found = _found(tmp_path, '<a class="hidden-xs">a</a> <p>hidden style</p> <a data-style=1>b</a>\n')

    assert _of(found, "隠す指定") == []
    assert [head for head, _, _ in _of(found, "タグの属性")] == ['<a class="hidden-xs">', "<a data-style=1>"]


# ---- 種類をまたぐ決めごと


def test_txtでは拾わない(tmp_path):
    text = "---\na: 1\n---\n[id]: x\n<div hidden>&#8238;</div>\n"
    assert _found(tmp_path, text, name="a.txt") == []
    assert len(_found(tmp_path, text, name="a.md")) == 4
    assert len(_found(tmp_path, text, name="A.MD")) == 4


def test_種類をまたいで行の順に並ぶ(tmp_path):
    zwsp = chr(0x200B)
    text = f"[id]: x\n<!-- c -->\n&amp;\n<div hidden>\n{zwsp}\n"
    assert [(f[0], f[2]) for f in _found(tmp_path, text)] == [
        ("参照定義", 1),
        ("コメント", 2),
        ("文字参照", 3),
        ("隠す指定", 4),
        ("見えない文字", 5),
    ]


def test_コードブロックの中でも数える(tmp_path):
    # ブロックの判定を入れると、判定のずれを突いて隠せる。見逃すより数えすぎる側
    text = "```\n<div hidden>&#8238;</div>\n[id]: x\n```\n"
    assert sorted(f[0] for f in _found(tmp_path, text)) == ["参照定義", "文字参照", "隠す指定"]


def test_上限を超えた分は種類ごとに畳み全量は合う(tmp_path):
    cap = pipeline.MAX_NOTES_PER_TYPE
    n = cap + 150
    shapes = {
        "文字参照": ("&#97; x\n", 5),
        "参照定義": ("[a]: b\n", 6),
        "隠す指定": ("<i hidden>\n", 10),
        "タグの属性": ("<i a=1>\n", 7),
    }
    text = "".join(unit * n for unit, _ in shapes.values())

    out = hidden.observe(_item(tmp_path, "a.md", text))

    for type_, (_, chars) in shapes.items():
        kept = [x for x in out["notes"] if x["type"] == type_]
        folded = pipeline.folded(out, (type_,))
        assert len(kept) == cap, type_
        assert folded == {"count": 150, "chars": 150 * chars}, type_
        assert sum(x["chars"] for x in kept) == cap * chars, type_


def test_一種類が溢れても他の種類の場所は消えない(tmp_path):
    # 参照定義を何千行並べても、その後ろの隠す指定は一件として場所つきで残る
    text = "[a]: b\n" * 5000 + "<div hidden>ここ</div>\n"

    found = _found(tmp_path, text)

    assert _of(found, "隠す指定") == [("<div hidden>", 5001, 12)]


def test_量の攻撃でも時間がかからない():
    # 当たりを一件ずつ Python で確かめる作りだと、ここが何十秒にもなる
    size = 1_000_000
    for unit in ("&", "&a", "&amp; ", "&#1;", "<a b>", "<a hidden>", "<", "<a ", "[", "[a]: b\n", "[\n", "---\n"):
        text = unit * (size // len(unit))
        started = time.perf_counter()
        hidden._scan_md(text)
        assert time.perf_counter() - started < 5, unit


# ---- 欄


def test_欄に出る抜粋は頭だけで量は全部(tmp_path):
    long_tag = '<div style="position:absolute;left:-9999px;top:-9999px;width:1px;height:1px">'
    out = hidden.observe(_item(tmp_path, "a.md", f"---\na: 1\n---\n{long_tag}x</div> &#8238;\n"))

    assert render.hidden_lines(out) == [
        f"ネイティブ表示では見えないもの: 3 件・{12 + len(long_tag) + 7} 文字",
        "L   1 フロントマター: ---\\u000aa: 1\\u000a---（12 文字）",
        f"L   4 隠す指定: {long_tag[:40]}…（{len(long_tag)} 文字）",
        "L   4 文字参照: &#8238; → U+202E（7 文字）",
    ]
