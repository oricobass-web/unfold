"""隠れた部位（hidden、#13）の試験: ネイティブ表示に出ないものを、黙って隠させない。"""

import time

import hidden
import pipeline
import render
import unfold


def _item(tmp_path, name, content: str, notes=None):
    copy = tmp_path / "001"
    copy.write_bytes(content.encode("utf-8"))
    return {"source": str(tmp_path / name), "copy": str(copy), "kind": "文書", "notes": notes or []}


def _found(tmp_path, name, content):
    out = hidden.observe(_item(tmp_path, name, content))
    return [(n["type"], n["text"], n["line"], n["chars"]) for n in out["notes"]]


def test_見えない文字は連続を一件にまとめ符号の名前と行と量で出る(tmp_path):
    text = "一行目\n請求書\u202egnp.exe と \u200b\u200b\u200b\u200d の後\n"

    assert _found(tmp_path, "a.txt", text) == [
        ("見えない文字", "U+202E", 2, 1),
        ("見えない文字", "U+200B×3 U+200D", 2, 4),
    ]


def test_抜粋は頭の数種類までで文字そのものは出さない(tmp_path):
    run = "\u200b\u200c\u200d\u2060\u2061\u2062"

    [(type_, head, _, chars)] = _found(tmp_path, "a.txt", f"x{run}y\n")

    assert (type_, chars) == ("見えない文字", 6)
    assert head == "U+200B U+200C U+200D U+2060 …"
    assert head.isprintable()


def test_タグ文字や異体字セレクタや制御文字も数えタブと普通の文字は数えない(tmp_path):
    smuggled = "".join(chr(0xE0000 + ord(c)) for c in "hi")  # タグ文字で運ばれた文字
    text = f"絵文字 😀 と\tタブ、全角　空白、a{smuggled}b\ufe0fc\x1b[31md\x00e\u00adf\n"

    found = _found(tmp_path, "a.txt", text)

    assert [f[1] for f in found] == ["U+E0068 U+E0069", "U+FE0F", "U+001B", "U+0000", "U+00AD"]


def test_見えない行区切りはLFとCRLF以外を種類の名前つきで出す(tmp_path):
    text = "a\x0bb\u2028c\rd\r\ne\x85f\x0cg\n"

    assert _found(tmp_path, "a.txt", text) == [
        ("見えない行区切り", "VT", 1, 1),
        ("見えない行区切り", "U+2028", 2, 1),
        ("見えない行区切り", "CR", 3, 1),
        ("見えない行区切り", "NEL", 5, 1),
        ("見えない行区切り", "FF", 6, 1),
    ]


def test_行番号は分解と同じ数え方になる(tmp_path):
    text = "一。\x0b二。\u2028三\u200b。\n"
    item = _item(tmp_path, "a.txt", text)

    parts = unfold.parse(item)["parts"]
    notes = hidden.observe(item)["notes"]

    zero_width = next(n for n in notes if n["text"] == "U+200B")
    assert zero_width["line"] == 3
    assert [p["line"] for p in parts if "三" in p["text"]] == [3]


def test_コメントは行をまたいでも一件で始まりの行と全量が出る(tmp_path):
    text = "# 題\n本文 <!-- 隠した\n二行目\n三行目 --> 続き <!--二つ目-->\n"

    assert _found(tmp_path, "a.md", text) == [
        ("コメント", "<!-- 隠した\n二行目\n三行目 -->", 2, 20),
        ("コメント", "<!--二つ目-->", 4, 10),
    ]


def test_閉じていないコメントは文書の最後までを隠すものとして数える(tmp_path):
    text = "見える。\n<!-- ここから先は全部隠れる\n" + "秘密の行。\n" * 50

    [(type_, head, line, chars)] = _found(tmp_path, "a.md", text)

    assert (type_, line) == ("コメント", 2)
    assert chars == len(text) - len("見える。\n")  # 始まりから最後まで
    assert head == text[5 : 5 + hidden.HEAD_CHARS]


def test_コメントの閉じ方の変種も拾う(tmp_path):
    text = "a<!-->b<!--->c<!-- x --!>d<!---->e<!-- -- -->f\n"

    assert [f[1] for f in _found(tmp_path, "a.md", text)] == [
        "<!-->",
        "<!--->",
        "<!-- x --!>",
        "<!---->",
        "<!-- -- -->",
    ]


def test_コメントはmdだけでtxtでは数えない(tmp_path):
    assert _found(tmp_path, "a.txt", "a <!-- 文字として見える --> b\n") == []


def test_コードの中のコメントも数える側に倒す(tmp_path):
    text = "```\n<!-- コードの中 -->\n```\n"
    assert [f[0] for f in _found(tmp_path, "a.md", text)] == ["コメント"]


def test_普通の文書には何も付かない(tmp_path):
    text = "# 題\r\n\r\n日本語の本文。English text, 123.\r\n- 箇条書き\r\n"
    assert _found(tmp_path, "a.md", text) == []


def test_リンクを上限まで並べても見えない文字の場所は埋もれない(tmp_path):
    # 枠が階層で一つだと、先に並べたリンクが枠を使い切り、後ろの観察は場所ごと畳まれる
    text = "[t](x)" * (pipeline.MAX_NOTES_PER_TYPE + 50) + "\n\n請求書\u202egnp.exe\n"
    item = hidden.observe(unfold.parse(_item(tmp_path, "a.md", text)))

    kept = [n for n in item["notes"] if n["type"] == "見えない文字"]
    assert kept == [{"type": "見えない文字", "text": "U+202E", "line": 3, "chars": 1}]
    assert pipeline.folded(item, ("リンク",)) == {"count": 50, "chars": 50 * len("[t](x)")}
    assert pipeline.folded(item, pipeline.HIDDEN_TYPES) is None


def test_何万個並べても時間内に畳んで数え全量は必ず出る(tmp_path):
    cap = pipeline.MAX_NOTES_PER_TYPE
    cases = [
        ("a.md", "a\u200b" * 120000 + "\n", "見えない文字", 120000, 120000),  # 240KB・1 行
        ("a.md", "\u200b" * 240000 + "\n", "見えない文字", 1, 240000),  # 一つの長い連続
        ("a.md", "<!--" * 60000 + "\n", "コメント", 1, 240001),  # 閉じない書き出しの山 = 最後まで一件
        ("a.md", "<!-->" * 48000 + "\n", "コメント", 48000, 240000),
        ("a.md", "<!--a" * 48000 + "-->\n", "コメント", 1, 240003),
        ("a.md", "<!-- --!>" * 26000 + "\n", "コメント", 26000, 234000),  # --> が一つも無い: 探し直さない
        ("a.txt", "a\x0b" * 120000 + "\n", "見えない行区切り", 120000, 120000),
    ]
    for name, text, type_, count, chars in cases:
        start = time.monotonic()
        out = hidden.observe(_item(tmp_path, name, text))
        elapsed = time.monotonic() - start

        kept = [n for n in out["notes"] if n["type"] == type_]
        folded = pipeline.folded(out, (type_,)) or {"count": 0, "chars": 0}
        assert elapsed < 5, text[:10]
        assert len(kept) == min(count, cap), text[:10]
        assert len(kept) + folded["count"] == count, text[:10]
        assert sum(n["chars"] for n in kept) + folded["chars"] == chars, text[:10]


def test_大きすぎる項目は読まない(tmp_path):
    item = _item(tmp_path, "a.md", "<!-- x -->\u200b\n", notes=[{"type": "大きすぎる", "text": ""}])
    assert hidden.observe(item) == item


def test_欄は件数と量と場所つきで出て畳んだ分は種類ごとに出る(tmp_path):
    item = {
        "notes": [
            {"type": "見えない文字", "text": "U+202E", "line": 3, "chars": 1},
            {"type": "コメント", "text": "<!-- 隠した\n二行目", "line": 5, "chars": 60},
            {"type": "リンク", "text": "https://example.com/", "line": 1, "chars": 20},
        ],
        "notes_overflow_types": {
            "見えない行区切り": {"count": 4, "chars": 4},
            "リンク": {"count": 9, "chars": 90},
        },
    }

    assert render.hidden_lines(item) == [
        "ネイティブ表示では見えないもの: 6 件・65 文字",  # 畳んだ分も合わせた全量。リンクは数えない
        "L   3 見えない文字: U+202E（1 文字）",
        "L   5 コメント: <!-- 隠した\\u000a二行目…（60 文字）",
        "ほか 見えない行区切り 4 件（計 4 文字）",
    ]


def test_見つからなくても欄は出る():
    assert render.hidden_lines({"notes": []}) == ["ネイティブ表示では見えないもの: なし（パターン照合の範囲で）"]


def test_textにもビューにも欄が出る(tmp_path):
    import reconcile
    import unclear
    import view

    item = _item(tmp_path, "a.md", "# 題\n本文\u200b。<!-- 隠した -->\n")
    out = pipeline.run(item)  # 文書の列を端から端まで

    assert "ネイティブ表示では見えないもの: 2 件・13 文字" in out["text"]
    assert "L   2 見えない文字: U+200B（1 文字）" in out["text"]
    html_ = (tmp_path / "001.view.html").read_text(encoding="utf-8")
    assert "L   2 コメント: &lt;!-- 隠した --&gt;（12 文字）" in html_
    assert reconcile and unclear and view  # 部品の登録のための import
